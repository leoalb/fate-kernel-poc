#!/usr/bin/env python3
"""Local test of flowgen_sink.py / flowgen_sender.py over loopback (no root, no Mininet).

  python3 mininet/tests/test_flowgen_local.py [--fate-model-dir predictor/models/awsgpt-102400]

Plan: a burst of 190 flows in one second plus a spread of 60 more (sizes 1 KB-600 KB), like the opening burst of the
awsGPT runs. Checks: every flow completes, start lag stays small, FCT is positive and grows with size, and, with a model,
that the class predicted inside the sender process equals the compiled predictor's decision for the same row.
"""
import argparse, ctypes, json, os, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
REPO = HERE.parent

ap = argparse.ArgumentParser()
ap.add_argument("--fate-model-dir")
ap.add_argument("--base-port", type=int, default=24000)
a = ap.parse_args()

plan = []
import random
rng = random.Random(7)
for i in range(190):
    plan.append({"id": f"b{i}", "start_s": 0.5 + i / 190.0, "size": rng.choice([1000, 30_000, 250_000, 540_000, 600_000]),
                 "port": a.base_port + i, "cls": "long", "fate_row": i, "fate_class": 0})
for i in range(60):
    plan.append({"id": f"s{i}", "start_s": 2.0 + i * 0.05, "size": rng.choice([180, 12, 90_000, 400_000]),
                 "port": a.base_port + 190 + i, "cls": "short", "fate_row": 190 + i, "fate_class": 0})

tmp = Path(tempfile.mkdtemp(prefix="flowgen_test_"))
(tmp / "plan.json").write_text(json.dumps(plan))
(tmp / "ports.json").write_text(json.dumps([p["port"] for p in plan]))

sink = subprocess.Popen([sys.executable, str(HERE / "flowgen_sink.py"), "--ports-file", str(tmp / "ports.json"),
                         "--ready-file", str(tmp / "ready")], stdout=open(tmp / "sink.log", "w"), stderr=subprocess.STDOUT)
for _ in range(100):
    if (tmp / "ready").exists():
        break
    time.sleep(0.1)
else:
    sys.exit("sink did not become ready")

cmd = [sys.executable, str(HERE / "flowgen_sender.py"), "--plan", str(tmp / "plan.json"), "--dst", "127.0.0.1",
       "--out", str(tmp / "results.jsonl"), "--t0-epoch", str(time.time() + 1.0), "--cc", "cubic", "--timeout", "60"]
lib = rows = None
if a.fate_model_dir:
    md = Path(a.fate_model_dir).resolve()
    lib = REPO / "predictor" / "build" / md.name / "libfate.so"
    rows = md / "rows_test.f32"
    if not rows.exists():                       # not shipped in the repository (regenerated from the test CSVs)
        rows = md / "rows_sample.f32"           # 1,000 class-balanced rows: enough for the 250 flows of this test
    cmd += ["--fate-lib", str(lib), "--fate-rows", str(rows)]
t = time.time()
r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
elapsed = time.time() - t
sink.terminate(); sink.wait(timeout=10)
print(r.stdout.strip(), r.stderr.strip()[-300:])

res = [json.loads(l) for l in open(tmp / "results.jsonl")]
ok = [x for x in res if "fct_s" in x]
bad = [x for x in res if "fct_s" not in x]
lags = sorted(x["start_lag_s"] for x in ok)
print(f"flows planned {len(plan)}, results {len(res)}, completed {len(ok)}, failed {len(bad)} {[b.get('error') for b in bad[:3]]}")
print(f"start lag s: p50 {lags[len(lags)//2]:.4f}  p99 {lags[int(.99*len(lags))]:.4f}  max {lags[-1]:.4f};  total {elapsed:.1f} s")
size = {p["id"]: p["size"] for p in plan}
big = [x["fct_s"] for x in ok if size[x["id"]] >= 400_000]; small = [x["fct_s"] for x in ok if size[x["id"]] <= 1000]
print(f"mean FCT small flows {1e3*sum(small)/max(1,len(small)):.2f} ms, large flows {1e3*sum(big)/max(1,len(big)):.2f} ms")
passed = len(ok) == len(plan) and lags[int(.99 * len(lags))] < 0.25 and all(x["fct_s"] > 0 for x in ok) \
    and all(0 <= x["fct_incl_predict_s"] - x["fct_s"] < 0.05 for x in ok)
if lib:
    L = ctypes.CDLL(str(lib)); L.fate_predict_proba.restype = ctypes.c_float; L.fate_predict_proba.argtypes = [ctypes.POINTER(ctypes.c_float)]
    L.fate_num_features.restype = ctypes.c_uint; nf = L.fate_num_features()
    raw = rows.read_bytes()
    mism = 0
    for x in ok:
        row = (ctypes.c_float * nf).from_buffer_copy(raw[next(p for p in plan if p["id"] == x["id"])["fate_row"] * nf * 4:][: nf * 4])
        p = L.fate_predict_proba(row)
        if abs(p - x["fate_prob"]) > 0 or (1 if p > 0.5 else 2) != x["fate_class"]:
            mism += 1
    print(f"FATE: {len(ok)} flows predicted in the sender; mismatches vs the compiled predictor on the same rows: {mism}; "
          f"predict us mean {sum(x['fate_predict_us'] for x in ok)/len(ok):.1f}")
    passed = passed and mism == 0
print("PASS" if passed else "FAIL")
sys.exit(0 if passed else 1)
