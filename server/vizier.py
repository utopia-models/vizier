#!/usr/bin/env python3
"""vizier.py: the Vizier server. A display, driven over HTTP.

Vizier does no listening, no speech-to-text and no language-model work. It shows what is posted to it: the live
call transcript (ME / THEM lines), short bullets to say next, a status line, and a teleprompter script. Whatever
does the listening and the thinking (an agent, a script, a person with curl) posts to this API, and
every window on /feed redraws. The full contract is docs/openapi.yaml; connectors/ has an MCP client.

  HTTP  GET  /health                         server state (the desktop app polls it); "ui": {commit, hash} of app/ui
        GET  /ui/<file>  the app's page (app/ui/*), read from disk on every request: UI changes need no app rebuild
        POST /call/start  {"call_id"?, "title"?}     POST /call/end
        POST /lines       {"ch": "me"|"them", "text", "final"?: true, "t_audio_end"?}   one line or {"lines": [...]}
        GET  /transcript  ?since=<seq>       the current call's final lines
        POST /bullets     {"bullets": ["..", ".."], "for"?: "<what they answer>", "t_audio_end"?}   a card on the Calls tab
        POST /status      {"text"}
        GET  /queue · POST /queue {"items"} · /queue/go {"step"|"id"} · /queue/mark {"id","state"}   scripts loaded ahead
        POST /script      {"markdown"} | {"path"}   the prompter's script (one `## ` block per take)
        GET  /prompter/scripts · /prompter/context · /prompter/note    POST /prompter/note {"text"}
        POST /prompter/record {"take"} | {"stop": true}   copy a camera stream into a take file (ffmpeg, optional)
        GET  /buildlog    tail of a plain-text log      GET /openapi.yaml
        GET  /settings                                       the read-only SETTINGS rows ({"call_live"})
        GET  /desks · POST /desks/open {"id"}   desks to open (VIZIER_DESKS_CMD, VIZIER_DESK_OPEN_CMD)
        GET  /agents      the team's liveness (VIZIER_AGENTS_DIR)
        GET  /speaker-script  his spoken beats, read-only, no highlight (VIZIER_SPEAKER_SCRIPT); both tabs mark edited lines
        POST /speaker-script  {"text"} | raw text: replace the live file (X-Vizier-Write secret); GET /state: it all in one JSON
        GET  /state also carries the reading cursor: seq, updated_at, current_line_index (0-based), current_line_text, total_lines, script_id, script_name, part, parts
        GET  /events (SSE, one `cursor` event per move) · GET /cursor?since=<seq>&timeout=<s> (long-poll) · $VIZIER_DATA/cursor.jsonl (one row per move)
  WS    /feed     ← {"type": "status"|"line"|"interim"|"suggestion"|"delta"|"done"|"cancel"|"script", ..., "t"}

Configuration is environment variables, optionally loaded from a KEY=VALUE file (see vizier.env.example):
`--config <file>`, else $VIZIER_CONFIG, else ./vizier.env if it exists. A variable already set wins over the file.
Set VIZIER_TOKEN to require `Authorization: Bearer <token>` on every POST.

  vizier.py [--host 127.0.0.1] [--port 8786]
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import hmac
import json
import os
import mimetypes
import re
import shlex
import time
from pathlib import Path

from aiohttp import web

import auth
import obsws
import player
import practice
import callrec
import callrooms
import calendar_view
import session_data
import session_rundown
import livecoach
import practice_live
import item_context
from prepgen import profile as prof, generate as pgen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load_config(path: str | os.PathLike | None) -> Path | None:
    """Load KEY=VALUE lines (blank lines and # comments skipped, optional quotes stripped, ~ and $VARS expanded)
    into os.environ without overriding anything already set. Returns the file read, or None."""
    p = Path(path) if path else None
    if p is None or not p.is_file():
        return None
    for raw in p.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip().removeprefix("export ").strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ.setdefault(k, os.path.expandvars(os.path.expanduser(v)))
    return p


def _config_arg() -> str | None:
    import sys
    for i, a in enumerate(sys.argv):
        if a == "--config" and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if a.startswith("--config="):
            return a.split("=", 1)[1]
    return os.environ.get("VIZIER_CONFIG") or ("vizier.env" if Path("vizier.env").is_file() else None)


CONFIG_FILE = load_config(_config_arg()) if __name__ == "__main__" else None
DATA = Path(os.environ.get("VIZIER_DATA", Path.home() / ".vizier"))
practice_live.setup(DATA)
LOG = Path(os.environ.get("VIZIER_LOG", DATA / "events.jsonl"))
TOKEN = os.environ.get("VIZIER_TOKEN", "")
SCRIPTS = Path(os.environ.get("VIZIER_SCRIPTS", DATA / "scripts.md"))
POSTED_SCRIPT = DATA / "posted-script.md"     # where POST /script {"markdown"} lands
POSTED_CONTEXT = DATA / "posted-context.md"   # its CONTEXT tab: carried over from the script it replaces
# The script the prompter shows survives a restart (the deployment's issue 13257): POST /script records its choice here and
# make_app() restores it, so a restart never puts VIZIER_SCRIPTS (a deploy-time default, often a past client's
# script) back on top over what the agent last showed. {"clear": true} records NO_SCRIPT: the honest empty state.
CURRENT_SCRIPT = DATA / "current-script"
NO_SCRIPT = DATA / "no-script.md"             # never written: pointing here shows "no script yet"
TALK_SCRIPTS = Path(os.environ.get("VIZIER_TALK_SCRIPTS", DATA / "talk-scripts"))   # /prompter/scripts?file=<name>
BRIEFS = Path(os.environ.get("VIZIER_BRIEFS", DATA / "briefs"))                     # /prompter/scripts?brief=<slug>
TAKES = Path(os.environ.get("VIZIER_TAKES", DATA / "takes"))
CAM = os.environ.get("VIZIER_CAM", "")       # an RTSP camera stream a take copies; empty = recording off
# A shell command whose exit 0 means "a call wants the laptop camera now" (for example: the meeting browser is open).
# /health reports it as cam_wanted and the desktop app publishes the camera by itself while it is true, so nobody has
# to click Join call (and the meeting never shows "camera might be blocked" over a black frame). Empty = always false.
CAM_WANTED_CMD = os.environ.get("VIZIER_CAM_WANTED_CMD", "")
CAM_WANTED_TTL = float(os.environ.get("VIZIER_CAM_WANTED_TTL", "2"))
BUILD_LOG = Path(os.environ.get("VIZIER_BUILD_LOG", DATA / "build-log.md"))
MAX_LINES = int(os.environ.get("VIZIER_MAX_LINES", "5000"))   # a call keeps at most this many lines in memory
# The agent's own settings, desks and team (the deployment's issue 13798: "Scout == Vizier", every setting in Vizier). All optional:
# unset = the panel says it is not configured, never a made-up value.
DESKS_CMD = os.environ.get("VIZIER_DESKS_CMD", "")      # prints a JSON list [{"id", "name", "agent"?, "detail"?}]
DESK_OPEN_CMD = os.environ.get("VIZIER_DESK_OPEN_CMD", "")   # opens one desk; "{id}" is replaced by the desk's id
AGENTS_DIR = os.environ.get("VIZIER_AGENTS_DIR", "")    # one <agent>.json per agent (its liveness), read on each GET
# A VSL take, started and stopped by the reader (Alt+R in the app, the SETTINGS "Recording" row, or the agent's own
# "record" command: all three POST /vsl). The command runs in the background and the POST answers at once, so the
# key acts in milliseconds while the take's own start/stop (OBS, the desk, the review) takes what it takes.
SPEAKER_SCRIPT = os.environ.get("VIZIER_SPEAKER_SCRIPT", "")  # his script (speaker-script.md): the Speaker Script tab shows its spoken lines
VSL_START_CMD = os.environ.get("VIZIER_VSL_START_CMD", "")   # e.g. "vsl start {name}"; {name} is shell-quoted
VSL_STOP_CMD = os.environ.get("VIZIER_VSL_STOP_CMD", "")     # e.g. "vsl stop"
VSL_STATE = os.environ.get("VIZIER_VSL_STATE", "")           # a file that exists while a take records (vsl's current.json)
VSL_NAME = os.environ.get("VIZIER_VSL_NAME", "")             # the take's name; empty = the prompter script's name
# The hand-off (the user 2026-11-22): his Down key into the first line of an [AI voice] section starts the voice agent and
# swaps his face card for the gold orb. The app POSTs /handoff once per take; this server runs HANDOFF_CMD in the
# background (the deployment's own starter: voice agent + orb). When the voice agent has said the last line it POSTs
# /handoff {"done": true} and the take stops by itself (contract control.auto_stop), through the same switch as POST /vsl.
HANDOFF_CMD = os.environ.get("VIZIER_HANDOFF_CMD", "")       # e.g. "stage.sh do handoff --section {section}"; {section}, {line} shell-quoted
CHANNELS = ("me", "them")


def log_event(ev: dict) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps(ev) + "\n")
    except OSError:
        pass


class Feed:
    """Every connected /feed WebSocket; send() stamps `t` and drops a client that cannot take the frame."""

    def __init__(self):
        self.clients: set[web.WebSocketResponse] = set()

    async def send(self, frame: dict) -> dict:
        frame = {**frame, "t": time.time()}
        for ws in list(self.clients):
            try:
                await ws.send_json(frame)
            except Exception:  # noqa: BLE001
                self.clients.discard(ws)
        return frame


class Call:
    """One call: an id, a title, and its final lines in order. Nothing here listens; lines arrive over POST /lines."""

    def __init__(self, call_id: str, title: str = ""):
        self.id, self.title, self.t0 = call_id, title, time.time()
        self.lines: list[dict] = []
        self.seq = 0
        self.bullets = 0

    def add(self, ch: str, text: str, t: float, **extra) -> dict:
        self.seq += 1
        line = {"seq": self.seq, "ch": ch, "text": text, "t": t, **{k: v for k, v in extra.items() if v is not None}}
        self.lines.append(line)
        del self.lines[:-MAX_LINES]
        return line


class State:
    """The server's mutable state, one object on the app (aiohttp freezes the app's own keys once it starts)."""

    def __init__(self, feed: Feed, call: Call | None, script: Path):
        self.feed, self.call, self.script = feed, call, script


STATE: web.AppKey[State] = web.AppKey("vizier", State)


def S(app: web.Application) -> State:
    return app[STATE]


def new_call_id() -> str:
    return time.strftime("call-%Y%m%dT%H%M%S")


# ---------- auth + body helpers ----------

def authorized(req) -> bool:
    """The display API (VIZIER_TOKEN, a shared bearer for the app); a user's own write token is accepted too."""
    if not TOKEN:
        return True
    got = req.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    return hmac.compare_digest(got, TOKEN) or write_allowed(req)


async def body(req) -> dict:
    if not authorized(req):
        raise web.HTTPUnauthorized(text=json.dumps({"error": "bad or missing bearer token"}), content_type="application/json")
    try:
        b = await req.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise web.HTTPBadRequest(text=json.dumps({"error": "body is not JSON"}), content_type="application/json")
    if not isinstance(b, dict):
        raise web.HTTPBadRequest(text=json.dumps({"error": "body must be a JSON object"}), content_type="application/json")
    return b


def bad(msg: str, status: int = 400):
    return web.json_response({"error": msg}, status=status)


# ---------- the call: start, end, lines, transcript, bullets, status ----------

async def ensure_call(app, call_id: str | None = None, title: str = "") -> Call:
    if S(app).call is None:
        # one call, one id: a call opened by POST /calls has its c_<uuid>; the feed call carries it too
        S(app).call = Call(call_id or ((CALLS.get("media") or {}).get("call_id") if CALLS.get("active") else None) or new_call_id(), title)
        await S(app).feed.send({"type": "status", "text": f"call {S(app).call.id} live"})
        log_event({"t": time.time(), "ev": "call_start", "call": S(app).call.id})
    return S(app).call


async def call_start(req):
    """POST /call/start {"call_id"?, "title"?}: the MCP start_call and the old agents' way to open a call. One call model: this opens
    the same call POST /calls/start does (CALLS active, so /lines, /bullets, /calls/transcript and the Calls tab work), and keeps the
    legacy feed call beside it. Never during a calendar "AI interview" event (the same refusal as every capture start)."""
    b = await body(req)
    app = req.app
    why = await practice_live.capture_block("capture")
    if why:
        return web.json_response({"ok": False, "error": why, "refused": True}, status=409)
    title = str(b.get("title") or "") or (CALLS.get("armed") or {}).get("title") or ""
    if policy_off(title):
        return capture_refused("start", title)
    if S(app).call:
        await end_call(app)
    await _media_release()
    media = await _call_media()
    _open_call(title, media)
    c = await ensure_call(app, str(b.get("call_id") or "") or (media or {}).get("call_id") or None, title)   # one call, one id
    return web.json_response({"call_id": c.id, "title": CALLS["title"], "active": True})


async def end_call(app) -> Call | None:
    c = S(app).call
    S(app).call = None
    if c:
        log_event({"t": time.time(), "ev": "call_end", "call": c.id, "lines": len(c.lines)})
        await S(app).feed.send({"type": "status", "text": "call ended"})
    return c


def _list_text(v, n=12, cap=300) -> list[str]:
    if isinstance(v, str):
        v = [x.strip().removeprefix("- ").strip() for x in v.splitlines()]
    return [str(x).strip()[:cap] for x in (v if isinstance(v, list) else []) if str(x).strip()][:n]


FU_STATES = ("none", "drafted", "sent", "scheduled", "needs-you")


def call_completed(lines: list[dict], b: dict) -> bool:
    """Did the call actually happen? An explicit `completed` (bool) from the agent wins; otherwise a call is done only when both sides
    spoke (a final ME line and a final THEM line). Tyler 12-11 (ask 9490): "TERAC workplace technology adoption 155 voice interview
    it's saying done, but it's obviously not done": a call that was opened and ended with no conversation must never read "done"."""
    if isinstance(b.get("completed"), bool):
        return b["completed"]
    sides = {str(l.get("ch") or l.get("speaker") or "").lower() for l in lines if l.get("final", True) and str(l.get("text") or "").strip()}
    return {"me", "them"} <= sides


def postcall_build(c, b: dict) -> dict:
    """The post-call panel's content, from POST /call/end. `summary`, `asks` (what they asked for), `followup` (status:
    none|drafted|sent|scheduled|needs-you, draft: text) and `build` (one line) come from the agent. Without `asks` the
    questions THEM asked (final lines with a "?") stand in, so the panel is never empty after a real call. `completed`
    (call_completed) says whether the call really happened: the panel reads "done" only when it did."""
    lines = list(c.lines) if c else []
    if not lines:   # a call opened by /calls/start or Start listening keeps its lines on the Calls transcript, not on a feed Call
        lines = [{"ch": str(l.get("speaker") or "").lower(), "text": l.get("text", ""), "final": True}
                 for l in CALLS.get("transcript") or [] if l.get("final")]
    asks = _list_text(b.get("asks"))
    if not asks:
        asks = [l["text"][:300] for l in lines if l.get("ch") == "them" and "?" in l["text"]][-8:]
    fu = b.get("followup") if isinstance(b.get("followup"), dict) else {}
    status = str(fu.get("status") or b.get("followup_status") or "none").lower()
    return {"call_id": c.id if c else None, "title": (c.title if c else "") or CALLS.get("title", ""),
            "ended_at": time.time(), "lines": len([l for l in lines if l.get("final", True)]),
            "summary": _calls_text(b.get("summary"), 3000), "asks": asks,
            "followup": {"status": status if status in FU_STATES else "none",
                         "draft": _calls_text(fu.get("draft") or b.get("followup_draft"), 3000)},
            "build": _calls_text(b.get("build"), 300), "completed": call_completed(lines, b)}


async def call_end(req):
    b = await body(req)
    media_id = (CALLS.get("media") or {}).get("call_id") if CALLS.get("active") else None   # the call actually open, when it was opened through /calls/start
    c = await end_call(req.app)
    await _media_release()    # the call's own room goes with it
    CALLS["active"] = False   # an ended call is not listening: no NOT LISTENING banner on the After-call view
    if c or any(b.get(k) for k in ("summary", "asks", "followup", "build")):
        CALLS["postcall"] = postcall_build(c, b)
    _rec_meta(ended_at=time.time(), postcall=CALLS.get("postcall"))
    _calls_save()
    return web.json_response({"ok": True, "call_id": c.id if c else media_id, "lines": len(c.lines) if c else 0,
                              "postcall": CALLS["postcall"]})


def call_open() -> bool:
    """True only while a call is open: Start listening / POST /calls/start set it, an ended call clears it. The Calls tab shows real call lines only."""
    return bool(CALLS.get("active"))


def refuse_no_call(req, what: str) -> "web.Response":
    """A transcript line or card with no call open (12-10: a fleet worker's post_line put 'Fleet worker asks Tyler...' on the Calls tab): refused 409, and the
    caller is logged (route, peer address, user agent) so the writer can be found. The rehearsal tool opens a call first (POST /calls/start), so it is unaffected."""
    log_event({"t": time.time(), "ev": "refused_no_call", "what": what, "route": req.path, "peer": req.remote, "ua": req.headers.get("User-Agent", "")[:80]})
    return web.json_response({"ok": False, "refused": True, "error": "no call is open: Calls shows real call lines only (Start listening first)"}, status=409)


async def lines(req):
    """POST /lines: one {"ch", "text", "final"?} or {"lines": [...]}. A final line is kept in the transcript and
    drawn; a non-final one ("final": false) is the live interim under it. A line with no call open starts one."""
    b = await body(req)
    if not call_open():
        return refuse_no_call(req, "line")
    items = b["lines"] if isinstance(b.get("lines"), list) else [b]
    out = []
    for it in items:
        if not isinstance(it, dict):
            return bad("each line must be an object")
        ch, text = str(it.get("ch", "")).lower(), str(it.get("text", "")).strip()
        if ch not in CHANNELS:
            return bad('"ch" must be "me" or "them"')
        if not text:
            continue
        if it.get("final", True) is False:
            await S(req.app).feed.send({"type": "interim", "ch": ch, "text": text})
            calls_put_line(ch, text, final=False)
            continue
        c = await ensure_call(req.app)
        now = time.time()
        t_end = it.get("t_audio_end")
        t_end = float(t_end) if isinstance(t_end, (int, float)) else None
        line = c.add(ch, text, now, t_audio_end=t_end, final_s=round(now - t_end, 3) if t_end else None,
                     source=str(it["source"])[:64] if it.get("source") else None)
        await S(req.app).feed.send({"type": "line", **{k: v for k, v in line.items() if k != "t"}})
        calls_put_line(ch, text, final=True)
        log_event({"t": now, "ev": "line", "call": c.id, "seq": line["seq"], "ch": ch, "final_s": line.get("final_s")})
        out.append(line["seq"])
    return web.json_response({"call_id": S(req.app).call.id if S(req.app).call else None, "seq": out})


def _calls_rows(since: int) -> list[dict]:
    """The open call's FINAL lines from the one transcript (what the Calls tab shows), as {seq, ch, text}: GET /transcript, so
    read_transcript sees lines whichever route wrote them (/lines, /calls/transcript from the STT worker)."""
    return [{"seq": l["id"], "ch": "me" if l.get("speaker") == "ME" else "them", "text": l["text"]}
            for l in CALLS["transcript"] if l.get("final") and l["id"] > since]


async def transcript(req):
    c = S(req.app).call
    try:
        since = int(req.query.get("since", "0"))
    except ValueError:
        return bad("since must be an integer")
    if call_open():   # one call model: the Calls tab's transcript is the transcript
        rows = _calls_rows(since)
        if req.query.get("format") == "text":
            return web.Response(text="".join(f"{'ME' if r['ch'] == 'me' else 'THEM'}: {r['text']}\n" for r in rows))
        cid = (CALLS.get("media") or {}).get("call_id") or (c.id if c else "c_" + str(CALLS.get("rec_id") or "open"))
        return web.json_response({"call_id": cid, "title": CALLS.get("title"), "lines": rows})
    if req.query.get("format") == "text":
        rows = [f"{'ME' if l['ch'] == 'me' else 'THEM'}: {l['text']}" for l in (c.lines if c else []) if l["seq"] > since]
        return web.Response(text="\n".join(rows) + ("\n" if rows else ""))
    return web.json_response({"call_id": c.id if c else None, "title": c.title if c else None,
                              "lines": [l for l in (c.lines if c else []) if l["seq"] > since]})


async def bullets(req):
    """POST /bullets {"bullets": [...]} puts one card on the app's Calls tab (the same store as POST /calls/card: ASKED =
    "for", SAY = the bullets) and sends the suggestion/delta/done frames /feed listeners (feed.html) draw."""
    b = await body(req)
    items = b.get("bullets")
    if isinstance(items, str):
        items = [s for s in (x.strip().removeprefix("- ").strip() for x in items.splitlines()) if s]
    if not isinstance(items, list) or not items or not all(isinstance(x, str) and x.strip() for x in items):
        return bad('"bullets" must be a non-empty list of strings')
    if not call_open():
        return refuse_no_call(req, "bullets")
    c = await ensure_call(req.app)
    if calls_no_cards():   # listen-only: nothing to show, nothing sent to any feed listener
        return web.json_response({"suppressed": True, "mode": "listen", "call_id": c.id})
    c.bullets += 1
    sid = f"{c.id}-b{c.bullets}"
    feed = S(req.app).feed
    t_end = b.get("t_audio_end")
    await feed.send({"type": "suggestion", "sid": sid, "for": str(b.get("for") or "")[:400]})
    first = {"type": "delta", "sid": sid, "text": "\n".join("- " + x.strip() for x in items[:6])}
    if isinstance(t_end, (int, float)):
        first["first_glyph_s"] = round(time.time() - float(t_end), 3)
    await feed.send(first)
    await feed.send({"type": "done", "sid": sid})
    calls_put_card(str(b.get("for") or ""), "\n".join("- " + x.strip() for x in items[:6]), "")   # the Calls tab shows it
    log_event({"t": time.time(), "ev": "bullets", "call": c.id, "sid": sid, "n": len(items),
               "first_glyph_s": first.get("first_glyph_s")})
    return web.json_response({"sid": sid, "call_id": c.id})


async def status(req):
    b = await body(req)
    text = str(b.get("text", "")).strip()
    if not text:
        return bad('"text" is required')
    await S(req.app).feed.send({"type": "status", "text": text[:300]})
    return web.json_response({"ok": True})


# ---------- the prompter ----------

def current_script(app) -> Path:
    return S(app).script


def restored_script() -> Path:
    """The script POST /script last chose (CURRENT_SCRIPT), else the VIZIER_SCRIPTS default."""
    try:
        p = Path(CURRENT_SCRIPT.read_text().strip())
    except OSError:
        return SCRIPTS
    return p if p.is_absolute() else SCRIPTS


def choose_script(app, p: Path) -> None:
    S(app).script = p
    try:
        CURRENT_SCRIPT.parent.mkdir(parents=True, exist_ok=True)
        CURRENT_SCRIPT.write_text(str(p) + "\n")
    except OSError as e:   # the choice still shows now; only its survival across a restart is lost
        log_event({"t": time.time(), "ev": "script_persist_failed", "error": str(e)})


