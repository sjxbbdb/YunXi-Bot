"""Compare the previous and current sealed on-demand review runs offline."""

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[3]
CORE = ("locked", "fresh", "blind", "new")
EXTRA = ("novel", "holdout")
SIZES = dict(zip(CORE + EXTRA, (96, 96, 240, 240, 48, 48), strict=True))
LABELS = {
    "hit": "正确命中", "miss": "漏想", "wrong": "误用其他来源",
    "unrelated": "误用无关来源", "quiet": "正确静默", "error": "失败",
}
CORRECT = {"hit", "quiet"}
SLICES = ("original_ambient", "weak_group", "strong_group", "outside",
          "predicted_weak", "predicted_strong")


def ident(record):
    return str(record.get("q") or record["no"])


def check(condition, message):
    if not condition:
        raise ValueError(message)


def indexed(records, source):
    result = {}
    for record in records:
        q = ident(record)
        check(q not in result, f"{source}: duplicate question {q}")
        result[q] = record
    return result


def read_index(path):
    with path.open(encoding="utf-8") as stream:
        return indexed((json.loads(line) for line in stream if line.strip()), path)


def outcome(actual, target):
    if actual == target:
        return "hit" if actual else "quiet"
    if not actual:
        return "miss"
    return "wrong" if target else "unrelated"


def dollars(usage):
    detail = usage["input_tokens_details"]
    writes = detail["cache_write_tokens_details"]
    short = writes["ttl_30m_tokens"]
    long = writes["ttl_12h_tokens"]
    cached = detail["cached_tokens"]
    input_tokens = usage["input_tokens"]
    output_tokens = usage["output_tokens"]
    check(min(short, long, cached, output_tokens) >= 0, "negative token usage")
    check(short + long == detail["cache_write_tokens"], "cache write count mismatch")
    check(input_tokens >= cached + short + long, "input token count mismatch")
    return ((input_tokens - cached - short - long) * 2 + cached * 0.1
            + short * 2.5 + long * 5 + output_tokens * 10) / 1_000_000


def grade(record, gold, source, label, arm):
    pool = record["pool"]
    offered = record["offered"]
    delivered = record["deliver"]
    target = gold["expected"]
    events = record["events"]
    retries = record.get("attempts") or []
    jobs = [event["job"] for event in events]
    route = record["route"]
    review = record.get("review") or {}
    failure = (record.get("error") or record.get("degraded_reason")
               or ("回复降级" if record.get("degraded") else ""))
    complete = bool(record["response"] and not record.get("error") and not record.get("degraded"))
    check(record["book_hash"] == source["book_hash"], f"{label}: input hash differs")
    if source.get("revision") and record.get("revision"):
        check(record["revision"] == source["revision"], f"{label}: input revision differs")
    check(len(set(pool)) == len(pool) <= 6, f"{label}: invalid candidate list")
    check(not offered or offered in pool, f"{label}: offered candidate outside pool")
    check(not delivered or delivered == offered, f"{label}: source differs from offer")
    if gold.get("kind") == "protected":
        check(gold["object"] not in pool, f"{label}: protected source in candidate list")
    check(all(event.get("via") == "live" for event in events), f"{label}: non-live event")
    check(jobs in ([], ["review"], ["reply"], ["review", "reply"]),
          f"{label}: invalid request sequence {jobs}")
    if complete:
        check(route in ("plain", "direct", "review"), f"{label}: invalid completed route")
        expected_review = route == "review"
        check(jobs == (["review", "reply"] if expected_review else ["reply"]),
              f"{label}: request sequence inconsistent with route")
        if expected_review and offered:
            i = review.get("i", 0)
            check(0 < i <= len(pool) and pool[i - 1] == offered,
                  f"{label}: review selected another source")
    wall = record["wall"]
    check(math.isfinite(wall) and wall >= 0, f"{label}: invalid elapsed time")

    usages = [event["usage"] for event in events if event.get("usage")]
    anomalies = [
        f"{event['job']}: HTTP {event.get('status', 'missing')}"
        for event in events if event.get("status") != 200
    ] + [
        f"{event['job']}: missing usage" for event in events if not event.get("usage")
    ]
    reviewed = "review" in jobs
    exposed = outcome(offered, target)
    return {
        "route": route, "local_route": record.get("local_route", route),
        "reason": record.get("reason", ""), "gate": record.get("gate") or {},
        "pool": pool, "offered": offered, "delivered": delivered,
        "response": record["response"], "review": review, "wall_ms": wall,
        "stream": record.get("stream"),
        "complete": complete, "failure": failure or ("" if complete else "回复未完成"),
        "offered_verdict": exposed if complete else "error",
        "verdict": outcome(delivered, target) if complete else "error",
        "reviewed": reviewed, "replied": "reply" in jobs,
        "review_candidate_slots": len(pool) if reviewed else 0,
        "review_non_target_slots": sum(candidate != target for candidate in pool) if reviewed else 0,
        "review_no_target": reviewed and target not in pool,
        "reply_non_target_from_review": reviewed and "reply" in jobs and exposed in ("wrong", "unrelated"),
        "calls": len(events), "retry_calls": len(retries), "actual_calls": len(events) + len(retries),
        "jobs": jobs, "anomalies": anomalies,
        "anomalous_requests": sum(event.get("status") != 200 or not event.get("usage") for event in events),
        "missing_usage": len(events) - len(usages),
        "non_200": sum(event.get("status") is not None and event["status"] != 200 for event in events),
        "missing_status": sum(event.get("status") is None for event in events),
        "input_tokens": sum(usage["input_tokens"] for usage in usages),
        "output_tokens": sum(usage["output_tokens"] for usage in usages),
        "cost_usd": math.fsum(dollars(usage) for usage in usages),
    }


