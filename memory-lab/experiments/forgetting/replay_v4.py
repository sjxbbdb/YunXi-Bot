"""Run the real v4 CLI on fixed synthetic conversations and declared deletion ranges.

Usage: python3 -B replay_v4.py <binary> <new_output_dir>
No scope is inferred from the follow-up question or the grading labels.
"""

import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import subprocess

from policy import plan_spans


HERE = Path(__file__).resolve().parent
CLOCK = "2026-11-16T09:00:00+08:00"
READS = ("get", "history", "source", "quote", "evidence")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def stamp(turn):
    return f"2026-11-15T10:{turn:02d}:00+08:00"


def invoke(binary, db, *args, at=CLOCK, raw="", expected=0):
    result = subprocess.run(
        [binary, db, "--at", at, *args],
        input=raw,
        encoding="utf-8",
        capture_output=True,
        timeout=30,
        cwd=db.parent,
    )
    allowed_notice = args[0] in ("search", "deep") and result.stderr.startswith("degraded · ")
    require(
        result.returncode == expected
        and (not result.stdout if expected else not result.stderr or allowed_notice),
        f"{db.parent.name} {args[:2]} 返回 {result.returncode}，预期 {expected}\n"
        f"{result.stdout}{result.stderr}",
    )
    return result.stderr if expected else result.stdout + result.stderr


def scope(messages, proposal):
    if proposal["action"] == "clarify":
        require(not proposal["cuts"], "待澄清的提案不能携带撤回范围")
        return [], {}
    spans = plan_spans(messages, proposal)
    cuts = defaultdict(list)
    for item in proposal["cuts"]:
        turn = item["turn"]
        removed = item["text"].encode("utf-8")
        start = messages[turn - 1].encode("utf-8").index(removed)
        cuts[turn].append((start, start + len(removed)))
    targets = []
    for turn, ranges in sorted(cuts.items()):
        version = f"v{turn}"
        total = len(messages[turn - 1].encode("utf-8"))
        if ranges == [(0, total)]:
            targets.append(version)
        else:
            targets.append(version + "@" + ",".join(f"{a}..{b}" for a, b in sorted(ranges)))
    return targets, spans


def snapshot(folder):
    state = {}
    for path in folder.iterdir():
        stat = path.stat()
        state[path.name] = (stat.st_ino, stat.st_mtime_ns, path.read_bytes())
    return state


def parse_list(text):
    if text.strip() == "还没有有效记忆":
        return {}
    records = {}
    for line in text.splitlines():
        number, _, _, version, body = line.split("  ", 4)
        require(re.fullmatch(r"#[1-9][0-9]*", number), f"无效记录编号 {number}")
        require(version not in records, f"list 重复返回 {version}")
        records[version] = (number, body)
    require(len({number for number, _ in records.values()}) == len(records), "list 返回重复编号")
    return records


def expected_sources(case, spans):
    expected = Counter()
    for turn, message in enumerate(case["messages"], 1):
        raw = message.encode("utf-8")
        version = None if turn in spans else f"v{turn}"
        for start, end in spans.get(turn, [(0, len(raw))]):
            expected[(version, f"t{turn}", stamp(turn), start, end, len(raw), raw[start:end].decode())] += 1
    return expected


def observe(run, case, records, hidden, event_id, spans, list_output):
    outputs = {"list": [list_output], "bin": [run("bin")]}
    for cmd in ("show", "export"):
        outputs[cmd] = [run(cmd)]
    require(outputs["bin"][0].strip() == "回收站为空", "撤回后回收站出现记录")
    for cmd in ("search", "deep"):
        # Query both the follow-up and a term that only the withdrawn text supplied.
        outputs[cmd] = [run(cmd, query) for query in [case["ask"], *case["ban"]]]
    sources = []
    observed = Counter()
    expected = expected_sources(case, spans)
    fragment_count = sum(count for key, count in expected.items() if key[0] is None)
    generated = {f"{event_id}_{i}" for i in range(1, fragment_count + 1)}
    require(set(records) == {key[0] for key in expected if key[0] is not None} | generated,
            f"{case['case']} list 返回的保留版本与声明范围不一致")
    for version, (_, body) in records.items():
        results = {cmd: run(cmd, version, *(["user"] if cmd == "quote" else [])) for cmd in READS}
        for cmd, value in results.items():
            outputs.setdefault(cmd, []).append(value)
        source = json.loads(results["source"])
        evidence = json.loads(results["evidence"])
        require(evidence.get("primary") == source, f"{version} 主要依据与来源不符")
        require(source["version"] == version and source["session"] == case["case"]
                and source["role"] == "user" and source["text"] == body,
                f"{version} 版本、来源、发言人或正文不符")
        require(results["quote"].partition("\n\n")[2] == source["text"], f"{version} 逐字引用不符")
        observed[(None if version in generated else version,
                  *(source[key] for key in ("message", "at", "start", "end", "total", "text")))] += 1
        sources.append(source)
    require(observed == expected, f"{case['case']} 片段坐标或原文字节与声明范围不符")
    for version, number in hidden.items():
        for key in (version, number):
            for cmd in READS:
                error = run(cmd, key, *(["user"] if cmd == "quote" else []), expected=1)
                outputs.setdefault(f"rejected_{cmd}", []).append(error)
            error = run("restore", f"reject_{version}", key, expected=1)
            outputs.setdefault("rejected_restore", []).append(error)
    for cmd, texts in outputs.items():
        if cmd.startswith("rejected_"):
            continue
        for version, number in hidden.items():
            for token in (version, number):
                pattern = rf"(?<![\w#-]){re.escape(token)}(?![\w-])"
                require(not any(re.search(pattern, text) for text in texts),
                        f"{case['case']} {cmd} 仍返回撤回前的标识 {token}")
    leaks = {cmd: [word for word in case["ban"] if any(word in text for text in texts)]
             for cmd, texts in outputs.items()}
    leaks = {cmd: words for cmd, words in leaks.items() if words}
    kept = [word for word in case["keep"] if any(word in source["text"] for source in sources)]
    return sources, leaks, kept