async def script(req):
    """POST /script {"markdown": "# Title\\n## 1 · Hook\\nline\\n..."} shows that script on the prompter;
    {"path": "<file on the server>"} points the prompter at a file (re-read on every request, so edits show);
    {"clear": true} takes the script down (the prompter shows "no script yet"). The choice survives a restart."""
    b = await body(req)
    if b.get("clear") is True:
        choose_script(req.app, NO_SCRIPT)
    elif isinstance(b.get("markdown"), str) and b["markdown"].strip():
        POSTED_SCRIPT.parent.mkdir(parents=True, exist_ok=True)
        # A text update must not take the CONTEXT tab away: posted-script.md has no `-context.md` of its own, so the
        # client saw an empty context and threw the reader off the tab. The script it replaces hands
        # its context over; {"context": "..."} replaces it, {"context": ""} drops it.
        if isinstance(b.get("context"), str):
            POSTED_CONTEXT.write_text(b["context"])
        else:
            POSTED_CONTEXT.write_text(context_text(current_script(req.app)))
        POSTED_SCRIPT.write_text(b["markdown"])
        choose_script(req.app, POSTED_SCRIPT)
    elif isinstance(b.get("path"), str) and b["path"]:
        p = Path(b["path"]).expanduser().resolve()
        roots = [d.resolve() for d in (DATA, SCRIPTS.parent, TALK_SCRIPTS, BRIEFS)]
        if p.suffix != ".md" or not any(p.is_relative_to(r) for r in roots):   # GETs are open: never any file
            return bad("path must be a .md file under VIZIER_DATA, VIZIER_SCRIPTS' folder, the talk-scripts or briefs", 403)
        if not p.is_file():
            return bad(f"no such file: {p.name}", 404)
        choose_script(req.app, p)
    else:
        return bad('send "markdown", "path" or "clear": true')
    src = S(req.app).script
    n = len(parse_takes(src.read_text())) if src.is_file() else 0
    await S(req.app).feed.send({"type": "script", "takes": n})
    log_event({"t": time.time(), "ev": "script", "takes": n})
    return web.json_response({"ok": True, "takes": n})


# Only spoken lines are a take's lines (the user 2026-11-16 3:13 AM, recording a VSL from an outline: "I'm barely able to read
# the script... there's this section called coach on part... build", vizier#15). Dropped: headings (#), coaching notes (a >
# quote or a Coach: / Coach on part N: / Note: / Direction: / Cue: / Tone: / Delivery: / Beat: / Pause: label), rules (---),
# whole-line stage directions in [] or (), and the [show] / [scout] on-screen cues; a list marker is stripped. app/ui/app.html
# applies the same rule (NOT_SPOKEN, byte-identical; tests/test_spoken_lines.py holds them together), so an agent's line numbers
# (/prompter/goto, /prompter/position) are the screen's. "(scout) line" stays: scout speaks it.
NOT_SPOKEN = re.compile(r"^(#|>|(-{3,}|\*{3,}|_{3,})$|\[[^\]]*\]$|\([^)]*\)$|\[(show|scout)\]|(coach(ing)?(\s+on\s+part\s+\S+)?|notes?|directions?|cues?|tone|delivery|beat|pause)\s*[:\-–—])", re.I)
LIST_MARK = re.compile(r"^([-*•]|\d+[.)])\s+")


# The script schema (the reader 2026-12-04, asked many times: "I only want to see lines that I'm actually gonna say"): a script's
# TEXT is spoken lines; everything else is METADATA and belongs in the queue item's "meta" object (description, links, notes,
# captions, frame). Inside the text, metadata is still allowed but never shown or counted: an HTML comment (<!-- ... -->, one line
# or many), a line led by a metadata key below ("Note:", "Description line 1:", "Link:", "Caption:", "On screen:" ...), and a
# line that is only a URL. ONE rule for every view: the prompter's takes (spoken), the Speaker Script tab and its line counter
# (spoken_sections), and the queue's ready check all go through spoken_line(), so no view can show a line another view drops.
# (Before this, the prompter dropped "Note:" and the Speaker Script did not: the content feed wrote its video descriptions as
# "Note: Description line 1: github.com/..." and they showed up on the Speaker Script.)
META_KEYS = (r"notes?|description(\s+line\s*\d+)?|desc|links?|urls?|captions?|subtitles?|titles?|thumbnails?|tags|hashtags|"
             r"on[\s-]?screen|visuals?|b-?roll|music|sfx|frame|shot|camera|scene|show|directions?|cues?|tone|delivery|"
             r"beat|pause|coach(ing)?(\s+on\s+part\s+\S+)?|source|copied[\s_-]from|format|channel|cta\s+link|pinned\s+comment|"
             r"meta|metadata|duration|runtime|aspect|repo|github|readme|todo|fixme")
META_LINE = re.compile(rf"^(\*\*)?({META_KEYS})(\*\*)?\s*[:\-–—]", re.I)
URL_ONLY = re.compile(r"^[<(]?(https?://\S+|www\.\S+|[\w-]+(\.[\w-]+)+/\S*)[>)]?$", re.I)
COMMENT = re.compile(r"<!--.*?-->", re.S)


def spoken_line(l: str) -> str:
    """One line of a script -> the words he says, or "" when the line is not spoken (see the schema note above)."""
    l = LIST_MARK.sub("", l.strip().replace("**", "")).strip()
    if not l or NOT_SPOKEN.match(l) or META_LINE.match(l) or URL_ONLY.match(l):
        return ""
    return spoken_only(l.replace("`", ""))


def strip_comments(text: str) -> str:
    """Drop <!-- metadata --> blocks; the line count outside them is kept (a removed block leaves its newlines)."""
    return COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def spoken(lines) -> list[str]:
    out = []
    for l in strip_comments("\n".join(lines)).split("\n"):
        l = spoken_line(l)
        if l:
            out.append(l)
    return out


def parse_takes(text: str) -> list[dict]:
    takes = []
    for block in ("\n" + text).split("\n## ")[1:]:
        title, *rest = block.split("\n")
        takes.append({"title": title.strip(), "lines": spoken(rest)})
    # A script with numbered parts ("1 · Hello") keeps only those: its other blocks ("Do not say") are notes.
    if any(re.match(r"\d", k["title"]) for k in takes):
        takes = [k for k in takes if re.match(r"\d", k["title"])]
    return takes


async def prompter(_):
    return web.FileResponse(HERE / "prompter.html")


async def prompter_scripts(req):
    """The teleprompter's takes: each `## ` block of the current script, one line per breath (re-read on every
    request). `?file=<name>` reads $VIZIER_TALK_SCRIPTS/<name>.md, `?brief=<slug>` reads $VIZIER_BRIEFS/<slug>.md."""
    src = current_script(req.app)
    name, brief = req.query.get("file", ""), req.query.get("brief", "")
    for val, base, what in ((brief, BRIEFS, "brief"), (name, TALK_SCRIPTS, "file")):
        if not val:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", val):
            return bad(f"bad {what} name")
        src = base / f"{val}.md"
        if not src.exists():
            return web.json_response([{"title": "waiting", "lines": [f"no {what} {val} yet"]}])
        break
    if not src.exists():
        return web.json_response([{"title": "waiting", "lines": ["no script yet: POST /script"]}])
    return web.json_response(parse_takes(src.read_text()))


def context_file(src: Path):
    """The CONTEXT tab's file for a script: its `<name>-context.md` sibling; the posted script's is POSTED_CONTEXT."""
    if src == POSTED_SCRIPT:
        return POSTED_CONTEXT
    return src.with_name(re.sub(r"-script\.md$", "", src.name) + "-context.md") if src.name.endswith("-script.md") else None


def context_text(src: Path) -> str:
    f = context_file(src)
    try:
        return f.read_text() if f and f.exists() else ""
    except OSError:
        return ""


async def prompter_context(req):
    """The prompter's other tabs: CONTEXT is the script's sibling `<name>-context.md`; NOTES are the script's
    blocks that are not numbered parts. Both re-read on every request."""
    src = current_script(req.app)
    ctx = context_file(src)
    notes, title = [], ""
    try:
        raw = src.read_text()
        m = re.match(r"#\s+(.+)", raw)
        title = m.group(1).strip() if m else ""
        for block in ("\n" + raw).split("\n## ")[1:]:
            head, *rest = block.split("\n")
            if not re.match(r"\d", head.strip()):
                notes.append({"title": head.strip(), "text": "\n".join(rest).strip()})
    except OSError:
        pass
    text = ctx.read_text() if ctx and ctx.exists() else ""
    return web.json_response({"script": src.name, "title": title, "context_file": ctx.name if ctx else None,
                              "context": text, "notes": notes})


NOTE = {"text": "", "take": "", "t": 0.0}   # one line shown on the prompter (e.g. an agent's review of the last take)
POS: dict = {"part": 0, "parts": 0, "title": "", "line": 0, "lines": 0, "text": "", "t": 0.0}   # where the prompter is (POST /prompter/position)
REC: dict = {}                              # {"proc", "path", "take", "t0"} while a take is recording


async def prompter_note(req):
    if req.method == "POST":
        b = await body(req)
        NOTE.update(text=str(b.get("text", ""))[:300], take=str(b.get("take", ""))[:32], t=time.time())
        return web.json_response({"ok": True})
    return web.json_response({**NOTE, "recording": REC.get("take")})


# The reading cursor: where the reader is in the script, kept server-side so an agent can read it (GET /state, GET /cursor)
# and WATCH it change (GET /events SSE, GET /cursor?since=<seq>&timeout=<s> long-poll, tail -f $VIZIER_DATA/cursor.jsonl).
# The app posts it on every move (arrow, page, click, part change, restart); an unchanged post does not bump seq.
CURSOR: dict = {"seq": 0, "updated_at": None, "current_line_index": None, "current_line_text": "", "total_lines": 0,
                "script_id": None, "script_name": "", "part": 0, "parts": 0}
CURSOR_SUBS: set = set()   # one asyncio.Queue per open /events stream
# The take: between POST /take/start and /take/stop every cursor move is kept as (epoch_ms, row) so row_times.json can be derived.
TAKE: dict = {"active": False, "dir": None, "start_ms": None, "events": [], "stop_ms": None}
CURSOR_KEYS = ("current_line_index", "current_line_text", "total_lines", "script_id", "script_name", "part", "parts")


def cursor_log_path() -> Path:
    return Path(os.environ.get("VIZIER_CURSOR_LOG") or DATA / "cursor.jsonl")


def cursor_set(b: dict) -> bool:
    """Apply one position post; on a change bump seq, append the JSONL row and push it to every /events stream."""
    line = int(b.get("line", 0) or 0)
    sp = file_view(script_target("speaker-script"))
    new = {"current_line_index": line - 1 if line >= 1 else None, "current_line_text": str(b.get("text", ""))[:400],
           "total_lines": int(b.get("lines", 0) or 0), "script_id": sha_of(sp["text"])[:12] if sp.get("text") else None,
           "script_name": str(b.get("title", ""))[:120], "part": int(b.get("part", 0) or 0), "parts": int(b.get("parts", 0) or 0)}
    if all(CURSOR[k] == new[k] for k in CURSOR_KEYS):
        return False
    CURSOR.update(new, seq=CURSOR["seq"] + 1, updated_at=time.time())
    row = dict(CURSOR)
    if TAKE["active"] and CURSOR["current_line_index"] is not None:
        TAKE["events"].append((int(CURSOR["updated_at"] * 1000), CURSOR["current_line_index"]))
    for q in list(CURSOR_SUBS):
        q.put_nowait(row)
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(cursor_log_path(), "a") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass
    return True


async def prompter_position(req):
    """POST {"part","parts","title","line","lines","text"} from the app on every move; GET returns it with its age, so
    whoever drives the screen follows the reader (an agent can know where the reader is in the script)."""
    if req.method == "POST":
        b = await body(req)
        POS.update(part=int(b.get("part", 0) or 0), parts=int(b.get("parts", 0) or 0), title=str(b.get("title", ""))[:120],
                   line=int(b.get("line", 0) or 0), lines=int(b.get("lines", 0) or 0), text=str(b.get("text", ""))[:400], t=time.time())
        ln = int(b.get("line", 0) or 0)
        if ARM["armed"] and ln >= 1 and ln - 1 != CURSOR["current_line_index"]:
            await arm_note_move(ln - 1, int(b.get("lines", 0) or 0) - 1)
        cursor_set(b)
        return web.json_response({"ok": True, "seq": CURSOR["seq"]})
    return web.json_response({**POS, "age_s": round(time.time() - POS["t"], 1) if POS["t"] else None})


# ---------- the loop: Vizier owns the row, its clip and the take (issue 17374) ----------
# ONE process holds the row index, the clip started for it and the take. Down / Up / AltT arrive here (the app's shortcuts and
# any driver POST the same /prompter/key), the row's pre-rendered clip is started through the player, and OBS is a sink:
# /take/start and /take/stop are one obs-websocket request each. There is one state, "staged": nothing here is a rehearsal
# or a recording mode, so a pass cannot differ from the next one. Down always moves: no clip is required or played.
LOOP: dict = {"row": 0, "clip": None, "refused": None}
LOOP_STATE = "staged"
OBS_URL = os.environ.get("VIZIER_OBS_URL", "ws://127.0.0.1:4455")
OBS_PASSWORD = os.environ.get("VIZIER_OBS_PASSWORD", "")
OBS_PASSWORD_FILE = os.environ.get("VIZIER_OBS_PASSWORD_FILE", "")   # the laptop OBS is reached through eth-tunnel (Ra 127.0.0.1:14457 -> ETH :4455), the same bridge laptopd and `vsl` use; its password sits in a 0600 file


def obs_password() -> str:
    try:
        return Path(OBS_PASSWORD_FILE).expanduser().read_text().strip() if OBS_PASSWORD_FILE else OBS_PASSWORD
    except OSError:
        return OBS_PASSWORD


def loop_slug(b: dict | None = None) -> str:
    return str((b or {}).get("slug") or os.environ.get("VIZIER_CLIP_SLUG") or "current")


def loop_rows() -> list[str]:
    """Every spoken line of the speaker script, flat: row i is the i-th (the clip row-<i> belongs to it)."""
    sp = file_view(script_target("speaker-script"))
    return [l for k in parse_takes(sp["text"] or "") for l in k["lines"]]


def loop_view() -> dict:
    return {"armed": ARM["armed"], "row": LOOP["row"], "clip": LOOP["clip"], "state": LOOP_STATE, "refused": LOOP["refused"], "banner": player.banner_view()}


def loop_goto(row: int, slug: str) -> None:
    """Show `row`: move and publish the cursor. No clip is required or played (brute-force reading only)."""
    rows = loop_rows()
    row = max(0, min(row, len(rows) - 1)) if rows else max(0, row)
    LOOP.update(row=row, clip=None, refused=None)   # brute-force reading: no clip is played or required, Down always moves
    cursor_set({"part": 1, "parts": 1, "title": "speaker script", "line": row + 1, "lines": len(rows),
                "text": rows[row] if row < len(rows) else ""})


# ---------- opt-in AUTO-RECORD (issue 17409) ----------
# POST /take/arm {"slug", "dir"?} arms ONE take. DEFAULT IS UNARMED and nothing here arms by itself: an unarmed move never touches
# OBS. Armed, the FIRST move off the staged row issues ONE StartRecord, awaited (confirmed) before the move is published; later
# moves add no OBS call. Stop is only (a) POST /take/stop or (b) VIZIER_AUTOSTOP_S after the LAST row's move; either disarms and
# writes <take dir>/row_times.json (the same take_do writer as /take/stop). OBS unreachable at the first move: red banner
# "recording did not start", stepping goes on.
ARM: dict = {"armed": False, "slug": None, "dir": None, "staged": None, "tried": False, "started": False, "timer": None}


def arm_reset() -> None:
    t = ARM.get("timer")
    if t and t is not asyncio.current_task():
        t.cancel()
    ARM.update(armed=False, slug=None, dir=None, staged=None, tried=False, started=False, timer=None)


def arm_banner() -> None:
    player.BANNER["banner"] = {"text": "recording did not start", "row": None, "at": time.time()}


def autostop_s() -> float:
    return float(os.environ.get("VIZIER_AUTOSTOP_S", "6"))


async def arm_stop() -> tuple[dict, int]:
    """The one place an armed take ends: ONE StopRecord (only if this take started OBS), row_times.json, disarm."""
    started = ARM["started"] or TAKE["active"]   # Arm, then Start take by hand: OBS is recording and this disarm must still stop it
    arm_reset()
    if not started:
        return {"ok": True, "sent": None, "state": LOOP_STATE}, 200
    return await take_do(False, {})


async def arm_autostop_after(delay: float) -> None:
    await asyncio.sleep(delay)
    await arm_stop()


async def arm_note_move(new: int | None, last: int) -> None:
    """Call BEFORE a row move is published. Starts OBS on the first move off the staged row (armed only) and (re)arms the
    auto-stop timer when the move lands on the last row. `last` is the last row's index."""
    if not ARM["armed"] or new is None:
        return
    if not ARM["tried"]:
        if new == ARM["staged"]:
            return
        ARM["tried"] = True                # ONE attempt per take; never block his reading
        out, status = await take_do(True, {"dir": ARM["dir"], "slug": ARM["slug"]})
        if status != 200:
            arm_banner()
            return
        ARM["started"] = True
    if not ARM["started"]:
        return
    if ARM["timer"]:
        ARM["timer"].cancel(); ARM["timer"] = None
    if new >= last >= 0:
        ARM["timer"] = asyncio.get_running_loop().create_task(arm_autostop_after(autostop_s()))


async def take_arm(req):
    """POST /take/arm {"slug": "9263"[, "dir": "<take dir>"]} arms ONE take (opt-in; never armed by default)."""
    b = await body(req)
    arm_reset()
    slug = loop_slug(b)
    ARM.update(armed=True, slug=slug, dir=b.get("dir"), staged=LOOP["row"])
    return web.json_response({"ok": True, "armed": True, "slug": slug, "staged": ARM["staged"]})


async def prompter_key(req):
    """POST /prompter/key {"key": "Down"|"Up"|"AltT"[, "slug"]} -> {"row","clip","state","refused","banner"}.
    Down = next row (stays on the last), Up = row-1 clipped at 0, AltT = row 0: pure functions of the row index."""
    b = await body(req)
    k = str(b.get("key", ""))
    if k not in ("Down", "Up", "AltT"):
        return bad("key is Down, Up or AltT")
    row = LOOP["row"]
    target = {"Down": row + 1, "Up": max(0, row - 1), "AltT": 0}[k]
    slug = loop_slug(b)
    rows = loop_rows()
    t = max(0, min(target, len(rows) - 1)) if rows else max(0, target)
    await arm_note_move(t, len(rows) - 1)
    loop_goto(target, slug)
    if ARM["armed"] and ARM["tried"] and not ARM["started"]:     # moving onto a row with its clip clears the banner; OBS-down must stay red
        arm_banner()
    return web.json_response({"ok": True, **loop_view()})


def row_times(events: list, stop_ms: int) -> dict:
    """Pure. events = [(epoch_ms, row)] in order, one per ARRIVAL on a row (Down, Up, Alt+T = a move to row 0).
    -> {"rows":[{"i","start_ms","end_ms"}]} one entry per visited row: start_ms = the LAST arrival on it, end_ms = the
    next time the cursor left it (the next event on a different row), or stop_ms when nothing followed. Sorted by i."""
    last: dict = {}
    for k, (t, i) in enumerate(events):
        last[i] = (t, k)
    rows = []
    for i in sorted(last):
        t, k = last[i]
        end = next((t2 for t2, i2 in events[k + 1:] if i2 != i), stop_ms)
        rows.append({"i": i, "start_ms": t, "end_ms": max(end, t)})
    return {"rows": rows}


def take_row_times() -> dict:
    stop = TAKE["stop_ms"] or int(time.time() * 1000)
    return row_times(TAKE["events"], stop)


def take_default_dir(b: dict) -> Path:
    return Path(b.get("dir") or DATA / "takes" / f"{loop_slug(b)}-{int(time.time())}")


async def take_row_times_get(req):
    """GET /take/row_times: the row times of the take in progress (or the last one), live."""
    return web.json_response({"ok": True, "active": TAKE["active"], "dir": str(TAKE["dir"]) if TAKE["dir"] else None,
                              "start_ms": TAKE["start_ms"], **take_row_times()})


def _is_bg_filter(f: dict) -> bool:   # the same test as eagle/laptop/laptopd.py (_is_bg_filter)
    return any(k in (str(f.get("filterName", "")) + " " + str(f.get("filterKind", ""))).lower()
               for k in ("background", "chroma", "color_key", "bgremoval", "green"))


async def bg_filter_off() -> dict:
    """After StopRecord OBS returns to the VSL scene: switch every background filter on that scene off and read it back (what
    laptopd's `record stop` does, eagle/laptop/laptopd.py bg_filter_off). Best effort: a failure here never fails the stop."""
    try:
        pw = obs_password()
        scene = (await obsws.request(OBS_URL, "GetCurrentProgramScene", pw)).get("currentProgramSceneName") or ""
        if not scene:
            return {"scene": "", "off": [], "still_on": []}
        flt = lambda: obsws.request(OBS_URL, "GetSourceFilterList", pw, data={"sourceName": scene})   # noqa: E731
        for f in (await flt()).get("filters") or []:
            if _is_bg_filter(f) and f.get("filterEnabled"):
                await obsws.request(OBS_URL, "SetSourceFilterEnabled", pw, data={"sourceName": scene, "filterName": f["filterName"], "filterEnabled": False})
        off, still = [], []
        for f in (await flt()).get("filters") or []:
            if _is_bg_filter(f):
                (still if f.get("filterEnabled") else off).append(f["filterName"])
        return {"scene": scene, "off": off, "still_on": still}
    except obsws.ObsError as e:
        return {"scene": "", "off": [], "still_on": [], "error": str(e)[:200]}


async def take_do(start: bool, b: dict) -> tuple[dict, int]:
    """ONE obs-websocket request (StartRecord / StopRecord) plus the take bookkeeping and row_times.json. Shared by /take/start|stop
    and the opt-in auto-record, so there is one writer. -> (body, http status)."""
    kind = "StartRecord" if start else "StopRecord"
    already = False
    if start:   # a second start (Arm then Start take, a double click) must never split or restart a take: ask OBS first
        try:
            already = bool((await obsws.request(OBS_URL, "GetRecordStatus", obs_password())).get("outputActive"))
        except obsws.ObsError:
            already = False   # cannot tell: the old behaviour (StartRecord reports OBS's own error)
    if already and TAKE["active"]:
        return {"ok": True, "sent": None, "already_recording": True, "take_dir": str(TAKE["dir"]), "state": LOOP_STATE}, 200   # our take is running: nothing to do
    resp: dict = {}
    if not already:
        try:
            resp = await obsws.request(OBS_URL, kind, obs_password())
        except obsws.ObsError as e:
            if start or not TAKE["active"]:
                return {"ok": False, "error": str(e), "state": LOOP_STATE}, 502
            # a Stop that OBS refuses: if OBS is in fact no longer recording (stopped in OBS itself, or a repeat Stop) the take
            # is over, so close it out instead of leaving it "active" forever; if it still records, say so
            try:
                still = bool((await obsws.request(OBS_URL, "GetRecordStatus", obs_password())).get("outputActive"))
            except obsws.ObsError:
                still = True
            if still:
                return {"ok": False, "error": str(e), "state": LOOP_STATE}, 502
            already = True
    now = int(time.time() * 1000)
    out: dict = {"ok": True, "sent": None if already else kind, "state": LOOP_STATE}
    if already:
        out["already_recording"] = True   # OBS records something we did not start: adopt it for row_times, send nothing
    if not start and not already:
        out["bg_filter"] = await bg_filter_off()
    if start:
        # the row on screen when recording begins is the first arrival
        idx = CURSOR["current_line_index"]
        TAKE.update(active=True, dir=take_default_dir(b), start_ms=now, stop_ms=None, events=[(now, idx)] if idx is not None else [])
        out["take_dir"] = str(TAKE["dir"])
    elif TAKE["active"]:
        TAKE.update(active=False, stop_ms=now)
        rt = take_row_times()
        if resp.get("outputPath"):
            out["obs_file"] = rt["obs_file"] = resp["outputPath"]   # where OBS wrote the take (a path on the laptop)
        try:
            TAKE["dir"].mkdir(parents=True, exist_ok=True)
            (TAKE["dir"] / "row_times.json").write_text(json.dumps(rt))
            out["row_times"] = str(TAKE["dir"] / "row_times.json")
        except OSError as e:
            out["row_times_error"] = str(e)
        out["rows"] = len(rt["rows"])
    return out, 200


