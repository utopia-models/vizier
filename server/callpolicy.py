"""T8 call policy: the mode a call gets, the ask detector, and the build-job spec an ask becomes (UTO-11766).

Modes: full (cards + build lane), listen+build, notes-only, off. Pure functions; vizier.py wires them to /calls/policy and /calls/ask.
Every started call defaults to `full`; where the invite bars AI (bars_ai) the default is `off`. The user lowers freely and raises only with a logged one-line notice.

Tenant settings (UTO-12635): nothing here names one company's domain, contacts or build lane. Read at call time from the
environment (or `vizier.env` through `vizier.py --config`):
  VIZIER_BUILD_DOMAIN   the domain a build preview's sandbox subdomain sits under. Unset: `localhost`, so the default preview
                        is `<slug>.localhost` on the user's own machine (browsers resolve *.localhost to loopback).
  VIZIER_BUILD_CAP_USD  the spend cap a build job carries (default 25).
  VIZIER_BUILD_LANE     who runs a build job. Unset or `none`: nobody; the job is only read back on the Calls panel.
                        `module:/path/pack.py` (or a bare .py path): a connector pack with build_job(job) -> job, called with
                        the scoped job and returning it (it may set `lane`, `sandbox`, `dispatched`, ...). A tenant keeps its
                        pack in its own repo; see examples/connector-pack/build_lane.py.
  VIZIER_CLIENT_NAMES   extra comma-separated contact names that make a call `full` (on top of client/prospect/design partner).
  VIZIER_INTERVIEW_VENUES  extra comma-separated venue names whose calls are always `off`.
"""
import importlib.util
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("callpolicy")

MODES = ("full", "listen+build", "notes-only", "off")
INTERVIEW_RE = re.compile(r"\bAI[\s_-]*interview\b|\b(alignerr|micro1|mercor|braintrust|terac)\b|\bno[\s-]+AI\b|\bassessment\b", re.I)
# Tyler 12-10 (ask 9452): "when there's like an interview that says like no AI, then like Vizier acts in a different way, that
# is good." The invite's own words bar AI: the title, the brief or the calendar description says so. Any of these turns the call
# `off` exactly like an AI-interview venue (no capture, no cards). Narrower than INTERVIEW_RE: a bare "assessment" is not a rule.
NO_AI_RE = re.compile(
    r"\bAI[\s_-]*interview\b"
    r"|\bno[\s-]+(use\s+of\s+)?(AI|LLMs?|ChatGPT|copilots?)\b"
    r"|\b(AI|LLMs?|ChatGPT|copilots?)(\s+(tools?|assistance|assistants?|use|usage))?\s+(is\s+|are\s+)?"
    r"(not\s+(allowed|permitted)|prohibited|forbidden|banned|disallowed)\b"
    r"|\b(without|do\s+not\s+use|don'?t\s+use|must\s+not\s+use|may\s+not\s+use|cannot\s+use|can'?t\s+use)\s+"
    r"(the\s+use\s+of\s+|any\s+)?(AI|LLMs?|ChatGPT|copilots?)\b"
    r"|\bAI[\s-]+free\b", re.I)
CLIENT_RE = re.compile(r"\b(client|prospect|design[\s-]*partner)\b", re.I)
# All-party-consent jurisdictions (R2): the invite gets an "AI notes on" line and capture start posts one chat line.
ALL_PARTY = {"CA", "FL", "IL", "MD", "MA", "MT", "NV", "PA", "WA", "NH", "EG", "EU"}
CONSENT_LINE = "AI notes are on for this call (transcript and summary). Say so if you would rather not."

ASK_RE = re.compile(
    r"\b(could|can|would|will)\s+(it|you|we|the\s+\w+)\s+(also\s+)?(\w+\s+){0,6}?"
    r"(build|make|show|add|support|do|handle|track|generate|send|create|pull|connect)\b[^?.]*\?"
    r"|\b(i\s+(want|need|wish)|we\s+(want|need)|is\s+there\s+a\s+way)\b[^.?]*", re.I)

BUILD_CAP_USD = 25
DEFAULT_BUILD_DOMAIN = "localhost"
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")


def _words(var: str) -> list[str]:
    return [w.strip() for w in os.environ.get(var, "").split(",") if w.strip()]


