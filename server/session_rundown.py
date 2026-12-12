"""The Session tab's run-of-show (UTO-13842, Tyler 12-11: "there's much more we do in a session than calls: videos, Handshake, Terac, VSLs,
network videos for accounts, videos for leads, loans, anything that makes me money ... the point of session is a more structured session
so it's not just freeballed").

One ordered list of BLOCKS for today. A block = what it is, why it makes money, est. minutes, the ready material (script on the prompter,
link, desk) and a Done / Skip with the outcome recorded. Prior art: broadcast rundown software (Rundown Studio, Cuez): a timed ordered
agenda with a live now / next and outcomes.

Sources, each one a function that can fail alone (a failed one is named in `errors`, the rest still render):
  fleet     $VIZIER_DATA/session-sources.json, written by the fleet's queue feeder: {"t": epoch, "items": [{"id", "kind", "title", "why"?,
            "usd"?, "minutes"?, "at"?: epoch, "ready"?: {"script_id"?, "link"?, "desk"?, "note"?}}]}. Kinds: terac, handshake, vsl,
            lead_video, account_video, network_video, loan, signing, call, task.
  prompter  the script queue's ready scripts (server/vizier.py queue.json) -> one video block each, ready.script_id set.
  calendar  today's events from /calendar/upcoming -> call blocks at their start time, with the Join link.
  plan      Eagle's session-plan.json items -> task blocks.
Ranking: a timed block that is running or starts within DUE_MIN minutes comes first (it will not wait); then the blocks open any time, by
money per minute, biggest first, then the shorter block; then the timed blocks still hours away, by the clock. The first block still open is NOW, the next one is NEXT. Done / skip state is kept per Cairo day.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")
DUE_MIN = 45
DEFAULT_MIN = {"terac": 25, "handshake": 20, "vsl": 12, "lead_video": 8, "account_video": 8, "network_video": 8, "loan": 15, "signing": 20,
               "call": 30, "task": 15}
KINDS = tuple(DEFAULT_MIN)
STATES = ("open", "done", "skip")
VIDEO_KINDS = ("vsl", "lead_video", "account_video", "network_video")
WHY = {"terac": "Paid study: cash for the minutes it takes.", "handshake": "Paid task queue: cash per task.",
       "vsl": "A recorded VSL goes out to a buyer.", "lead_video": "A video to a lead is the strongest touch we send.",
       "account_video": "A video to an account keeps the client and opens the next ask.", "network_video": "A video to your network opens intros.",
       "loan": "Credit and loan steps lower the cost of money.", "signing": "A signature turns a yes into revenue.", "call": "A booked call."}


def day_key(now: dt.datetime) -> str:
    return now.astimezone(CAIRO).strftime("%Y-%m-%d")


def _num(v, default=0.0) -> float:
    try:
        return max(0.0, float(v))
    except (TypeError, ValueError):
        return default


def _text(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def block_norm(it: dict, source: str) -> dict | None:
    """One raw item -> a block, or None when it has no title or id. Unknown kinds become `task`."""
    if not isinstance(it, dict):
        return None
    title = _text(it.get("title"), 140)
    if not title:
        return None
    kind = it.get("kind") if it.get("kind") in KINDS else "task"
    bid = re.sub(r"[^A-Za-z0-9_.:-]", "-", str(it.get("id") or f"{kind}-{title}"))[:96]
    ready = it.get("ready") if isinstance(it.get("ready"), dict) else {}
    at = _num(it.get("at"))
    return {"id": f"{source}:{bid}", "kind": kind, "title": title, "why": _text(it.get("why"), 200) or WHY.get(kind, ""),
            "usd": round(_num(it.get("usd")), 2), "minutes": int(_num(it.get("minutes")) or DEFAULT_MIN[kind]), "at": at or None,
            "end": _num(it.get("end")) or None, "source": source,
            "ready": {k: _text(ready.get(k), 300) for k in ("script_id", "link", "desk", "note") if ready.get(k)}}


def rank(blocks: list[dict], now_t: float) -> list[dict]:
    def key(b):
        timed = b["at"] is not None
        due = timed and (b["at"] - now_t) <= DUE_MIN * 60 and (b["end"] or b["at"] + b["minutes"] * 60) > now_t
        per_min = b["usd"] / max(1, b["minutes"])
        grp = 0 if due else 2 if timed else 1   # due now / open any time (by money) / fixed later (by clock)
        return (grp, b["at"] if grp != 1 else 0, -per_min if grp == 1 else 0, b["minutes"], b["id"])
    return sorted(blocks, key=key)


def build(raw: list[tuple[str, list]], state: dict, now: dt.datetime, videos: int = 0, errors: dict | None = None) -> dict:
    """raw = [(source, [item, ...]), ...]. state = {"day", "blocks": {id: {"state", "outcome", "t"}}}. Pure: no I/O."""
    now_t = now.timestamp()
    st = state.get("blocks", {}) if state.get("day") == day_key(now) else {}
    seen, blocks = set(), []
    for source, items in raw:
        for it in items:
            b = block_norm(it, source)
            if not b or b["id"] in seen:
                continue
            seen.add(b["id"])
            s = st.get(b["id"]) or {}
            b["state"] = s.get("state") if s.get("state") in STATES else "open"
            b["outcome"] = _text(s.get("outcome"), 300)
            b["decided_at"] = s.get("t")
            blocks.append(b)
    blocks = rank(blocks, now_t)
    cur = nxt = None
    for i, b in enumerate(blocks):
        b["position"] = i + 1
        b["role"] = ""
        if b["state"] == "open":
            if cur is None:
                cur, b["role"] = i, "now"
            elif nxt is None:
                nxt, b["role"] = i, "next"
    done = [b for b in blocks if b["state"] == "done"]
    skipped = [b for b in blocks if b["state"] == "skip"]
    left = [b for b in blocks if b["state"] == "open"]
    by_kind: dict[str, int] = {}
    for b in done:
        by_kind[b["kind"]] = by_kind.get(b["kind"], 0) + 1
    return {"day": day_key(now), "blocks": blocks, "now": blocks[cur]["id"] if cur is not None else None,
            "next": blocks[nxt]["id"] if nxt is not None else None, "errors": errors or {},
            "summary": {"total": len(blocks), "done": len(done), "skipped": len(skipped), "open": len(left),
                        "minutes_left": sum(b["minutes"] for b in left), "usd_earned": round(sum(b["usd"] for b in done), 2),
                        "usd_open": round(sum(b["usd"] for b in left), 2), "videos_recorded": max(videos, sum(by_kind.get(k, 0) for k in VIDEO_KINDS)),
                        "by_kind": by_kind,
                        "outputs": [{"id": b["id"], "kind": b["kind"], "title": b["title"], "usd": b["usd"], "outcome": b["outcome"]} for b in done]}}


# ---- sources ----

def _json(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def src_fleet(data: Path) -> list:
    d = _json(data / "session-sources.json")
    if d is None:
        raise FileNotFoundError("session-sources.json: the fleet feeder has not written it")
    return d.get("items", []) if isinstance(d, dict) and isinstance(d.get("items"), list) else []


def src_prompter(queue: dict) -> list:
    out = []
    for it in queue.get("items", []):
        if it.get("state", "ready") != "ready":
            continue
        meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
        out.append({"id": it.get("id"), "kind": "vsl", "title": f"Record: {it.get('title') or it.get('id')}", "usd": meta.get("usd") or 0,
                    "minutes": meta.get("minutes") or 0, "ready": {"script_id": str(it.get("id")), "desk": "prompter"}})
    return out


def src_calendar(events: list, now: dt.datetime) -> list:
    out, today = [], day_key(now)
    for e in events:
        try:
            s = dt.datetime.fromisoformat(e["start"])
            en = dt.datetime.fromisoformat(e["end"])
        except (KeyError, ValueError, TypeError):
            continue
        if e.get("all_day") or day_key(s) != today or en <= now:
            continue
        out.append({"id": e.get("id") or e["start"], "kind": "call", "title": e.get("title") or "Call", "at": s.timestamp(), "end": en.timestamp(),
                    "minutes": max(5, int((en - s).total_seconds() // 60)), "ready": {"link": e.get("join_url") or "", "note": ", ".join(e.get("people") or [])[:200]}})
    return out


def src_plan(plan) -> list:
    if not isinstance(plan, dict) or not isinstance(plan.get("items"), list):
        return []
    return [{"id": it.get("id") or i, "kind": "task", "title": it.get("title"), "why": it.get("detail") or ""}
            for i, it in enumerate(plan["items"]) if isinstance(it, dict) and not it.get("done")]


# ---- state ----

def state_load(path: Path) -> dict:
    d = _json(path)
    return d if isinstance(d, dict) and isinstance(d.get("blocks"), dict) else {"day": "", "blocks": {}}


def state_set(state: dict, now: dt.datetime, block_id: str, new: str, outcome: str = "") -> dict:
    """Record Done / Skip (or reopen) on one block. A new Cairo day starts a clean state."""
    if new not in STATES:
        raise ValueError(f"state must be one of {', '.join(STATES)}")
    if state.get("day") != day_key(now):
        state = {"day": day_key(now), "blocks": {}}
    if new == "open":
        state["blocks"].pop(block_id, None)
    else:
        state["blocks"][block_id] = {"state": new, "outcome": _text(outcome, 300), "t": now.timestamp()}
    return state
