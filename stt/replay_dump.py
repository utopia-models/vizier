#!/usr/bin/env python3
"""replay_dump.py: play call-mic dumps (*.npy, 16 kHz float32) through call_stt's Ears as BOTH tracks at real-time pace and print the lag of
every line. Offline proof for the segmenter / decode path; no LiveKit, no server. `me` plays the dumps from the start, `them` from the
middle of the list, so the two tracks overlap the way a call does.

  replay_dump.py [--stt PATH/call_stt.py] [--dump DIR] [--seconds 120] [--skip N] [--model DIR]

Lag = when the final was emitted minus when its segment closed (the same number the worker logs per line). Works on any version of
call_stt.py that has Ears(c, loop, emit) and Ears.put(op, u, f), so before and after can be compared on the same audio.
"""
import argparse, asyncio, glob, importlib.util, os, statistics, sys, time
import numpy as np


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stt", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "call_stt.py"))
    ap.add_argument("--dump", default=os.path.expanduser("~/.local/state/vizier-call-stt/dump"))
    ap.add_argument("--seconds", type=float, default=120)
    ap.add_argument("--skip", type=int, default=0)
    a = ap.parse_args()
    os.environ.setdefault("VIZIER_WRITE", "x")
    spec = importlib.util.spec_from_file_location("stt_under_test", a.stt)
    C = importlib.util.module_from_spec(spec); sys.modules["stt_under_test"] = C; spec.loader.exec_module(C)
    c = C.cfg()
    loop = asyncio.get_running_loop()
    closes, emits = {}, {}

    def emit(side, key, text, final):
        if final and key not in emits and text is not None:
            emits[key] = (time.monotonic(), side, text)
    ears = C.Ears(c, loop, emit)
    put = ears.put
    def spy(op, u, f):
        if op == "close":
            closes[u["key"]] = (time.monotonic(), sum(len(b) for b in u["buf"]) / 16000, u["side"])
        return put(op, u, f)
    ears.put = spy
    files = sorted(glob.glob(a.dump.rstrip("/") + "/*.npy"))[a.skip:]
    half = len(files) // 2
    rng = np.random.default_rng(1)

    def frames(x):
        x = (x * 32768.0).astype(np.float32)
        for i in range(0, len(x) - 159, 160):
            yield x[i:i + 160]

    async def play(side, names, t0):
        s = {"u": None, "pre": [], "pre_s": 0.0}
        fed, nxt = 0.0, t0
        for f in names:
            if fed >= a.seconds:
                break
            x = np.load(f).astype(np.float32)
            gap = (rng.standard_normal(16000) * 0.0008).astype(np.float32)   # 1 s of room noise between dumps
            for fr in list(frames(gap)) + list(frames(x)):
                nxt += 0.01
                d = nxt - time.monotonic()
                if d > 0:
                    await asyncio.sleep(d)
                ears.feed(side, s, fr)
            fed += len(x) / 16000 + 1
        for fr in frames(np.zeros(16000, np.float32)):
            ears.feed(side, s, fr)
        return fed

    t0 = time.monotonic()
    fed = await asyncio.gather(play("me", files[:half], t0), play("them", files[half:], t0))
    fed_wall = time.monotonic() - t0
    await ears.drain(1800)
    await asyncio.sleep(0.5)
    lags = [(emits[k][0] - closes[k][0], closes[k][1], closes[k][2]) for k in closes if k in emits]
    print(f"{os.path.basename(a.stt)}: fed 2 x {fed[0]:.0f} s of audio in {fed_wall:.0f} s; drained {time.monotonic() - t0:.0f} s after start")
    print(f"segments {len(closes)}  lines {len(emits)}  (an echo of the other track is dropped, so lines can be fewer)")
    for side in ("me", "them"):
        L = sorted(l for l, _, s in lags if s == side)
        if L:
            print(f"lag {side:4s}: n {len(L)}  mean {statistics.mean(L):.1f} s  median {statistics.median(L):.1f} s  p90 {L[int(.9 * (len(L) - 1))]:.1f} s  max {L[-1]:.1f} s")
    L = sorted(l for l, _, _ in lags)
    if L:
        print(f"lag all : n {len(L)}  mean {statistics.mean(L):.1f} s  median {statistics.median(L):.1f} s  p90 {L[int(.9 * (len(L) - 1))]:.1f} s  max {L[-1]:.1f} s")


asyncio.run(main())
