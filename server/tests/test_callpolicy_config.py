"""Call policy tenant settings (UTO-12635): the build sandbox domain, cap, build lane and contact names come from config, and
the default works for a standalone user with no fleet: previews sit under `localhost` and nothing is dispatched."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_calls import H, load, run  # noqa: E402

import callpolicy as cp  # noqa: E402

SERVER = Path(__file__).resolve().parents[1]
REPO = SERVER.parent
VARS = ("VIZIER_BUILD_DOMAIN", "VIZIER_BUILD_CAP_USD", "VIZIER_BUILD_LANE", "VIZIER_CLIENT_NAMES", "VIZIER_INTERVIEW_VENUES")


@pytest.fixture
def clean(monkeypatch):
    for k in VARS:
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def test_no_tenant_domain_or_names_in_code():
    src = (SERVER / "callpolicy.py").read_text().lower()
    for marker in ("utopiamodels", "utopia", "yusuf", "usman", "corey", "fleet"):
        assert marker not in src, marker


def test_standalone_default(clean):
    j = cp.build_job("could it build a dashboard?", "Ann Lee", "c1")
    assert j["sandbox"] == "ann-lee-c1.localhost" and j["cap_usd"] == 25 and j["lane"] == "none"
    assert cp.settings() == {"build_domain": "localhost", "build_cap_usd": 25, "build_lane": "none",
                             "client_names": 0, "interview_venues": 0}


def test_domain_and_cap_from_config(clean):
    clean.setenv("VIZIER_BUILD_DOMAIN", "https://Previews.Example.com/")
    clean.setenv("VIZIER_BUILD_CAP_USD", "40")
    j = cp.build_job("can you add a chart?", "Ann", "c9")
    assert j["sandbox"] == "ann-c9.previews.example.com" and j["cap_usd"] == 40


@pytest.mark.parametrize("bad", ["not a domain", "a..b", "-x.com"])
def test_bad_domain_refused(clean, bad):
    clean.setenv("VIZIER_BUILD_DOMAIN", bad)
    with pytest.raises(ValueError):
        cp.build_job("could it build a dashboard?", "Ann", "c1")


def test_slug_never_ends_in_dash(clean):
    j = cp.build_job("could it build x?", "a" * 29 + " b", "c")
    assert j["sandbox"].split(".")[0][-1] != "-"


def test_client_names_and_venues_from_config(clean):
    assert cp.decide("Call with Dana")["mode"] == "full"  # UTO-15738: default is full
    assert cp.decide("Call with Corey")["mode"] == "full"
    clean.setenv("VIZIER_CLIENT_NAMES", "Dana, Omar")
    clean.setenv("VIZIER_INTERVIEW_VENUES", "HireCo")
    assert cp.decide("Call with Dana")["mode"] == "full"
    assert cp.decide("HireCo screen", "Dana")["mode"] == "off"
    assert cp.decide("Mercor async")["mode"] == "off"                   # built-in AI-barred venues stay


def test_build_lane_pack(clean, tmp_path):
    pack = tmp_path / "lane.py"
    pack.write_text("def build_job(job):\n    return {**job, 'dispatched': True, 'lane': 'acme'}\n")
    clean.setenv("VIZIER_BUILD_LANE", f"module:{pack}")
    j = cp.build_job("could it build a dashboard?", "Ann", "c1")
    assert j["dispatched"] is True and j["lane"] == "acme" and j["sandbox"] == "ann-c1.localhost"
    assert cp.settings()["build_lane"] == "module"
    clean.setenv("VIZIER_BUILD_LANE", "ruby:/x")
    with pytest.raises(ValueError):
        cp.build_lane_spec()


def test_example_pack_runs(clean, monkeypatch):
    clean.setenv("VIZIER_BUILD_LANE", str(REPO / "examples" / "connector-pack" / "build_lane.py"))
    clean.setenv("BUILD_LANE_DOMAIN", "sandbox.example.org")
    j = cp.build_job("could it build a dashboard?", "Ann", "c1")
    assert j["sandbox"] == "ann-c1.sandbox.example.org" and j["lane"] == "example" and j["dispatched"] is False


def test_endpoints_read_config(tmp_path, monkeypatch):
    v = load(tmp_path, monkeypatch)

    async def f(c):
        a = await (await c.get("/calls/policy")).json()
        monkeypatch.setenv("VIZIER_BUILD_DOMAIN", "builds.example.net")
        b = await (await c.get("/calls/policy")).json()
        k = await (await c.post("/calls/ask", json={"text": "could it build a dashboard?", "contact": "Ann", "call_id": "c1"},
                                headers=H)).json()
        return a, b, k
    a, b, k = run(v, f)
    assert a["ok"] and a["build_domain"] == "localhost"
    assert b["build_domain"] == "builds.example.net"
    assert k["ask"] is True and k["job"]["sandbox"] == "ann-c1.builds.example.net"