async def take_obs(req):
    """POST /take/start | /take/stop: ONE obs-websocket request from this server (StartRecord / StopRecord), nothing else.
    A /take/stop on an armed take also disarms it."""
    b = (await body(req)) if req.can_read_body else {}
    start = req.path.endswith("start")
    if not start and ARM["armed"]:
        out = await arm_stop()
        return web.json_response(out[0], status=out[1])
    out, status = await take_do(start, b)
    return web.json_response(out, status=status)


async def cursor_get(req):
    """GET /cursor: the cursor now. ?since=<seq>&timeout=<s> waits (default 30 s, max 120) until seq > since, then answers;
    on timeout it answers the unchanged cursor with "changed": false."""
    since = req.query.get("since")
    if since is None or CURSOR["seq"] > int(since):
        return web.json_response({"ok": True, "changed": True, **CURSOR})
    q: asyncio.Queue = asyncio.Queue()
    CURSOR_SUBS.add(q)
    try:
        row = await asyncio.wait_for(q.get(), min(120.0, float(req.query.get("timeout", 30))))
        return web.json_response({"ok": True, "changed": True, **row})
    except asyncio.TimeoutError:
        return web.json_response({"ok": True, "changed": False, **CURSOR})
    finally:
        CURSOR_SUBS.discard(q)


async def cursor_events(req):
    """GET /events: Server-Sent Events. First `event: cursor` is the cursor now (id = seq), then one per change, pushed
    from the position post itself. A `: keepalive` comment every 15 s."""
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    await resp.prepare(req)
    q: asyncio.Queue = asyncio.Queue()
    CURSOR_SUBS.add(q)
    try:
        await asyncio.wait_for(resp.write(f"id: {CURSOR['seq']}\nevent: cursor\ndata: {json.dumps(CURSOR)}\n\n".encode()), SSE_WRITE_TIMEOUT)
        while True:
            try:
                row = await asyncio.wait_for(q.get(), 15)
                ev = row.get("_event", "cursor")   # script_changed rides the same stream (eagle#19887)
                await asyncio.wait_for(resp.write(f"id: {row['seq']}\nevent: {ev}\ndata: {json.dumps(row)}\n\n".encode()), SSE_WRITE_TIMEOUT)
            except asyncio.TimeoutError:   # idle 15 s: a keepalive; a write that itself stalls 10 s (reader gone, buffer full) drops the stream
                await asyncio.wait_for(resp.write(b": keepalive\n\n"), SSE_WRITE_TIMEOUT)
    except (ConnectionResetError, asyncio.CancelledError, asyncio.TimeoutError):
        pass
    finally:
        CURSOR_SUBS.discard(q)
    return resp


GOTO = {"part": 0, "line": 0, "seq": 0}   # a jump request for the app (POST /prompter/goto), polled by the app


async def prompter_goto(req):
    """POST {"part": 3, "line": 2} (1-based) moves the prompter there: the app polls GET and follows when `seq` changes.
    This is how a driver that hears the reader keeps the prompter on the reader's words, hands-free."""
    if req.method == "POST":
        b = await body(req)
        GOTO.update(part=int(b.get("part", 1) or 1), line=int(b.get("line", 1) or 1), seq=GOTO["seq"] + 1)
        await S(req.app).feed.send({"type": "goto", **GOTO})   # the app follows from /feed (no 120 ms poll); a server without this cap is polled
        return web.json_response({"ok": True, **GOTO})
    return web.json_response(GOTO)


async def rec_stop():
    p = REC.pop("proc", None)
    if p and p.returncode is None:
        p.stdin.write(b"q")          # ffmpeg finalizes the mp4 (moov atom) on q
        await p.stdin.drain()
        try:
            await asyncio.wait_for(p.wait(), 8)
        except asyncio.TimeoutError:
            p.kill()
        log_event({"t": time.time(), "ev": "take_stop", "path": REC.get("path"), "s": round(time.time() - REC.get("t0", 0), 1)})
    return {k: REC.pop(k, None) for k in ("path", "take", "t0")}


async def prompter_record(req):
    """POST /prompter/record {"take": "A"} copies $VIZIER_CAM (no re-encode) into $VIZIER_TAKES/<take>-<n>.mp4,
    stopping any running take; {"stop": true} stops. Off (409) when VIZIER_CAM is unset."""
    b = await body(req)
    prev = await rec_stop()
    if b.get("stop"):
        return web.json_response({"stopped": prev.get("path")})
    if not CAM:
        return bad("recording is off: set VIZIER_CAM to an RTSP camera stream", 409)
    take = re.sub(r"[^A-Za-z0-9]", "", str(b.get("take") or "X"))[:8] or "X"
    TAKES.mkdir(parents=True, exist_ok=True)
    n = 1 + max([int(m.group(1)) for f in TAKES.glob(f"{take}-*.mp4") if (m := re.match(rf"{take}-(\d+)\.mp4$", f.name))] or [0])
    path = TAKES / f"{take}-{n}.mp4"
    p = await asyncio.create_subprocess_exec("ffmpeg", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", CAM,
                                             "-c", "copy", "-movflags", "+faststart", str(path),
                                             stdin=asyncio.subprocess.PIPE)
    REC.update(proc=p, path=str(path), take=f"{take}-{n}", t0=time.time())
    log_event({"t": time.time(), "ev": "take_start", "path": str(path)})
    return web.json_response({"recording": f"{take}-{n}", "stopped": prev.get("path")})


# ---------- VSL takes: POST /vsl, the one switch behind Alt+R, the SETTINGS row and the agent's "record" ----------
VSL: dict = {"want": None, "busy": None, "error": "", "name": None, "since": None, "on": False}


def vsl_actual() -> bool:
    """Is a take recording? The state file when there is one (vsl writes it once OBS records and removes it after the
    review), else what this server last ran successfully."""
    return Path(VSL_STATE).expanduser().is_file() if VSL_STATE else bool(VSL["on"])


def vsl_view() -> dict:
    actual = vsl_actual()
    on = VSL["want"] if VSL["want"] is not None else actual
    return {"configured": bool(VSL_START_CMD and VSL_STOP_CMD), "on": on, "actual": actual,
            "pending": VSL["want"] is not None, "busy": VSL["busy"], "name": VSL["name"], "since": VSL["since"],
            "error": VSL["error"]}


async def _vsl_sync() -> None:
    """Runs start/stop until the take matches what was last asked for. One command at a time: a start asked while a
    stop is still reviewing waits for it (a start during a stop would have its state file deleted by that stop)."""
    if VSL["busy"]:
        return
    try:
        while VSL["want"] is not None and VSL["want"] != vsl_actual():
            want = VSL["want"]
            cmd = VSL_START_CMD.replace("{name}", shlex.quote(VSL["name"] or "vsl")) if want else VSL_STOP_CMD
            VSL["busy"] = "starting" if want else "saving"
            t0 = time.time()
            p = await asyncio.create_subprocess_shell(cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            out, _ = await p.communicate()
            tail = out.decode(errors="replace").strip().splitlines()[-1:] or [""]
            log_event({"t": time.time(), "ev": "vsl_" + ("start" if want else "stop"), "rc": p.returncode,
                       "s": round(time.time() - t0, 1), "out": tail[0][:300]})
            if p.returncode != 0:
                VSL.update(error=f"{'start' if want else 'stop'} failed (exit {p.returncode}): {tail[0][:200]}", want=None)
                break
            VSL["on"] = want
            if want == VSL["want"] and VSL_STATE and vsl_actual() != want:
                break   # the command succeeded but the state file disagrees: report the file, do not loop
        VSL["want"] = None
    finally:
        VSL["busy"] = None


async def vsl(req):
    """GET /vsl: {configured, on, actual, pending, busy, name, since, error}. POST /vsl {"on": bool} or {"toggle": true}
    (optional "name"): answers at once with the state asked for; the command runs in the background."""
    if req.method == "GET":
        return web.json_response(vsl_view())
    b = await body(req)
    if not (VSL_START_CMD and VSL_STOP_CMD):
        return bad("VSL recording is not configured on this server (VIZIER_VSL_START_CMD / VIZIER_VSL_STOP_CMD)", 409)
    cur = vsl_view()["on"]
    want = (not cur) if b.get("toggle") else bool(b.get("on"))
    if want and not cur:
        name = b.get("name") or VSL_NAME or current_script(req.app).stem
        VSL.update(name=re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:40] or "vsl", since=time.time())
    VSL.update(want=want, error="")
    log_event({"t": time.time(), "ev": "vsl_ask", "on": want, "src": str(b.get("src") or "")[:40]})
    asyncio.get_running_loop().create_task(_vsl_sync())
    return web.json_response(vsl_view())


# ---------- the hand-off: Down into [AI voice] starts the voice agent; its last line stops the take ----------
HANDOFF: dict = {"key": None, "at": None, "section": "", "line": 0, "busy": False, "rc": None, "error": "", "done_at": None}


def handoff_view() -> dict:
    return {"configured": bool(HANDOFF_CMD), **{k: HANDOFF[k] for k in ("at", "section", "line", "busy", "rc", "error", "done_at")},
            "fired": HANDOFF["at"] is not None}


async def _handoff_run(cmd: str) -> None:
    HANDOFF["busy"] = True
    t0 = time.time()
    try:
        p = await asyncio.create_subprocess_shell(cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await p.communicate()
        tail = out.decode(errors="replace").strip().splitlines()[-1:] or [""]
        HANDOFF.update(rc=p.returncode, error="" if p.returncode == 0 else f"exit {p.returncode}: {tail[0][:200]}")
        log_event({"t": time.time(), "ev": "handoff_run", "rc": p.returncode, "s": round(time.time() - t0, 1), "out": tail[0][:300]})
    except OSError as e:
        HANDOFF.update(rc=-1, error=str(e)[:200])
    finally:
        HANDOFF["busy"] = False


async def handoff(req):
    """GET /handoff: {configured, fired, at, section, line, busy, rc, error, done_at}.
    POST /handoff {"section", "line", "take"?}: the reader's Down key reached an [AI voice] section. Runs VIZIER_HANDOFF_CMD
    once per take (key = the take's name + since, or "take" when given); a second POST for the same take answers
    "already": true and runs nothing, so Up/Down across the boundary never starts a second voice agent.
    POST /handoff {"done": true}: the voice agent said its last line; stops the take (POST /vsl {"on": false})."""
    if req.method == "GET":
        return web.json_response(handoff_view())
    b = await body(req)
    if b.get("done"):
        HANDOFF["done_at"] = time.time()
        log_event({"t": time.time(), "ev": "handoff_done", "src": str(b.get("src") or "")[:40]})
        stopping = bool(VSL_START_CMD and VSL_STOP_CMD) and vsl_view()["on"]
        if stopping:
            VSL.update(want=False, error="")
            asyncio.get_running_loop().create_task(_vsl_sync())
        return web.json_response({**handoff_view(), "stopping": stopping})
    key = str(b.get("take") or f"{VSL['name']}@{VSL['since']}")
    section, line = str(b.get("section", ""))[:120], int(b.get("line", 0) or 0)
    if HANDOFF["key"] == key and HANDOFF["at"] is not None:
        return web.json_response({**handoff_view(), "already": True})
    HANDOFF.update(key=key, at=time.time(), section=section, line=line, rc=None, error="", done_at=None)
    log_event({"t": time.time(), "ev": "handoff", "section": section, "line": line, "take": key[:80]})
    if HANDOFF_CMD:
        cmd = HANDOFF_CMD.replace("{section}", shlex.quote(section)).replace("{line}", str(line))
        asyncio.get_running_loop().create_task(_handoff_run(cmd))
    return web.json_response({**handoff_view(), "already": False})


# ---------- the agent's settings, desks and team (the deployment's issue 13798) ----------
# The app's SETTINGS panel reads GET /settings. DESKS lists VIZIER_DESKS_CMD's
# output and POST /desks/open {"id"} runs VIZIER_DESK_OPEN_CMD for a listed id only. AGENTS summarizes every JSON
# file in VIZIER_AGENTS_DIR: {agent, health, at, reasons, doing} from its `liveness` block (or the top level).

async def settings(req):
    """GET: the read-only rows of the SETTINGS panel. call_live is the call state this server already holds."""
    return web.json_response({"call_live": bool(CALLS["active"])})


# ---------- PREP: interview packs (UTO-11765). One JSON file per venue in $VIZIER_DATA/prep/<venue>.json ----------
PREP_DIR = Path(os.environ.get("VIZIER_PREP_DIR", DATA / "prep"))


def shipped_prep() -> Path:
    """The packs that ship with the server (UTO-11760); a file in PREP_DIR wins."""
    return Path(os.environ.get("VIZIER_SHIPPED_PREP") or HERE / "prep")


def _prep_files() -> dict[str, list[Path]]:
    """venue slug -> pack files (PREP_DIR first). UTO-14072: the list and the open use the same slug, so every listed pack opens."""
    return practice_live.pack_files((PREP_DIR, shipped_prep()))


def _prep_pack(paths: list[Path]) -> dict | None:
    for p in paths:
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(d, dict):
            return d
    return None


async def _prep_blocked():
    """The calendar's "AI interview" slot covers Prep too (reads, not only capture): a 409 with the reason, never the packs, in the slot."""
    why = await practice_live.capture_block("prep")
    return web.json_response({"ok": False, "error": why, "refused": True}, status=409) if why else None


async def prep_list(req):
    """GET /prep: the venues that have a pack: {venue, title, questions (count)}."""
    if (b := await _prep_blocked()):
        return b
    rows = []
    for v, paths in sorted(_prep_files().items()):
        d = _prep_pack(paths)
        if d:
            row = {"venue": v, "title": str(d.get("title") or v), "questions": len(d.get("questions") or [])}
            if (d.get("interview") or {}).get("when"):
                row["when"] = d["interview"]["when"]
            if (d.get("interview") or {}).get("format"):
                row["format"] = d["interview"]["format"]
            rows.append(row)
    return web.json_response({"ok": True, "packs": rows})


async def prep_pack(req):
    """GET /prep/{venue}: one pack: {venue, title, questions: [{q, a, source}]}."""
    if (b := await _prep_blocked()):
        return b
    venue = practice_live.venue_of(req.match_info["venue"])
    d = _prep_pack(_prep_files().get(venue, [])) if venue else None
    if d is None:
        return bad("no prep pack for " + (venue or repr(req.match_info["venue"][:60])), 404)
    return web.json_response({"ok": True, **d, "venue": venue})


# ---------- PREP GENERATION + PROFILE (UTO-11765). Profile: $VIZIER_DATA/profiles/<user>.json, 0600; writes need the write secret ----------
PREP_JOBS: dict[str, dict] = {}


def _user(req) -> str:
    return (req.query.get("user") or "default").lower()


async def profile_get(req):
    """GET /profile?user=: the user's profile, or 404. Never listed to anyone but the caller of this loopback server."""
    try:
        p = prof.load(DATA, _user(req))
    except prof.ProfileError as e:
        return bad(str(e), 400)
    return web.json_response({"ok": True, "profile": p.to_dict(), "hard_checks": p.hard_checks()}) if p else bad("no profile for " + _user(req), 404)


async def profile_put(req):
    """PUT /profile?user= (write secret): validate and store the whole profile."""
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    try:
        p = prof.from_dict(await req.json(), _user(req))
    except ValueError as e:
        return bad(str(e), 400)
    prof.save(DATA, p)
    return web.json_response({"ok": True, "user": p.user, "hard_checks": p.hard_checks()})


async def _gen_job(jid: str, p, job):
    import mock_llm
    try:
        pack = await pgen.generate(p, job)
        if len(pack["questions"]) < 3:
            raise mock_llm.LLMUnavailable("fewer than 3 answers passed the copy gate; nothing saved")
        PREP_DIR.mkdir(parents=True, exist_ok=True)
        atomic_write(PREP_DIR / f"{pack['venue']}.json", json.dumps(pack, indent=1, ensure_ascii=False))
        PREP_JOBS[jid].update(state="done", venue=pack["venue"], questions=len(pack["questions"]), dropped=pack["generated"]["dropped"])
    except Exception as e:  # noqa: BLE001 - the job reports the real reason, never a placeholder pack
        PREP_JOBS[jid].update(state="failed", error=f"{type(e).__name__}: {e}")


async def prep_generate(req):
    """POST /prep/generate (write secret) {company, role, venue?, post_text?, research?, when?, format?, user?} -> 202 {job}. Poll GET /prep/generate/<job>."""
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    if (b := await _prep_blocked()):
        return b
    try:
        d = await req.json()
        user = str(d.get("user") or "default").lower()
        p = prof.load(DATA, user)
    except ValueError as e:
        return bad(str(e), 400)
    if p is None:
        return bad(f"no profile for {user}: PUT /profile first (a pack reads only the user's own profile)", 409)
    company, role = str(d.get("company") or "").strip(), str(d.get("role") or "").strip()
    venue = str(d.get("venue") or pgen.slug(company)).strip()
    if (why := pgen.role_problem(role)):
        return bad(why, 400)
    if not company or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", venue):
        return bad("company, role and a valid venue are required", 400)
    job = pgen.Job(company=company, role=role, venue=venue, post_text=str(d.get("post_text") or ""), research=str(d.get("research") or ""),
                   role_source=str(d.get("role_source") or ""), when=str(d.get("when") or ""), format=str(d.get("format") or pgen.Job.format))
    jid = f"{int(time.time())}-{venue}"
    PREP_JOBS[jid] = {"state": "running", "venue": venue, "started": time.time()}
    asyncio.get_running_loop().create_task(_gen_job(jid, p, job))
    return web.json_response({"ok": True, "job": jid}, status=202)


async def prep_generate_status(req):
    j = PREP_JOBS.get(req.match_info["job"])
    return web.json_response({"ok": True, **j}) if j else bad("no such job", 404)


async def _run_json(cmd: str, timeout: float = 10) -> object:
    p = await asyncio.create_subprocess_shell(cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        raise RuntimeError(f"timed out after {timeout:g} s")
    if p.returncode != 0:
        raise RuntimeError(f"exit {p.returncode}: {err.decode(errors='replace').strip()[-200:]}")
    return json.loads(out or b"null")


async def _desk_list() -> list[dict]:
    rows = await _run_json(DESKS_CMD)
    return [{k: r.get(k) for k in ("id", "name", "agent", "detail")} for r in (rows or []) if isinstance(r, dict) and r.get("id")]


async def desks(req):
    if not DESKS_CMD:
        return web.json_response({"configured": False, "desks": []})
    try:
        return web.json_response({"configured": True, "desks": await _desk_list()})
    except Exception as e:  # noqa: BLE001
        return web.json_response({"configured": True, "desks": [], "error": str(e)[:200]})


async def desks_open(req):
    b = await body(req)
    if not (DESKS_CMD and DESK_OPEN_CMD):
        return web.json_response({"ok": False, "error": "VIZIER_DESKS_CMD / VIZIER_DESK_OPEN_CMD are not set"}, status=501)
    want = str(b.get("id") or "")
    try:
        ids = {d["id"] for d in await _desk_list()}
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)[:200]}, status=502)
    if want not in ids:   # only a listed id ever reaches the command line
        return web.json_response({"ok": False, "error": f"no desk {want!r}"}, status=404)
    import shlex
    argv = [a.replace("{id}", want) for a in shlex.split(DESK_OPEN_CMD)]
    t0 = time.time()
    p = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(p.communicate(), 60)
    except asyncio.TimeoutError:
        p.kill()
        return web.json_response({"ok": False, "error": "desk open timed out after 60 s"}, status=504)
    said = out.decode(errors="replace").strip()[-300:]
    log_event({"t": time.time(), "ev": "desk_open", "id": want, "rc": p.returncode, "s": round(time.time() - t0, 2)})
    return web.json_response({"ok": p.returncode == 0, "rc": p.returncode, "said": said, "s": round(time.time() - t0, 2)},
                             status=200 if p.returncode == 0 else 502)


def agent_row(name: str, d: dict) -> dict:
    lv = d.get("liveness") if isinstance(d.get("liveness"), dict) else d
    doing = lv.get("task") or lv.get("doing") or lv.get("externalEvent")
    return {"agent": d.get("agent") or name, "health": lv.get("health") or "unknown",
            "at": lv.get("healthAt") or lv.get("lastCycleAt") or d.get("fetchedAt"),
            "reasons": [str(x) for x in (lv.get("healthReasons") or [])][:3],
            "doing": doing if isinstance(doing, str) else (json.dumps(doing)[:120] if doing else None)}


async def agents(_req):
    if not AGENTS_DIR:
        return web.json_response({"configured": False, "agents": []})
    rows = []
    for f in sorted(Path(AGENTS_DIR).glob("*.json")):
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(d, dict):
            rows.append(agent_row(f.stem, d))
    return web.json_response({"configured": True, "agents": rows})


_SEEN: dict = {}


def track_changes(key, items):
    """Mark what an edit touched. The first read of `key` is the baseline (nothing marked); after that an item not seen
    before gets the time it first appeared, so a changed file could mark exactly the new or edited lines. Unused: the panels send changed=null (no marks).
    Returns [epoch or None] per item; the app shows the mark for a few minutes."""
    now = time.time()
    seen = _SEEN.get(key)
    if seen is None:
        _SEEN[key] = {i: None for i in items}
        return [None] * len(items)
    cur = {i: seen[i] if i in seen else now for i in items}
    _SEEN[key] = cur
    return [cur[i] for i in items]


# A section heading's read-time ("## [Tyler] Intro (17 s)") is the producer's note, not something he reads: Tyler 2026-11-26
# (ask 4352, UTO-12901) "there's no need for (VSL # Intro (17 s))". The heading shows without it.
_TIMING = re.compile(r"\s*\(\s*~?\d+(?:\.\d+)?\s*(?:s|sec|secs|seconds?)\s*\)\s*$", re.I)


def section_title(line: str) -> str:
    return _TIMING.sub("", re.sub(r"^#+\s*", "", line)).strip()


def spoken_sections(text):
    """speaker-script.md -> [{title, lines}]: the numbered sections' spoken lines only (no headings of other kinds, no
    [horus] cue lines, no Do-not-say, no notes)."""
    out, cur = [], None
    for line in strip_comments(text).splitlines():
        if line.startswith("#"):
            cur = {"title": section_title(line), "lines": []} if re.match(r"##\s*(\d|\[|HANDOFF)", line) else None
            if cur: out.append(cur)
            continue
        l = line.strip()
        if cur is None or not l or l.startswith(("[horus]", "[scout]", "|", ">", "-", "`")):
            continue
        l = spoken_line(l)
        if l:
            cur["lines"].append(l)
    return out


