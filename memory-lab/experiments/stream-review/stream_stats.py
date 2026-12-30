"""Measure streamed reply timing against the archived on-demand review run."""

import argparse
from collections import Counter
import csv
import io
import json
import math

from demand_stats import CORE, EXTRA, LABELS, ROOT, compare, distribution, load_pairs


TIMINGS = {
    "first_ms": "新首字绘制毫秒",
    "complete_ms": "新完整绘制毫秒",
    "first_delta_ms": "新接口首片毫秒",
    "ready_ms": "新解析出可见文字毫秒",
    "model_done_ms": "新模型结束毫秒",
    "text_ms": "新最后可见文字提交毫秒",
}
STREAM_FIELDS = {
    **TIMINGS, "frames": "新推送帧数", "chars": "新回复字符数",
    "early": "新首字早于模型结束",
}
DELTAS = {
    "scope_complete_minus_first_ms": "较旧完整回复提前毫秒",
    "demand_complete_minus_first_ms": "较新完整绘制提前毫秒",
    "model_done_minus_first_ms": "较新模型结束提前毫秒",
    "ready_minus_first_delta_ms": "接口首片到可见文字毫秒",
    "first_minus_ready_ms": "可见文字到首字绘制毫秒",
}
ARM_FIELDS = {
    "route": "路由", "local_route": "本地路由", "reason": "路由理由",
    "gate": "门控", "complete": "回复成功", "verdict": "判分",
    "wall_ms": "完整回复耗时毫秒", "calls": "逻辑调用数",
    "actual_calls": "实际调用尝试数", "retry_calls": "额外重试调用数",
    "cost_usd": "费用美元", "input_tokens": "输入令牌", "output_tokens": "输出令牌",
    "jobs": "调用阶段", "anomalies": "调用异常", "failure": "失败原因", "response": "回复",
}


def stream_measurements(record):
    stream = record.get("stream")
    if not isinstance(stream, dict):
        stream = {}
    values = {}
    for field in TIMINGS:
        value = stream.get(field)
        if type(value) in (float, int) and math.isfinite(value) and value >= 0:
            values[field] = value
    for field in ("frames", "chars"):
        value = stream.get(field)
        if type(value) is int and value >= 0:
            values[field] = value
    if type(stream.get("early")) is bool:
        values["early"] = stream["early"]
    return values


def subtract(end, start):
    return round(end - start, 3) if end is not None and start is not None else None


def stream_row(pair):
    old, new = pair["scope"], pair["demand"]
    measures = stream_measurements(new)
    first = measures.get("first_ms")
    ready = measures.get("ready_ms")
    deltas = {
        "scope_complete_minus_first_ms": (
            subtract(old["wall_ms"], first) if old["complete"] else None
        ),
        "demand_complete_minus_first_ms": subtract(measures.get("complete_ms"), first),
        "model_done_minus_first_ms": subtract(measures.get("model_done_ms"), first),
        "ready_minus_first_delta_ms": subtract(ready, measures.get("first_delta_ms")),
        "first_minus_ready_ms": subtract(first, ready),
    }
    if not new["complete"]:
        deltas = dict.fromkeys(DELTAS)
    return {
        "pair": pair,
        "measures": measures,
        "deltas": deltas,
        "missing": [field for field in STREAM_FIELDS if field not in measures],
    }


def cohort_rows(rows):
    groups = {name: [] for name in (
        "all", "core", "extra", "one_call", "two_calls", "plain", "direct",
        "review", "weak", "strong", *CORE, *EXTRA,
    )}
    call_groups = {1: "one_call", 2: "two_calls"}
    gate_groups = {"implicit_weak": "weak", "implicit_strong": "strong"}
    for row in rows:
        pair = row["pair"]
        tag, new = pair["tag"], pair["demand"]
        groups["all"].append(row)
        groups[tag].append(row)
        groups["core" if tag in CORE else "extra"].append(row)
        if new["actual_calls"] in call_groups:
            groups[call_groups[new["actual_calls"]]].append(row)
        if new["route"] in ("plain", "direct", "review"):
            groups[new["route"]].append(row)
        reason = new["gate"].get("reason")
        if reason in gate_groups:
            groups[gate_groups[reason]].append(row)
    return groups


