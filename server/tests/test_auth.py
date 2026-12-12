"""Auth (server/auth.py): Vizier's own per-user tokens; no unix group, no shared host secret needed (UTO-12637)."""
import asyncio, importlib, json, os, stat, subprocess, sys
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith("VIZIER_"):
            monkeypatch.delenv(k)
    (tmp_path / "speaker-script.md").write_text("# T\n\n## 1 · open\nHello there.\n")
    monkeypatch.setenv("VIZIER_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("VIZIER_SPEAKER_SCRIPT", str(tmp_path / "speaker-script.md"))
    import auth
    importlib.reload(auth)
    return tmp_path


def app():
    import vizier
    return importlib.reload(vizier)


def run(v, fn):
    async def go():
        async with TestClient(TestServer(v.make_app())) as c:
            return await fn(c)
    return asyncio.run(go())


def test_no_credential_means_read_only(env):
    v = app()
    async def f(c):
        s = await (await c.get("/state")).json()
        return s["write_enabled"], (await c.post("/speaker-script", data="x\n")).status
    assert run(v, f) == (False, 403)


def test_user_token_writes_and_names_the_writer(env):
    import auth
    tok, row = auth.add_token("dana", "write")
    assert tok.startswith("vz_") and tok not in (env / "data" / "tokens.json").read_text()   # only the hash is kept
    assert stat.S_IMODE((env / "data" / "tokens.json").stat().st_mode) == 0o600
    v = app()
    async def f(c):
        bearer = await c.post("/speaker-script", data="# A\n\nOne.\n", headers={"Authorization": f"Bearer {tok}", "X-Vizier-Who": "spoof"})
        header = await c.post("/speaker-script", data="# B\n\nTwo.\n", headers={"X-Vizier-Write": tok})
        wrong = await c.post("/speaker-script", data="# C\n\nThree.\n", headers={"Authorization": "Bearer vz_nope"})
        s = await (await c.get("/state")).json()
        return bearer.status, header.status, wrong.status, s["write_enabled"]
    assert run(v, f) == (200, 200, 403, True)
    log = [json.loads(l) for l in (env / "data" / "script-writes.jsonl").read_text().splitlines()]
    assert [r.get("who") for r in log] == ["dana", "dana"]   # the token names the writer; X-Vizier-Who cannot spoof it


def test_revoke_takes_effect_on_the_next_request(env):
    import auth
    tok, _ = auth.add_token("dana")
    v = app()
    async def f(c):
        a = (await c.post("/speaker-script", data="# A\n\nOne.\n", headers={"X-Vizier-Write": tok})).status
        assert auth.revoke("dana") == 1
        b = (await c.post("/speaker-script", data="# B\n\nTwo.\n", headers={"X-Vizier-Write": tok})).status
        return a, b
    assert run(v, f) == (200, 403)


def test_queue_and_calls_take_a_user_token(env):
    import auth
    tok, _ = auth.add_token("dana")
    H = {"Authorization": f"Bearer {tok}"}
    v = app()
    async def f(c):
        q = await c.post("/queue", json={"items": [{"id": "a", "title": "A", "text": "# Speaker script: a\n## [Reader] Intro\nhello\n"}], "source": "t"}, headers=H)
        s = await c.post("/calls/start", json={"title": "t"}, headers=H)
        return q.status, s.status
    assert run(v, f) == (200, 200)


def test_display_token_server_still_takes_a_user_token(env, monkeypatch):
    """VIZIER_TOKEN guards the display API with one bearer; a user's own token in Authorization must not be refused by it."""
    monkeypatch.setenv("VIZIER_TOKEN", "display-tok")
    import auth
    tok, _ = auth.add_token("dana")
    v = app()
    async def f(c):
        return (await c.post("/calls/start", json={"title": "t"}, headers={"Authorization": f"Bearer {tok}"})).status
    assert run(v, f) == 200


def test_approve_role_names_the_approver(env):
    import auth
    w, _ = auth.add_token("writer", "write")
    a, _ = auth.add_token("sam", "approve")
    v = app()
    async def f(c):
        no = (await c.post("/approve", json={}, headers={"Authorization": f"Bearer {w}"})).status
        r = await c.post("/approve", json={}, headers={"Authorization": f"Bearer {a}"})
        return no, r.status, await r.json()
    no, st, j = run(v, f)
    assert no == 403 and st == 200 and json.dumps(j).count("sam") >= 1


def test_legacy_shared_secret_still_writes_with_no_group(env, monkeypatch):
    """Tenant 1 keeps its shared secret file until it moves to tokens; any readable file works, nothing checks a group."""
    (env / "secret").write_text("legacy\n")
    monkeypatch.setenv("VIZIER_WRITE_SECRET_FILE", str(env / "secret"))
    v = app()
    async def f(c):
        return (await c.post("/speaker-script", data="# A\n\nOne.\n", headers={"X-Vizier-Write": "legacy", "X-Vizier-Who": "horus"})).status
    assert run(v, f) == 200
    assert json.loads((env / "data" / "script-writes.jsonl").read_text().splitlines()[0])["who"] == "horus"


def test_connector_pack(env, monkeypatch):
    (env / "s").write_text("packsecret")
    monkeypatch.setenv("VIZIER_AUTH", "module:" + str(ROOT / "examples" / "auth-pack" / "shared_secret.py"))
    monkeypatch.setenv("AUTH_PACK_SECRET_FILE", str(env / "s"))
    v = app()
    async def f(c):
        ok = (await c.post("/speaker-script", data="# A\n\nOne.\n", headers={"X-Vizier-Write": "packsecret", "X-Vizier-Who": "agent"})).status
        bad = (await c.post("/speaker-script", data="# A\n\nOne.\n", headers={"X-Vizier-Write": "nope"})).status
        return ok, bad
    assert run(v, f) == (200, 403)
    assert json.loads((env / "data" / "script-writes.jsonl").read_text().splitlines()[0])["who"] == "agent"


def test_broken_pack_refuses(env, monkeypatch):
    (env / "pack.py").write_text("def authenticate(h):\n    raise RuntimeError('down')\n")
    monkeypatch.setenv("VIZIER_AUTH", f"module:{env / 'pack.py'}")
    v = app()
    async def f(c):
        return (await c.post("/speaker-script", data="# A\n\nOne.\n", headers={"X-Vizier-Write": "x"})).status
    assert run(v, f) == 403


def test_auth_off_is_read_only_even_with_a_token(env, monkeypatch):
    import auth
    tok, _ = auth.add_token("dana")
    monkeypatch.setenv("VIZIER_AUTH", "off")
    v = app()
    async def f(c):
        return (await c.post("/speaker-script", data="# A\n\nOne.\n", headers={"X-Vizier-Write": tok})).status
    assert run(v, f) == 403


def test_first_start_makes_an_owner_token_once(env):
    import auth
    p = auth.ensure_owner_token()
    assert p == env / "data" / "owner.token" and stat.S_IMODE(p.stat().st_mode) == 0o600
    tok = p.read_text().strip()
    assert auth.can({"X-Vizier-Write": tok}, "write") and auth.can({"X-Vizier-Write": tok}, "approve")
    assert auth.ensure_owner_token() is None and p.read_text().strip() == tok   # never remade, never overwritten


def test_no_owner_token_when_a_credential_is_configured(env, monkeypatch):
    import auth
    (env / "secret").write_text("legacy\n")
    monkeypatch.setenv("VIZIER_WRITE_SECRET_FILE", str(env / "secret"))
    assert auth.ensure_owner_token() is None and not (env / "data" / "owner.token").exists()


def test_cli_add_list_revoke(env):
    e = {**os.environ}
    r = subprocess.run([sys.executable, str(ROOT / "server" / "auth.py"), "add", "dana", "--role", "approve"], capture_output=True, text=True, env=e)
    assert r.returncode == 0 and r.stdout.strip().startswith("vz_")
    l = subprocess.run([sys.executable, str(ROOT / "server" / "auth.py"), "list"], capture_output=True, text=True, env=e)
    assert "dana\tapprove" in l.stdout and r.stdout.strip() not in l.stdout
    x = subprocess.run([sys.executable, str(ROOT / "server" / "auth.py"), "revoke", "dana"], capture_output=True, text=True, env=e)
    assert x.returncode == 0 and "revoked 1" in x.stdout


def test_vizier_say_uses_the_owner_token_without_any_group(env):
    """The standalone path end to end: the server's owner token is all vizier-say needs."""
    import auth
    tok = auth.ensure_owner_token().read_text().strip()
    v = app()
    async def f(c):
        url = str(c.make_url("")).rstrip("/")
        (env / "s.md").write_text("# Say\n\nHello from the CLI.\n")
        p = await asyncio.create_subprocess_exec(sys.executable, str(ROOT / "scripts" / "vizier-say"), str(env / "s.md"),
                                                 env={**os.environ, "VIZIER_URL": url}, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.PIPE)
        out, err = await p.communicate()
        return p.returncode, out.decode(), err.decode()
    code, out, err = run(v, f)
    assert code == 0, err
    assert json.loads(out)["ok"] is True and tok not in out + err


def test_no_fleet_group_or_host_secret_in_the_product():
    for f in ("server/vizier.py", "server/auth.py", "scripts/vizier-say", "scripts/vizier-load"):
        t = (ROOT / f).read_text()
        assert "fleet-vizier-write" not in t and "/etc/vizier" not in t, f