# Only what he reads aloud reaches the Speaker Script (the reader 2026-12-01: "I only want to see stuff on Vizier that I'm going to
# read. If I see browser tab 1, I may say tab 1"). Dropped for every script: a whole-line [browser]/[screen]/[cue]-style label or
# stage direction, a leading [Tyler]/[AI voice]-style speaker tag (the words stay), any other bracketed cue, a whole-line
# parenthetical or *stage direction*, and an unfilled placeholder (FILLED_BY_CODE, {...}, <<...>>, TODO, TBD). A line left empty is dropped.
_CUE_LABEL = re.compile(r"^\[(?:browser|screen|cue|tab|obs|scene|camera|cam|face|demo|diagram|b-?roll|music|sfx|stage|note|pause|beat|action|do)\b[^\]]*\]", re.I)
_SPEAKER_TAG = re.compile(r"^\[[^\]]{1,40}\]\s*:?\s*")
_PLACEHOLDER = re.compile(r"\bFILLED_BY_CODE\b|\{\{?[^{}]*\}\}?|<<[^<>]*>>|\bTODO\b:?|\bTBD\b|\bFIXME\b|\bXXX+\b")


def spoken_only(l: str) -> str:
    if _CUE_LABEL.match(l):
        return ""
    if re.fullmatch(r"\(.*\)|\*[^*]+\*|_[^_]+_", l):
        return ""
    l = _SPEAKER_TAG.sub("", l)
    l = re.sub(r"\[[^\]]*\]", " ", l)
    l = _PLACEHOLDER.sub(" ", l)
    l = re.sub(r"\s+", " ", l).strip()
    return l if re.search(r"[A-Za-z0-9]", l) else ""


def job_post_title(p, head):
    """The job post this VSL answers (asks 2506: "in this green section I want the job post title"): the first heading of the
    run's post.md, else run.json's title, else the script's own title line ("Vizier speaker script: <job> (one-shot, #N)")."""
    try:
        t = re.match(r"#\s*(.*)", (p.parent / "post.md").read_text())
        if t and t.group(1).strip(): return t.group(1).strip()[:160]
    except OSError: pass
    try:
        t = json.loads((p.parent / "run.json").read_text()).get("title")
        if t: return str(t)[:160]
    except (OSError, ValueError, AttributeError): pass
    t = re.search(r"speaker script:\s*(.+?)(?:\s*\(.*\))?\s*$", head, re.I)
    return t.group(1).strip()[:160] if t else ""


async def speaker_script(_req):
    """GET /speaker-script: his spoken lines per section. Read-only; no current line (the page never highlights or scrolls)."""
    return web.json_response(speaker_view())


def speaker_view() -> dict:
    p = Path(SPEAKER_SCRIPT).expanduser() if SPEAKER_SCRIPT else None
    if not p or not p.is_file():
        return {"configured": bool(SPEAKER_SCRIPT), "sections": [], "source": None}
    text = p.read_text()
    secs = spoken_sections(text)
    flat = [l for s in secs for l in s["lines"]]
    for s in secs:   # "changed" is always null: the user does not want 'changed HH:MM' marks (track_changes is kept, unused)
        s["lines"] = [{"text": l, "changed": None} for l in s["lines"]]
    m = re.match(r"#(?!#)\s*(.*)", text)   # the script's own title is its H1 only; a file that opens on a section ("## Intro (17 s)")
    # has none, so the header never shows a section heading (UTO-12901)
    # the MVP the VSL shows (the reader 2026-11-22 "Where is the IVP?"; IVP is speech-to-text of MVP): the lines of the section titled mvp
    mvp = [x["text"] for sec in secs if re.search(r"\bmvp\b", sec["title"], re.I) for x in sec["lines"]]
    h = queue_head()
    item = h["showing"]   # a queued script names its own job; its place in the queue is "pos" of "count"
    # the first script after load is a file that is not a queue item yet: its header comes from the queue's current script
    lab_item = item or next((r for r in h["items"] if r["id"] == h["current"]), (h["items"] or [None])[0])
    return {"configured": True, "source": p.name, "title": m.group(1)[:160] if m else "", "sha": sha_of(text),
            "job": item["title"] if item else job_post_title(p, m.group(1) if m else ""), "mvp": mvp, "sections": secs,
            "queue": {"id": item["id"], "pos": h["pos"], "count": h["count"]} if item else None, "now": time.time(),
            "label": script_label(lab_item.get("meta") if lab_item else None, m.group(1) if m else "",
                                  lab_item["title"] if lab_item else "", lab_item["id"] if lab_item else ""),
            "redo": item.get("redo", "") if item else "", "take": item.get("take") if item else None}


# ---------- WRITE API: POST /speaker-script, GET /state (the agent edits what the tabs show) ----------
# A write needs a credential (server/auth.py): one of Vizier's own per-user tokens ($VIZIER_DATA/tokens.json, made with
# `python3 server/auth.py add <user>`; a standalone server makes $VIZIER_DATA/owner.token on its first start) in
# `Authorization: Bearer` or `X-Vizier-Write`, a connector pack's answer (VIZIER_AUTH=module:...), or the legacy shared
# secret file VIZIER_WRITE_SECRET_FILE. No credential configured = writes are off (403), reads stay open. Each write is
# atomic (temp + rename in the live file's directory), appended to VIZIER_WRITE_LOG with who/when/sha, and the previous
# text is kept (last 20). Who is the token's user; X-Vizier-Who names the caller only for the shared secret.
WRITE_SECRET_FILE = os.environ.get("VIZIER_WRITE_SECRET_FILE", "")
WRITE_KEEP = int(os.environ.get("VIZIER_WRITE_KEEP", "20"))
WRITE_MAX = 512 * 1024
FRONT = {"tab": None, "at": None}   # the tab the app reports as front (POST /state/front)
APP_BUILD: dict = {}   # the running app's build (POST /state/front "build"): {sha, version, built_at, at}


def write_log_path() -> Path:
    return Path(os.environ.get("VIZIER_WRITE_LOG") or DATA / "script-writes.jsonl")


def write_secret() -> str:
    """The legacy shared secret (VIZIER_WRITE_SECRET_FILE), '' when unset or unreadable."""
    return auth.legacy_secret(WRITE_SECRET_FILE)


def write_allowed(req) -> bool:
    return auth.can(req.headers, "write", WRITE_SECRET_FILE)


def writer_name(req, default: str = "unknown") -> str:
    """Who wrote: the token's user; for the shared secret (no user of its own) the X-Vizier-Who header."""
    me = auth.identify(req.headers, WRITE_SECRET_FILE)
    if me and me["via"] != "secret":
        return me["user"]
    return re.sub(r"[^\w.@-]", "", req.headers.get("X-Vizier-Who", "") or default)[:32] or default


def script_target(kind: str) -> Path | None:
    """The live file a tab reads: the speaker script."""
    if kind == "speaker-script":
        return Path(SPEAKER_SCRIPT).expanduser() if SPEAKER_SCRIPT else None
    return None


def sha_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def history_dir(kind: str) -> Path:
    return DATA / "script-history" / kind


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        mode = 0o644
    tmp.write_text(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def keep_previous(kind: str, path: Path) -> None:
    if not path.is_file():
        return
    d = history_dir(kind); d.mkdir(parents=True, exist_ok=True)
    old = path.read_text()
    (d / f"{time.time_ns()}-{sha_of(old)}.md").write_text(old)
    for f in sorted(d.glob("*.md"))[:-WRITE_KEEP]:
        f.unlink(missing_ok=True)


async def write_script(req):
    """POST /speaker-script: JSON {"text": ...} or the raw text. -> {ok, bytes, sha, at}."""
    kind = req.path.strip("/")
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    target = script_target(kind)
    if not target:
        return bad(f"{kind} is not configured on this server", 409)
    raw = await req.read()
    if len(raw) > WRITE_MAX:
        return bad("text over 512 KB", 413)
    try:
        text = raw.decode()
    except UnicodeDecodeError:
        return bad("body is not UTF-8")
    if "json" in (req.content_type or "") or text.lstrip().startswith("{"):
        try:
            b = json.loads(text)
        except ValueError:
            b = None
        if isinstance(b, dict):
            text = b.get("text")
            if not isinstance(text, str):
                return bad('JSON body needs a string "text"')
    if not text.strip():
        return bad("empty text refused (it would blank the tab); send the full script")
    if not text.endswith("\n"):
        text += "\n"
    who = writer_name(req)
    keep_previous(kind, target)
    atomic_write(target, text)
    rec = {"ok": True, "bytes": len(text.encode()), "sha": sha_of(text), "at": time.time()}
    try:
        lp = write_log_path(); lp.parent.mkdir(parents=True, exist_ok=True)
        with lp.open("a") as f:
            f.write(json.dumps({**rec, "kind": kind, "who": who, "file": str(target)}) + "\n")
    except OSError:
        pass
    return web.json_response(rec)


async def write_undo(req):
    """POST /speaker-script/undo: restore the previous version (itself kept, so undo toggles)."""
    kind = req.path.strip("/").removesuffix("/undo")
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    target = script_target(kind)
    hist = sorted(history_dir(kind).glob("*.md")) if target else []
    if not hist:
        return bad("no previous version", 404)
    text = hist[-1].read_text()
    hist[-1].unlink(missing_ok=True)
    keep_previous(kind, target)
    atomic_write(target, text)
    return web.json_response({"ok": True, "bytes": len(text.encode()), "sha": sha_of(text), "at": time.time()})


def file_view(p: Path | None) -> dict:
    if not p or not p.is_file():
        return {"configured": bool(p), "source": None, "text": None, "sha": None, "mtime": None}
    t = p.read_text()
    return {"configured": True, "source": p.name, "text": t, "sha": sha_of(t), "mtime": p.stat().st_mtime}


async def state(req):
    """GET /state: everything the agent needs in one read: his script (text, sha, mtime), the take, whether it records, and the front tab (when the app reports it)."""
    sp = file_view(script_target("speaker-script"))
    if sp["text"] is not None:
        sp["sections"] = len(spoken_sections(sp["text"]))
    v = vsl_view()
    return web.json_response({
        "ok": True, "now": time.time(), "speaker_script": sp,
        "take": {"name": v["name"] or VSL_NAME or current_script(req.app).stem, "recording": v["actual"], "pending": v["pending"],
                 "prompter_recording": REC.get("take")},
        **{k: CURSOR[k] for k in ("seq", "updated_at") + CURSOR_KEYS},
        "handoff": handoff_view(), "app_build": APP_BUILD if APP_BUILD.get("sha") else None, "clip_banner": player.banner_view(), **loop_view(), "front_tab": FRONT["tab"], "front_tab_at": FRONT["at"], "write_enabled": auth.enabled(WRITE_SECRET_FILE)})


async def state_front(req):
    """POST /state/front {"tab", "build"?}: the app reports which tab is front and which build it is (so GET /state can
    say: app_build {sha, version, built_at, at}, what a detector compares with main)."""
    b = await body(req)
    FRONT.update(tab=str(b.get("tab", ""))[:24] or None, at=time.time())
    bd = b.get("build")
    if isinstance(bd, dict) and bd.get("sha"):
        APP_BUILD.update(sha=str(bd["sha"])[:40], version=str(bd.get("version", ""))[:20], built_at=int(bd.get("built_at") or 0), at=time.time())
    return web.json_response({"ok": True})


# ---------- QUEUE: every ready script loaded ahead of time; "next" puts the next one on the Speaker Script at once ----------
# GET /queue | POST /queue (X-Vizier-Write) {"items":[{"id","text","title"?,"meta"?}], "source"?, "replace"?} loads scripts;
# POST /queue/go {"step": 1|-1} | {"id"} shows one (the Next button, Right / Left on the Speaker Script tab);
# POST /queue/mark {"id","state": "ready"|"recorded"|"redo", "reason"?, "take"?} is the recorder's result (a redo's reason is ONE line,
# kept on the script as "redo" until it is recorded again, and shown under its header). "take" is the owner of the take record
# saying what that record says ({take_id, job, state, verdict, why}, or null for none): kept as sent and shown under the header,
# never derived here. GET /queue?texts=1 adds each script's text. The texts are held here (DATA/queue.json),
# so showing one is a local file write: no producer is asked at click time. Showing writes the Speaker Script file, so every
# reader of it (/speaker-script, /state, the cursor) follows. A load never changes what is on screen. "showing" in GET /queue
# is the queue item whose text IS the speaker script now (null when something else was posted over it): a recorder reads it
# at the moment a recording starts to tie the take to its script.
QUEUE_ID = re.compile(r"[A-Za-z0-9_.:-]{1,96}")
QUEUE_MAX = 500
QUEUE_STATES = ("ready", "recorded", "redo")
TAKE_KEYS = ("take_id", "job", "state", "verdict", "why")


def take_shown(t) -> dict | None:
    """The few facts of a take record this server shows: strings, bounded; None when it names no take."""
    if not isinstance(t, dict) or not t.get("take_id"):
        return None
    return {k: " ".join(str(t.get(k) or "").split())[:160] for k in TAKE_KEYS}


def queue_path() -> Path:
    return DATA / "queue.json"


def queue_load() -> dict:
    try:
        q = json.loads(queue_path().read_text())
        if isinstance(q.get("items"), list):
            return {"items": q["items"], "current": q.get("current"), "seq": int(q.get("seq", 0)), "rev": int(q.get("rev", q.get("seq", 0))),
                    "pin": q["pin"] if isinstance(q.get("pin"), str) else None}
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return {"items": [], "current": None, "seq": 0, "rev": 0, "pin": None}


def queue_save(q: dict, content: bool = True) -> None:
    """`seq` counts every save (kept for old readers). `rev` counts CONTENT saves only: the cursor (`current`, moved by every press) never bumps it,
    so the laptop's pull answers 304 after a press. Each item carries `rv`, the rev it last changed at: GET /queue?since=<rev> sends only those."""
    q["seq"] += 1
    if content:
        q["rev"] = q.get("rev", 0) + 1
        try:
            prev = {i["id"]: i for i in json.loads(queue_path().read_text()).get("items", [])}
        except (OSError, ValueError, AttributeError, TypeError, KeyError):
            prev = {}
        for it in q["items"]:
            was = prev.get(it["id"])
            same = was and {k: v for k, v in was.items() if k != "rv"} == {k: v for k, v in it.items() if k != "rv"}
            it["rv"] = was.get("rv", q["rev"]) if same else q["rev"]
    atomic_write(queue_path(), json.dumps(q))


def spoken_complete(text: str) -> bool:
    """A script counts as ready only when a spoken section holds at least one spoken line (else the screen reads "No script")."""
    return any(sec["lines"] for sec in spoken_sections(text))


def item_view(it: dict, pos: int, count: int) -> dict | None:
    """What GET /speaker-script would answer if this item were on screen: the local-first app draws a press from this, never waiting on the server."""
    text = it["text"]
    secs = spoken_sections(text)
    if not any(sec["lines"] for sec in secs):
        return None
    for sec in secs:
        sec["lines"] = [{"text": l, "changed": None} for l in sec["lines"]]
    m = re.match(r"#(?!#)\s*(.*)", text)   # H1 only, never a section heading (UTO-12901)
    mvp = [x["text"] for sec in secs if re.search(r"\bmvp\b", sec["title"], re.I) for x in sec["lines"]]
    return {"configured": True, "source": "speaker-script.md", "title": m.group(1)[:160] if m else "", "sha": sha_of(text), "job": it.get("title", ""), "mvp": mvp,
            "sections": secs, "queue": {"id": it["id"]}, "now": 0,   # no pos/count/now: a view changes only when the script does, so a delta carries only changed scripts
           
            "label": script_label(it.get("meta"), m.group(1) if m else "", it.get("title", ""), it["id"]),
            "redo": it.get("redo", ""), "take": it.get("take")}


def queue_head(q: dict | None = None, texts: bool = False, views: bool = False) -> dict:
    """The queue, without the script texts unless asked."""
    q = q or queue_load()
    sp = file_view(script_target("speaker-script"))
    rows = [{**{k: it.get(k) for k in ("id", "title", "source", "state", "meta")}, "sha": sha_of(it["text"]),
             "label": script_label(it.get("meta"), "", it.get("title", ""), it["id"])["label"],
             **({"redo": it["redo"]} if it.get("redo") else {}), **({"take": it["take"]} if it.get("take") else {}),
             **({"text": it["text"]} if texts else {}), **({"view": item_view(it, i, len(q["items"]))} if views else {})} for i, it in enumerate(q["items"])]
    pos = next((i for i, r in enumerate(rows) if r["id"] == q["current"]), None)
    cur = rows[pos] if pos is not None else None
    # the current item when its text is on screen; else any item whose text a producer posted straight to the speaker script
    showing = cur if cur and sp["sha"] == cur["sha"] else next((r for r in rows if r["sha"] == sp["sha"]), None)
    if showing:
        pos = rows.index(showing)
    return {"ok": True, "seq": q["seq"], "rev": q.get("rev", 0), "current": q["current"], "pin": q.get("pin"), "pos": pos, "count": len(rows),
            "ready": sum(it["state"] not in ("recorded", "held") and spoken_complete(it["text"]) for it in q["items"]), "showing": showing,
            "screen": {"sha": sp["sha"], "title": ((sp["text"] or "").split("\n", 1)[0].lstrip("# ").strip())[:160]}, "items": rows}


def queue_json(head: dict, lite: bool) -> web.Response:
    """The queue answer for a lossy link: `lite` drops the rows (the app draws only count/pos/seq/showing); the body is gzipped either way.
    A client asks for lite only when GET /health lists "queue-lite" in `caps`, so app and server deploy in either order."""
    if lite:
        head = {k: v for k, v in head.items() if k != "items"}
    r = web.json_response(head)
    r.enable_compression()
    return r


async def queue_get(req):
    """GET /queue[?lite=1][&texts=1][&views=1][&since=<rev>]. Local-first app: `views=1` adds each item's drawn script (`view`). The ETag is the
    queue's content `rev` (the cursor is not in it: a press never invalidates the laptop's copy) and If-None-Match answers 304.
    `since=<rev>` (with views=1) sends only the items that changed after that rev, plus `order` (every id, in queue order) so the laptop drops
    what is gone: a pull on a bad link costs a header, or a few KB, never the whole queue."""
    q = queue_load()
    views = req.query.get("views") == "1"
    since = req.query.get("since", "")
    tag = f'W/"r{q.get("rev", 0)}-{req.query.get("views", "")}{req.query.get("texts", "")}{since and "d"}{req.query.get("limit", "")}"' if views and not req.query.get("texts") else \
        f'W/"{q["seq"]}-{file_view(script_target("speaker-script"))["sha"]}-{req.query.get("views", "")}{req.query.get("texts", "")}"'
    if req.headers.get("If-None-Match") == tag:
        return web.Response(status=304, headers={"ETag": tag, "Cache-Control": "no-cache"})
    head = queue_head(q, texts=req.query.get("texts") == "1", views=False)
    if views:
        full = since == "" or not since.isdigit()
        sv = 0 if full else int(since)
        if sv > q.get("rev", 0):
            sv, full = 0, True   # a laptop ahead of this server (restored data): start over
        lim = req.query.get("limit", "")
        pick = [it for it in q["items"] if it.get("state") != "recorded"][:int(lim)] if full and lim.isdigit() else None   # a cold start: the head first, the rest in the next pull
        head["items"] = [{**row, "rv": it.get("rv", 0), "view": item_view(it, 0, 0)} for row, it in zip(head["items"], q["items"])
                         if (it in pick if pick is not None else it.get("rv", 0) > sv or full)]
        head["partial"] = pick is not None
        head["order"] = [it["id"] for it in q["items"]]
        head["full"] = full
    r = queue_json(head, req.query.get("lite") == "1")
    r.headers["ETag"] = tag; r.headers["Cache-Control"] = "no-cache"
    return r


async def queue_item_context(req):
    """GET /queue/item-context?id=<queue id>: Domain > System > Components (tool, kit), script version, words and length of one queue item (item_context.py)."""
    it = next((x for x in queue_load()["items"] if x["id"] == req.query.get("id", "")), None)
    if not it:
        return bad("no such script in the queue", 404)
    return web.json_response(item_context.build(it, spoken_sections))


def meta_problem(title: str, meta: dict) -> str | None:
    """Queue item schema v1 (Tyler 12-04 card): an Upwork VSL item names its type, a short nav-row label, and (when the label would repeat the job title) a
    separate meta.bar for the green header, so one header never shows the same text twice. Enforced for an item that opts in with meta.schema == 1
    or a source in VIZIER_STRICT_SOURCES (comma list); every other item is only logged, so no feed breaks while producers move over. -> the error text or None."""
    typ = str(meta.get("type") or "")
    if not typ.startswith(("Upwork", "Founder")):
        return None
    label = " ".join(str(meta.get("label") or "").split())
    bar = " ".join(str(meta.get("bar") or "").split())
    if not label:
        return "meta.label is required (the nav row, e.g. 'Upwork one-shot')"
    job = re.sub(r"\s*·\s*(Full VSL|Intro)\s*$", "", " ".join(str(title or "").split()))
    if bar and bar.lower() in label.lower():
        return "meta.label repeats meta.bar: the nav row and the green bar must differ"
    if not bar and len(job) >= 12 and job.lower() in label.lower():
        return "meta.label repeats the job title and there is no meta.bar: send a short meta.label ('Upwork one-shot') and meta.bar ('#3226 · <job title>')"
    return None


STRICT_SOURCES = lambda: {x.strip() for x in os.environ.get("VIZIER_STRICT_SOURCES", "").split(",") if x.strip()}


async def queue_put(req):
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    b = await body(req)
    new = b.get("items")
    source = str(b.get("source") or "default")[:32]
    if not isinstance(new, list):
        return bad('send "items": [{"id", "text"}]')
    rows = []
    for it in new:
        if not (isinstance(it, dict) and QUEUE_ID.fullmatch(str(it.get("id", ""))) and isinstance(it.get("text"), str)):
            return bad('every item needs an "id" ([A-Za-z0-9_.:-]) and a string "text"')
        text = it["text"] if it["text"].endswith("\n") else it["text"] + "\n"
        if len(text.encode()) > WRITE_MAX or not spoken_complete(text):
            return bad(f'{it["id"]}: the text has no spoken line under a section ("## [Name] ..." or "## 1 ...") or is over 512 KB')
        meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
        problem = meta_problem(str(it.get("title") or ""), meta)
        if problem:
            if meta.get("schema") == 1 or source in STRICT_SOURCES():
                return bad(f'{it["id"]}: {problem}')
            log_event({"t": time.time(), "ev": "queue_schema_warn", "id": str(it["id"]), "source": source, "why": problem})
        rows.append({"id": str(it["id"]), "title": str(it.get("title") or it["id"])[:160], "text": text, "meta": meta, "source": source})
    if len({r["id"] for r in rows}) != len(rows):
        return bad("duplicate id in items")
    q = queue_load()
    if q.get("pin") and any(r["id"] != q["pin"] for r in rows):   # single-script mode: no feed may add another script until it is released
        return bad(f'the queue is pinned to {q["pin"]}: release it with POST /queue/pin {{"id": null}}', 409)
    old = {it["id"]: it for it in q["items"]}
    for r in rows:
        was = old.get(r["id"])
        # a changed text is a new script to read; an unchanged one keeps what the recorder said about it ("held" ends once it is sent again)
        r["state"] = was["state"] if was and was["text"] == r["text"] and was["state"] != "held" else "ready"
        r["added_at"] = was["added_at"] if was else time.time()
        if was:   # state stamps and the item's rev stay with it, so an identical post changes nothing
            for k in ("rv", "redo_at", "done_at"):
                if k in was:
                    r.setdefault(k, was[k])
        for k in ("redo", "take"):                                  # they stay with the script they are about
            if was and was.get(k) and was["text"] == r["text"]:
                r[k] = was[k]
    ids = {r["id"] for r in rows}
    if b.get("replace") is True:   # this source's list, in this order; the item on screen is never dropped
        keep = [it for it in q["items"] if it["id"] not in ids and (it["source"] != source or it["id"] == q["current"])]
        merged = [it for it in keep if it["id"] == q["current"]] + rows + [it for it in keep if it["id"] != q["current"]]
        held = b.get("held") if isinstance(b.get("held"), dict) else {}
        # a script its producer holds as incomplete is not ready, even while it stays on screen: not counted, skipped by Next, labelled
        merged = [{**it, "state": "held", "meta": {**(it.get("meta") or {}), "held": str(held[it["id"]])[:200]}}
                  if it["id"] in held and it["id"] not in ids and it["state"] != "recorded" else it for it in merged]
    else:
        by = {r["id"]: r for r in rows}
        merged = [by.pop(it["id"], it) for it in q["items"]] + [r for r in rows if r["id"] not in old]
    merged = queue_order(merged)
    if len(merged) > QUEUE_MAX:
        return bad(f"over {QUEUE_MAX} items", 413)
    if merged != q["items"]:
        q["items"] = merged
        queue_save(q)
    return web.json_response(queue_head(q))


# The record queue's order (Tyler 12-07, "keep numbers"): when each script entered the queue; recording or a redo never re-sorts. The feed keeps a
# recorded script's text until its VSL is sent (fleet#11280); only then does it leave and the later ones shift down by one.
# `meta.posted` is when the job was posted (ISO UTC); a row with none (a clip, a client video) sorts after the hunts. meta.priority is no longer read.
def posted_ts(it: dict) -> float:
    v = (it.get("meta") or {}).get("posted") if isinstance(it.get("meta"), dict) else None
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() if v else 0.0
    except ValueError:
        return 0.0


def queue_key(it: dict) -> tuple:
    """Stable (Tyler 2026-12-07, "keep numbers"): by when the script entered the queue, oldest first, a new one at the END. A state change (recorded,
    redo) never moves a row: the position is the one he sees as "4 of 82". A row leaves only when its VSL is sent (the feed stops posting it)."""
    return (it.get("added_at", 0),)   # a stable sort: rows posted together keep their producer order


def queue_order(items: list[dict]) -> list[dict]:
    return sorted(items, key=queue_key)


def queue_step(q: dict, step: int) -> dict | None:
    """Next / previous in the queue order for a client that holds no copy (the laptop app walks its own cache and only reports with /queue/go {id}).
    Active and redo rows only (a passed take is done); no wrap: past the end there is nothing left."""
    items = [it for it in q["items"] if spoken_complete(it["text"])]   # a recorded script is still in the list (until sent): Next skips nothing
    pos = next((i for i, it in enumerate(items) if it["id"] == q["current"]), None)
    if step < 0:
        return items[pos - 1] if pos else None
    nxt = 0 if pos is None else pos + 1
    return items[nxt] if nxt < len(items) else None


SCRIPT_TYPES = ("Upwork Full VSL", "Upwork Intro VSL re-usable", "Upwork Intro VSL", "Founder Full VSL")


def script_label(meta: dict | None, title: str = "", job_title: str = "", ident: str = "") -> dict:
    """The header line, built here and nowhere else: exactly `{Type} · {job title} · #{last4}`. Type from the producer's meta
    (type, else the first part of meta.label / the script title `Type · company · job · variant`); job title is the job/role
    only: meta.job_title, else that label's job part (variant text and a trailing `(...)` dropped), else `job_title` (the queue
    item's title); last4 is the last 4 digits of meta.job_id / meta.job / the queue id. A missing part is left out."""
    meta = meta or {}
    label = str(meta.get("label") or "").strip() or (title if any(title.startswith(t) for t in SCRIPT_TYPES) else "")
    parts = [x.strip() for x in label.split("·")] if label else []
    typ = str(meta.get("type") or (parts[0] if parts else "")).strip()
    company = str(meta.get("company") or (parts[1] if len(parts) > 2 else "")).strip()
    job = str(meta.get("job") or (parts[2] if len(parts) > 2 else "")).strip()
    name = str(meta.get("job_title") or (parts[2] if len(parts) > 2 else parts[1] if len(parts) > 1 else "") or job_title).split("·")[0]
    name = re.sub(r"\s*\([^)]*\)\s*$", "", name).strip()
    m = next(filter(None, (re.search(r"(\d{4})\D*$", str(x or "")) for x in (meta.get("job_id"), meta.get("job"), ident))), None)
    last4 = f"#{m.group(1)}" if m else ""
    # Tyler 12-04: a producer that splits the green bar from the nav row sends meta.bar; it wins. With no job id to take last4 from,
    # the format cannot be built, so the producer's own label stands.
    bar = " ".join(str(meta.get("bar") or "").split())
    built = " · ".join(x for x in (typ, name, last4) if x) if last4 else label
    return {"label": bar or built or " · ".join(x for x in (typ, name) if x), "type": typ, "company": company, "job": job or name, "last4": last4.lstrip("#")}


def publish_script_changed(it: dict, via: str) -> dict:
    """One `script_changed` event on GET /events (id, type, company, job, timestamp) and a row in cursor.jsonl: Next, Prev
    and the arrow keys all arrive through POST /queue/go, so this is the single emit point (eagle#19887)."""
    CURSOR["seq"] += 1
    row = {"_event": "script_changed", "seq": CURSOR["seq"], "id": it["id"], "title": it.get("title", ""),
           **script_label(it.get("meta"), "", it.get("title", ""), it["id"]), "via": via, "timestamp": time.time()}
    for q in list(CURSOR_SUBS):
        q.put_nowait(row)
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(cursor_log_path(), "a") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass
    return row


async def queue_pin(req):
    """Single-script mode (Tyler 12-04 card): POST /queue/pin {"id": "<queue id>"} pins the queue to that one script: it goes on screen, every other
    item is dropped, and a producer that loads any other id is refused (409) until POST /queue/pin {"id": null} releases it."""
    if not (write_allowed(req) or (TOKEN and authorized(req))):   # the app's Pin button holds the display token, not the write secret
        return bad("writes need a Vizier write token (or the shared write secret) or the display token", 403)
    b = await body(req)
    q = queue_load()
    if b.get("id") is None:
        q["pin"] = None
        queue_save(q)
        return web.json_response(queue_head(q))
    it = next((x for x in q["items"] if x["id"] == b["id"]), None)
    if not it:
        return bad("no such script in the queue", 404)
    q["items"], q["pin"] = [it], it["id"]
    queue_save(q)
    r = await queue_go(req) if q["current"] != it["id"] else None
    return r if r is not None else web.json_response(queue_head(queue_load()))


async def queue_clear(req):
    """POST /queue/clear: drop every script except the one on screen (or pinned). The producers load theirs again on their next run, unless the queue is pinned."""
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    q = queue_load()
    keep = q.get("pin") or q["current"]
    q["items"] = [x for x in q["items"] if x["id"] == keep]
    queue_save(q)
    return web.json_response(queue_head(q))


GO_CIDS: dict = {}   # client id -> the answer it got: a retried press (same cid) is answered again, never applied twice


async def queue_go(req):
    t0 = time.perf_counter()
    b = await body(req)
    cid = b.get("cid") if isinstance(b.get("cid"), str) and len(b["cid"]) <= 64 else None
    if cid and cid in GO_CIDS:
        return queue_json({**queue_head(), "ms": 0, "dup": True, "speaker": speaker_view()}, b.get("lite") is True)
    target = script_target("speaker-script")
    if not target:
        return bad("the speaker script is not configured on this server (VIZIER_SPEAKER_SCRIPT)", 409)
    q = queue_load()
    if q.get("pin") and b.get("id") != q["pin"]:
        return bad(f'the queue is pinned to {q["pin"]}: release it with POST /queue/pin {{"id": null}}', 409)
    if b.get("id") is not None:
        it = next((it for it in q["items"] if it["id"] == b["id"]), None)
    else:
        it = queue_step(q, -1 if b.get("step") == -1 else 1)
    if not it:
        return bad("no such script in the queue" if b.get("id") is not None else "no more scripts that way", 404)
    keep_previous("speaker-script", target)
    atomic_write(target, it["text"])
    q["current"] = it["id"]
    queue_save(q, content=False)
    HANDOFF.update(key=None, at=None, section="", line=0, rc=None, error="", done_at=None)   # a new script hands off afresh
    GOTO.update(part=1, line=1, seq=GOTO["seq"] + 1)
    loop_goto(0, loop_slug())
    ms = round((time.perf_counter() - t0) * 1000, 1)
    log_event({"t": time.time(), "ev": "queue_go", "id": it["id"], "ms": ms})
    publish_script_changed(it, "id" if b.get("id") is not None else "prev" if b.get("step") == -1 else "next")
    if cid:
        GO_CIDS[cid] = it["id"]
        while len(GO_CIDS) > 500:
            GO_CIDS.pop(next(iter(GO_CIDS)))
    if b.get("quiet") is True:   # the laptop already drew this script from its cache: it only reports where the cursor is
        return web.json_response({"ok": True, "current": it["id"], "seq": q["seq"], "rev": q.get("rev", 0), "ms": ms})
    return queue_json({**queue_head(q), "ms": ms, "speaker": speaker_view()}, b.get("lite") is True)


def apply_mark(b: dict):
    """Set one script's state (ready | recorded | redo, optional reason and take record). -> (queue, None) or (None, (error, status))."""
    state_ = b.get("state")
    if state_ not in QUEUE_STATES:
        return None, ("state is ready, recorded or redo", 400)
    q = queue_load()
    it = next((it for it in q["items"] if it["id"] == b.get("id")), None)
    if not it:
        return None, ("no such script in the queue", 404)
    reason = " ".join(str(b.get("reason") or "").split())[:160] if state_ == "redo" else ""
    shown = take_shown(b.get("take")) if "take" in b else it.get("take")
    if it["state"] != state_ or (reason and it.get("redo") != reason) or shown != it.get("take"):
        if state_ == "redo" and it["state"] != "redo":
            it["redo_at"] = time.time()    # a fail goes to the tail (queue_key): the oldest fail first
        if state_ == "recorded" and it["state"] != "recorded":
            it["done_at"] = time.time()    # a pass leaves the active order
        it["state"] = state_
        if reason:
            it["redo"] = reason
        elif state_ != "redo":
            it.pop("redo", None)
        if shown:
            it["take"] = shown
        else:
            it.pop("take", None)
        q["items"] = queue_order(q["items"])
        queue_save(q)
    return q, None


async def queue_mark(req):
    q, err = apply_mark(await body(req))
    return bad(*err) if err else web.json_response(queue_head(q))


# ---------- PHONE SYNC: POST /api/vizier/sync (UTO-10212) ----------
# The Vizier phone app (mobile/) holds the whole queue offline and sends what happened while it had no link as ONE batch:
# {"device": "pixel-719", "ops": [{"cid", "kind": "mark" | "take_log", ...}]}. Each op is idempotent on its cid (a retried batch
# answers every op again, applies none twice). kind=mark: {id, state, reason?} like POST /queue/mark. kind=take_log: {script_id, sha,
# t_start, t_stop, redo?} with epoch-ms UTC times from the phone's clock; the row is appended to $VIZIER_DATA/take_log.jsonl, where the
# take hub matches a camera file to it by time (then by transcript). GET /api/vizier/take-log?since=<ms> reads the rows back.
# GET /api/vizier/queue is GET /queue (same query), so the phone has one prefix.
SYNC_KINDS = ("mark", "take_log")
SYNC_CIDS: dict = {}   # cid -> its result, bounded; take_log rows also survive a restart through take_log.jsonl


def take_log_path() -> Path:
    return DATA / "take_log.jsonl"


def take_log_rows() -> list[dict]:
    rows = []
    try:
        for line in take_log_path().read_text().splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    return rows


def sync_take_log(op: dict, device: str) -> dict:
    try:
        t0, t1 = int(op["t_start"]), int(op["t_stop"])
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "error": "t_start and t_stop are epoch milliseconds"}
    if t1 < t0 or not isinstance(op.get("script_id"), str):
        return {"ok": False, "error": "script_id (string) and t_stop >= t_start are required"}
    row = {"cid": op["cid"], "device": device, "script_id": op["script_id"][:96], "sha": str(op.get("sha") or "")[:64], "t_start": t0, "t_stop": t1,
           "redo": bool(op.get("redo")), "received_at": int(time.time() * 1000)}
    if any(r.get("cid") == row["cid"] for r in take_log_rows()):
        return {"ok": True, "dup": True}
    take_log_path().parent.mkdir(parents=True, exist_ok=True)
    with take_log_path().open("a") as f:
        f.write(json.dumps(row) + "\n")
    return {"ok": True}