def request_summary(pairs, arm):
    records = [pair[arm] for pair in pairs]
    return {
        "actual_calls": sum(record["actual_calls"] for record in records),
        "retry_calls": sum(record["retry_calls"] for record in records),
        "actual_call_distribution": dict(sorted(Counter(record["actual_calls"] for record in records).items())),
    }


def stream_summary(rows):
    pairs = [row["pair"] for row in rows]
    completed = [row for row in rows if row["pair"]["demand"]["complete"]]
    early = [row["measures"]["early"] for row in completed if "early" in row["measures"]]
    missing = Counter(field for row in completed for field in row["missing"])
    comparison = compare(pairs)
    for arm in ("scope", "demand"):
        comparison[arm].update(request_summary(pairs, arm))
    return {
        **comparison,
        "scope_failures": sum(not pair["scope"]["complete"] for pair in pairs),
        "demand_failures": len(rows) - len(completed),
        "stream": {
            "successful_turns": len(completed),
            "successful_turns_with_all_stream_fields": sum(not row["missing"] for row in completed),
            "missing_or_invalid_on_success_by_field": {field: missing[field] for field in STREAM_FIELDS},
            "early": {
                "n": len(early), "count": sum(early),
                "rate": round(sum(early) / len(early), 6) if early else None,
            },
            "timing_ms": {
                key: distribution(row["measures"][key] for row in completed if key in row["measures"])
                for key in TIMINGS
            },
            "delta_ms": {
                key: distribution(row["deltas"][key] for row in completed if row["deltas"][key] is not None)
                for key in DELTAS
            },
        },
    }


def build_report(rows):
    return {
        "definitions": {
            "arms": "scope 为上轮弱关联过滤与强关联直送，demand 为本轮流式。",
            "success": "有回复且无 error、无降级。两轮各自的判分、调用和用量沿用 demand_stats。",
            "cohorts": "core 对应 672 轮，extra 对应 96 轮。调用组按本轮实际调用尝试数划分，路由和弱强门控分组按本轮记录划分，包含符合该组条件的失败。",
            "weak_strong": "按本轮门控理由 implicit_weak、implicit_strong 划分。",
            "timing_ms": "各字段从当轮发送计时。时序分布采用本轮成功且对应测量存在的轮次，P95 为最近秩法。每项附实际样本数。",
            "delta_ms": "各提前量为相应终点减首字绘制时间，正数表示首字更早。与旧版对比时要求两轮均成功。",
            "early": "本轮成功且记录了 early 布尔值的轮次为分母。",
            "missing": "缺失或无效测量在 CSV 留空。失败轮及已观测调用、可计算费用仍计入总量。",
            "actual_calls": "实际调用尝试数为逻辑调用记录加额外重试记录。旧档案提供逻辑调用记录。",
            "cost_usd": "以有记账记录的用量估算，缺失用量或状态的调用数另列。",
        },
        "groups": {name: stream_summary(group) for name, group in cohort_rows(rows).items()},
    }


def csv_cell(value, field):
    if field == "verdict":
        return LABELS[value]
    if field == "cost_usd":
        return f"{value:.8f}"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True) if value else ""
    return value


def write_csv(file, rows):
    writer = csv.writer(file)
    writer.writerow([
        "数据集", "题号", "输入编号", "场景", "输入", "预期来源",
        *(prefix + heading for prefix in ("旧", "新") for heading in ARM_FIELDS.values()),
        *STREAM_FIELDS.values(), *DELTAS.values(), "缺失或无效流式指标",
    ])
    for row in rows:
        pair = row["pair"]
        writer.writerow([
            *(pair[key] for key in ("tag", "id", "q", "kind", "question", "target")),
            *(csv_cell(pair[arm][field], field) for arm in ("scope", "demand") for field in ARM_FIELDS),
            *(csv_cell(row["measures"].get(field), field) for field in STREAM_FIELDS),
            *(row["deltas"][field] for field in DELTAS),
            "、".join(row["missing"]),
        ])