def _any_word(words: list[str], text: str) -> bool:
    return bool(words) and bool(re.search(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b", text, re.I))


def build_domain() -> str:
    """The tenant's sandbox domain (VIZIER_BUILD_DOMAIN), else `localhost`. A bad value raises: a preview link must not be
    built on a typo."""
    v = os.environ.get("VIZIER_BUILD_DOMAIN", "").strip().lower().strip(".")
    if v.startswith(("http://", "https://")):
        v = v.split("://", 1)[1].split("/", 1)[0]
    if not v:
        return DEFAULT_BUILD_DOMAIN
    if not _DOMAIN_RE.match(v):
        raise ValueError(f"VIZIER_BUILD_DOMAIN={v!r} is not a domain name")
    return v


def build_cap_usd() -> float | int:
    v = os.environ.get("VIZIER_BUILD_CAP_USD", "").strip()
    if not v:
        return BUILD_CAP_USD
    n = float(v)
    if n < 0:
        raise ValueError("VIZIER_BUILD_CAP_USD must be >= 0")
    return int(n) if n == int(n) else n


def build_lane_spec() -> str | None:
    v = os.environ.get("VIZIER_BUILD_LANE", "").strip()
    if not v or v.lower() in ("none", "off"):
        return None
    path = v[len("module:"):] if v.startswith("module:") else v
    if not path.endswith(".py"):
        raise ValueError(f"VIZIER_BUILD_LANE={v!r}: use module:/path/to/pack.py or none")
    return str(Path(path).expanduser())


def _load_lane(path: str):
    spec = importlib.util.spec_from_file_location(f"vizier_build_lane_{abs(hash(path))}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn = getattr(mod, "build_job", None)
    if not callable(fn):
        raise ValueError(f"{path}: a build-lane pack needs build_job(job) -> job")
    return fn


def settings() -> dict:
    """What this server's call policy is configured with (GET /calls/policy)."""
    lane = build_lane_spec()
    return {"build_domain": build_domain(), "build_cap_usd": build_cap_usd(), "build_lane": "module" if lane else "none",
            "client_names": len(_words("VIZIER_CLIENT_NAMES")), "interview_venues": len(_words("VIZIER_INTERVIEW_VENUES"))}


def bars_ai(*texts) -> bool:
    """True when the call's own text bars AI: an AI-interview venue (VIZIER_INTERVIEW_VENUES) or a no-AI rule written in the title,
    brief or invite ("no AI", "AI tools are not allowed", "without the use of AI", ...). The server's enforcement (capture refused,
    no cards) and decide() both read this, so a call the policy names `off` is never captured or carded."""
    text = " ".join(str(t) for t in texts if t)
    return bool(text) and bool(NO_AI_RE.search(text) or _any_word(_words("VIZIER_INTERVIEW_VENUES"), text))


def _default_mode(text: str) -> tuple[str, str]:
    """The per-call setting's default: `off` where the call's own text bars AI (bars_ai), `full` (cards) otherwise."""
    if INTERVIEW_RE.search(text) or bars_ai(text):
        return "off", "invite bars AI: default is off"
    return "full", "default for a started call (cards)"


def decide(title="", contact="", regions=(), requested=None, notice=None) -> dict:
    """The call's per-call assistance setting (full = cards, listen+build / notes-only = listen only, off) and why.
    Default: `full`, or `off` where bars_ai() says the call bars AI. `requested` (the person's choice) may lower freely;
    it raises above the default only with `notice` (the one-line notice the person was shown), which is logged. A raise
    without a notice is ignored and the default stands."""
    text = f"{title} {contact}"
    default, why = _default_mode(text)
    mode, path = default, "default"
    if requested in MODES and requested != default:
        if MODES.index(requested) > MODES.index(default):
            mode, path, why = requested, "lowered", f"lowered by the user from {default}"
        elif str(notice or "").strip():
            mode, path, why = requested, "raised", f"raised by the user from {default} after notice"
            log.warning("call assistance raised %s -> %s for %r; notice: %s", default, requested,
                        str(title)[:80], " ".join(str(notice).split())[:200])
        else:
            why = f"raise to {requested} refused: no notice acknowledged; default {default} stands"
            path = "raise_refused"
    allp = sorted({str(r).upper() for r in regions} & ALL_PARTY)
    return {"mode": mode, "default": default, "path": path, "why": why,
            "raise_notice": f"This call bars AI. Turning {requested} on is your choice and is logged." if path == "raise_refused" and default == "off" else
                            (f"Raising to {requested} is logged." if path == "raise_refused" else None),
            "consent_line": CONSENT_LINE if allp and mode != "off" else None, "all_party": allp}


def detect_ask(text: str) -> bool:
    return bool(ASK_RE.search(str(text or "")))


def build_job(text: str, contact: str = "", call_id: str = "") -> dict:
    """The scoped job an ask becomes: acceptance, a sandbox subdomain of the tenant's build domain, a spend cap. The preview goes
    back to the Calls panel; a link leaves only through the contact's send door, never from here. With a build lane configured,
    its pack receives the job (and may dispatch it); without one the job is only read back."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()[:400]
    slug = re.sub(r"[^a-z0-9]+", "-", f"{contact} {call_id}".lower()).strip("-")[:30].strip("-") or "call"
    job = {"kind": "build", "ask": t, "contact": contact, "call_id": call_id,
            "acceptance": [f"A working preview that does: {t}", "Deployed to the sandbox subdomain only", "Read back on screen before it starts"],
            "sandbox": f"{slug}.{build_domain()}", "cap_usd": build_cap_usd(), "send": "contact send door only", "lane": "none"}
    lane = build_lane_spec()
    if lane:
        out = _load_lane(lane)(dict(job))
        if isinstance(out, dict):
            job = {**job, "lane": "module", **out}
    return job