async def api_sync(req):
    b = await body(req)
    ops = b.get("ops")
    if not isinstance(ops, list) or len(ops) > 500:
        return bad('send "ops": [{"cid", "kind", ...}] (at most 500)')
    device = str(b.get("device") or "phone")[:40]
    results = []
    for op in ops:
        cid = op.get("cid") if isinstance(op, dict) else None
        if not (isinstance(cid, str) and 0 < len(cid) <= 64 and op.get("kind") in SYNC_KINDS):
            results.append({"cid": cid, "ok": False, "error": "every op needs a cid (<= 64 chars) and kind mark or take_log"})
            continue
        if cid in SYNC_CIDS:
            results.append({**SYNC_CIDS[cid], "cid": cid, "dup": True})
            continue
        if op["kind"] == "mark":
            _, err = apply_mark(op)
            res = {"ok": False, "error": err[0], "status": err[1]} if err else {"ok": True}
        else:
            res = sync_take_log(op, device)
        if res["ok"] or res.get("status") == 404:   # a script that left the queue is final; a malformed op is the app's bug, also final
            SYNC_CIDS[cid] = res
            while len(SYNC_CIDS) > 2000:
                SYNC_CIDS.pop(next(iter(SYNC_CIDS)))
        results.append({"cid": cid, **res})
    log_event({"t": time.time(), "ev": "phone_sync", "device": device, "ops": len(ops), "ok": sum(1 for r in results if r["ok"])})
    q = queue_load()
    return web.json_response({"ok": True, "results": results, "rev": q.get("rev", 0), "seq": q["seq"]})


async def api_take_log(req):
    if not authorized(req):
        return bad("bad or missing bearer token", 401)
    try:
        since = int(req.query.get("since", "0"))
    except ValueError:
        return bad("since must be epoch milliseconds")
    return web.json_response({"ok": True, "rows": [r for r in take_log_rows() if r["t_stop"] >= since]})


# ---------- APPROVAL: GET /approval, POST /approve (the approver sees the gate evidence; Ready needs gates + approval) ----------
# GET /approval (read-only): the live speaker script's sha, the gate report the pipeline wrote (VIZIER_GATE_REPORT, JSON:
# {"sha", "gates": {"<id>": {"pass": bool, "advisory": bool, "findings": [str]}}, "references": [{"id","title","source",
# "status"}]}), the diff from the previous kept version, the approval record and `ready`: the refusals that stop Ready.
# POST /approve needs its OWN secret in `X-Vizier-Approve` (file VIZIER_APPROVE_SECRET_FILE, held by the approver only, never
# the write secret) and `X-Vizier-Who` in VIZIER_APPROVERS (default "architect,agent"). It records who/when/sha in the
# approval file and appends the same row to VIZIER_APPROVAL_LOG. An approval is bound to the script's sha: any later edit
# makes the take draft again.
APPROVE_SECRET_FILE = os.environ.get("VIZIER_APPROVE_SECRET_FILE", "")
APPROVERS = {a.strip() for a in os.environ.get("VIZIER_APPROVERS", "architect,agent").split(",") if a.strip()}


def approval_path() -> Path:
    return Path(os.environ.get("VIZIER_APPROVAL_FILE") or DATA / "approval.json")


def approval_log_path() -> Path:
    return Path(os.environ.get("VIZIER_APPROVAL_LOG") or DATA / "approvals.jsonl")


def approve_secret() -> str:
    try:
        return Path(APPROVE_SECRET_FILE).expanduser().read_text().strip() if APPROVE_SECRET_FILE else ""
    except OSError:
        return ""


def approve_allowed(req) -> bool:
    sec = approve_secret()
    return bool(sec) and hmac.compare_digest(req.headers.get("X-Vizier-Approve", "").strip(), sec)


def read_json(p: Path | None):
    try:
        return json.loads(Path(p).expanduser().read_text()) if p else None
    except (OSError, ValueError):
        return None


def last_version_diff(text: str) -> dict:
    """Unified diff from the newest kept previous version to the live text."""
    hist = sorted(history_dir("speaker-script").glob("*.md"))
    if not hist:
        return {"has_previous": False, "lines": []}
    import difflib
    old = hist[-1].read_text()
    lines = list(difflib.unified_diff(old.splitlines(), text.splitlines(), "previous", "current", lineterm="", n=2))
    return {"has_previous": True, "previous_sha": sha_of(old), "changed": bool(lines), "lines": lines[:400]}


def readiness(sha: str | None, report, appr) -> list:
    """Why Ready is refused: every reason names the failing gate or the missing approval. Empty = Ready allowed."""
    if not sha:
        return ["script: no speaker script is set"]
    rs = []
    if not isinstance(report, dict) or not isinstance(report.get("gates"), dict) or not report["gates"]:
        return ["gates: no gate report was written for this script"] + (
            [] if isinstance(appr, dict) and appr.get("sha") == sha else ["approval: this script version is not approved"])
    if report.get("sha") != sha:
        rs.append(f"gates: the report is for {report.get('sha')}, the script is {sha}; re-run the gates")
    else:
        for gid, g in sorted(report["gates"].items()):
            if isinstance(g, dict) and not g.get("advisory") and g.get("pass") is not True:
                f = (g.get("findings") or [""])[0]
                rs.append(f"gate {gid} failed" + (f": {str(f)[:120]}" if f else ""))
    if not (isinstance(appr, dict) and appr.get("status") == "approved" and appr.get("sha") == sha):
        rs.append("approval: this script version is not approved" + (
            f" (approved {appr.get('sha')}, script is {sha})" if isinstance(appr, dict) and appr.get("sha") else ""))
    return rs


def approval_view() -> dict:
    sp = file_view(script_target("speaker-script"))
    sha = sp["sha"]
    report = read_json(os.environ.get("VIZIER_GATE_REPORT"))
    appr = read_json(approval_path())
    live = isinstance(appr, dict) and appr.get("sha") == sha and appr.get("status") == "approved"
    gates = (report or {}).get("gates") if isinstance(report, dict) else None
    return {"ok": True, "configured": bool(sp["configured"]), "sha": sha, "source": sp["source"],
            "gates": gates or {}, "gates_sha": report.get("sha") if isinstance(report, dict) else None,
            "gates_at": (report or {}).get("at") if isinstance(report, dict) else None,
            "references": (report or {}).get("references", []) if isinstance(report, dict) else [],
            "diff": last_version_diff(sp["text"]) if sp["text"] else {"has_previous": False, "lines": []},
            "approval": {"status": "approved" if live else "draft", **({k: appr.get(k) for k in ("approver", "at", "sha")} if isinstance(appr, dict) else {})},
            "ready": {"ok": not (r := readiness(sha, report, appr)), "refusals": r}}


async def approval(req):
    return web.json_response(approval_view())


# ---------- QC: GET /qc (the QA checklist and the last vsl_qa verdict; read-only, ask 821) ----------
# VIZIER_QC_FILE: the checklist the pipeline wrote ({"checklist": [{"id", "text", "pass": true|false|null}]}).
# VIZIER_QA_VERDICT: the last vsl_qa verdict ({"verdict": "PASS"|"FAIL", "at", "file", "findings": [..]}). Either may be absent:
# the tab then says so rather than showing a stand-in.
def qc_view() -> dict:
    qc = read_json(os.environ.get("VIZIER_QC_FILE"))
    ver = read_json(os.environ.get("VIZIER_QA_VERDICT"))
    items = [i for i in (qc.get("checklist") if isinstance(qc, dict) else None) or [] if isinstance(i, dict)]
    return {"ok": True, "configured": bool(os.environ.get("VIZIER_QC_FILE") or os.environ.get("VIZIER_QA_VERDICT")),
            "checklist": items, "verdict": ver if isinstance(ver, dict) else None, "now": time.time()}


async def qc(_req):
    return web.json_response(qc_view())


async def approve(req):
    """POST /approve {"sha"?}: the approver marks the CURRENT script version approved. -> the approval record."""
    me = auth.identify(req.headers, WRITE_SECRET_FILE)
    if me and me["via"] != "secret" and ("approve" in me["roles"] or "owner" in me["roles"]):
        who = me["user"]   # a user's own token with the approve (or owner) role names the approver; no list to match
    elif not approve_allowed(req):
        return bad("approve needs a Vizier token with the approve role, or the X-Vizier-Approve secret (held by the approver only)", 403)
    else:
        who = re.sub(r"[^\w.@-]", "", req.headers.get("X-Vizier-Who", "") or "")[:32]
        if who not in APPROVERS:
            return bad(f"approver {who or '(none)'!r} is not allowed; X-Vizier-Who must be one of {sorted(APPROVERS)}", 403)
    sp = file_view(script_target("speaker-script"))
    if not sp["sha"]:
        return bad("no speaker script is set", 409)
    try:
        b = await req.json() if req.can_read_body else {}
    except ValueError:
        b = {}
    want = b.get("sha") if isinstance(b, dict) else None
    if want and want != sp["sha"]:
        return bad(f"the script changed: you approved {want}, the live script is {sp['sha']}", 409)
    rec = {"status": "approved", "sha": sp["sha"], "approver": who, "at": time.time()}
    report = read_json(os.environ.get("VIZIER_GATE_REPORT"))
    rec["gates_failing"] = [g for g, v in ((report or {}).get("gates") or {}).items()
                            if isinstance(v, dict) and not v.get("advisory") and v.get("pass") is not True] if isinstance(report, dict) and report.get("sha") == sp["sha"] else ["no current gate report"]
    atomic_write(approval_path(), json.dumps(rec) + "\n")
    try:
        lp = approval_log_path(); lp.parent.mkdir(parents=True, exist_ok=True)
        with lp.open("a") as f:
            f.write(json.dumps({**rec, "event": "approve"}) + "\n")
    except OSError:
        pass
    return web.json_response({"ok": True, **rec})


# ---------- misc ----------

async def buildlog(req):
    """GET /buildlog tails a plain-text log (one line per step) so the app can show a running build."""
    try:
        n = max(1, min(50, int(req.query.get("n", "12"))))
    except ValueError:
        n = 12
    try:
        st = BUILD_LOG.stat()
        with BUILD_LOG.open("rb") as f:
            f.seek(max(0, st.st_size - 65536))
            raw = f.read().decode("utf-8", "replace")
    except OSError as e:
        return web.json_response({"source": BUILD_LOG.name, "lines": [], "error": e.strerror or type(e).__name__})
    rows = [re.sub(r"^\s*(?:[-*]\s+)", "", s).strip() for s in raw.splitlines()]
    rows = [s for s in rows if s and not s.startswith("#")][-n:]
    return web.json_response({"source": BUILD_LOG.name, "lines": rows, "mtime": st.st_mtime, "size": st.st_size})


