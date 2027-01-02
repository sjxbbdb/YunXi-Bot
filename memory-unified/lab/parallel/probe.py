"""Synthetic-only comparison of cooperating processes and a serial bitmap index.

All identifiers and paths are generated. No ledger, drafts, persistent files,
production access control, native connectors or changes to Router decisions.
"""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from os import getpid
from time import perf_counter_ns


class Stale(Exception):
    """Another input has superseded the event whose result is being read."""


class Fixture:
    # Deliberate collisions within each branch. All roots share event numbers.
    roots = (('person', 17), ('time', 19), ('place', 23), ('cause', 29))

    def __init__(self, size):
        if not 0 < size <= 100_000:
            raise ValueError('fixture size')
        self.size = size
        self.all_ids = (1 << size) - 1
        self.width = (size + 7) // 8
        table = {}
        for i in range(size):
            byte, bit = divmod(i, 8)
            for path in self.paths(i):
                for key in self.levels(path):
                    if key not in table:
                        table[key] = bytearray(self.width)
                    table[key][byte] |= 1 << bit
        self.offsets = {key: j * self.width for j, key in enumerate(table)}
        self.bits = b''.join(table.values())

    @staticmethod
    def paths(i):
        return tuple((name, (i % m) // 5, i % m) for name, m in Fixture.roots)

    @staticmethod
    def levels(path):
        return path[:2], path

    def scan(self, paths):
        if not paths:
            return 0
        result = 0
        for i in range(self.size):
            keys = self.paths(i)
            if all(p in keys for p in paths):
                result |= 1 << i
        return result


def narrow(index, start, width, allowed):
    """Dense paths use bulk AND. Tiny remaining sets need only individual bytes."""
    if allowed.bit_count() > 8:
        return allowed & int.from_bytes(index[start:start + width], 'little'), width
    result = read = 0
    while allowed:
        bit = allowed & -allowed
        byte, offset = divmod(bit.bit_length() - 1, 8)
        if index[start + byte] & (1 << offset):
            result |= bit
        read += 1
        allowed ^= bit
    return result, read


def intersect(graph, paths):
    result = graph.all_ids if paths else 0
    for path in dict.fromkeys(paths):
        for key in graph.levels(path):
            start = graph.offsets[key]
            result, _ = narrow(graph.bits, start, graph.width, result)
    return result


@dataclass(frozen=True)
class Receipt:
    seq: int
    pid: int
    start: int
    stop: int
    peers_seen: bool
    path: tuple
    lists_read: int
    posting_bytes: int
    peer_pruned: bool


@dataclass(frozen=True)
class Result:
    matches: int
    kept: frozenset
    released: frozenset
    receipts: tuple


def _attach(index, mask, version, lock):
    global _index, _mask, _version, _lock
    _index = memoryview(index).cast('B').toreadonly()
    _mask = memoryview(mask).cast('B')
    _version = version
    _lock = lock


def _descend(seq, path, offsets):
    # Exchange updates after each level. Do not hold the shared lock while
    # reading a posting list. A late writer must never touch a new event.
    start = perf_counter_ns()
    width = len(_mask)
    peers_seen = False
    last = None
    count = total_read = 0
    local = None
    peer_pruned = False
    for offset in offsets:
        with _lock:
            if _version.value != seq:
                return None
            current = int.from_bytes(_mask, 'little')
            if last is not None and current != last:
                peers_seen = True
        if not current:
            break
        hit, read = narrow(_index, offset, width, current)
        if local is not None and local.bit_count() > 8 and read < width:
            peer_pruned = True
        local = hit
        total_read += read
        count += 1
        with _lock:
            if _version.value != seq:
                return None
            other = int.from_bytes(_mask, 'little')
            peers_seen |= current != other
            last = other & hit
            _mask[:] = last.to_bytes(width, 'little')
    return Receipt(seq, getpid(), start, perf_counter_ns(), peers_seen, path, count,
                   total_read, peer_pruned)


class Search:
    """One coordinator owns a synthetic event. Workers share index and progress."""
    def __init__(self, graph):
        ctx = get_context('spawn')
        self.graph = graph
        self.active = frozenset()
        self.seq = ctx.RawValue('Q', 0)
        self.lock = ctx.Lock()
        self.mask = ctx.RawArray('B', graph.width)
        self.index = ctx.RawArray('B', graph.bits)
        self.pool = ProcessPoolExecutor(len(graph.roots), mp_context=ctx,
                                        initializer=_attach,
                                        initargs=(self.index, self.mask, self.seq, self.lock))

    def _reset(self, allowed):
        with self.lock:
            self.seq.value += 1
            memoryview(self.mask).cast('B')[:] = allowed.to_bytes(self.graph.width, 'little')
            return self.seq.value

    def cancel(self):
        self._reset(0)
        self.active = frozenset()

    def start(self, paths, allowed=None):
        try:
            paths = tuple(dict.fromkeys(paths))
            if allowed is None:
                allowed = self.graph.all_ids
            if type(allowed) is not int or not 0 <= allowed <= self.graph.all_ids:
                raise ValueError('invalid scope')
            self.active = frozenset(i for i in self.active if allowed & (1 << i))
            seq = self._reset(allowed if paths else 0)
            tasks = []
            for path in paths:
                offsets = tuple(self.graph.offsets[k] for k in self.graph.levels(path))
                tasks.append(self.pool.submit(_descend, seq, path, offsets))
            return seq, tasks
        except Exception:
            self.cancel()
            raise

    def finish(self, pending):
        seq, tasks = pending
        try:
            traces = tuple(f.result(timeout=10) for f in tasks)
        except Exception:
            if seq == self.seq.value:
                self.cancel()
            raise
        with self.lock:
            if self.seq.value != seq or any(t is None or t.seq != seq for t in traces):
                raise Stale()
            candidates = int.from_bytes(memoryview(self.mask), 'little')
        # Only candidate references are exercised. Never resolve source text.
        rest = candidates
        # When an edit widens the range, keep every surviving active reference
        # before allocating empty slots. An ID sort must not evict shared hits.
        keep = {i for i in self.active if candidates & (1 << i)}
        for i in keep:
            rest ^= 1 << i
        while rest and len(keep) < 8:
            bit = rest & -rest
            keep.add(bit.bit_length() - 1)
            rest ^= bit
        dropped = self.active - keep
        self.active = frozenset(keep)
        return Result(candidates, self.active, dropped, traces)

    def preview(self, paths, allowed=None):
        return self.finish(self.start(paths, allowed))

    def close(self):
        self.cancel()
        self.pool.shutdown(wait=True, cancel_futures=True)
