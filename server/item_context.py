"""GET /queue/item-context?id=...: what a prompter script is, read from the Backstage catalog and the queue item, never typed by hand.
Domain > System > Components (each with its main tool and the resource-kit entries it copies), plus the script version, word count and length.
Prior art: Backstage catalog descriptor + progressive disclosure | https://backstage.io/docs/features/software-catalog/descriptor-format ; https://www.nngroup.com/articles/progressive-disclosure/ | copy"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

CATALOG = Path(os.environ.get("VIZIER_CATALOG", "/srv/utopia-fleet/catalog"))
CONFIG = Path(__file__).with_name("item_context.json")
A = "utopia.models/"
_cache: dict = {"sig": None, "docs": []}

_DUMP = "import sys,json,yaml;print(json.dumps([d for f in sys.argv[1:] for d in yaml.safe_load_all(open(f)) if d],default=str))"


def _load_yaml(files: list[str]) -> list[dict]:
    try:
        import yaml
        return [d for f in files for d in yaml.safe_load_all(open(f)) if d]
    except ImportError:   # the vizier venv carries no PyYAML: the system python does
        return json.loads(subprocess.run(["/usr/bin/python3", "-c", _DUMP, *files], capture_output=True, text=True, timeout=20, check=True).stdout)


def docs() -> list[dict]:
    files = sorted(str(p) for p in CATALOG.glob("*/*.yaml")) + [str(CATALOG / "domains.yaml")]
    files = [f for f in files if os.path.exists(f)]
    sig = tuple((f, os.stat(f).st_mtime_ns) for f in files)
    if _cache["sig"] != sig:
        _cache.update(sig=sig, docs=_load_yaml(files))
    return _cache["docs"]


def system_name(item: dict, cfg: dict) -> str:
    meta = item.get("meta") or {}
    return str(meta.get("system") or cfg["by_source"].get(str(item.get("source") or "")) or cfg["by_touch"].get(str(meta.get("touch") or "")) or "")


def _split(v) -> list[str]:
    return [x.strip() for x in str(v or "").replace(";", ",").split(",") if x.strip() and x.strip().lower() != "none"]


def component(d: dict) -> dict:
    a = (d.get("metadata") or {}).get("annotations") or {}
    tool = a.get(A + "main-tool") or a.get(A + "tool") or a.get(A + "tech") or a.get(A + "source-path") or (_split(a.get(A + "runs")) or [""])[0]
    return {"name": d["metadata"]["name"], "type": (d.get("spec") or {}).get("type", ""), "tool": str(tool),
            "kit": _split(a.get(A + "kit") or a.get(A + "resource-kit")), "prior_art": str(a.get(A + "prior-art") or ""),
            "description": str(d["metadata"].get("description") or "")[:200]}


def words_of(text: str, spoken_sections) -> int:
    return sum(len(str(l).split()) for sec in spoken_sections(text) for l in sec["lines"])


def build(item: dict, spoken_sections) -> dict:
    cfg = json.loads(CONFIG.read_text())
    meta = item.get("meta") or {}
    words = words_of(item.get("text", ""), spoken_sections)
    out = {"ok": True, "id": item["id"], "source": item.get("source"), "touch": meta.get("touch"), "type": meta.get("type"),
           "script_version": meta.get("script_version"), "spec": meta.get("spec"), "script_file": meta.get("script_file"),
           "words": words, "seconds": round(words / cfg["words_per_second"]), "words_per_second": cfg["words_per_second"],
           "domain": None, "system": None, "components": []}
    name = system_name(item, cfg)
    try:
        ds = docs()
    except Exception as e:   # an unreadable catalog is said, never papered over
        out["error"] = f"catalog unreadable: {e}"[:200]
        return out
    sysdoc = next((d for d in ds if d.get("kind") == "System" and d["metadata"]["name"] == name), None)
    if not sysdoc:
        out["error"] = f"no catalog System for source={item.get('source')!r} touch={meta.get('touch')!r}" if not name else f"System {name!r} is not in the catalog"
        return out
    dom = (sysdoc.get("spec") or {}).get("domain", "")
    dd = next((d for d in ds if d.get("kind") == "Domain" and d["metadata"]["name"] == dom), None)
    out["domain"] = {"name": dom, "title": (dd or {}).get("metadata", {}).get("title") or dom}
    out["system"] = {"name": name, "title": sysdoc["metadata"].get("title") or name, "description": str(sysdoc["metadata"].get("description") or "")[:300]}
    out["components"] = [component(d) for d in ds if d.get("kind") == "Component" and (d.get("spec") or {}).get("system") == name]
    return out