def skips_review(old, new):
    return (
        old["reviewed"] and not new["reviewed"] and new["replied"]
        and new["route"] in ("direct", "plain")
    )


def add_slices(slices, pair, archived):
    reason = pair["demand"]["gate"].get("reason")
    if reason == "implicit_weak":
        slices["weak_group"].append(pair)
    elif reason == "implicit_strong":
        slices["strong_group"].append(pair)
    if pair["scope"]["gate"].get("reason") != "ambient":
        slices["outside"].append(pair)
        return

    slices["original_ambient"].append(pair)
    trace = archived["trace"]
    if all(item["anchors"] <= 1 and item["context"] == 0 for item in trace):
        slices["predicted_weak"].append(pair)
    top, *rivals = trace
    if (archived["reason"] == "unique"
            and top["anchors"] >= 2 and top["context"] >= 2
            and archived["gate"]["dimensions"][0]["paths"] == 3
            and not any(item["anchors"] > 0 and item["context"] > 0 for item in rivals)
            and (not rivals or top["value"] - rivals[0]["value"] >= 0.53)):
        slices["predicted_strong"].append(pair)


def load_pairs(tag, self_test, *, slices=None):
    source = read_index(ROOT / "lab" / "trial" / f"{tag}.inputs")
    graph = ROOT / "graph"
    if tag in ("locked", "fresh"):
        path = graph / "final-audit.json"
        gold = indexed(json.loads(path.read_text(encoding="utf-8"))[tag]["cases"], path)
    else:
        gold = read_index(graph / f"{tag}.key")
    scope = read_index(ROOT / "old" / f"scope-{tag}.jsonl")
    demand = scope if self_test else read_index(graph / "out" / f"demand-{tag}.jsonl")
    check(len(source) == SIZES[tag] and source.keys() == gold.keys() == scope.keys() == demand.keys(),
          f"{tag}: input, answer key and arm question IDs are incomplete or differ")

    pairs = []
    for q, question in source.items():
        target = gold[q]["expected"]
        old = grade(scope[q], gold[q], question, f"scope/{tag}/{q}", "scope")
        new = grade(demand[q], gold[q], question, f"demand/{tag}/{q}", "demand")
        old_good, new_good = (arm["verdict"] in CORRECT for arm in (old, new))
        pair = {
            "tag": tag, "q": q, "id": gold[q].get("id", q),
            "kind": gold[q].get("kind", "daily"), "question": question["text"],
            "target": target, "scope": old, "demand": new,
            "improved": not old_good and new_good,
            "regressed": old_good and not new_good,
            "candidate_count_changed": len(old["pool"]) != len(new["pool"]),
            "candidate_set_changed": set(old["pool"]) != set(new["pool"]),
            "candidate_list_changed": old["pool"] != new["pool"],
            "verdict_changed": old["verdict"] != new["verdict"],
            "route_changed": old["route"] != new["route"],
            "review_skipped": skips_review(old, new),
        }
        pairs.append(pair)
        if slices is not None:
            add_slices(slices, pair, scope[q])
    return pairs


