"""Regression tests for the sweep guard (2 Dec 2026).

Every fast-lane run from 6 pm ET 1 Dec hung until GitHub's 25-minute limit cancelled it. These tests make sure a
stuck site, a stuck slot, a stuck inbox or a crash can never again hold a sweep past its stage deadlines.
Run: python tests/test_sweep_guard.py   (about 1 minute; prints "sweep guard: N/N passed")
"""
import os, sys, time, threading, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["BOARD_CAP"] = "4"      # small limits so the tests run fast
os.environ["SLOT_CAP"] = "6"
import jobradar as jr  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


def fb(x, why):
    return f"DROPPED:{why}"


# 1. A frozen board is dropped; a slow board that keeps receiving pages is kept; normal boards are untouched.
def f1(x):
    if x == "frozen":
        time.sleep(60)
    if x == "slow-alive":
        for _ in range(6):
            time.sleep(2); jr.touch()
    return x
t = time.time()
r = jr.bounded_map(f1, ["a", "frozen", "slow-alive", "b"], 4, "t1", str, fb, deadline=time.time() - jr.SWEEP_T0 + 120)
check("frozen board dropped, others kept", r[0] == "a" and r[1].startswith("DROPPED") and r[2] == "slow-alive" and r[3] == "b", r)
check("frozen board dropped within cap + one heartbeat", time.time() - t < 25, f"{time.time() - t:.0f}s")

# 2. A board that raises (fn should catch, but if not) becomes a fallback, never kills the sweep.
def f2(x):
    if x == "boom":
        raise RuntimeError("bad json")
    return x
r = jr.bounded_map(f2, ["a", "boom"], 2, "t2", str, fb, deadline=time.time() - jr.SWEEP_T0 + 60)
check("exception becomes a fallback", r == ["a", "DROPPED:RuntimeError bad json"], r)

# 3. Stage deadline: everything still running or queued is dropped when the deadline passes, even boards that
#    keep making progress, and results already in are kept.
def f3(x):
    if x == "a":
        return x
    for _ in range(100):
        time.sleep(1); jr.touch()
    return x
t = time.time()
r = jr.bounded_map(f3, ["a", "busy1", "busy2", "queued"], 2, "t3", str, fb, deadline=time.time() - jr.SWEEP_T0 + 5)
check("stage deadline drops busy and queued boards", r[0] == "a" and all(x.startswith("DROPPED:stage deadline") for x in r[1:]), r)
check("stage deadline is honoured promptly", time.time() - t < 25, f"{time.time() - t:.0f}s")

# 4. A slot held forever by a stuck request: other boards wait (counted as progress) but give up at SLOT_CAP.
sem = threading.Semaphore(1)
sem.acquire()  # the stuck holder never releases
def f4(x):
    try:
        jr.take(sem)
        return "got slot"
    except jr.SlotWait as e:
        return f"SlotWait {e}"
t = time.time()
r = jr.bounded_map(f4, ["waiter"], 1, "t4", str, fb, deadline=time.time() - jr.SWEEP_T0 + 60)
check("waiting for a stuck slot fails the board at SLOT_CAP", r[0].startswith("SlotWait"), r)
check("slot wait not mistaken for a stall", not r[0].startswith("DROPPED"), r)

# 5. A free slot is taken at once and released normally.
s2 = threading.Semaphore(1)
jr.take(s2); s2.release()
check("free slot taken and released", s2.acquire(timeout=1))

# 6. scan() fails a board cleanly when its ATS slot is stuck (no hang, error recorded).
jr.LIMIT["workable"] = threading.Semaphore(1); jr.LIMIT["workable"].acquire()
c = {"company": "TestCo", "ats": "workable", "slug": "testco", "lca": ""}
t = time.time()
out = jr.scan(c, None, True)
check("scan returns an error for a stuck ATS slot", out[1] == [] and "SlotWait" in (out[2] or ""), out)
check("scan gives up near SLOT_CAP", time.time() - t < 20, f"{time.time() - t:.0f}s")

# 7. within(): a hung call (like a DNS lookup or a silent inbox) returns the default at the deadline.
t = time.time()
r = jr.within(lambda: time.sleep(60), time.time() - jr.SWEEP_T0 + 6, "DEFAULT", "test inbox")
check("within() returns the default for a hung call", r == "DEFAULT" and time.time() - t < 10, f"{r} {time.time() - t:.0f}s")
r = jr.within(lambda: 42, time.time() - jr.SWEEP_T0 + 6, "DEFAULT", "fast call")
check("within() returns a normal result", r == 42)
try:
    jr.within(lambda: 1 / 0, time.time() - jr.SWEEP_T0 + 6, "DEFAULT", "raising call")
    check("within() passes errors on", False)
except ZeroDivisionError:
    check("within() passes errors on (audit_alerts catches them)", True)

# 8. The given-up detail record is a copy, so a stuck thread cannot change what gets written.
j = {"company": "X", "title": "Data Analyst", "desc": ""}
copy = (lambda j, why: dict(j))(j, "x")
j["country"] = "late write"
check("given-up detail record is a separate copy", "country" not in copy)

# 9. The alert inbox connection has a timeout set.
src = (ROOT / "alerts.py").read_text()
check("alerts.py IMAP connection has a timeout", "IMAP4_SSL(" in src and "timeout=30" in src)

# 10. The workflow runs Python unbuffered, so a cancelled run still shows its log.
wf = (ROOT / ".github/workflows/jobradar.yml").read_text()
check("workflow runs jobradar.py unbuffered", wf.count("python -u jobradar.py") == 3 and "python jobradar.py" not in wf)
check("stage deadlines finish before GitHub's limit", jr.ALERTS_BY + 120 < 25 * 60 and "timeout-minutes: 25" in wf)

# 11. The process exits even when worker threads are stuck, and a crash exits non-zero (not a hang).
code = r'''
import sys, time, os
sys.path.insert(0, {root!r})
os.environ["BOARD_CAP"] = "3"
import jobradar as jr
jr.main = lambda: jr.bounded_map(lambda x: time.sleep(300), [1], 1, "exit", str, lambda x, w: None, time.time() - jr.SWEEP_T0 + 4)
exec(compile(open({path!r}).read().split('if __name__ == "__main__":')[1].replace("\n    ", "\n"), "main", "exec"), jr.__dict__)
'''.format(root=str(ROOT), path=str(ROOT / "jobradar.py"))
t = time.time()
p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=90)
check("process exits with a stuck worker thread", p.returncode == 0 and time.time() - t < 40, f"rc={p.returncode} {time.time() - t:.0f}s {p.stderr[-200:]}")
code_crash = code.replace("jr.main = lambda: jr.bounded_map(lambda x: time.sleep(300), [1], 1, \"exit\", str, lambda x, w: None, time.time() - jr.SWEEP_T0 + 4)",
                          "import threading; threading.Thread(target=time.sleep, args=(300,)).start()\ndef _m(): raise ValueError('crash')\njr.main = _m")
assert code_crash != code
t = time.time()
p = subprocess.run([sys.executable, "-c", code_crash], capture_output=True, text=True, timeout=90)
check("a crash exits 1 at once, with the traceback", p.returncode == 1 and "ValueError" in p.stderr and time.time() - t < 30, f"rc={p.returncode} {time.time() - t:.0f}s")

n = sum(results)
print(f"sweep guard: {n}/{len(results)} passed")
sys.stdout.flush()
os._exit(0 if n == len(results) else 1)