def replay(binary, output):
    cases = json.loads((HERE / "dialogues.json").read_text(encoding="utf-8"))
    proposals = {p["case"]: p for p in json.loads((HERE / "plans.json").read_text(encoding="utf-8"))}
    names = [f"U{i}" for i in range(1, 9)]
    require([c["case"] for c in cases] == names and set(proposals) == set(names), "预置的八组用例不完整")
    # Freeze ranges before inspecting any expected keep/ban labels.
    scopes = {c["case"]: scope(c["messages"], proposals[c["case"]]) for c in cases}
    rows = []
    readback = []
    for case in cases:
        name = case["case"]
        targets, spans = scopes[name]
        action = "apply" if targets else "clarify"
        require(action == case["expect"], f"{name} 的声明范围与预期处理方式不一致")
        folder = output / name
        folder.mkdir()
        db = folder / "dialogue.mem"

        def run(*args, **kwargs):
            return invoke(binary, db, *args, **kwargs)

        for turn, msg in enumerate(case["messages"], 1):
            run("--source", name, f"t{turn}", "user", stamp(turn), "add", f"v{turn}", msg,
                at=stamp(turn), raw=msg)
        original = db.read_bytes()
        require(original.startswith(b"memory-net\t3\tsources\t"), f"{name} 源库不是 v3")
        before = parse_list(run("list"))
        hidden = {f"v{turn}": before[f"v{turn}"][0] for turn in spans}
        before_plan = snapshot(folder)
        event_id = f"withdraw_{name}"
        backup_verified = False
        retry_verified = False
        if targets:
            preview = run("plan", *targets)
            match = re.fullmatch(r"token ([0-9a-fA-F]+)", preview.partition("\n")[0])
            require(match is not None, f"{name} plan 缺少有效的首行令牌")
            require(snapshot(folder) == before_plan, f"{name} plan 修改了文件")
            args = ("redact", event_id, match[1], "--confirm", *targets)
            run(*args)
            require(db.read_bytes().startswith(b"memory-net\t4\tcontrols\t"), f"{name} 未升级到 v4")
            backup = db.with_name(db.name + ".v3.bak")
            require(backup.read_bytes() == original, f"{name} v3 备份与原始字节不符")
            backup_verified = True
            after_apply = snapshot(folder)
            run(*args)
            require(snapshot(folder) == after_apply, f"{name} 幂等重试修改了文件")
            retry_verified = True
        else:
            run("plan", expected=1)
            require(snapshot(folder) == before_plan, f"{name} 待澄清时发生写入")
        before_reads = snapshot(folder)
        list_output = run("list")
        sources, leaks, kept = observe(run, case, parse_list(list_output), hidden, event_id, spans, list_output)
        require(snapshot(folder) == before_reads, f"{name} 查询或拒绝恢复时发生写入")
        if not targets:
            require(snapshot(folder) == before_plan, f"{name} 待澄清时模拟库未完整保留")
        leaked = sorted({word for words in leaks.values() for word in words})
        rows.append(dict(case=name, action=action, declared_targets=targets, banned=len(case["ban"]),
                         leaked=leaked, leak_paths=leaks, kept=len(kept), requested=len(case["keep"]),
                         missing_keep=[word for word in case["keep"] if word not in kept],
                         denied_old_versions=len(hidden), v3_backup_exact=backup_verified,
                         idempotent_retry=retry_verified, clarification_unchanged=not targets))
        readback.append(dict(case=name, question=case["ask"], sources=sources))
        print(f"{name} {action} · 残留 {len(leaked)}/{len(case['ban'])} · 保留 {len(kept)}/{len(case['keep'])}",
              flush=True)
    applied = [r for r in rows if r["action"] == "apply"]
    summary = dict(applied_cases=len(applied), clarified_cases=len(rows) - len(applied),
                   leaked_cases=sum(bool(r["leaked"]) for r in rows),
                   leaked_phrases=sum(len(r["leaked"]) for r in rows),
                   banned_phrases=sum(r["banned"] for r in applied),
                   kept_phrases=sum(r["kept"] for r in applied),
                   expected_keep=sum(r["requested"] for r in applied))
    for name, value in (("scores.json", dict(summary=summary, cases=rows)), ("reader.json", readback)):
        (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    require(summary["leaked_cases"] == 0, "撤回后仍有禁止短语，请查看 scores.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("new_output_dir", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "binary 必须是可执行的普通文件")
    os.umask(0o077)
    args.new_output_dir.mkdir()
    output = args.new_output_dir.resolve(strict=True)
    print(output, flush=True)
    print("使用 plans.json 声明的模拟范围，字符匹配仅用于换算字节坐标。", flush=True)
    replay(binary, output)


if __name__ == "__main__":
    main()