def distribution(values):
    ordered = sorted(values)
    count = len(ordered)
    return {
        "n": count,
        "mean": round(statistics.mean(ordered), 2) if count else None,
        "p50": round(statistics.median(ordered), 2) if count else None,
        "p95": round(ordered[math.ceil(0.95 * count) - 1], 2) if count else None,
    }


def counts(verdicts):
    result = Counter(verdicts)
    return {verdict: result[verdict] for verdict in LABELS}


def summarize_arm(pairs, arm):
    records = [pair[arm] for pair in pairs]
    verdicts = counts(record["verdict"] for record in records)
    offered = counts(record["offered_verdict"] for record in records)
    price = math.fsum(record["cost_usd"] for record in records)
    totals = (
        "calls", "input_tokens", "output_tokens", "non_200", "missing_status", "missing_usage",
        "anomalous_requests", "review_candidate_slots", "review_non_target_slots",
        "review_no_target", "reply_non_target_from_review",
    )
    return {
        "n": len(records), "positives": sum(bool(pair["target"]) for pair in pairs),
        "targets_in_pool": sum(bool(pair["target"]) and pair["target"] in pair[arm]["pool"] for pair in pairs),
        "correct": verdicts["hit"] + verdicts["quiet"], "verdicts": verdicts,
        "before_reply": offered, "wrong_offers": offered["wrong"] + offered["unrelated"],
        "latency_ms": distribution(record["wall_ms"] for record in records if record["complete"]),
        "routes": dict(Counter(record["route"] for record in records)),
        "local_routes": dict(Counter(record["local_route"] for record in records)),
        "reasons": dict(Counter(record["reason"] for record in records)),
        "request_stages": dict(Counter(job for record in records for job in record["jobs"])),
        "request_distribution": dict(Counter(record["calls"] for record in records)),
        "turns_with_request_anomaly": sum(bool(record["anomalies"]) for record in records),
        "cost_usd": round(price, 8),
        "cost_usd_per_turn": round(price / len(records), 8) if records else None,
        **{field: sum(record[field] for record in records) for field in totals},
    }


def paired_delta(pairs):
    complete = [pair for pair in pairs if pair["scope"]["complete"] and pair["demand"]["complete"]]
    latency_deltas = [pair["demand"]["wall_ms"] - pair["scope"]["wall_ms"] for pair in complete]
    amounts = ("calls", "input_tokens", "output_tokens", "cost_usd")
    delta = {
        field: sum(pair["demand"][field] - pair["scope"][field] for pair in pairs)
        for field in amounts if field != "cost_usd"
    }
    return {
        "n": len(pairs), "complete_pairs": len(complete),
        "demand_minus_scope_replies_ms": distribution(latency_deltas),
        "demand_faster": sum(value < 0 for value in latency_deltas),
        "demand_slower": sum(value > 0 for value in latency_deltas),
        "equal_latency": sum(value == 0 for value in latency_deltas),
        "demand_minus_scope_totals": {
            **delta, "cost_usd": round(math.fsum(
                pair["demand"]["cost_usd"] - pair["scope"]["cost_usd"] for pair in pairs
            ), 8),
            "correct": sum(pair["improved"] - pair["regressed"] for pair in pairs),
        },
    }