def self_check():
    # Reuse sealed input and grading to construct a success, a partially measured
    # failure, and a success with missing timing without touching the live results.
    archived = load_pairs("locked", True)
    one = next(pair for pair in archived if pair["demand"]["calls"] == 1)
    two = next(pair for pair in archived if pair["demand"]["calls"] == 2)
    partial = dict(first_ms=100, first_delta_ms=70, ready_ms=90, frames=2)
    measures = dict(partial, complete_ms=310, model_done_ms=290, text_ms=275,
                    chars=len(one["demand"]["response"]), early=True)
    success = dict(one, demand=dict(one["demand"], stream=measures, wall_ms=310))
    failure = dict(two, demand=dict(two["demand"], stream=partial, complete=False,
                                    verdict="error", offered_verdict="error", failure="测试失败"))
    no_timing = dict(two, demand=dict(two["demand"], stream={"first_ms": False},
                                     retry_calls=1, actual_calls=3))
    rows = [stream_row(pair) for pair in (success, failure, no_timing)]
    report = build_report(rows)["groups"]
    total = report["all"]
    assert total["demand"]["n"] == 3 and total["demand_failures"] == 1
    assert total["demand"]["calls"] == 5 and total["demand"]["actual_calls"] == 6
    assert total["demand"]["retry_calls"] == 1
    assert total["demand"]["actual_call_distribution"] == {1: 1, 2: 1, 3: 1}
    assert total["demand"]["cost_usd"] == round(one["demand"]["cost_usd"] + 2 * two["demand"]["cost_usd"], 8)
    assert total["stream"]["early"] == {"n": 1, "count": 1, "rate": 1.0}
    assert total["stream"]["timing_ms"]["first_ms"] == {"n": 1, "mean": 100, "p50": 100, "p95": 100}
    assert total["stream"]["delta_ms"]["scope_complete_minus_first_ms"]["mean"] == round(one["scope"]["wall_ms"] - 100, 2)
    assert total["stream"]["delta_ms"]["demand_complete_minus_first_ms"]["p50"] == 210
    assert total["stream"]["delta_ms"]["model_done_minus_first_ms"]["p95"] == 190
    assert total["stream"]["delta_ms"]["ready_minus_first_delta_ms"]["mean"] == 20
    assert total["stream"]["missing_or_invalid_on_success_by_field"]["first_ms"] == 1
    assert report["two_calls"]["demand_failures"] == 1
    assert report["one_call"]["demand"]["n"] == 1
    assert report["review"]["demand"]["n"] == 2
    assert report["locked"] == report["core"] == report["all"]
    assert report["extra"]["stream"]["timing_ms"]["complete_ms"]["n"] == 0
    file = io.StringIO(newline="")
    write_csv(file, rows)
    file.seek(0)
    csv_rows = list(csv.DictReader(file))
    assert len(csv_rows) == 3 and csv_rows[1]["新失败原因"] == "测试失败"
    assert csv_rows[1]["新首字绘制毫秒"] == "100" and csv_rows[1]["较新完整绘制提前毫秒"] == ""
    assert csv_rows[2]["新首字绘制毫秒"] == "" and csv_rows[2]["新实际调用尝试数"] == "3"
    assert csv_rows[0]["新回复"] == one["demand"]["response"]
    print("Self-test passed: in-memory stream timings, failure accounting, cohorts and CSV.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true",
                        help="exercise the report in memory and write nothing")
    args = parser.parse_args()
    if args.self_test:
        self_check()
        return
    rows = [stream_row(pair) for tag in CORE + EXTRA for pair in load_pairs(tag, False)]
    report = build_report(rows)
    result = ROOT / "results"
    (result / "stream.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    with (result / "stream.csv").open("w", encoding="utf-8-sig", newline="") as file:
        write_csv(file, rows)
    print(f"Wrote {len(rows)} pairs to {result / 'stream.json'} and {result / 'stream.csv'}.")


if __name__ == "__main__":
    main()
