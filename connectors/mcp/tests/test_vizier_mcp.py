"""The MCP server end to end: a real Vizier server on a free port, the MCP server over stdio, every tool called."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def test_tools_drive_a_live_server(tmp_path):
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("VIZIER_")}
    srv = subprocess.Popen([sys.executable, str(ROOT / "server/vizier.py"), "--port", str(port)],
                           env={**env, "VIZIER_DATA": str(tmp_path), "VIZIER_SESSION_PLAN": str(tmp_path / "session-plan.json")})
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/health", timeout=1); break
            except OSError:
                time.sleep(0.1)
        mcp = subprocess.Popen([sys.executable, str(ROOT / "connectors/mcp/vizier_mcp.py")], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True, env={**env, "VIZIER_URL": url})
        n = 0

        def rpc(method, params=None):
            nonlocal n
            n += 1
            mcp.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params or {}}) + "\n")
            mcp.stdin.flush()
            return json.loads(mcp.stdout.readline())

        init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
        assert init["result"]["serverInfo"]["name"] == "vizier" and "experimental" not in init["result"]["capabilities"]
        mcp.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        names = [t["name"] for t in rpc("tools/list")["result"]["tools"]]
        assert {"post_line", "post_bullets", "read_transcript", "set_script", "set_status"} <= set(names)
        tool = lambda name, args: rpc("tools/call", {"name": name, "arguments": args})["result"]
        assert not tool("start_call", {"call_id": "t1"})["isError"]
        assert not tool("post_line", {"ch": "them", "text": "Can you start Monday?"})["isError"]
        assert tool("post_bullets", {"bullets": ["Yes, Monday works.", "What is first?"]})["content"][0]["text"] == "shown as card t1-b1"
        assert tool("set_script", {"markdown": "## 1 · A\nx\n## 2 · B\ny\n"})["content"][0]["text"] == "script set: 2 takes"
        assert not tool("set_status", {"text": "ok"})["isError"]
        t = tool("read_transcript", {})["content"][0]["text"]
        assert "[1] THEM: Can you start Monday?" in t
        bad = tool("post_line", {"ch": "nobody", "text": "x"})
        assert bad["isError"] and "HTTP 400" in bad["content"][0]["text"]
        assert "1 line(s)" in tool("end_call", {})["content"][0]["text"]
        # the Session feed outside a call: notes come back newest first, the plan is one list
        assert not tool("post_session_note", {"text": "first", "kind": "know"})["isError"]
        assert not tool("post_session_note", {"text": "second", "kind": "say"})["isError"]
        assert not tool("set_session_plan", {"title": "Day", "items": [{"title": "A"}, {"title": "B", "done": True}]})["isError"]
        sess = json.loads(urllib.request.urlopen(url + "/api/vizier/session", timeout=5).read())
        assert [n["text"] for n in sess["notes"]] == ["second", "first"] and sess["notes"][0]["kind"] == "say"
        mcp.kill()
    finally:
        srv.kill()


def test_push_ch_them_pushes_only_the_other_side(tmp_path):
    """VIZIER_MCP_PUSH_CH=them pushes only THEM lines, and a call that POST /lines starts loses none of its first lines."""
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("VIZIER_")}
    srv = subprocess.Popen([sys.executable, str(ROOT / "server/vizier.py"), "--port", str(port)],
                           env={**env, "VIZIER_DATA": str(tmp_path), "VIZIER_SESSION_PLAN": str(tmp_path / "session-plan.json")})
    url = f"http://127.0.0.1:{port}"

    def post(path, body):
        req = urllib.request.Request(url + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=5).read() or b"{}")
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/health", timeout=1); break
            except OSError:
                time.sleep(0.1)
        mcp = subprocess.Popen([sys.executable, str(ROOT / "connectors/mcp/vizier_mcp.py")], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True,
                               env={**env, "VIZIER_URL": url, "VIZIER_MCP_PUSH": "1", "VIZIER_MCP_PUSH_CH": "them",
                                    "VIZIER_MCP_POLL_S": "0.1"})
        mcp.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}) + "\n")
        mcp.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        mcp.stdin.flush()
        init = json.loads(mcp.stdout.readline())
        assert "experimental" in init["result"]["capabilities"]
        post("/call/start", {})                           # lines need an open call (Calls shows real call lines only)
        time.sleep(0.5)                                   # the pusher has read the transcript's current end
        post("/lines", {"ch": "me", "text": "my own words", "final": True})
        post("/lines", {"ch": "them", "text": "Can you start Monday?", "final": True})
        post("/lines", {"ch": "me", "text": "more of mine", "final": True})
        post("/lines", {"ch": "them", "text": "Great.", "final": True})
        got = []

        def read():                                       # a reader thread, so a missing event fails, never hangs
            for raw in mcp.stdout:
                m = json.loads(raw)
                if m.get("method") == "notifications/claude/channel":
                    got.append(m["params"]["content"])
        threading.Thread(target=read, daemon=True).start()
        time.sleep(2)
        assert got == ["THEM: Can you start Monday?", "THEM: Great."]
        mcp.kill()
    finally:
        srv.kill()


def test_session_driver_tools_and_persona(tmp_path):
    """The persona's session-driver tools against a real server: rundown, queue, go, keep/redo, prompter, calls; and the pack as prompts."""
    port = free_port()
    (tmp_path / "secret").write_text("s3cret")
    env = {k: v for k, v in os.environ.items() if not k.startswith("VIZIER_")}
    srv = subprocess.Popen([sys.executable, str(ROOT / "server/vizier.py"), "--port", str(port)],
                           env={**env, "VIZIER_DATA": str(tmp_path), "VIZIER_SESSION_PLAN": str(tmp_path / "session-plan.json"),
                                "VIZIER_SPEAKER_SCRIPT": str(tmp_path / "speaker-script.md"),
                                "VIZIER_WRITE_SECRET_FILE": str(tmp_path / "secret")})
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/health", timeout=1); break
            except OSError:
                time.sleep(0.1)
        items = [{"id": f"s{i}", "title": f"Script {i}", "text": f"## 1 · Hook\nLine {i} of the take.\n"} for i in (1, 2)]
        urllib.request.urlopen(urllib.request.Request(
            url + "/queue", data=json.dumps({"source": "t", "replace": True, "items": items}).encode(), method="POST",
            headers={"Content-Type": "application/json", "X-Vizier-Write": "s3cret"}), timeout=5)
        mcp = subprocess.Popen([sys.executable, str(ROOT / "connectors/mcp/vizier_mcp.py")], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True, env={**env, "VIZIER_URL": url, "VIZIER_PERSONA": "eagle"})
        n = 0

        def rpc(method, params=None):
            nonlocal n
            n += 1
            mcp.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params or {}}) + "\n")
            mcp.stdin.flush()
            return json.loads(mcp.stdout.readline())
        init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
        assert "Eagle: the session driver" in init["result"]["instructions"] and "prompts" in init["result"]["capabilities"]
        assert {p["name"] for p in rpc("prompts/list")["result"]["prompts"]} == {"session-driver", "take-keep-redo", "call-listen-notes"}
        assert "queue_mark" in rpc("prompts/get", {"name": "take-keep-redo"})["result"]["messages"][0]["content"]["text"]
        assert rpc("prompts/get", {"name": "nope"})["error"]["code"] == -32602
        tool = lambda name, args=None: rpc("tools/call", {"name": name, "arguments": args or {}})["result"]
        text = lambda r: r["content"][0]["text"]
        assert "2 scripts" in text(tool("queue_list")) and "s1 [ready]" in text(tool("queue_list"))
        assert text(tool("queue_go", {"id": "s1"})) == "showing s1"
        assert "s1 [ready] <- on screen" in text(tool("queue_list"))
        assert text(tool("queue_mark", {"id": "s1", "state": "redo", "reason": "stumbled"})) == "s1 is now redo (stumbled)"
        assert text(tool("queue_mark", {"id": "s2", "state": "recorded"})) == "s2 is now recorded"
        assert "s2 [recorded]" in text(tool("queue_list", {"state": "recorded"})) and "- s1" not in text(tool("queue_list", {"state": "recorded"}))
        assert tool("queue_mark", {"id": "zz", "state": "recorded"})["isError"]
        assert "no position yet" in text(tool("prompter_position"))
        assert text(tool("prompter_goto", {"part": 1, "line": 1})) == "prompter moved to part 1 line 1"
        assert "block(s)" in text(tool("session_rundown"))
        assert "call not open" in text(tool("calls_state"))
        mcp.kill()
    finally:
        srv.kill()


