"""The live call copilot: GET /calls/state, POST /calls/transcript | card | start | reset (write secret), kept in DATA/calls.json."""
import asyncio, importlib, json, os, sys
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
SECRET = "s3cret-for-tests"
H = {"X-Vizier-Write": SECRET}


def load(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith("VIZIER_"):
            monkeypatch.delenv(k)
    (tmp_path / "secret").write_text(SECRET + "\n")
    monkeypatch.setenv("VIZIER_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("VIZIER_WRITE_SECRET_FILE", str(tmp_path / "secret"))
    import vizier
    return importlib.reload(vizier)


@pytest.fixture
def vz(tmp_path, monkeypatch):
    return load(tmp_path, monkeypatch), tmp_path, monkeypatch


def run(v, fn):
    async def go():
        async with TestClient(TestServer(v.make_app())) as c:
            return await fn(c)
    return asyncio.run(go())


def test_state_shape_when_empty(vz):
    v, *_ = vz
    async def f(c):
        r = await c.get("/calls/state"); return r.status, await r.json()
    st, j = run(v, f)
    assert st == 200 and j["ok"] is True and j["active"] is False and j["title"] == ""
    assert j["transcript"] == [] and j["cards"] == [] and "updated_at" in j


def test_append_then_interim_replaced_by_id(vz):
    v, *_ = vz
    async def f(c):
        await c.post("/calls/start", json={"title": "t"}, headers=H)   # a call must be open: Calls shows real call lines only
        a = await (await c.post("/calls/transcript", json={"speaker": "THEM", "text": "how much", "final": False}, headers=H)).json()
        b = await (await c.post("/calls/transcript", json={"speaker": "ME", "text": "hello", "final": True}, headers=H)).json()
        a2 = await (await c.post("/calls/transcript", json={"speaker": "THEM", "text": "how much does it cost", "final": True, "id": a["id"]}, headers=H)).json()
        return a, b, a2, await (await c.get("/calls/state")).json()
    a, b, a2, st = run(v, f)
    assert a["final"] is False and a["speaker"] == "THEM" and a2["id"] == a["id"] and b["id"] != a["id"]
    assert [x["text"] for x in st["transcript"]] == ["how much does it cost", "hello"]
    assert st["transcript"][0]["final"] is True and st["transcript"][1]["speaker"] == "ME"


def test_cards_append_and_caps(vz):
    v, *_ = vz
    async def f(c):
        await c.post("/calls/start", json={"title": "t"}, headers=H)   # a call must be open: Calls shows real call lines only
        for i in range(55):
            r = await c.post("/calls/card", json={"asked": f"q{i}", "say": "s", "next": "n"}, headers=H)
            assert r.status == 200
        for i in range(310):
            await c.post("/calls/transcript", json={"speaker": "ME", "text": f"l{i}", "final": True}, headers=H)
        return await (await c.get("/calls/state")).json()
    st = run(v, f)
    assert len(st["cards"]) == 50 and st["cards"][-1]["asked"] == "q54" and set(st["cards"][0]) == {"id", "t", "asked", "say", "next", "source", "used"}
    assert len(st["transcript"]) == 300 and st["transcript"][-1]["text"] == "l309"


def test_start_and_reset(vz):
    v, *_ = vz
    async def f(c):
        await c.post("/calls/transcript", json={"speaker": "ME", "text": "old", "final": True}, headers=H)
        await c.post("/calls/start", json={"title": "Demo call"}, headers=H)
        s1 = await (await c.get("/calls/state")).json()
        await c.post("/calls/card", json={"asked": "a", "say": "b", "next": "c"}, headers=H)
        await c.post("/calls/reset", headers=H)
        return s1, await (await c.get("/calls/state")).json()
    s1, s2 = run(v, f)
    assert s1["title"] == "Demo call" and s1["active"] is True and s1["transcript"] == [] and s1["cards"] == []
    assert s2["active"] is False and s2["cards"] == [] and s2["transcript"] == []


def test_persists_across_a_module_reload(vz):
    v, tmp, mp = vz
    async def f(c):
        await c.post("/calls/start", json={"title": "Kept"}, headers=H)
        await c.post("/calls/transcript", json={"speaker": "THEM", "text": "hi", "final": True}, headers=H)
        await c.post("/calls/card", json={"asked": "a", "say": "b", "next": "c"}, headers=H)
    run(v, f)
    assert json.loads((tmp / "data" / "calls.json").read_text())["title"] == "Kept"
    assert sorted(p.name for p in (tmp / "data").iterdir()) == ["calls.json"]   # nothing else is written
    v2 = importlib.reload(v)
    async def g(c):
        return await (await c.get("/calls/state")).json()
    st = run(v2, g)
    assert st["title"] == "Kept" and st["active"] is True and st["transcript"][0]["text"] == "hi" and st["cards"][0]["say"] == "b"


@pytest.mark.parametrize("path", ["/calls/transcript", "/calls/card", "/calls/start", "/calls/reset"])
def test_posts_need_the_secret_and_get_is_open(vz, path):
    v, *_ = vz
    async def f(c):
        r1 = await c.post(path, json={"text": "x", "speaker": "ME"})
        r2 = await c.post(path, json={"text": "x"}, headers={"X-Vizier-Write": "wrong"})
        r3 = await c.get("/calls/state")
        return r1.status, r2.status, r3.status, await r3.json()
    s1, s2, s3, j = run(v, f)
    assert (s1, s2, s3) == (403, 403, 200) and j["transcript"] == [] and j["cards"] == []


def test_listen_needs_a_paired_device_token(vz):
    """POST /calls/listen opens the call only for a paired device (X-Vizier-Listen = DATA/listen.token); /calls/state stays armed and never goes active by itself."""
    v, *_ = vz

    async def f(c):
        await c.post("/calls/arm", json={"title": "Yusuf"})
        before = await (await c.get("/calls/state")).json()
        none = await c.post("/calls/listen", json={})
        bad = await c.post("/calls/listen", json={}, headers={"X-Vizier-Listen": "nope"})
        still = await (await c.get("/calls/state")).json()
        tok = v.listen_token()
        ok = await (await c.post("/calls/listen", json={}, headers={"X-Vizier-Listen": tok})).json()
        after = await (await c.get("/calls/state")).json()
        again = await (await c.post("/calls/listen", json={}, headers={"X-Vizier-Listen": tok})).json()
        return before, none.status, bad.status, still, ok, after, again, oct(v.DATA.joinpath("listen.token").stat().st_mode & 0o777)
    before, n, b, still, ok, after, again, mode = run(v, f)
    assert before["active"] is False and before["armed"]["title"] == "Yusuf"
    assert n == 403 and b == 403 and still["active"] is False
    assert ok["active"] is True and ok["title"] == "Yusuf" and after["active"] is True and again.get("already") is True
    assert mode == "0o600"


def test_listen_check_never_opens_a_call(vz):
    v, *_ = vz

    async def f(c):
        no = await c.get("/calls/listen/check")
        yes = await c.get("/calls/listen/check", headers={"X-Vizier-Listen": v.listen_token()})
        st = await (await c.get("/calls/state")).json()
        return no.status, yes.status, (await yes.json())["paired"], st["active"]
    assert run(v, f) == (403, 200, True, False)


def test_legacy_call_start_opens_the_one_call_model(tmp_path):
    """MCP start_call posts /call/start: it must open the call /lines, /bullets and /transcript use (they 409 with none open)."""
    import json, os, socket, subprocess, sys, time, urllib.request, urllib.error
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env = {k: v for k, v in os.environ.items() if not k.startswith("VIZIER_")}
    srv = subprocess.Popen([sys.executable, str(root / "server/vizier.py"), "--port", str(port)], env={**env, "VIZIER_DATA": str(tmp_path)})
    url = f"http://127.0.0.1:{port}"

    def req(path, body=None):
        r = urllib.request.Request(url + path, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        try:
            return 200, json.loads(urllib.request.urlopen(r, timeout=5).read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/health", timeout=1); break
            except OSError:
                time.sleep(0.1)
        assert req("/lines", {"ch": "them", "text": "x"})[0] == 409          # no call open
        st, j = req("/call/start", {"title": "Acme"})
        assert st == 200 and j["active"] and req("/calls/state")[1]["active"]
        assert req("/lines", {"ch": "them", "text": "Hello there"})[0] == 200
        assert req("/bullets", {"bullets": ["Hi"]})[0] == 200
        t = req("/transcript")[1]
        assert t["call_id"] and [l["text"] for l in t["lines"]] == ["Hello there"] and t["lines"][0]["ch"] == "them"
        assert req("/call/end", {})[0] == 200 and not req("/calls/state")[1]["active"]
    finally:
        srv.kill()


def test_each_armed_call_has_its_own_brief(vz):
    """UTO-13978: two calendar calls armed in turn; /calls/state returns each open call's own brief, never the other's."""
    v, *_ = vz
    async def f(c):
        out = []
        for eid, title, md in (("ev1", "Intro Acme", "# Acme\n## Goal\nsell A"), ("ev2", "Review Beta", "# Beta\n## Goal\nsell B")):
            await c.post("/calls/arm", json={"event_id": eid, "title": title, "markdown": md}, headers=H)
            armed = await (await c.get("/calls/state")).json()
            await c.post("/calls/start", json={"title": title}, headers=H)
            st = await (await c.get("/calls/state")).json()
            await c.post("/calls/reset", headers=H)
            out.append((armed["brief"], st["brief"], st["event_id"]))
        await c.post("/calls/briefs", json={"briefs": [{"id": "ev3", "title": "C", "goal": "sell C"}]}, headers=H)
        await c.post("/calls/arm", json={"event_id": "ev4", "title": "No brief"}, headers=H)
        await c.post("/calls/start", json={"title": "No brief"}, headers=H)
        none = (await (await c.get("/calls/state")).json())["brief"]
        await c.post("/calls/reset", headers=H)
        await c.post("/calls/arm", json={"event_id": "ev3", "title": "C"}, headers=H)
        three = (await (await c.get("/calls/state")).json())["brief"]
        return out, none, three
    out, none, three = run(v, f)
    assert out[0] == ("# Acme\n## Goal\nsell A",) * 2 + ("ev1",) and out[1][1].endswith("sell B") and out[1][2] == "ev2"
    assert none == "" and "sell C" in three


def test_drop_takes_back_an_interim_only(vz):
    """The STT worker drops an interim that turned out to be the far end heard again by the room mic; a final is never dropped."""
    v, *_ = vz
    async def f(c):
        await c.post("/calls/start", json={"title": "t"}, headers=H)
        a = await (await c.post("/calls/transcript", json={"speaker": "ME", "text": "could you tell me", "final": False}, headers=H)).json()
        b = await (await c.post("/calls/transcript", json={"speaker": "ME", "text": "real line", "final": True}, headers=H)).json()
        await c.post("/calls/transcript", json={"speaker": "ME", "id": a["id"], "drop": True}, headers=H)
        await c.post("/calls/transcript", json={"speaker": "ME", "id": b["id"], "drop": True}, headers=H)
        return await (await c.get("/calls/state")).json()
    st = run(v, f)
    assert [x["text"] for x in st["transcript"]] == ["real line"]