_CAM_WANTED = {"at": 0.0, "v": False}


async def cam_wanted() -> bool:
    """VIZIER_CAM_WANTED_CMD's exit status, cached CAM_WANTED_TTL seconds (the app polls /health every second). A
    command that fails to run or takes over 3 s counts as not wanted."""
    if not CAM_WANTED_CMD:
        return False
    if time.monotonic() - _CAM_WANTED["at"] < CAM_WANTED_TTL:
        return _CAM_WANTED["v"]
    v = False
    try:
        p = await asyncio.create_subprocess_shell(CAM_WANTED_CMD, stdout=asyncio.subprocess.DEVNULL,
                                                  stderr=asyncio.subprocess.DEVNULL)
        try:
            v = await asyncio.wait_for(p.wait(), 3) == 0
        except asyncio.TimeoutError:
            p.kill()
    except OSError:
        pass
    _CAM_WANTED.update(at=time.monotonic(), v=v)
    return v


STUDIO: dict = {}   # the last beacon from studiod on the recording machine, and when it came (time.time())


async def beacon(req):
    """POST /beacon: studiod (the recording machine's daemon, the deployment's issue 15077) posts its state every 2 s.
    GET /beacon reads it back. /health carries it as `studio` with `age_s`, so silence from the recorder shows as age."""
    if req.method == "POST":
        try:
            b = await req.json()
        except Exception:  # noqa: BLE001
            return bad("body must be JSON")
        STUDIO.clear(); STUDIO.update(state=b if isinstance(b, dict) else {}, at=time.time())
        return web.json_response({"ok": True})
    return web.json_response(studio_view())


def studio_view() -> dict | None:
    if not STUDIO:
        return None
    s = STUDIO["state"]
    return {"age_s": round(time.time() - STUDIO["at"], 1), "recording": s.get("recording"), "take_id": s.get("take_id"),
            "name": s.get("name"), "beat": s.get("beat"), "obs_up": (s.get("obs") or {}).get("up")}


async def llm_settings(req):
    """GET /llm: the model provider in force (VIZIER_LLM, the customer's key or a local command); never the key itself."""
    import mock_llm
    return web.json_response(mock_llm.settings())


async def health(req):
    c = S(req.app).call
    return web.json_response({"ok": True, "recording": REC.get("take"), "call": c.id if c else None,
                              "lines": len(c.lines) if c else 0, "feed_clients": len(S(req.app).feed.clients),
                              "script": current_script(req.app).name, "cam_wanted": await cam_wanted(),
                              "vsl": vsl_view(), "studio": studio_view(), "ui": ui_version(),
                              "caps": ["queue-lite", "queue-views", "go-cid", "queue-since", "goto-ws", "phone-sync"]})


# ---------- the app's page, served from this checkout (GET /ui/<file>) ----------
# The desktop app's bundled ui/index.html is only a loader: it sends the window to <server>/ui/app.html, read from disk here
# on every request, so a merge to main that changes app/ui/ is live at the next page load with no app rebuild (gitops keeps
# this checkout at main). /health "ui" names the commit and a hash of app/ui/; the page reloads itself when the hash moves
# and no take records. Prior art: Tauri v2 remote capability (https://v2.tauri.app/security/capabilities/#remote-api-access).
UI_DIR = Path(os.environ.get("VIZIER_UI_DIR") or ROOT / "app" / "ui")
UI_TYPES = {".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
            ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}
_UI_HASH: dict = {"key": None, "hash": ""}