def test_persona_overlay_appends_and_replaces(tmp_path):
    """An overlay pack adds its text to the persona and a skill of the same name replaces the pack's."""
    (tmp_path / "skills").mkdir()
    (tmp_path / "PERSONA.md").write_text("# House rules\nSay it short.\n")
    (tmp_path / "skills" / "take-keep-redo.md").write_text("---\nname: take-keep-redo\ndescription: mine\n---\nMy loop.\n")
    (tmp_path / "skills" / "extra.md").write_text("---\ndescription: extra\n---\nExtra.\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("VIZIER_")}
    mcp = subprocess.Popen([sys.executable, str(ROOT / "connectors/mcp/vizier_mcp.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           text=True, env={**env, "VIZIER_PERSONA": "eagle", "VIZIER_PERSONA_OVERLAY": str(tmp_path)})
    try:
        def rpc(i, method, params=None):
            mcp.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n")
            mcp.stdin.flush()
            return json.loads(mcp.stdout.readline())
        ins = rpc(1, "initialize", {"protocolVersion": "2025-06-18"})["result"]["instructions"]
        assert "Eagle: the session driver" in ins and ins.rstrip().endswith("Say it short.")
        prompts = {p["name"]: p["description"] for p in rpc(2, "prompts/list")["result"]["prompts"]}
        assert prompts["take-keep-redo"] == "mine" and "extra" in prompts and "session-driver" in prompts
        assert rpc(3, "prompts/get", {"name": "take-keep-redo"})["result"]["messages"][0]["content"]["text"].strip() == "My loop."
    finally:
        mcp.kill()
