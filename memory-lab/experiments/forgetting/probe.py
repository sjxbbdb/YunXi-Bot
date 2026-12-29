"""Replay only the included synthetic conversations. Does not accept a user DB or model."""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from collections import Counter
from policy import Review, plan_spans

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
BIN = LAB / "target/release/memory-net"
CLOCK = "2026-11-16T09:00:00+08:00"


def invoke(db, *args, at=CLOCK, raw="", expected=0):
    result = subprocess.run([BIN, db, "--at", at, *args], input=raw.encode(),
                            capture_output=True, timeout=30)
    if result.returncode != expected or (expected and result.stdout):
        raise RuntimeError((db.name, args[0], result.returncode, result.stderr.decode()))
    if result.stderr and not expected:
        raise RuntimeError(result.stderr.decode())
    return result.stdout.decode()


def stamp(i):
    return f"2026-11-15T10:{i:02d}:00+08:00"


def save(db, case, i, text, span=None):
    key = f"v{i}"
    flags = ["--source", case, f"t{i}", "user", stamp(i)]
    if span is None:
        body = text
    else:
        start, end = span
        key += f"_{start}_{end}"
        body = text.encode()[start:end].decode()
        flags.extend(["--span", str(start), str(end)])
    invoke(db, *flags, "add", key, body, raw=text, at=CLOCK if span else stamp(i))
    return key, body


def stage(db, case, messages, chosen, strategy, stop=False):
    """One synthetic writer. In real storage this requires the existing writer lock."""
    originals = db.read_bytes()
    live = {f"v{i}": msg for i, msg in enumerate(messages,1)}
    if not chosen:
        return live
    with tempfile.TemporaryDirectory(dir=db.parent) as folder:
        work = Path(folder) / "staged.mem"
        shutil.copyfile(db, work)
        for i, spans in chosen.items():
            if strategy == "fragment":
                for span in spans:
                    key, value = save(work, case, i, messages[i-1], span)
                    live[key] = value
            invoke(work, "forget", f"r{i}", f"v{i}")
            del live[f"v{i}"]
            if strategy == "one":
                break
        if stop:
            raise InterruptedError("synthetic interruption before publication")
        # Reject stale plans before publishing. The isolated test has no concurrent writers.
        if db.read_bytes() != originals:
            raise Review("已变化，须重算")
        invoke(work, "status")
        os.replace(work, db)
    return live


def observe(db, ask, live, hidden):
    # Never append the user's question to the inspected outputs.
    records = []
    results = {"list":invoke(db,"list"), "show":invoke(db,"show"), "export":invoke(db,"export"),
               "search":invoke(db,"search",ask), "deep":invoke(db,"deep",ask)}
    for name, value in live.items():
        origin = json.loads(invoke(db,"source",name))
        turn = int(origin["message"][1:])
        assert origin["text"] == value and origin["at"] == stamp(turn) and origin["role"] == "user"
        records.append(dict(at=origin["at"],text=origin["text"],partial=origin["total"]!=len(value.encode())))
        for op in ["history","get","evidence"]:
            results[op] = results.get(op,"") + invoke(db,op,name)
        quote = invoke(db,"quote",name,"user")
        assert quote.partition("\n\n")[2] == value
        results["quote"] = results.get("quote","") + quote
    for key in hidden:
        for args in [("get",),("source",),("history",),("evidence",),("quote","user")]:
            invoke(db,args[0],key,*args[1:],expected=1)
    return results, sorted(records,key=lambda r:r["at"])


def replay(out):
    cases = json.loads((HERE/"dialogues.json").read_text())
    proposals = {p["case"]:p for p in json.loads((HERE/"plans.json").read_text())}
    # Freeze all substrings from the independent parser before consulting held-out labels.
    decisions = {}
    for case in cases:
        key = case["case"]
        try:
            decisions[key] = plan_spans(case["messages"], proposals[key])
        except Review:
            decisions[key] = {}
    summary = {}
    rows = [["对话","策略","处理","禁留短语残留数","保住的原文短语","应保留短语","仍返回禁留短语的入口"]]
    for strategy in ("one","whole","fragment"):
        folder = out/strategy
        folder.mkdir()
        readback = []
        totals = Counter()
        for c in cases:
            name, messages = c["case"], c["messages"]
            chosen = decisions[name]
            base = out/f"{name}.mem"
            if not base.exists():
                for i, msg in enumerate(messages,1):
                    save(base, name, i, msg)
            db = folder/f"{name}.mem"
            shutil.copyfile(base,db)
            if chosen and strategy=="fragment":
                try:
                    stage(db, name, messages, chosen, strategy, stop=True)
                except InterruptedError:
                    assert db.read_bytes() == base.read_bytes()
                    totals["unpublished_interruptions"] += 1
                else:
                    raise AssertionError("interruption did not occur")
            live = stage(db,name,messages,chosen,strategy)
            hidden = {f"v{i}" for i in range(1,len(messages)+1)}-set(live)
            if not chosen:
                assert db.read_bytes() == base.read_bytes()
            results, records = observe(db,c["ask"],live,hidden)
            readback.append({"case":name,"question":c["ask"],"available":records})
            # All grading is downstream of actual v3 reads and cannot change a plan.
            decision = "apply" if chosen else "clarify"
            totals["scope_agreement"] += int(c["expect"]==decision)
            if c["expect"] == "apply":
                assert all(any(word in m for m in messages) for word in c["ban"]+c["keep"])
                leaked = {word for word in c["ban"] if any(word in v for v in results.values())}
                paths = [op for op,v in results.items() if any(word in v for word in c["ban"])]
                kept = [word for word in c["keep"] if any(word in origin["text"] for origin in records)]
                totals.update(cases=1,leak_cases=int(bool(leaked)),leaked_phrases=len(leaked),
                              banned=len(c["ban"]),kept=len(kept),requested=len(c["keep"]))
                rows.append([name,strategy,decision,len(leaked),len(kept),len(c["keep"]),"/".join(paths)])
            else:
                rows.append([name,strategy,decision,"—","—","—",""])
            print(strategy,name,decision,flush=True)
        (folder/"reader.json").write_text(json.dumps(readback,ensure_ascii=False,indent=2))
        summary[strategy]=dict(totals)
    with (out/"results.csv").open("w",encoding="utf-8-sig",newline="") as f:
        csv.writer(f).writerows(rows)
    (out/"scores.json").write_text(json.dumps(summary,indent=2))
    print(summary)


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("须启用 Python 校验")
    os.umask(0o077)
    dest=LAB.parent/"data/acceptance"
    dest.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix="forgetting-replay-",dir=dest))
    print(folder,flush=True)
    replay(folder)