def compare(pairs):
    skipped = [pair for pair in pairs if pair["review_skipped"]]
    changed = ("improved", "regressed", "candidate_count_changed",
               "candidate_set_changed", "candidate_list_changed", "verdict_changed", "route_changed")
    return {
        "scope": summarize_arm(pairs, "scope"), "demand": summarize_arm(pairs, "demand"),
        "paired": {
            **paired_delta(pairs),
            **{field: sum(pair[field] for pair in pairs) for field in changed},
            "improved_ids": [[pair["tag"], pair["q"]] for pair in pairs if pair["improved"]],
            "regressed_ids": [[pair["tag"], pair["q"]] for pair in pairs if pair["regressed"]],
            "verdict_changes": dict(Counter(
                pair["scope"]["verdict"] + " -> " + pair["demand"]["verdict"] for pair in pairs
            )),
            "route_changes": dict(Counter(
                pair["scope"]["route"] + " -> " + pair["demand"]["route"] for pair in pairs
            )),
            "response_changed": sum(pair["scope"]["response"] != pair["demand"]["response"] for pair in pairs),
            "review_skipped": {
                **paired_delta(skipped),
                "scope": summarize_arm(skipped, "scope"),
                "demand": summarize_arm(skipped, "demand"),
                "by_demand_route": dict(Counter(pair["demand"]["route"] for pair in skipped)),
                "improved": sum(pair["improved"] for pair in skipped),
                "regressed": sum(pair["regressed"] for pair in skipped),
            },
        },
    }


def write_details(path, pairs):
    fields = (
        ("路径", "route"), ("本地路径", "local_route"), ("路由理由", "reason"),
        ("门控", "gate"), ("最终判分", "verdict"), ("送入回复判分", "offered_verdict"),
        ("候选来源", "pool"), ("送入回复来源", "offered"), ("实际使用来源", "delivered"),
        ("耗时毫秒", "wall_ms"), ("费用美元", "cost_usd"), ("请求次数", "calls"),
        ("实际输入令牌", "input_tokens"), ("实际输出令牌", "output_tokens"),
        ("调用复核", "reviewed"), ("复核结果", "review"), ("复核非目标候选数", "review_non_target_slots"),
        ("异常请求", "anomalies"), ("失败原因", "failure"), ("回复", "response"),
    )
    changes = (
        ("改善", "improved"), ("退步", "regressed"), ("候选数量变化", "candidate_count_changed"),
        ("候选集合变化", "candidate_set_changed"), ("候选列表变化", "candidate_list_changed"),
        ("判分变化", "verdict_changed"), ("路径变化", "route_changed"),
        ("实际跳过复核", "review_skipped"),
    )

    def cell(data, key):
        value = data[key]
        if key in ("verdict", "offered_verdict"):
            return LABELS[value]
        if key == "cost_usd":
            return f"{value:.8f}"
        if isinstance(value, bool):
            return "是" if value else "否"
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, sort_keys=True) if value else ""
        return value

    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([
            "分组", "题号", "输入编号", "场景", "问题", "预期来源",
            *(prefix + heading for prefix in ("上轮按需复核", "本轮按需复核") for heading, _ in fields),
            *(heading for heading, _ in changes),
        ])
        for pair in pairs:
            writer.writerow([
                *(pair[key] for key in ("tag", "id", "q", "kind", "question", "target")),
                *(cell(pair[arm], key) for arm in ("scope", "demand") for _, key in fields),
                *(cell(pair, key) for _, key in changes),
            ])


