"""UTO-13842: the Session tab's run-of-show: ordered money blocks, now / next, Done / Skip with outcome, end-of-session summary."""
import datetime as dt
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import session_rundown as sr  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
NOW = dt.datetime(2026, 12, 11, 14, 0, tzinfo=dt.timezone.utc)
T = NOW.timestamp()
FLEET = [
    {"id": "terac1", "kind": "terac", "title": "Terac study $44", "usd": 44, "minutes": 20},
    {"id": "resul", "kind": "lead_video", "title": "Resul video", "usd": 0, "minutes": 8, "ready": {"script_id": "resul-1", "desk": "prompter"}},
    {"id": "upw", "kind": "vsl", "title": "Upwork #8051 VSL", "usd": 200, "minutes": 15, "why": "Buyer waits on it"},
    {"id": "sign", "kind": "signing", "title": "Avant signing", "usd": 1000, "minutes": 30, "at": T + 20 * 60},
    {"id": "late", "kind": "call", "title": "Later call", "usd": 5000, "minutes": 30, "at": T + 5 * 3600},
]


def ids(r):
    return [b["id"] for b in r["blocks"]]


def test_ranking_due_block_first_then_money_per_minute():
    r = sr.build([("fleet", FLEET)], {}, NOW)
    assert ids(r) == ["fleet:sign", "fleet:upw", "fleet:terac1", "fleet:resul", "fleet:late"]
    assert ids(r)[1] == "fleet:upw"          # 13.3 $/min beats 2.2 $/min
    assert r["now"] == "fleet:sign" and r["next"] == "fleet:upw"
    assert [b["role"] for b in r["blocks"]][:2] == ["now", "next"]


def test_block_carries_what_why_minutes_and_ready_material():
    b = {x["id"]: x for x in sr.build([("fleet", FLEET)], {}, NOW)["blocks"]}["fleet:resul"]
    assert b["title"] == "Resul video" and b["minutes"] == 8 and b["why"]
    assert b["ready"] == {"script_id": "resul-1", "desk": "prompter"}


def test_done_and_skip_advance_now_and_feed_the_summary():
    st = sr.state_set({}, NOW, "fleet:sign", "done", "signed, $1000 retainer")
    st = sr.state_set(st, NOW, "fleet:upw", "skip", "buyer moved it")
    r = sr.build([("fleet", FLEET)], st, NOW)
    assert r["now"] == "fleet:terac1"
    s = r["summary"]
    assert (s["done"], s["skipped"], s["open"], s["usd_earned"]) == (1, 1, 3, 1000.0)
    assert s["outputs"][0]["outcome"] == "signed, $1000 retainer"
    assert s["by_kind"] == {"signing": 1}


def test_state_resets_on_a_new_cairo_day():
    st = sr.state_set({}, NOW, "fleet:sign", "done")
    tomorrow = NOW + dt.timedelta(days=1)
    assert sr.build([("fleet", FLEET)], st, tomorrow)["summary"]["done"] == 0


def test_reopen_and_bad_state():
    st = sr.state_set({}, NOW, "fleet:sign", "done")
    assert sr.state_set(st, NOW, "fleet:sign", "open")["blocks"] == {}
    try:
        sr.state_set({}, NOW, "x", "maybe")
        assert False
    except ValueError:
        pass


def test_prompter_calendar_and_plan_sources():
    q = {"items": [{"id": "s1", "title": "Kerim video", "state": "ready"}, {"id": "s2", "title": "old", "state": "recorded"}]}
    p = sr.src_prompter(q)
    assert [x["title"] for x in p] == ["Record: Kerim video"] and p[0]["ready"]["script_id"] == "s1"
    ev = [{"id": "e1", "title": "Kyle", "start": (NOW + dt.timedelta(minutes=30)).isoformat(), "end": (NOW + dt.timedelta(hours=1)).isoformat(),
           "join_url": "https://meet.example/x", "people": ["Kyle"]},
          {"id": "e2", "title": "tomorrow", "start": (NOW + dt.timedelta(days=1)).isoformat(), "end": (NOW + dt.timedelta(days=1, hours=1)).isoformat()}]
    c = sr.src_calendar(ev, NOW)
    assert [x["title"] for x in c] == ["Kyle"] and c[0]["ready"]["link"] == "https://meet.example/x"
    plan = sr.src_plan({"items": [{"id": "a", "title": "Do A", "detail": "because", "done": False}, {"id": "b", "title": "B", "done": True}]})
    assert [x["title"] for x in plan] == ["Do A"]
    r = sr.build([("prompter", p), ("calendar", c), ("plan", plan)], {}, NOW)
    assert r["blocks"][0]["kind"] == "call"   # starts in 30 min: due


def test_http_rundown_and_block_post(tmp_path):
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env = {k: v for k, v in os.environ.items() if not k.startswith("VIZIER_")}
    (tmp_path / "session-sources.json").write_text(json.dumps({"items": FLEET[:3]}))
    srv = subprocess.Popen([sys.executable, str(ROOT / "server/vizier.py"), "--port", str(port)],
                           env={**env, "VIZIER_DATA": str(tmp_path), "VIZIER_SESSION_PLAN": str(tmp_path / "plan.json")})
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/health", timeout=1); break
            except OSError:
                time.sleep(0.1)
        r = json.loads(urllib.request.urlopen(url + "/api/vizier/session/rundown", timeout=10).read())
        assert r["ok"] and r["now"] == "fleet:upw" and len(r["blocks"]) >= 3
        req = urllib.request.Request(url + "/session/block", data=json.dumps({"id": "fleet:upw", "state": "done", "outcome": "sent"}).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        r2 = json.loads(urllib.request.urlopen(req, timeout=10).read())
        assert r2["now"] == "fleet:terac1" and r2["summary"]["usd_earned"] == 200.0
    finally:
        srv.terminate(); srv.wait(5)
