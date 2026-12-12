"""Call recordings: full transcript on disk, analysis, practice from a recorded call."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_calls import H, run, vz  # noqa: F401


def test_record_analyse_practise(vz, monkeypatch):
    monkeypatch.setenv('VIZIER_RECORD_CALLS', '1')
    v, tmp, _ = vz
    async def f(c):
        st = await (await c.post("/calls/start", json={"title": "Client call"}, headers=H)).json()
        for sp, t in [("THEM", "What is your rate?"), ("ME", "Um, my rate is like 90 an hour, you know."),
                      ("THEM", "Can you start Monday?"), ("THEM", "And the timeline?")]:
            await c.post("/calls/transcript", json={"speaker": sp, "text": t, "final": True}, headers=H)
        await c.post("/call/end", json={"summary": "x"})
        rid = st["recording"]
        lst = await (await c.get("/calls/recordings")).json()
        rec = await (await c.get(f"/calls/recordings/{rid}")).json()
        an = await (await c.get(f"/calls/recordings/{rid}/analysis")).json()
        pr = await (await c.post(f"/calls/recordings/{rid}/practice")).json()
        return lst, rec, an, pr
    lst, rec, an, pr = run(v, f)
    assert lst["recordings"][0]["lines"] == 4 and rec["title"] == "Client call" and rec["ended_at"]
    # the Calendar tab's past-calls list searches the summary and shows the follow-up chip (UTO-13841)
    assert lst["recordings"][0]["summary"] == "x" and lst["recordings"][0]["followup"] == "none"
    assert an["questions_asked_by_them"] and len(an["unanswered"]) == 2 and an["filler_count"] >= 3
    assert len(pr["questions"]) == 3 and pr["mode"] == "practice"