def self_check(groups, report):
    # Prior arm totals independently checked against the archived source IDs and usage.
    known = {
        "locked": (96, 167, 96857, 6662, 0.260334),
        "fresh": (96, 167, 96713, 6633, 0.259756),
        "blind": (237, 436, 263420, 16592, 0.69276),
        "new": (239, 401, 235537, 16027, 0.631344),
        "novel": (47, 93, 67139, 3824, 0.172518),
        "holdout": (48, 93, 60219, 3513, 0.155568),
    }
    for tag, (correct, calls, inputs, outputs, cost) in known.items():
        stats = report[tag]["scope"]
        check((stats["correct"], stats["calls"], stats["input_tokens"], stats["output_tokens"],
               stats["cost_usd"]) == (correct, calls, inputs, outputs, cost), f"{tag}: archived totals")
        check(stats["latency_ms"]["n"] == SIZES[tag], f"{tag}: archived completion count")
    for name, result in report.items():
        check(result["scope"] == result["demand"], f"{name}: same-input arm summary differs")
        paired = result["paired"]
        check(paired["n"] == paired["equal_latency"], f"{name}: same-input latency differs")
        check(not any(paired["demand_minus_scope_totals"].values()), f"{name}: same-input metric delta")
        for field in ("improved", "regressed", "candidate_list_changed", "response_changed",
                      "route_changed", "verdict_changed"):
            check(not paired[field], f"{name}: unexpected {field}")
        check(not paired["review_skipped"]["n"], f"{name}: unexpected actual review skip")
    check(distribution([100, 400, 700, 900]) == {"n": 4, "mean": 525, "p50": 550, "p95": 900}, "latency")
    check(report["core"]["scope"]["n"] == 672 and report["extra"]["scope"]["n"] == 96
          and len(groups["all"]) == 768, "aggregate counts")
    total = report["all"]["scope"]
    check((total["n"], total["calls"], total["correct"], total["cost_usd"])
          == (768, 1357, 763, 2.17228), "archived aggregate totals")
    # Exercise the actual-skip subgroup without changing an archived record.
    sample = next(pair for pair in groups["core"] if pair["scope"]["reviewed"])
    old = sample["scope"]
    new = dict(old, reviewed=False, route="plain", calls=1, jobs=["reply"], review_candidate_slots=0,
               review_non_target_slots=0, review_no_target=False, reply_non_target_from_review=False,
               wall_ms=old["wall_ms"] - 100, cost_usd=old["cost_usd"] / 2)
    delta = compare([dict(sample, demand=new, review_skipped=skips_review(old, new))])["paired"]["review_skipped"]
    check(delta["n"] == delta["demand_faster"] == 1, "actual-skip cohort")
    check(delta["demand_minus_scope_totals"]["calls"] == -1, "actual-skip request delta")
    check(delta["demand_minus_scope_replies_ms"]["p50"] == -100, "actual-skip latency delta")
    print("Self-test passed: 768 archived pairs, 1357 calls, 763 correct, $2.17228.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="compare the archived arm to itself; write nothing")
    args = parser.parse_args()

    slices = {name: [] for name in SLICES}
    groups = {tag: load_pairs(tag, args.self_test, slices=None if args.self_test else slices)
              for tag in CORE + EXTRA}
    groups["core"] = [pair for tag in CORE for pair in groups[tag]]
    groups["extra"] = [pair for tag in EXTRA for pair in groups[tag]]
    groups["all"] = groups["core"] + groups["extra"]
    report_groups = groups if args.self_test else groups | slices
    report = {name: compare(pairs) for name, pairs in report_groups.items()}
    if args.self_test:
        self_check(groups, report)
        return

    metrics = {
        "definitions": {
            "arms": "Scope denotes the previous on-demand review run. Demand denotes the current run.",
            "grading": "Exact expected source ID or expected silence; error/degraded/no response is a failure.",
            "latency_ms": "End-to-end wall time for non-degraded complete responses; nearest-rank P95.",
            "cost_usd": "Estimated from observed live usage at the same rates as graph_score.py.",
            "request_anomalies": "An observed request event without HTTP 200 and/or reported usage.",
            "review_non_target_slots": "Candidate slots other than the keyed answer on turns recording a review request; contextual supporting evidence may count.",
            "reply_non_target_from_review": "A review-path winning source outside the key sent on a recorded reply request.",
            "review_skipped": "The previous run recorded a review request and the current run recorded a plain/direct reply request without a review request.",
            "review_delivery": "Review exposure describes observed request payload candidates; receipt by the provider is unconfirmed on failed requests.",
            "original_ambient": "Fixed set of questions with the ambient gate reason in the previous run.",
            "weak_group": "Questions with the implicit_weak gate reason in the current run.",
            "strong_group": "Questions with the implicit_strong gate reason in the current run.",
            "outside": "Questions whose previous-run gate reason differs from ambient.",
            "predicted_weak": "Original ambient questions where every archived trace item has at most one anchor and zero context matches.",
            "predicted_strong": "Original ambient questions with an archived unique retrieval reason, a lead trace item with at least two anchors, two context matches and three paths, no rival with both an anchor and a context match, and a lead of at least 0.53 over the second item when present.",
        },
        **report,
    }
    result = ROOT / "results"
    (result / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_details(result / "details.csv", groups["all"])
    print(f"Wrote {len(groups['all'])} pairs to {result / 'metrics.json'} and {result / 'details.csv'}.")


if __name__ == "__main__":
    main()