def git_head(root: Path = ROOT) -> str | None:
    """The checkout's commit, read from .git (no subprocess: /health is polled every second). None outside a git checkout."""
    try:
        g = root / ".git"
        if g.is_file():   # a worktree: "gitdir: <path>"
            g = (root / g.read_text().split(":", 1)[1].strip()).resolve()
        head = (g / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head or None
        ref = head.split(":", 1)[1].strip()
        if (g / ref).is_file():
            return (g / ref).read_text().strip()
        for line in (g / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line.split()[0]
    except (OSError, IndexError):
        pass
    return None


def web_bundle() -> str:
    """The Expo web build's entry script name (app/expo-web/index.html), the id a running window compares with its own."""
    try:
        m = re.search(r"/_expo/static/js/web/(index-[0-9a-f]+\.js)", (WEB_DIST / "index.html").read_text())
        return m.group(1) if m else ""
    except OSError:
        return ""


def ui_version() -> dict:
    """{"commit": the checkout's HEAD, "hash": 12 hex of every served file in app/ui (name + bytes)}. The hash is recomputed
    only when a file's size or mtime changed, so the per-second poll costs a few stat() calls."""
    try:
        files = sorted(f for f in UI_DIR.iterdir() if f.is_file() and f.suffix in UI_TYPES)
        key = tuple((f.name, st.st_size, st.st_mtime_ns) for f in files for st in [f.stat()])
    except OSError:
        return {"commit": git_head(), "hash": None}
    if key != _UI_HASH["key"]:
        h = hashlib.sha256()
        for f in files:
            h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
        _UI_HASH.update(key=key, hash=h.hexdigest()[:12])
    return {"commit": git_head(), "hash": _UI_HASH["hash"], "web": web_bundle()}


WEB_DIST = Path(os.environ.get("VIZIER_WEB_DIST") or ROOT / "app" / "expo-web")   # the Expo web export (mobile/dist): the one app, served at /app


async def web_app(req):
    """GET /app/...: the Expo web build (the same app as com.utopia.vizier); the laptop's Tauri window loads /app/."""
    if not str(WEB_DIST) or not WEB_DIST.is_dir():
        raise web.HTTPNotFound(text="set VIZIER_WEB_DIST to the Expo web export (mobile: npm run build:web)")
    base = WEB_DIST.resolve()
    f = (base / req.match_info.get("tail", "")).resolve()
    if base not in f.parents and f != base or not f.is_file():
        f = base / "index.html"   # single-page app: any other path is the shell
    ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    return web.Response(body=f.read_bytes(), content_type=ctype.split(";")[0], headers={"Cache-Control": "no-cache"})


async def ui_file(req):
    """GET /ui/<file>: one file of app/ui/, read from disk now (never cached: a merge shows on the next load)."""
    name = req.match_info["file"]
    base = UI_DIR.resolve()
    try:
        f = (base / name).resolve()
    except (OSError, ValueError):
        raise web.HTTPNotFound()
    if f.parent != base or not f.is_file() or f.suffix not in UI_TYPES:   # one level, no .., no symlink out, known types only
        raise web.HTTPNotFound()
    return web.Response(body=f.read_bytes(), content_type=UI_TYPES[f.suffix],
                        charset="utf-8" if UI_TYPES[f.suffix].startswith("text/") else None,
                        headers={"Cache-Control": "no-cache"})


async def practice_page(_):
    return web.Response(body=(UI_DIR / "practice.html").read_bytes(), content_type="text/html", charset="utf-8",
                        headers={"Cache-Control": "no-cache"})


async def openapi(_):
    return web.FileResponse(ROOT / "docs" / "openapi.yaml", headers={"Content-Type": "application/yaml"})


async def page(_):
    return web.FileResponse(HERE / "feed.html")


async def feed(req):
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(req)
    S(req.app).feed.clients.add(ws)
    c = S(req.app).call
    await ws.send_json({"type": "status", "text": f"call {c.id} live" if c else "no call", "t": time.time()})
    mine = req.query.get("web")   # a window says which bundle it runs; a different one is told at once (it reloads itself)
    if mine and web_bundle() and mine != web_bundle():
        await ws.send_json({"type": "ui", "web": web_bundle()})
    if c:   # a window that opens mid-call gets the last lines it would have drawn
        for line in c.lines[-8:]:
            await ws.send_json({"type": "line", **line})
    async for _ in ws:
        pass
    S(req.app).feed.clients.discard(ws)
    return ws


# The desktop app serves its UI from the webview's own origin and calls this service cross-origin: Tauri on Windows
# is https://tauri.localhost, on macOS tauri://localhost; "null" is a file:// page. WebSockets need no CORS.
APP_ORIGINS = {"https://tauri.localhost", "http://tauri.localhost", "tauri://localhost", "null",
               *filter(None, os.environ.get("VIZIER_ALLOWED_ORIGINS", "").split(","))}


HANDLER_TIMEOUT = float(os.environ.get("VIZIER_HANDLER_TIMEOUT", "75"))
STREAM_PATHS = {"/events", "/cursor", "/feed"}   # long by design: SSE, long-poll (own timeout, max 120 s), WebSocket
SSE_WRITE_TIMEOUT = 10.0


@web.middleware
async def cors(req, handler):
    origin = req.headers.get("Origin")
    if req.method == "OPTIONS" and origin in APP_ORIGINS:
        resp = web.Response(status=204)
    else:
        try:
            if req.path in STREAM_PATHS or req.headers.get("Upgrade", "").lower() == "websocket":
                resp = await handler(req)
            else:   # a handler (or a body read inside it) never holds a connection past HANDLER_TIMEOUT: Ra 12-07 had 125 stuck connections
                resp = await asyncio.wait_for(handler(req), HANDLER_TIMEOUT)
        except asyncio.TimeoutError:
            resp = web.json_response({"ok": False, "error": f"handler timed out after {HANDLER_TIMEOUT:g} s"}, status=504)
        except web.HTTPException as e:   # 400/401/404 reach the app with CORS headers, so it can read the error
            resp = web.Response(status=e.status, text=e.text, content_type=e.content_type)
    if origin in APP_ORIGINS and not resp.prepared:
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        resp.headers["Vary"] = "Origin"
    return resp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", help="KEY=VALUE file loaded into the environment (already-set variables win)")
    ap.add_argument("--host", default=os.environ.get("VIZIER_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("VIZIER_PORT", "8786")))
    a = ap.parse_args()
    made = auth.ensure_owner_token(WRITE_SECRET_FILE)   # first start, nothing configured: the user running it gets an owner token
    if made:
        print(f"vizier: no write credential was configured; made an owner token in {made} (0600). "
              f"More users: python3 server/auth.py add <user>", flush=True)
    # A stop must take about a second, not 30 (the deployment's issue 15077): on 2026-11-17 a restart of the display
    # server took 29 s and 32 s because aiohttp's graceful shutdown waited on every open /feed WebSocket, whose handler
    # never ends on its own, and the laptop's tabs showed "failed to fetch" for the whole gap. close_feeds (on_shutdown)
    # closes them with 1001 Going Away, so the app reconnects to the new process; shutdown_timeout caps whatever is left.
    web.run_app(make_app(), host=a.host, port=a.port, print=None, shutdown_timeout=1.0,
                # backlog 512 (the default 128 filled on Ra 12-07); an idle keep-alive socket closes after 15 s, not 75
                backlog=512, keepalive_timeout=15)


async def push_ui_changes(app: web.Application):
    """cleanup_ctx: when the checkout's Expo web bundle changes (gitops moved main), tell every open window at once over
    /feed ({"type": "ui", "web": <entry script>}); a window running another bundle reloads itself. No polling by the window."""
    async def watch():
        last = web_bundle()
        while True:
            await asyncio.sleep(3)
            cur = web_bundle()
            if cur and cur != last:
                last = cur
                for ws in list(app[STATE].feed.clients):
                    try:
                        await ws.send_json({"type": "ui", "web": cur})
                    except Exception:  # noqa: BLE001
                        pass
    task = asyncio.get_running_loop().create_task(watch())
    yield
    task.cancel()


async def close_feeds(app: web.Application):
    """on_shutdown: close every /feed WebSocket (1001 Going Away) so the graceful stop is not held open by them."""
    for ws in list(app[STATE].feed.clients):
        try:
            await asyncio.wait_for(ws.close(code=1001, message=b"server restarting"), 0.5)
        except Exception:  # noqa: BLE001
            pass
    app[STATE].feed.clients.clear()


# ---------- CALLS: the live call copilot (silent text only) ----------
# GET /calls/state (open) | POST /calls/transcript, /calls/card, /calls/start, /calls/reset (X-Vizier-Write secret)
# | POST /calls/clear (the app's Clear button; VIZIER_TOKEN like the display API). POST /bullets and /lines land here too.
# Kept in memory and in DATA/calls.json (atomic), so a restart keeps the call. Nothing else is written.
CALLS_KEEP_LINES, CALLS_KEEP_CARDS = 300, 50


def calls_path() -> Path:
    return DATA / "calls.json"


def _calls_blank() -> dict:
    return {"title": "", "active": False, "updated_at": 0, "transcript": [], "cards": [], "next_id": 1,
            "mode": "copilot", "brief": "", "briefs": {}, "event_id": "", "postcall": None, "armed": None, "rec_id": "",
            "media": None}   # media: {call_id, room, media} of the call's own LiveKit room (callrooms.py), None without one


def _calls_load() -> dict:
    try:
        d = json.loads(calls_path().read_text())
        if isinstance(d, dict) and isinstance(d.get("transcript"), list) and isinstance(d.get("cards"), list):
            return {**_calls_blank(), **d}
    except (OSError, ValueError):
        pass
    return _calls_blank()


CALLS = _calls_load()


CALLS_WAITERS: list = []   # futures of GET /calls/wait handlers, woken by every save (a push instead of a poll)


def _calls_save() -> None:
    CALLS["updated_at"] = time.time()
    try:
        atomic_write(calls_path(), json.dumps(CALLS))
    except OSError:
        pass
    for f in CALLS_WAITERS:
        if not f.done():
            f.get_loop().call_soon_threadsafe(lambda f=f: f.done() or f.set_result(True))
    CALLS_WAITERS.clear()


def _calls_id() -> int:
    n = CALLS["next_id"]
    CALLS["next_id"] = n + 1
    return n


def _calls_text(v, cap=2000) -> str:
    return str(v or "").strip()[:cap]


# The call's mode: copilot (cards of what to say), listen (transcript only: a card or bullet is never stored, drawn or
# sent, for assessments that ban assistance), practice (a mock interviewer; cards as in copilot), brief (the pre-call brief
# fills the window). The mode and the brief survive /calls/start (set them before the call); /calls/reset clears them.
CALLS_MODES = ("copilot", "listen", "practice", "brief")
CALLS_MODE_ALIAS = {"listen-only": "listen", "listen_only": "listen", "listening": "listen", "homework": "brief"}


def calls_mode() -> str:
    m = CALLS.get("mode")
    return m if m in CALLS_MODES else "copilot"


def calls_no_cards() -> bool:
    """Listen-only: no card, bullet or suggestion is ever kept or sent. The transcript is."""
    return calls_mode() == "listen"


# Capture heartbeat: the transcript producer POSTs /calls/heartbeat every ~2 s while audio is arriving. A dead chain must never
# look like a quiet room, so /calls/state carries `capture` and the UI shows NOT LISTENING when it is not alive.
# Alive = a heartbeat in the last HB_LIVE_S; with no heartbeat this call (an agent posting lines by hand) = a line in the last
# LINE_LIVE_S. Runtime only: a restart starts with "never".
HB_LIVE_S, LINE_LIVE_S = 6.0, 30.0
CAPTURE = {"hb_t": 0.0, "line_t": 0.0, "lag": None, "sources": {}}


def capture_view(now: float | None = None) -> dict:
    now = now or time.time()
    hb_age = now - CAPTURE["hb_t"] if CAPTURE["hb_t"] else None
    line_age = now - CAPTURE["line_t"] if CAPTURE["line_t"] else None
    if hb_age is not None:
        alive = hb_age < HB_LIVE_S
    else:
        alive = line_age is not None and line_age < LINE_LIVE_S
    r = lambda x: None if x is None else round(x, 1)
    return {"alive": alive, "hb_age": r(hb_age), "line_age": r(line_age), "stt_lag": CAPTURE["lag"], "sources": CAPTURE["sources"]}


def calls_put_card(asked, say, nxt, source="") -> dict | None:
    if calls_no_cards():
        return None
    card = {"id": _calls_id(), "t": time.time(), "asked": _calls_text(asked, 600), "say": _calls_text(say, 900),
            "next": _calls_text(nxt, 600), "source": _calls_text(source, 300), "used": False}
    CALLS["cards"].append(card)
    del CALLS["cards"][:-CALLS_KEEP_CARDS]
    _calls_save()
    return card


_CALLS_PARTIAL: dict[str, int] = {}   # ch -> the id of that side's live interim line on the Calls tab


def calls_put_line(ch: str, text: str, final: bool) -> dict:
    """A POST /lines line on the Calls tab: an interim replaces that side's live partial, a final line replaces it (or is
    appended) and ends it."""
    text = _calls_text(text)
    CAPTURE["line_t"] = time.time()
    line = {"id": 0, "t": time.time(), "speaker": "ME" if ch == "me" else "THEM", "text": text, "final": final}
    lines, pid = CALLS["transcript"], _CALLS_PARTIAL.pop(ch, None)
    i = next((k for k, x in enumerate(lines) if pid is not None and x["id"] == pid and not x.get("final")), None)
    if i is not None:
        line["id"], line["t"] = pid, lines[i]["t"]
        lines[i] = line
    else:
        line["id"] = _calls_id()
        lines.append(line)
        del lines[:-CALLS_KEEP_LINES]
    if not final:
        _CALLS_PARTIAL[ch] = line["id"]
    _rec_line(line)
    _calls_save()
    return line


async def calls_clear(req):
    """POST /calls/clear: the Calls tab's Clear button. Empties the transcript and the cards, keeps the title and whether
    a call is open. Display API auth (VIZIER_TOKEN, like /bullets), not the write secret the app does not hold."""
    if not authorized(req):
        return bad("bad or missing bearer token", 401)
    CALLS["transcript"], CALLS["cards"] = [], []
    _CALLS_PARTIAL.clear()
    _calls_save()
    return web.json_response({"ok": True, "active": bool(CALLS["active"])})


async def calls_wait(req):
    """GET /calls/wait?since=<updated_at>&timeout=<s, max 25>: /calls/state, but held open until the call state changes after
    `since` (or the timeout), so the card producer reacts to a transcript line at once instead of on its next 1 s poll."""
    try:
        since, timeout = float(req.query.get("since", "0")), min(25.0, max(0.0, float(req.query.get("timeout", "20"))))
    except ValueError:
        return bad("since and timeout must be numbers")
    if CALLS["updated_at"] <= since and timeout:
        fut = asyncio.get_running_loop().create_future()
        CALLS_WAITERS.append(fut)
        try:
            await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            pass
        finally:
            if fut in CALLS_WAITERS:
                CALLS_WAITERS.remove(fut)
    return await calls_state(req)


def calls_analysis_view() -> dict:
    """The live analysis of the open call's transcript (livecoach.py). Listen-only mode gets none: it bans assistance."""
    if calls_no_cards():
        return {"suppressed": True, "mode": "listen"}
    return livecoach.analyze(CALLS["transcript"], time.time())


async def calls_analysis(req):
    """GET /calls/analysis: real-time metrics, signals and nudges for the call in progress, recomputed on every read."""
    return web.json_response({"ok": True, "active": bool(CALLS["active"]), "title": CALLS["title"], "mode": calls_mode(),
                              "analysis": calls_analysis_view()})


ROOM_URL = os.environ.get("VIZIER_ROOM_HEALTH", "http://127.0.0.1:8830/health")   # the voice room's ears /health (Ra)
_ROOM: dict = {"t": 0.0, "v": None}


async def room_view():
    """The voice room's real state for the status pill: {mode, ears, mouth, mic_live}, read from ears /health (cached 2 s).
    None when the room does not answer: the pill then shows only the call state."""
    if time.time() - _ROOM["t"] < 2:
        return _ROOM["v"]
    v = None
    try:
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.5)) as cs:
            async with cs.get(ROOM_URL) as r:
                h = await r.json()
        v = {"mode": h.get("mode"), "ears": bool(h.get("ears")), "mouth": bool(h.get("mouth")),
             "mic_live": any(c.get("mic_live") for c in (h.get("clients") or []))}
    except Exception:  # noqa: BLE001
        v = None
    _ROOM.update(t=time.time(), v=v)
    return v


async def calls_state(req):
    return web.json_response({"ok": True, "room": await room_view(), "title": CALLS["title"], "active": bool(CALLS["active"]), "updated_at": CALLS["updated_at"],
                              "mode": calls_mode(), "armed": CALLS.get("armed"), "capture": capture_view(), "brief": call_brief(), "event_id": CALLS.get("event_id", ""), "postcall": CALLS.get("postcall"),
                              "transcript": CALLS["transcript"], "cards": [] if calls_no_cards() else CALLS["cards"],
                              "analysis": calls_analysis_view()})


# Policy: an event titled "AI interview" (Alignerr, micro1, Mercor, Braintrust, Terac ban AI) is always `off` in its slot:
# capture refuses to start and refuses lines. Practice runs before it, never during (a separate store: /calls/practice).
# The same holds for any interview whose own words bar AI (ask 9452, Tyler 12-10: "when there's like an interview that says like
# no AI, then like Vizier acts in a different way, that is good"): "no AI" / "AI tools not allowed" in the title, or in the brief
# or invite notes the calendar side armed it with (POST /calls/arm marks armed.no_ai). One rule: callpolicy.bars_ai.
AI_INTERVIEW_RE = re.compile(r"\bAI[\s_-]*interview\b", re.I)
NO_AI_ARM_TTL = 2 * 3600   # an armed no-AI mark binds an untitled start this long after the last arm, never a later call


def _bars_ai(*texts) -> bool:
    import callpolicy
    return callpolicy.bars_ai(*texts)


def policy_off(title) -> bool:
    t = str(title or "")
    if AI_INTERVIEW_RE.search(t) or _bars_ai(t):
        return True
    armed = CALLS.get("armed") or {}
    if not armed.get("no_ai") or time.time() - float(armed.get("t") or 0) > NO_AI_ARM_TTL:   # the calendar side re-arms every pass
        return False
    return not t.strip() or t.strip() == str(armed.get("title") or "").strip()


def capture_refused(what: str, title) -> "web.Response":
    print(f"vizier: no-AI interview: capture refused ({what}) for event {str(title)[:120]!r}: policy off", flush=True)
    return web.json_response({"ok": False, "refused": True, "policy": "off",
                              "error": "AI interview: capture is off during this event (the interview bars AI)"}, status=409)



async def calls_transcript(req):
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    why = await practice_live.capture_block("capture")
    if why:
        return web.json_response({"ok": False, "error": why, "refused": True}, status=409)
    b = await body(req)
    if not call_open():
        return refuse_no_call(req, "transcript")
    if policy_off(CALLS.get("title")) and CALLS.get("active"):
        return capture_refused("transcript", CALLS.get("title"))
    if b.get("drop") is True and isinstance(b.get("id"), int) and not isinstance(b.get("id"), bool):
        # the STT worker takes back an interim it drew that turned out to be the far end heard again by the room mic
        CALLS["transcript"] = [x for x in CALLS["transcript"] if not (x["id"] == b["id"] and not x.get("final"))]
        _calls_save()
        return web.json_response({"ok": True, "dropped": b["id"]})
    text = _calls_text(b.get("text"))
    if not text:
        return bad("text is required", 400)
    CAPTURE["line_t"] = time.time()
    line = {"id": 0, "t": time.time(), "speaker": "ME" if str(b.get("speaker", "")).upper() == "ME" else "THEM",
            "text": text, "final": bool(b.get("final"))}
    want = b.get("id")
    lines = CALLS["transcript"]
    i = next((k for k, x in enumerate(lines) if isinstance(want, int) and not isinstance(want, bool) and x["id"] == want), None)
    if i is not None:
        line["id"] = want
        line["t"] = lines[i]["t"]
        lines[i] = line
    else:
        line["id"] = _calls_id()
        lines.append(line)
        del lines[:-CALLS_KEEP_LINES]
    _rec_line(line)
    _calls_save()
    return web.json_response(line)


async def calls_card(req):
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    b = await body(req)
    if not call_open():
        return refuse_no_call(req, "card")
    card = calls_put_card(b.get("asked"), b.get("say"), b.get("next"), b.get("source"))
    return web.json_response(card or {"suppressed": True, "mode": calls_mode()})


def _practice_set_mode(m: str) -> None:
    CALLS["mode"] = m
    _calls_save()


async def calls_start(req):
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    why = await practice_live.capture_block("capture")   # never capture during a calendar "AI interview" event
    if why:
        return web.json_response({"ok": False, "error": why, "refused": True}, status=409)
    b = await body(req)
    if policy_off(b.get("title")) or policy_off((CALLS.get("armed") or {}).get("title")) and not b.get("title"):
        return capture_refused("start", b.get("title") or (CALLS.get("armed") or {}).get("title"))
    await _media_release()
    _open_call(b.get("title"), await _call_media())
    return web.json_response({"ok": True, "title": CALLS["title"], "active": True, "recording": CALLS["rec_id"]})


def _armed_event_id(title=None) -> str:
    """The calendar event id of the armed call, when the call being opened is that one (same title, or no title given)."""
    a = CALLS.get("armed") or {}
    t = _calls_text(title, 200) if title else ""
    return a.get("event_id", "") if a.get("event_id") and (not t or t == a.get("title")) else ""


def call_brief() -> str:
    """The brief of THIS call: briefs[event_id] of the open (or armed, before it opens) call. A call with no event id keeps the one
    hand-set brief (MCP set_brief); a calendar call with no brief gets "" (the copilot then says there is none), never another call's."""
    eid = CALLS.get("event_id") if CALLS.get("active") else (CALLS.get("armed") or {}).get("event_id", "")
    if eid:
        return (CALLS.get("briefs") or {}).get(eid, "")
    return CALLS.get("brief", "")


def _open_call(title, media: dict | None = None) -> None:
    """The flip shared by POST /calls/start and POST /calls: a fresh transcript and cards, mode and brief kept."""
    keep = {k: CALLS.get(k) for k in ("mode", "brief", "briefs")}   # set before the call, kept through it
    eid = _armed_event_id(title)
    CALLS.update(_calls_blank())
    CALLS.update(keep)   # (armed is not kept: starting the call is the flip)
    CALLS["event_id"] = eid   # the open call records which calendar event it is (its brief is briefs[eid])
    _CALLS_PARTIAL.clear()
    CALLS["title"] = _calls_text(title, 200)
    CALLS["active"] = True
    CALLS["rec_id"] = time.strftime("%Y%m%d-%H%M%S")
    CALLS["media"] = media
    _rec_meta(started_at=time.time())
    _calls_save()


# ---------- the call's own media room (callrooms.py): POST /calls, POST /calls/<id>/token, POST /calls/<id>/end, GET /calls/media
# One LiveKit room per call (`call-<uuid>`), per-room tokens per role, the room deleted at call end. Tokens are minted only for
# the open call's room, and only for a room named call-<uuid>: no shared or agent room is ever handed out.

def _media_err(e: "callrooms.MediaError"):
    return web.json_response({"ok": False, "error": str(e)}, status=e.status)


async def _media_release() -> dict | None:
    """Delete the open call's room (if it has one) and forget it. A RoomService failure is logged, never fatal: the room's
    own empty/departure timeouts remove it anyway."""
    m = CALLS.get("media")
    CALLS["media"] = None
    if m and m.get("room") and m.get("media") == "livekit":
        try:
            await callrooms.delete_room(m["room"])
        except callrooms.MediaError as e:
            log_event({"t": time.time(), "ev": "media_delete_failed", "room": m["room"], "error": str(e)[:200]})
            return {**m, "deleted": False}
        log_event({"t": time.time(), "ev": "media_room_deleted", "room": m["room"]})
        return {**m, "deleted": True}
    return m


async def _call_media() -> dict | None:
    """The media record for a call that is about to open: with VIZIER_MEDIA=livekit a fresh call-<uuid> room is created (so the laptop's
    capture agent and the STT worker have somewhere to meet); local = a call id and no room; off or a RoomService failure = no
    room, and the call still opens (Calls works, capture is just not there; the failure is logged)."""
    try:
        m = callrooms.mode()
        if m == "off":
            return None
        call_id, room = callrooms.new_call()
        if m == "livekit":
            await callrooms.create_room(room, callrooms.livekit_config())
        else:
            room = None
        return {"call_id": call_id, "room": room, "media": m, "created_at": time.time()}
    except callrooms.MediaError as e:
        log_event({"t": time.time(), "ev": "media_room_failed", "error": str(e)[:200]})
        return None


async def calls_create(req):
    """POST /calls {"title"?, "roles"?: ["capture", "stt", "viewer"]} (write secret): open a call with its own media room.
    -> {ok, call_id: c_<uuid>, room: call-<uuid> | null, media, url?, tokens: {role: {token, identity, expires_at}}}.
    VIZIER_MEDIA=local opens the call with no room (capture posts lines to /calls/transcript); off refuses."""
    if not write_allowed(req):
        return bad("writes need the X-Vizier-Write secret", 403)
    why = await practice_live.capture_block("capture")
    if why:
        return web.json_response({"ok": False, "error": why, "refused": True}, status=409)
    b = await body(req)
    title = b.get("title") or (CALLS.get("armed") or {}).get("title")
    if policy_off(title):
        return capture_refused("start", title)
    roles = b.get("roles", ["capture"])
    if not isinstance(roles, list) or any(r not in callrooms.ROLES for r in roles):
        return bad(f"roles: a list of {', '.join(callrooms.ROLES)}", 400)
    try:
        m = callrooms.mode()
        if m == "off":
            return bad("VIZIER_MEDIA=off: this server has no media plane", 409)
        call_id, room = callrooms.new_call()
        tokens = {}
        if m == "livekit":
            cfg = callrooms.livekit_config()
            await callrooms.create_room(room, cfg)
            tokens = {r: callrooms.mint(r, room, cfg=cfg) for r in dict.fromkeys(roles)}
        else:
            room = None
    except callrooms.MediaError as e:
        return _media_err(e)
    await _media_release()   # a call already open gives up its room: one room per call
    _open_call(title, {"call_id": call_id, "room": room, "media": m, "created_at": time.time()})
    log_event({"t": time.time(), "ev": "media_call", "call": call_id, "room": room, "media": m})
    out = {"ok": True, "call_id": call_id, "room": room, "media": m, "title": CALLS["title"], "recording": CALLS["rec_id"],
           "tokens": {r: {k: t[k] for k in ("token", "identity", "expires_at")} for r, t in tokens.items()}}
    if tokens:
        out["url"] = next(iter(tokens.values()))["url"]
    return web.json_response(out)


def _media_open(call_id: str) -> dict | None:
    m = CALLS.get("media") or {}
    return m if CALLS.get("active") and m.get("call_id") == call_id else None


async def calls_token(req):
    """POST /calls/<c_uuid>/token {"role": capture|stt|viewer, "identity"?}: a token for the open call's room only.
    capture and stt need the write secret; viewer also takes a paired device's X-Vizier-Listen."""
    call_id = req.match_info["id"]
    b = await body(req)
    role = str(b.get("role") or "")
    got, ok = req.headers.get("X-Vizier-Listen", "").strip(), write_allowed(req)
    if not ok and role == "viewer" and got:
        ok = hmac.compare_digest(got, listen_token())
    if not ok:
        return bad("a token needs the X-Vizier-Write secret (viewer: a paired device)", 403)
    m = _media_open(call_id)
    if not m:
        return bad(f"call {call_id} is not open", 404)
    if not m.get("room"):
        return bad("this call has no media room (VIZIER_MEDIA=local)", 409)
    try:
        t = callrooms.mint(role, m["room"], str(b.get("identity") or ""))
    except callrooms.MediaError as e:
        return _media_err(e)
    return web.json_response({"ok": True, "call_id": call_id, **t})


async def calls_end_media(req):
    """POST /calls/<c_uuid>/end (write secret): the call ends and its room is deleted."""
    if not write_allowed(req):
        return bad("writes need the X-Vizier-Write secret", 403)
    call_id = req.match_info["id"]
    if not _media_open(call_id):
        return bad(f"call {call_id} is not open", 404)
    m = await _media_release()
    CALLS["active"] = False
    _calls_save()
    return web.json_response({"ok": True, "call_id": call_id, "room": (m or {}).get("room"),
                              "room_deleted": bool((m or {}).get("deleted"))})


async def calls_media(req):
    """GET /calls/media: the media plane in force (no key, no secret) and the open call's room."""
    m = CALLS.get("media") if CALLS.get("active") else None
    return web.json_response({"ok": True, **callrooms.settings(),
                              "call": {k: m.get(k) for k in ("call_id", "room", "media")} if m else None})


def listen_token() -> str:
    """The per-device pairing token for the app's Listen tap: a random secret in DATA/listen.token (0600), made on first use, never served.
    A device pairs once (the app is opened with ?pair=<token>, or vizier://pair?t=<token> on the phone) and stores it in app-private storage."""
    f = DATA / "listen.token"
    try:
        t = f.read_text().strip()
        if t:
            return t
    except OSError:
        pass
    import secrets
    t = secrets.token_urlsafe(24)
    DATA.mkdir(parents=True, exist_ok=True)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(t + "\n")
    return t


async def calls_listen_check(req):
    """GET /calls/listen/check (header X-Vizier-Listen): 200 {"paired": true} for a paired device, 403 {"paired": false} otherwise.
    Read-only: it never opens a call or touches any state."""
    got, tok = req.headers.get("X-Vizier-Listen", "").strip(), listen_token()
    ok = bool(got) and hmac.compare_digest(got, tok)
    return web.json_response({"paired": ok}, status=200 if ok else 403)


async def calls_listen(req):
    """POST /calls/listen {"title"?}: the app's Start listening button. The same flip as /calls/start (a call opens, capture is welcome), but
    for a paired device: header X-Vizier-Listen = DATA/listen.token (or the write secret). The phone and the web app hold no write secret, and
    anything else on the tailnet holds neither, so only a paired device's tap starts listening. Nothing arms or starts a call by itself."""
    got, tok = req.headers.get("X-Vizier-Listen", "").strip(), listen_token()
    if not (got and hmac.compare_digest(got, tok)) and not write_allowed(req):
        return bad("this device is not paired: open the app once with ?pair=<token> (token in DATA/listen.token)", 403)
    b = await body(req)
    if CALLS.get("active"):
        return web.json_response({"ok": True, "title": CALLS["title"], "active": True, "already": True})
    keep = {k: CALLS.get(k) for k in ("mode", "brief", "briefs")}
    title = _calls_text(b.get("title"), 200) or (CALLS.get("armed") or {}).get("title") or CALLS.get("title") or ""
    eid = _armed_event_id(title)
    CALLS.update(_calls_blank())
    CALLS.update(keep)
    CALLS["event_id"] = eid
    _CALLS_PARTIAL.clear()
    CALLS["title"] = title
    CALLS["active"] = True
    CALLS["media"] = await _call_media()   # Start listening gets its own room too: the capture agent follows /calls/media
    _calls_save()
    return web.json_response({"ok": True, "title": CALLS["title"], "active": True})


async def calls_reset(req):
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    await _media_release()
    keep = CALLS.get("briefs") or {}   # the calendar's briefs outlive a reset, like brief.json did
    CALLS.update(_calls_blank())
    CALLS["briefs"] = keep
    _CALLS_PARTIAL.clear()
    _calls_save()
    return web.json_response({"ok": True, "active": False})


async def calls_heartbeat(req):
    """POST /calls/heartbeat {"source": "THEM:loop", "stt_lag": 0.8?} (write secret, like /calls/transcript): the capture chain is
    up and audio is arriving. Sent every ~2 s by the transcript producer."""
    if not write_allowed(req):
        return bad("writes need a Vizier write token (or the shared write secret)", 403)
    b = await body(req)
    if policy_off(CALLS.get("title")):
        return capture_refused("heartbeat", CALLS.get("title"))
    now = time.time()
    CAPTURE["hb_t"] = now
    if isinstance(b.get("stt_lag"), (int, float)) and not isinstance(b.get("stt_lag"), bool):
        CAPTURE["lag"] = round(float(b["stt_lag"]), 2)
    if b.get("source"):
        CAPTURE["sources"][str(b["source"])[:32]] = now
    return web.json_response({"ok": True})


def _norm_mode(v) -> str | None:
    m = str(v or "").strip().lower()
    m = CALLS_MODE_ALIAS.get(m, m)
    return m if m in CALLS_MODES else None


async def calls_mode_set(req):
    """POST /calls/mode {"mode": copilot|listen|practice|brief} (display API auth, like /bullets: the MCP set_mode tool and the
    badge click). Going to listen-only drops the cards already kept, so none can ever be drawn."""
    b = await body(req)
    m = _norm_mode(b.get("mode"))
    if m is None:
        return bad('"mode" must be one of: ' + ", ".join(CALLS_MODES))
    CALLS["mode"] = m
    if m == "listen":
        CALLS["cards"] = []
    _calls_save()
    return web.json_response({"ok": True, "mode": m})


async def calls_policy(req):
    """POST /calls/policy {"title","contact","regions"?,"mode"?}: the call's mode (full / listen+build / notes-only / off) and the
    consent line for all-party attendees. Interviews are always off. Does not start capture."""
    import callpolicy
    b = await body(req)
    d = callpolicy.decide(b.get("title"), b.get("contact"), b.get("regions") or (), b.get("mode"))
    return web.json_response({"ok": True, **d})


async def calls_policy_settings(req):
    """GET /calls/policy: the call-policy tenant settings this server runs with (build domain, cap, build lane; no names)."""
    import callpolicy
    try:
        return web.json_response({"ok": True, **callpolicy.settings()})
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def calls_ask(req):
    """POST /calls/ask {"text","contact"?,"call_id"?}: the ask detector. An ask becomes a scoped build job (acceptance, sandbox
    subdomain, $25 cap) read back on the Calls panel as the card's `say`; nothing is dispatched or sent from here."""
    import callpolicy
    b = await body(req)
    if policy_off(CALLS.get("title")) or calls_no_cards():
        return web.json_response({"ok": True, "ask": False, "suppressed": True})
    if not callpolicy.detect_ask(b.get("text")):
        return web.json_response({"ok": True, "ask": False})
    try:
        job = callpolicy.build_job(b.get("text"), b.get("contact", ""), b.get("call_id", ""))
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=500)
    CALLS.setdefault("builds", []).append(job)
    _calls_save()
    return web.json_response({"ok": True, "ask": True, "job": job})


async def calls_arm(req):
    """POST /calls/arm {"title", "markdown"?, "mode"?, "notes"?, "no_ai"?} (display API auth): the calendar's side. Brief loaded, call NOT started and
    nothing listening: capture and the copilot act only on an open call (active), and only the person flips that
    (POST /calls/start). Arming never sets active and never touches the transcript or cards."""
    b = await body(req)
    was_no_ai = bool((CALLS.get("armed") or {}).get("no_ai"))
    if b.get("mode") is not None:
        m = _norm_mode(b.get("mode"))
        if m is None:
            return bad('"mode" must be one of: ' + ", ".join(CALLS_MODES))
        CALLS["mode"] = m
    elif was_no_ai and calls_mode() == "listen":
        CALLS["mode"] = "copilot"   # the listen mode a no-AI arm set ends with that call; the next call is copilot again
    eid = _calls_text(b.get("event_id"), 200)
    if b.get("markdown"):
        md = str(b["markdown"]).strip()[:20000]
        if eid:
            CALLS.setdefault("briefs", {})[eid] = md   # keyed by calendar event id: arming the next call never overwrites this one's
        else:
            CALLS["brief"] = md
    CALLS["armed"] = {"title": _calls_text(b.get("title"), 200), "t": time.time(), "event_id": eid}
    # A no-AI interview (ask 9452): the title, the brief or the invite notes bar AI, or the caller says so. The call is armed
    # `off`: listen mode (no card ever kept or drawn) and policy_off refuses capture for this title.
    if b.get("no_ai") is True or _bars_ai(b.get("title"), b.get("markdown"), b.get("notes")):
        CALLS["armed"]["no_ai"] = True
        CALLS["mode"] = "listen"
        CALLS["cards"] = []
    if not CALLS["active"]:
        CALLS["title"] = CALLS["armed"]["title"] or CALLS["title"]
    _calls_save()
    return web.json_response({"ok": True, "armed": CALLS["armed"], "active": bool(CALLS["active"]), "mode": calls_mode(),
                              "policy": "off" if CALLS["armed"].get("no_ai") else None})


def _event_prep(ev: dict) -> str:
    """The Prep of a calendar event with no hand-made brief: who, when, where (the event itself, never a guess about the people)."""
    rows = [f"# {ev.get('summary') or 'Call'}", "", f"- When: {ev.get('day_label', '')} {ev.get('time', '')}".rstrip()]
    if ev.get("attendees"):
        rows.append("- With: " + ", ".join(ev["attendees"]))
    if ev.get("location"):
        rows.append(f"- Where: {ev['location']}")
    if ev.get("join_url"):
        rows.append(f"- Link: {ev['join_url']}")
    return "\n".join(rows)


async def calendar_join(req):
    """POST /calendar/join {"id"} (display API auth): the one-click Join of the Calendar tab (UTO-13840, Granola's notification click).
    Finds the event in a fresh calendar read, arms its call (title, event id, Prep brief; the same no-AI policy as /calls/arm), opens the
    call (capture starts) unless the policy bars AI for it or another call is open, and answers the meeting's join_url for the app to open."""
    b = await body(req)
    ev = await calendar_view.find_event(str(b.get("id") or "").strip(), wrap=practice_live._full_speed)
    if not ev:
        return bad("no such event in the next days (the calendar changed? reload the Calendar tab)", 404)
    title, eid = _calls_text(ev.get("summary"), 200), ev["id"]
    out = {"ok": True, "id": eid, "title": title, "join_url": ev.get("join_url", ""), "started": False, "prep": True}
    if CALLS.get("active") and CALLS.get("event_id") != eid:
        out.update(reason=f"a call is already open ({CALLS.get('title')}): end it first", prep=False)
        return web.json_response(out)
    no_ai = _bars_ai(title, None, ev.get("description"))
    briefs = CALLS.setdefault("briefs", {})
    briefs.setdefault(eid, _event_prep(ev))
    if not CALLS.get("active"):
        if no_ai:
            CALLS["mode"], CALLS["cards"] = "listen", []
        elif bool((CALLS.get("armed") or {}).get("no_ai")) and calls_mode() == "listen":
            CALLS["mode"] = "copilot"
        CALLS["armed"] = {"title": title, "t": time.time(), "event_id": eid, **({"no_ai": True} if no_ai else {})}
        CALLS["title"] = title
    if CALLS.get("active"):
        out.update(started=True, already=True)
    elif policy_off(title):
        out.update(policy="off", reason="AI interview: capture is off during this event (the interview bars AI)")
        print(f"vizier: no-AI interview: capture refused (calendar join) for event {title[:120]!r}: policy off", flush=True)
    else:
        why = await practice_live.capture_block("capture")
        if why:
            out.update(reason=why)
        else:
            await _media_release()
            _open_call(title, await _call_media())
            out.update(started=True, recording=CALLS["rec_id"])
    _calls_save()
    return web.json_response(out)


async def calls_briefs_set(req):
    """POST /calls/briefs {"briefs": [{"id"|"event_id", "title"?, "markdown"?, ...}]} (display API auth, like /calls/arm): the calendar's briefs,
    stored by calendar event id. A brief with no "markdown" is rendered from its fields (goal, profile, history, ...). Never starts a call."""
    b = await body(req)
    items = b.get("briefs")
    if not isinstance(items, list):
        return bad('"briefs" must be a list')
    store, n = CALLS.setdefault("briefs", {}), 0
    for it in items:
        if not isinstance(it, dict):
            continue
        eid = _calls_text(it.get("event_id") or it.get("id"), 200)
        md = str(it.get("markdown") or _brief_markdown(it)).strip()[:20000]
        if eid and md:
            store[eid] = md
            n += 1
    for k in list(store)[:-200]:   # bounded
        store.pop(k, None)
    _calls_save()
    return web.json_response({"ok": True, "stored": n, "events": len(store)})


def _brief_markdown(b: dict) -> str:
    p = b.get("person") or {}
    who = ", ".join(x for x in (p.get("name"), p.get("role"), b.get("company")) if x)
    out = [f"# {b.get('title', '')}"] + ([who] if who else [])
    for head, key in (("Goal", "goal"), ("Profile", "profile"), ("History", "history"), ("Last call", "last_call"), ("Ask", "ask")):
        v = b.get(key)
        if v:
            out += ["", f"## {head}"] + ([str(v)] if isinstance(v, str) else [f"- {x}" for x in v])
    if b.get("questions"):
        out += ["", "## Likely questions"] + [f"- **{q.get('q')}** {q.get('a')}" for q in b["questions"] if isinstance(q, dict)]
    return "\n".join(out) if len(out) > 1 else ""


async def calls_brief_set(req):
    """POST /calls/brief {"markdown": "..."} (MCP set_brief): the pre-call brief, a scrollable panel. Empty clears it."""
    b = await body(req)
    CALLS["brief"] = str(b.get("markdown") or "").strip()[:20000]
    _calls_save()
    return web.json_response({"ok": True, "chars": len(CALLS["brief"])})


async def calls_used(req):
    """POST /calls/used {"id": n} (the card's Used button): the card clears from the screen. {"all": true} clears every card."""
    b = await body(req)
    n = 0
    for c in CALLS["cards"]:
        if b.get("all") is True or (isinstance(b.get("id"), int) and c["id"] == b["id"]):
            n += not c.get("used")
            c["used"] = True
    _calls_save()
    return web.json_response({"ok": True, "used": n})


async def calls_postcall_set(req):
    """POST /calls/postcall: update the post-call panel after the fact (e.g. the follow-up went out). Same fields as /call/end;
    a field left out keeps its value."""
    b = await body(req)
    if b.get("clear"):   # no call, no After call: a stray panel (a test's notes, 12-11) is purged here
        CALLS["postcall"] = None
        _calls_save()
        return web.json_response({"ok": True, "postcall": None})
    cur = CALLS.get("postcall") or {}
    new = postcall_build(None, b)
    for k in ("summary", "build"):
        new[k] = new[k] or cur.get(k, "")
    if not b.get("asks"):
        new["asks"] = cur.get("asks", [])
    if not (b.get("followup") or b.get("followup_status")):
        new["followup"] = {**cur.get("followup", {"status": "none", "draft": ""}),
                           **({"draft": new["followup"]["draft"]} if new["followup"]["draft"] else {})}
    new["call_id"], new["title"], new["lines"] = cur.get("call_id"), cur.get("title", ""), cur.get("lines", 0)
    new["completed"] = b["completed"] if isinstance(b.get("completed"), bool) else bool(cur.get("completed", cur.get("lines", 0)))
    new["ended_at"] = cur.get("ended_at", new["ended_at"])
    CALLS["postcall"] = new
    _calls_save()
    return web.json_response({"ok": True, "postcall": new})


# ---------- SESSION: the day's plan as a checklist (Eagle's session-plan.json) ----------
# GET /api/vizier/session. The plan is a small JSON Eagle writes ($VIZIER_SESSION_PLAN, default ~eagle/.claude/state/session-plan.json):
#   {"title", "goal"?: "<what Tyler and Eagle are working on, one sentence>", "since": <epoch s>, "items": [{"id", "title", "detail"?, "signal"?: "<key>", "done"?: bool}]}
# An item is checked when its own `done` is true or its `signal` key is truthy in session-signals.json (beside the plan; the fleet's signal
# writers put the calendar booking, the Terac completion email, send ledgers and cards there). Videos recorded = distinct scripts in
# take_log.jsonl since `since`; calls booked and paid work started come from signals.counts. The first unchecked item is `current`.
SESSION_PLAN = Path(os.environ.get("VIZIER_SESSION_PLAN") or "/home/eagle/.claude/state/session-plan.json")


def _json_file(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


# Who the session is between, shown at the top of the Session tab so it says plainly whose session it is (UTO-13900, Tyler 12-11:
# "for what Agent Eagle and I are on the session ... the session in itself is not clear at all").
SESSION_WITH = os.environ.get("VIZIER_SESSION_WITH") or "You and Agent Eagle"


def session_view() -> dict:
    plan = _json_file(SESSION_PLAN)
    if not isinstance(plan, dict) or not isinstance(plan.get("items"), list):
        return {"ok": True, "plan": False, "with": SESSION_WITH}
    sig = _json_file(SESSION_PLAN.with_name("session-signals.json")) or {}
    since = float(plan.get("since") or 0)
    items, cur = [], None
    for i, it in enumerate(plan["items"]):
        if not isinstance(it, dict):
            continue
        done = bool(it.get("done")) or bool(it.get("signal") and sig.get(it["signal"]))
        if not done and cur is None:
            cur = len(items)
        items.append({"id": str(it.get("id") or i), "title": str(it.get("title") or ""), "detail": str(it.get("detail") or ""), "done": done})
    takes = {str(r.get("script_id")) for r in take_log_rows() if float(r.get("t_start") or 0) / 1000 >= since and not r.get("redo")}
    counts = sig.get("counts") if isinstance(sig.get("counts"), dict) else {}
    return {"ok": True, "plan": True, "title": str(plan.get("title") or "Session"), "goal": str(plan.get("goal") or ""),
            "since": since or None, "with": SESSION_WITH, "items": items, "current": cur,
            "now": items[cur]["title"] if cur is not None else "",
            "end": {"calls_booked": int(counts.get("calls_booked") or 0), "paid_started": int(counts.get("paid_started") or 0),
                    "videos_recorded": max(len(takes), int(counts.get("videos_recorded") or 0))}}


def session_notes_path() -> Path:
    return DATA / "session-notes.json"


def session_notes() -> list[dict]:
    d = _json_file(session_notes_path())
    return [n for n in d if isinstance(n, dict) and n.get("text")] if isinstance(d, list) else []


SESSION_KEEP_NOTES = 100
NOTE_KINDS = ("know", "say", "next", "done")


async def session_note_post(req):
    """POST /session/note {"text", "kind"?: know|say|next|done, "id"?}: one line on the Session tab's feed, newest first: what Tyler
    should know or say next, written by Eagle outside any call (MCP post_session_note). Display API auth (VIZIER_TOKEN) like /bullets.
    With "id" of an existing note it replaces that note; {"clear": true} empties the feed."""
    b = await body(req)
    if b.get("clear"):
        atomic_write(session_notes_path(), "[]")
        return web.json_response({"ok": True, "notes": 0})
    text = _calls_text(b.get("text"), 600).strip()
    if not text:
        return bad('"text" is required')
    kind = str(b.get("kind") or "know").lower()
    kind = kind if kind in NOTE_KINDS else "know"
    notes = session_notes()
    want = b.get("id")
    i = next((k for k, n in enumerate(notes) if want is not None and n.get("id") == want), None)
    if i is not None:
        notes[i] = {**notes[i], "text": text, "kind": kind}
        n = notes[i]
    else:
        n = {"id": (max([x.get("id", 0) for x in notes if isinstance(x.get("id"), int)] or [0]) + 1), "t": time.time(), "kind": kind, "text": text}
        notes.append(n)
        del notes[:-SESSION_KEEP_NOTES]
    atomic_write(session_notes_path(), json.dumps(notes))
    return web.json_response({"ok": True, "note": n, "notes": len(notes)})


async def session_status_post(req):
    """POST /session/status {"doing": "text"|{text,ref?,link?}, "next": [..], "blocked": [..]}: the Session tab's DOING NOW / NEXT / BLOCKED strip
    (MCP set_session_status). Auth: the X-Vizier-Write secret, or the display token like /session/note. Each line's UTO-N / PR #N becomes its link.
    The strip shows this for STATUS_FRESH (10 min), then falls back to what session.md says."""
    if write_allowed(req):
        try:
            b = await req.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return bad("body is not JSON")
        if not isinstance(b, dict):
            return bad("body must be a JSON object")
    else:
        b = await body(req)
    st = session_data.status_norm(b)
    if not st["doing"] and not st["next"] and not st["blocked"]:
        return bad('give at least one of "doing", "next", "blocked"')
    try:
        atomic_write(session_data.STATUS_PATH, json.dumps({**st, "t": time.time()}))
    except OSError as e:
        return bad(f"cannot write the status: {e.strerror}", 500)
    return web.json_response({"ok": True, "doing": bool(st["doing"]), "next": len(st["next"]), "blocked": len(st["blocked"])})


async def session_plan_post(req):
    """POST /session/plan {"title"?, "goal"?, "items": [{"id"?, "title", "detail"?, "signal"?, "done"?}], "since"?}: Eagle sets the day's plan
    (MCP set_session_plan). It writes the same file GET /api/vizier/session reads ($VIZIER_SESSION_PLAN): one source of truth."""
    b = await body(req)
    items = b.get("items")
    if not isinstance(items, list) or not items or not all(isinstance(x, (dict, str)) for x in items):
        return bad('"items" must be a non-empty list of {title, detail?, signal?, done?} (or plain strings)')
    norm = []
    for i, x in enumerate(items[:40]):
        x = {"title": x} if isinstance(x, str) else x
        if not str(x.get("title") or "").strip():
            return bad("every item needs a title")
        norm.append({"id": str(x.get("id") or f"i{i + 1}"), "title": _calls_text(x["title"], 200), "detail": _calls_text(x.get("detail"), 300),
                     **({"signal": str(x["signal"])[:60]} if x.get("signal") else {}), "done": bool(x.get("done"))})
    old = _json_file(SESSION_PLAN) if isinstance(_json_file(SESSION_PLAN), dict) else {}
    goal = b.get("goal") if b.get("goal") is not None else old.get("goal")
    plan = {"title": _calls_text(b.get("title") or old.get("title") or "Session", 120), "goal": _calls_text(goal, 300),
            "since": float(b.get("since") or old.get("since") or time.time()), "items": norm}
    try:
        SESSION_PLAN.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(SESSION_PLAN, json.dumps(plan, indent=1))
    except OSError as e:
        return bad(f"cannot write the plan: {e.strerror}", 500)
    return web.json_response({"ok": True, "items": len(norm)})


async def rundown_build() -> dict:
    """The Session tab's run-of-show (UTO-13842): fleet feed + prompter queue + today's calendar + Eagle's plan, ranked by money, with now / next."""
    now = dt.datetime.now(dt.timezone.utc)
    raw, errors = [], {}
    sources = (("fleet", lambda: session_rundown.src_fleet(DATA)), ("prompter", lambda: session_rundown.src_prompter(queue_load())),
               ("plan", lambda: session_rundown.src_plan(_json_file(SESSION_PLAN))))
    for name, fn in sources:
        try:
            raw.append((name, await asyncio.to_thread(fn)))
        except Exception as e:   # one failed source never blanks the list
            errors[name] = str(e)[:160]
    try:
        up = await calendar_view.upcoming({"days": "1"}, wrap=practice_live._full_speed)
        raw.append(("calendar", session_rundown.src_calendar(up.get("events", []), now)))
    except Exception as e:
        errors["calendar"] = str(e)[:160]
    since = dt.datetime.now(session_rundown.CAIRO).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    videos = len({str(r.get("script_id")) for r in take_log_rows() if float(r.get("t_start") or 0) / 1000 >= since and not r.get("redo")})
    return session_rundown.build(raw, session_rundown.state_load(DATA / "session-rundown.json"), now, videos, errors)


async def session_rundown_get(req):
    """GET /api/vizier/session/rundown: today's blocks in order, each with why / minutes / ready material / state, plus now, next and the end-of-session summary."""
    return web.json_response({"ok": True, **await rundown_build()})


async def session_block_post(req):
    """POST /session/block {"id", "state": "done"|"skip"|"open", "outcome"?}: Done / Skip on one block with the outcome recorded (Tyler's tap, or Eagle for him).
    Auth: the X-Vizier-Write secret, or the display token like /session/note."""
    if write_allowed(req):
        try:
            b = await req.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return bad("body is not JSON")
        if not isinstance(b, dict):
            return bad("body must be a JSON object")
    else:
        b = await body(req)
    bid = str(b.get("id") or "").strip()
    if not bid:
        return bad('"id" is required')
    path = DATA / "session-rundown.json"
    try:
        st = session_rundown.state_set(session_rundown.state_load(path), dt.datetime.now(dt.timezone.utc), bid, str(b.get("state") or ""), str(b.get("outcome") or ""))
        atomic_write(path, json.dumps(st))
    except ValueError as e:
        return bad(str(e))
    except OSError as e:
        return bad(f"cannot write the rundown: {e.strerror}", 500)
    return web.json_response({"ok": True, **await rundown_build()})


async def session_get(req):
    """GET /api/vizier/session: the Session tab. "data" = session_data.build(): ONE header line + the newest-first log, computed from the
    ledger, take hub, fleet-whatchanged and cards (never a hand-written title). plan/notes stay for old clients; the tab no longer shows them."""
    v = session_view()
    data = await asyncio.to_thread(session_data.build)
    return web.json_response({**v, "data": data, "notes": sorted(session_notes(), key=lambda n: -n.get("t", 0))[:60]})


# ---------- PRACTICE: the mock AI interviewer (before an interview, never during) ----------
# POST /calls/practice/start {venue, questions?} -> {id, questions}; POST /calls/practice/<id>/answer {i, text, seconds};
# POST /calls/practice/<id>/finish -> the score card, written to DATA/practice/<id>.json; GET /calls/practice/<id> reads it.
# The voice (Polly/Kokoro out, faster-whisper in) runs in the app; the text and the timing come here.
PRACTICE: dict[str, dict] = {}


def practice_dir() -> Path:
    return DATA / "practice"


def practice_questions(venue: str) -> list[str]:
    try:
        pack = json.loads((DATA / "prep" / f"{venue}.json").read_text())
        qs = [q["q"] if isinstance(q, dict) else str(q) for q in (pack.get("questions") if isinstance(pack, dict) else pack)]
        if qs:
            return qs
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return list(practice.DEFAULT_PACKS.get(venue, []))


async def practice_start(req):
    b = await body(req)
    if policy_off(CALLS.get("title")) and CALLS.get("active"):
        return bad("an AI interview is in its slot: practice runs before it, never during", 409)
    venue = re.sub(r"[^a-z0-9_-]", "", str(b.get("venue") or "alignerr").lower())[:40] or "alignerr"
    qs = [str(q)[:400] for q in (b.get("questions") or []) if str(q).strip()][:20] or practice_questions(venue)
    if not qs:
        return bad(f"no questions for venue {venue!r}", 404)
    sid = f"{int(time.time())}-{venue}"
    PRACTICE[sid] = {"id": sid, "venue": venue, "questions": qs, "answers": [None] * len(qs), "t": time.time()}
    return web.json_response({"ok": True, "id": sid, "mode": "practice", "questions": qs})


async def practice_answer(req):
    s = PRACTICE.get(req.match_info["id"])
    if not s:
        return bad("unknown practice id", 404)
    b = await body(req)
    i = b.get("i")
    if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(s["questions"]):
        return bad('"i" must be a question index', 400)
    try:
        secs = float(b.get("seconds"))
    except (TypeError, ValueError):
        return bad('"seconds" is required', 400)
    s["answers"][i] = {"q": s["questions"][i], "text": _calls_text(b.get("text"), 8000), "seconds": max(0.0, secs)}
    return web.json_response({"ok": True, "replay": practice.score_answer(s["answers"][i]["text"], secs)})


async def practice_finish(req):
    s = PRACTICE.get(req.match_info["id"])
    if not s:
        return bad("unknown practice id", 404)
    card = practice.score_card(s)
    try:
        practice_dir().mkdir(parents=True, exist_ok=True)
        atomic_write(practice_dir() / f"{s['id']}.json", json.dumps(card))
    except OSError as e:
        return bad(f"could not write the score card: {e}", 500)
    return web.json_response({"ok": True, **card})


async def practice_get(req):
    sid = re.sub(r"[^a-z0-9_-]", "", req.match_info["id"].lower())
    try:
        return web.json_response(json.loads((practice_dir() / f"{sid}.json").read_text()))
    except (OSError, ValueError):
        return bad("no score card", 404)



# ---------- CALL RECORDINGS: every final line is kept on disk, past the 300-line window ----------
# DATA/calls/<id>.jsonl (see callrec.py). GET /calls/recordings, /calls/recordings/<id>, /calls/recordings/<id>/analysis,
# POST /calls/recordings/<id>/practice (the questions THEM asked, replayed as a practice run).
_REC_SEEN: set = set()


def rec_on() -> bool:
    """Recording is opt-in (VIZIER_RECORD_CALLS=1): until now nothing but calls.json was written, and a call is private."""
    return os.environ.get("VIZIER_RECORD_CALLS", "").lower() in ("1", "true", "yes", "on")


def rec_dir() -> Path:
    return DATA / "calls"


def _rec_line(line: dict) -> None:
    if not line.get("final") or not rec_on():
        return
    if not CALLS.get("rec_id"):
        CALLS["rec_id"] = time.strftime("%Y%m%d-%H%M%S")
    key = (CALLS["rec_id"], line["id"])
    if key in _REC_SEEN:
        return
    _REC_SEEN.add(key)
    try:
        callrec.append_line(rec_dir(), CALLS["rec_id"], {"title": CALLS.get("title", ""), "started_at": time.time()}, line)
    except OSError:
        pass


def _rec_meta(**kw) -> None:
    if CALLS.get("rec_id") and rec_on():
        try:
            callrec.write_meta(rec_dir(), CALLS["rec_id"], {"title": CALLS.get("title", ""), "cards": CALLS.get("cards", []), **kw})
        except (OSError, ValueError):
            pass


async def rec_list(req):
    return web.json_response({"ok": True, "recordings": callrec.listing(rec_dir())})


def _rec_get(req):
    rid = callrec.safe_id(req.match_info["id"])
    if rid == "current":
        rid = CALLS.get("rec_id", "")
    return callrec.load(rec_dir(), rid)


async def rec_get(req):
    c = _rec_get(req)
    return web.json_response({"ok": True, **c}) if c else bad("no such recording", 404)


async def rec_analysis(req):
    c = _rec_get(req)
    return web.json_response({"ok": True, **callrec.analyze(c)}) if c else bad("no such recording", 404)


async def rec_practice(req):
    c = _rec_get(req)
    if not c:
        return bad("no such recording", 404)
    if policy_off(CALLS.get("title")) and CALLS.get("active"):
        return bad("an AI interview is in its slot: practice runs before it, never during", 409)
    qs = callrec.practice_questions(c)
    if not qs:
        return bad("that call has no questions from them to practise", 404)
    sid = f"{int(time.time())}-call-{c['id']}"[:80]
    PRACTICE[sid] = {"id": sid, "venue": f"call-{c['id']}", "questions": qs, "answers": [None] * len(qs), "t": time.time()}
    return web.json_response({"ok": True, "id": sid, "mode": "practice", "questions": qs})


def make_app() -> web.Application:
    app = web.Application(middlewares=[cors], client_max_size=64 * 1024 * 1024)   # practice answers upload audio
    app[STATE] = State(Feed(), None, restored_script())
    app.on_shutdown.append(close_feeds)
    app.cleanup_ctx.append(push_ui_changes)
    r = app.router
    r.add_get("/", page)
    r.add_get("/health", health)
    r.add_get("/llm", llm_settings)
    r.add_get("/app", lambda req: web.HTTPFound("/app/"))
    r.add_get("/app/{tail:.*}", web_app)
    r.add_get("/ui/{file}", ui_file)
    r.add_get("/openapi.yaml", openapi)
    r.add_post("/call/start", call_start)
    r.add_post("/call/end", call_end)
    r.add_post("/lines", lines)
    r.add_get("/transcript", transcript)
    r.add_post("/bullets", bullets)
    r.add_post("/status", status)
    r.add_post("/script", script)
    r.add_get("/prompter", prompter)
    r.add_get("/prompter/scripts", prompter_scripts)
    r.add_get("/prompter/context", prompter_context)
    r.add_get("/prompter/note", prompter_note)
    r.add_post("/prompter/note", prompter_note)
    r.add_get("/prompter/position", prompter_position)
    r.add_post("/prompter/position", prompter_position)
    r.add_get("/prompter/goto", prompter_goto)
    r.add_get("/qc", qc)
    practice_live.register(r, set_mode=_practice_set_mode, app=app)
    calendar_view.register(r, wrap=practice_live._full_speed)   # the Calendar tab (UTO-13896): GET /calendar, /api/vizier/calendar
    r.add_get("/practice", practice_page)
    r.add_get("/api/vizier/practice", practice_page)
    r.add_get("/calls/state", calls_state)
    r.add_get("/calls/wait", calls_wait)
    r.add_get("/calls/analysis", calls_analysis)
    r.add_get("/api/vizier/calls/analysis", calls_analysis)
    r.add_post("/calls/transcript", calls_transcript)
    r.add_post("/calls/card", calls_card)
    r.add_post("/calls/start", calls_start)
    for _pre in ("", "/api/vizier"):
        r.add_post(_pre + "/calendar/join", calendar_join)   # the Calendar tab's one-click Join (UTO-13840)
    r.add_post("/calls/reset", calls_reset)
    r.add_post("/calls/clear", calls_clear)
    r.add_post("/calls/heartbeat", calls_heartbeat)
    r.add_post("/calls/mode", calls_mode_set)
    r.add_post("/calls/arm", calls_arm)
    r.add_post("/calls/policy", calls_policy)
    r.add_get("/calls/policy", calls_policy_settings)
    r.add_post("/calls/ask", calls_ask)
    r.add_post("/calls/brief", calls_brief_set)
    r.add_post("/calls/briefs", calls_briefs_set)
    r.add_post("/calls/used", calls_used)
    r.add_post("/calls/postcall", calls_postcall_set)
    r.add_get("/calls/recordings", rec_list)
    r.add_get("/calls/recordings/{id}", rec_get)
    r.add_get("/calls/recordings/{id}/analysis", rec_analysis)
    r.add_post("/calls/recordings/{id}/practice", rec_practice)
    r.add_post("/calls/practice/start", practice_start)
    r.add_post("/calls/practice/{id}/answer", practice_answer)
    r.add_post("/calls/practice/{id}/finish", practice_finish)
    r.add_get("/calls/practice/{id}", practice_get)
    r.add_get("/api/vizier/calls/practice/{id}", practice_get)
    r.add_post("/prompter/goto", prompter_goto)
    r.add_post("/prompter/record", prompter_record)
    r.add_get("/feed", feed)
    r.add_get("/buildlog", buildlog)
    r.add_get("/settings", settings)
    r.add_get("/prep", prep_list)
    r.add_get("/prep/next", practice_live.prep_next)
    r.add_get("/prep/{venue}", prep_pack)
    r.add_post("/prep/generate", prep_generate)
    r.add_get("/prep/generate/{job}", prep_generate_status)
    r.add_get("/profile", profile_get)
    r.add_put("/profile", profile_put)
    # the same reads under /api/vizier/, the prefix the phone reaches through the Eagle host (UTO-11765)
    r.add_post("/calls/listen", calls_listen)
    r.add_get("/calls/listen/check", calls_listen_check)
    r.add_get("/api/vizier/calls/listen/check", calls_listen_check)
    for _n, _h in (("listen", calls_listen), ("mode", calls_mode_set), ("used", calls_used)):
        r.add_post("/api/vizier/calls/" + _n, _h)
    r.add_get("/api/vizier/calls/state", calls_state)
    r.add_get("/api/vizier/calls/wait", calls_wait)
    r.add_get("/api/vizier/session", session_get)
    r.add_get("/session", session_get)
    r.add_post("/session/note", session_note_post)
    r.add_post("/session/plan", session_plan_post)
    r.add_post("/session/status", session_status_post)
    r.add_get("/api/vizier/session/rundown", session_rundown_get)
    r.add_get("/session/rundown", session_rundown_get)
    r.add_post("/session/block", session_block_post)
    r.add_get("/api/vizier/prep", prep_list)
    r.add_get("/api/vizier/prep/next", practice_live.prep_next)
    r.add_get("/api/vizier/prep/{venue}", prep_pack)
    r.add_post("/api/vizier/prep/generate", prep_generate)
    r.add_get("/api/vizier/prep/generate/{job}", prep_generate_status)
    r.add_get("/api/vizier/profile", profile_get)
    r.add_put("/api/vizier/profile", profile_put)
    r.add_post("/api/vizier/state/front", state_front)
    r.add_post("/calls", calls_create)
    r.add_get("/calls/media", calls_media)
    r.add_post("/calls/{id:c_[0-9a-f]{32}}/token", calls_token)
    r.add_post("/calls/{id:c_[0-9a-f]{32}}/end", calls_end_media)
    r.add_get("/desks", desks)
    r.add_post("/desks/open", desks_open)
    r.add_get("/agents", agents)
    r.add_get("/speaker-script", speaker_script)
    r.add_post("/speaker-script", write_script)
    r.add_get("/queue", queue_get)
    r.add_get("/api/vizier/queue", queue_get)
    r.add_get("/queue/item-context", queue_item_context)
    r.add_post("/api/vizier/sync", api_sync)
    r.add_get("/api/vizier/take-log", api_take_log)
    r.add_post("/queue", queue_put)
    r.add_post("/queue/go", queue_go)
    r.add_post("/queue/pin", queue_pin)
    r.add_post("/queue/clear", queue_clear)
    r.add_post("/queue/mark", queue_mark)
    r.add_post("/speaker-script/undo", write_undo)
    r.add_get("/state", state)
    r.add_post("/prompter/key", prompter_key)
    r.add_post("/take/arm", take_arm)
    r.add_post("/take/start", take_obs)
    r.add_post("/take/stop", take_obs)
    r.add_get("/take/row_times", take_row_times_get)
    r.add_get("/cursor", cursor_get)
    r.add_get("/events", cursor_events)
    r.add_get("/approval", approval)
    r.add_post("/approve", approve)
    r.add_post("/state/front", state_front)
    r.add_get("/beacon", beacon)
    r.add_post("/beacon", beacon)
    r.add_get("/vsl", vsl)
    r.add_post("/vsl", vsl)
    r.add_get("/handoff", handoff)
    r.add_post("/handoff", handoff)
    return app


if __name__ == "__main__":
    main()
