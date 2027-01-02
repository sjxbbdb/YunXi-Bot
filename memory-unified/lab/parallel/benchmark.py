"""Run from this directory with python3 -B benchmark.py (no service or data)."""
from itertools import combinations
from math import ceil
from statistics import median
from time import perf_counter_ns
import json

from probe import Fixture, Search, intersect


def elapsed(t):
    return (perf_counter_ns() - t) / 1_000_000


def run(size, repeats=100):
    t = perf_counter_ns()
    graph = Fixture(size)
    build = elapsed(t)
    t = perf_counter_ns()
    engine = Search(graph)
    latencies = {'scan': [], 'serial': [], 'shared': []}
    overlap = observed = pruned = 0
    touched = []
    workers = set()
    try:
        engine.preview(graph.paths(1))
        cold = elapsed(t)
        for j in range(repeats):
            paths = graph.paths((31 + 911 * j) % size)
            if j % 2:
                paths = paths[::-1]
            t = perf_counter_ns()
            exact = graph.scan(paths)
            latencies['scan'].append(elapsed(t))
            t = perf_counter_ns()
            serial = intersect(graph, paths)
            latencies['serial'].append(elapsed(t))
            t = perf_counter_ns()
            result = engine.preview(paths)
            latencies['shared'].append(elapsed(t))
            if not exact == serial == result.matches:
                raise AssertionError('result drift')
            traces = result.receipts
            touched.append(sum(t.posting_bytes for t in traces))
            pruned += any(t.peer_pruned for t in traces)
            workers.update(t.pid for t in traces)
            overlap += any(a.pid != b.pid and max(a.start, b.start) < min(a.stop, b.stop)
                           for a, b in combinations(traces, 2))
            observed += any(t.peers_seen for t in traces)
    finally:
        engine.close()
    return dict(events=size, runs=repeats, build_ms=build, first_pool_ms=cold,
                worker_count=len(workers), overlapping_turns=overlap,
                turns_observing_peer_update=observed, index_bytes=len(graph.bits),
                peer_pruned_turns=pruned, mean_posting_bytes=sum(touched)/repeats,
                dense_posting_bytes=len(graph.roots)*2*graph.width,
                timings_ms={key: dict(median=median(v), p95=sorted(v)[ceil(.95*len(v))-1])
                            for key, v in latencies.items()})


if __name__ == '__main__':
    for size in (1_000, 10_000, 100_000):
        print(json.dumps(run(size)), flush=True)
