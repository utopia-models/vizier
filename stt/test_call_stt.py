"""Channel labels, echo drop and per-track decode for call_stt (no model, no LiveKit)."""
import asyncio, importlib.util, os, queue, sys, time
from pathlib import Path

os.environ.setdefault("VIZIER_WRITE", "x")
spec = importlib.util.spec_from_file_location("call_stt", Path(__file__).with_name("call_stt.py"))
C = importlib.util.module_from_spec(spec); sys.modules["call_stt"] = C; spec.loader.exec_module(C)

Q = "could you tell me a bit about your professional background and current role"


def test_echo_is_the_far_end_in_the_mic():
    e = C.Echo(12.0, 0.7)
    e.hear_them("them-1", Q, 100.0)
    assert e.is_echo("alright could you tell me a bit about your professional background and", 103.0)
    assert not e.is_echo("so i was a founding software engineer at sales blaster", 103.0)
    assert not e.is_echo("tell me", 103.0)                 # under 3 words is never judged
    assert not e.is_echo(Q, 140.0)                         # outside the window


def test_echo_judges_one_utterance_not_the_union():
    e = C.Echo(12.0, 0.7)
    e.hear_them("them-1", "tell me about your background", 100.0)
    e.hear_them("them-2", "how many engineers are on your team", 101.0)
    assert not e.is_echo("i was on your team about my background", 102.0)


class FakeRec:
    """Stands in for the sherpa recognizer: the text is whatever the test put in the stream."""
    def create_stream(self): return type("S", (), {"text": "", "input_finished": lambda s: None, "accept_waveform": lambda s, r, f: None})()
    def is_ready(self, s): return False
    def decode_stream(self, s): pass
    def get_result_all(self, s): return type("R", (), {"text": s.text})()
    def get_result(self, s): return s.text


def test_each_track_has_its_own_worker_and_label_is_the_track():
    import threading
    class R(FakeRec):
        def create_stream(self):
            s = super().create_stream(); s.text = R.next; return s
    R.next = "hello there friend"
    async def go():
        out = []
        ears = C.Ears({"echo_s": 12.0, "echo_overlap": 0.7}, asyncio.get_running_loop(), lambda *a: out.append(a), rec=R())
        names = {t.name for t in threading.enumerate() if t.name.startswith("decode-")}
        return names, ears
    names, ears = asyncio.run(go())
    assert {"decode-me", "decode-them"} <= names
    assert set(ears.tracks) == {"me", "them"} and ears.tracks["me"].q is not ears.tracks["them"].q
