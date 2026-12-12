"""Call recordings: the full transcript of every call kept on disk, an analysis of it, and practice questions made from it.
Pure functions plus the on-disk layout (DATA/calls/<id>.jsonl: line 1 is the meta, then one JSON line per final transcript line).
Vizier still does no listening: the lines come from whatever posts to /lines or /calls/transcript."""
from __future__ import annotations

import json
import re
from pathlib import Path

import practice


def safe_id(s: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "", str(s or "").lower())[:60]


def append_line(d: Path, rid: str, meta: dict, line: dict) -> None:
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{rid}.jsonl"
    new = not f.exists()
    with open(f, "a") as fh:
        if new:
            fh.write(json.dumps({"meta": meta}) + "\n")
        fh.write(json.dumps({"line": line}) + "\n")


def write_meta(d: Path, rid: str, meta: dict) -> None:
    """Merge meta into line 1 (title, started_at, ended_at, cards, postcall)."""
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{rid}.jsonl"
    rows = f.read_text().splitlines() if f.exists() else []
    cur = json.loads(rows[0]).get("meta", {}) if rows and rows[0].startswith('{"meta"') else {}
    head = json.dumps({"meta": {**cur, **meta}})
    body = rows[1:] if rows and rows[0].startswith('{"meta"') else rows
    tmp = f.with_suffix(".tmp")
    tmp.write_text("\n".join([head, *body]) + "\n")
    tmp.replace(f)


def load(d: Path, rid: str) -> dict | None:
    try:
        rows = [json.loads(x) for x in (d / f"{safe_id(rid)}.jsonl").read_text().splitlines() if x.strip()]
    except (OSError, ValueError):
        return None
    meta = next((r["meta"] for r in rows if "meta" in r), {})
    return {"id": safe_id(rid), **meta, "lines": [r["line"] for r in rows if "line" in r]}


def listing(d: Path) -> list[dict]:
    out = []
    for f in sorted(d.glob("*.jsonl"), reverse=True) if d.is_dir() else []:
        c = load(d, f.stem)
        if c:
            pc = c.get("postcall") if isinstance(c.get("postcall"), dict) else {}
            fu = pc.get("followup") if isinstance(pc.get("followup"), dict) else {}
            out.append({"id": c["id"], "title": c.get("title", ""), "started_at": c.get("started_at"),
                        "ended_at": c.get("ended_at"), "lines": len(c["lines"]),
                        "summary": str(pc.get("summary") or "")[:400], "followup": str(fu.get("status") or "")})
    return out


def analyze(call: dict) -> dict:
    lines = call.get("lines", [])
    mine = [l for l in lines if l.get("speaker") == "ME"]
    theirs = [l for l in lines if l.get("speaker") == "THEM"]
    my_text = " ".join(l["text"] for l in mine)
    mw, tw = len(practice._words(my_text)), len(practice._words(" ".join(l["text"] for l in theirs)))
    # a question they asked is "answered" when ME speaks after it
    unanswered, asked = [], []
    for i, l in enumerate(lines):
        if l.get("speaker") == "THEM" and "?" in l["text"]:
            asked.append(l["text"][:300])
            if not any(x.get("speaker") == "ME" for x in lines[i + 1:i + 3]):
                unanswered.append(l["text"][:300])
    mono = max(((len(practice._words(l["text"])), l["text"][:200]) for l in mine), default=(0, ""))
    ts = [l["t"] for l in lines if isinstance(l.get("t"), (int, float))]
    secs = (max(ts) - min(ts)) if len(ts) > 1 else 0
    fillers = practice.count_fillers(my_text)
    n_fill = sum(fillers.values())
    notes = []
    if mw + tw and mw / (mw + tw) > 0.65:
        notes.append("you talked more than 65% of the call: ask more, say less")
    if mw and n_fill / mw > 0.03:
        notes.append("too many filler words")
    if unanswered:
        notes.append(f"{len(unanswered)} question(s) from them got no reply from you")
    return {"id": call.get("id"), "title": call.get("title", ""), "lines": len(lines), "seconds": round(secs, 1),
            "talk_ratio_me": round(mw / (mw + tw), 2) if mw + tw else None, "words_me": mw, "words_them": tw,
            "questions_asked_by_them": asked, "unanswered": unanswered,
            "longest_me_turn": {"words": mono[0], "text": mono[1]},
            "fillers": fillers, "filler_count": n_fill, "cards_shown": len(call.get("cards", [])), "notes": notes}


def practice_questions(call: dict, limit: int = 10) -> list[str]:
    """The questions THEM asked on the call, so the same call can be replayed as practice."""
    qs = [l["text"][:400] for l in call.get("lines", []) if l.get("speaker") == "THEM" and "?" in l["text"]]
    return qs[:limit]
