"""Bounded working subgraph for one authorized, immutable lab projection.

The owner supplies approved IDs after final review, a live version/permission
check, and a loader for only that projection. Call invalidate on notifications.
Recheck before using detached results, which Python cannot retract from callers.

Warm and load may run concurrently. Warm/evict own temporary vectors for this
instance only. Evict must be short, synchronous, idempotent and non-reentrant.
"""

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import math
from threading import RLock
from time import monotonic

from activation import ScopeChanged


class CapacityExceeded(RuntimeError):
    """The request needs more node slots or task leases than the lab budget."""


@dataclass
class _Node:
    touched: float
    uses: int = 0
    warmed: bool = False
    metadata: dict | None = None
    edges: tuple = ()
    row: Mapping | None = None


def _ids(values, limit):
    if isinstance(values, str):
        raise ValueError("expected an iterable of node IDs")
    seen = {}
    for value in values:
        if type(value) is not str or not value:
            raise ValueError("expected a nonempty string node ID")
        seen[value] = None
        if len(seen) == limit:
            break
    return tuple(seen)


def _node_data(key, row):
    if not isinstance(row, Mapping) or row.get("id", key) != key:
        raise ValueError("loader returned the wrong node")
    retention = row.get("retention", 0)
    if type(retention) not in (int, float) or not math.isfinite(retention):
        raise ValueError("invalid node retention")
    data = {"retention": retention}
    for field in ("summary", "group", "version", "revision"):
        if field in row:
            value = row[field]
            if value is not None and not isinstance(value, (str, int)):
                raise ValueError("invalid node metadata")
            data[field] = value

    edges = []
    for edge in row.get("neighbors", ()):
        target, layer, weight = edge["id"], edge["layer"], edge["weight"]
        if (type(target) is not str or not target or type(layer) is not int
                or layer not in (1, 2, 3) or type(weight) not in (int, float)
                or not math.isfinite(weight)):
            raise ValueError("invalid node edge")
        edges.append((key, target, layer, weight))
    return data, tuple(edges)


class _Lease:
    def __init__(self, owner, token):
        self._owner = owner
        self._token = token

    def read(self, key):
        return self._owner._read(key, self._token)

    def check(self):
        with self._owner._guard(deliver=True, token=self._token):
            self._owner._lease_ids(self._token)
        return True


class Residency:
    def __init__(self, load, warm, evict, check, *, capacity=24, clock=monotonic):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("capacity must be a positive integer")
        self._load, self._warm, self._evict = load, warm, evict
        self._check, self._clock, self._capacity = check, clock, capacity
        self._lock = RLock()
        self._last_time = -math.inf
        self._retired = False
        self._seq = self._active_seq = -1
        self._committed = False
        self._preview = None
        self._active = {}
        self._nodes = {}
        self._cold = {}
        self._warming = set()
        self._leases = {}

    def invalidate(self):
        """Retire the entire projection, even when tasks still hold leases."""
        with self._lock:
            if self._retired:
                return
            self._retired = True
            nodes, self._nodes = self._nodes, {}
            self._active.clear()
            self._cold.clear()
            self._leases.clear()
            self._preview = None
            error = None
            for key, node in nodes.items():
                node.row = node.metadata = None
                node.edges = ()
                if node.warmed:
                    try:
                        self._evict(key)
                    except Exception as exc:
                        error = exc
            if error is not None:
                raise RuntimeError("resident vector eviction failed") from error

    def _require_current(self):
        # The view owner may hold its own lock when delivering invalidation.
        try:
            allowed = self._check() is True
        except Exception as exc:
            self.invalidate()
            raise ScopeChanged("authorization could not be verified") from exc
        if not allowed:
            self.invalidate()
        if self._retired:
            raise ScopeChanged("reacquire authorized residency")

    def _sample_time(self, minimum):
        try:
            now = self._clock()
            if type(now) not in (int, float) or not math.isfinite(now) or now < minimum:
                raise ValueError("invalid monotonic clock")
        except Exception as exc:
            self.invalidate()
            raise ScopeChanged("invalid residency clock") from exc
        return now

    def _check_delivery(self, token=None):
        self._require_current()
        if token is not None:
            now = self._sample_time(self._last_time)
            # A token is never reused. Check its immutable deadline and current
            # membership with one lookup, without waiting on the residency lock.
            lease = self._leases.get(token)
            if lease is None or lease[0] <= now:
                raise ScopeChanged("task lease ended")

    @contextmanager
    def _guard(self, *, deliver=False, token=None):
        self._require_current()
        with self._lock:
            if self._retired:
                raise ScopeChanged("reacquire authorized residency")
            now = self._sample_time(self._last_time)
            self._last_time = now
            self._expire(now)
            yield now
        if deliver:
            # An owner change can happen while this operation waits for the lock.
            self._check_delivery(token)

    def _pinned(self):
        return {key for _, keys in self._leases.values() for key in keys}

    def _expire(self, now):
        expired = [token for token, (deadline, _) in self._leases.items() if deadline <= now]
        for token in expired:
            del self._leases[token]
        if expired:
            self._cool_unused()

    def _lease_ids(self, token):
        if token not in self._leases:
            raise ScopeChanged("task lease ended")
        return self._leases[token][1]

    def _drop_vector(self, key):
        try:
            self._evict(key)
        except Exception as exc:
            self.invalidate()
            raise RuntimeError("resident vector eviction failed") from exc

    def _forget_node(self, key):
        node = self._nodes.pop(key)
        node.row = node.metadata = None
        node.edges = ()
        if node.warmed:
            self._drop_vector(key)
        self._cold[key] = None
        if len(self._cold) > self._capacity:
            del self._cold[next(iter(self._cold))]

    def _cool_unused(self):
        protected = self._active.keys() | self._pinned()
        for key in self._nodes.keys() - protected:
            node = self._nodes[key]
            node.row = None
            if not node.warmed and node.metadata is None:
                self._forget_node(key)

    def _retract(self, protected):
        for key in tuple(self._nodes.keys() - protected):
            node = self._nodes[key]
            if node.warmed:
                node.warmed = False
                self._drop_vector(key)
        self._cool_unused()

    def _trim(self, target, protected):
        def priority(key):
            node = self._nodes[key]
            retention = 0 if node.metadata is None else node.metadata["retention"]
            affinity = max((weight for _, other, _, weight in node.edges
                            if other in self._active), default=0)
            return (key in self._active, key in (self._preview or ()), retention + affinity,
                    node.touched, node.uses, key)

        excess = len(self._nodes) - target
        if excess <= 0:
            return ()
        removed = tuple(sorted(self._nodes.keys() - protected, key=priority)[:excess])
        for key in removed:
            self._active.pop(key, None)
            self._forget_node(key)
        return removed

    def _put(self, key, now):
        self._cold.pop(key, None)
        node = self._nodes.setdefault(key, _Node(now))
        node.touched = now
        return node

    def _check_seq(self, seq, *, preview=False):
        if type(seq) is not int or seq < 0:
            raise ValueError("expected a nonnegative event sequence")
        if seq < self._seq or (seq == self._seq and (preview or self._committed)):
            raise ScopeChanged("obsolete residency event")

    def _check_preview(self, seq):
        if seq != self._seq or self._preview is None:
            raise ScopeChanged("obsolete residency preview")

    def _prepare(self, key, seq):
        with self._guard():
            self._check_preview(seq)
            node = self._nodes.get(key)
            if node is not None and node.warmed:
                return
            if key in self._warming or len(self._warming) >= self._capacity:
                return
            self._warming.add(key)

        kept = False
        try:
            self._require_current()
            warmed = self._warm(key)
            with self._guard(deliver=True) as now:
                self._check_preview(seq)
                if warmed is False:
                    return
                protected = self._pinned() | self._active.keys() | set(self._preview)
                if key not in self._nodes:
                    self._trim(self._capacity - 1, protected)
                    if len(self._nodes) >= self._capacity:
                        return
                self._put(key, now).warmed = True
                kept = True
        finally:
            with self._lock:
                try:
                    if not kept:
                        self._drop_vector(key)
                finally:
                    self._warming.remove(key)

    def preview(self, seq, ids):
        """Warm a bounded ordered prefix. An empty edit retracts the draft."""
        chosen = _ids(ids, self._capacity)
        with self._guard():
            self._check_seq(seq, preview=True)
            self._seq, self._committed = seq, False
            self._preview = chosen
            self._retract(self._pinned() | self._active.keys() | set(chosen))
        for key in chosen:
            self._prepare(key, seq)
        with self._guard(deliver=True):
            self._check_preview(seq)
            return tuple(key for key in chosen if key in self._nodes and self._nodes[key].warmed)

    def commit(self, seq, ids, *, discard_inactive=False):
        """Publish IDs the caller independently approved for this final input."""
        chosen = _ids(ids, self._capacity + 1)
        with self._guard(deliver=True) as now:
            self._check_seq(seq)
            return self._activate(seq, chosen, now, discard_inactive=discard_inactive)

    def replace(self, seq, ids):
        """Replace the current selection with IDs independently reapproved by its owner."""
        chosen = _ids(ids, self._capacity + 1)
        with self._guard(deliver=True) as now:
            if not self._committed or seq != self._seq or seq != self._active_seq:
                raise ScopeChanged("obsolete residency selection")
            return self._activate(seq, chosen, now, discard_inactive=True)

    def _activate(self, seq, chosen, now, *, discard_inactive):
        protected = self._pinned() | set(chosen)
        if len(protected) > self._capacity:
            raise CapacityExceeded("committed IDs and leases exceed residency capacity")
        self._seq = self._active_seq = seq
        self._committed = True
        self._preview = None
        self._active = dict.fromkeys(chosen)
        self._retract(protected)
        missing = sum(key not in self._nodes for key in chosen)
        limit = len(protected) if discard_inactive else self._capacity
        self._trim(limit - missing, protected)
        for key in chosen:
            self._put(key, now)
        return chosen

    def settle(self, seq, key):
        """Narrow a committed review pool without granting a new reader."""
        with self._guard(deliver=True):
            if not self._committed or seq != self._seq or seq != self._active_seq:
                raise ScopeChanged("obsolete review result")
            if key is not None and key not in self._active:
                raise KeyError("selection outside committed pool")
            self._active = {} if key is None else {key: None}
            self._retract(self._active.keys() | self._pinned())
            return tuple(self._active)

    def read(self, key):
        """On demand, load one node selected by the current final input."""
        return self._read(key, None)

    def _read(self, key, token):
        def authorized_ids():
            return self._active if token is None else self._lease_ids(token)

        with self._guard(deliver=True, token=token) as now:
            if key not in authorized_ids():
                raise KeyError("node is outside the requested working subgraph")
            seq = self._active_seq
            node = self._nodes[key]
            if node.row is not None:
                node.touched = now
                node.uses += 1
                return node.row

        try:
            row = self._load(key)
            data, edges = _node_data(key, row)
        except Exception:
            with self._guard():
                raise
        with self._guard(deliver=True, token=token) as now:
            if (key not in authorized_ids() or self._nodes.get(key) is not node
                    or (token is None and self._active_seq != seq)):
                raise ScopeChanged("obsolete node read")
            if node.row is None:
                node.row, node.metadata, node.edges = row, data, edges
            node.uses += 1
            node.touched = now
            return node.row

    @contextmanager
    def pin(self, ids, timeout=30):
        """Protect currently committed nodes for a bounded task lifetime."""
        keys = _ids(ids, self._capacity + 1)
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        with self._guard() as now:
            if not keys or any(key not in self._active for key in keys):
                raise KeyError("task can only pin currently committed nodes")
            if len(self._leases) >= self._capacity:
                raise CapacityExceeded("too many task leases")
            deadline = now + timeout
            if not math.isfinite(deadline):
                raise ValueError("expected a finite deadline")
            token = object()
            self._leases[token] = (deadline, keys)
        try:
            self._check_delivery(token)
            yield _Lease(self, token)
        finally:
            with self._lock:
                if self._leases.pop(token, None) is not None:
                    self._cool_unused()

    def trim(self, target=0):
        """Release unpinned residents until the target count is reached."""
        if type(target) is not int or target < 0:
            raise ValueError("target must be a nonnegative integer")
        with self._guard(deliver=True):
            if target == 0:
                self._preview = None
            return self._trim(target, self._pinned())

    def graph(self):
        """Describe the active subgraph using material that was read on demand."""
        with self._guard(deliver=True):
            pinned = self._pinned()
            nodes = {}
            edges = []
            for key in self._active:
                node = self._nodes[key]
                nodes[key] = dict(node.metadata or {}, state="locked" if key in pinned else "active")
                edges.extend(edge for edge in node.edges if edge[1] in self._active)
            return {"nodes": nodes, "edges": tuple(edges)}

    def stats(self):
        """Count mutually exclusive states for the bounded working set."""
        with self._guard(deliver=True):
            pinned = self._pinned()
            counts = dict(frozen=len(self._cold), dormant=0, warming=0, active=0, locked=0)
            for key, node in self._nodes.items():
                if key in pinned:
                    counts["locked"] += 1
                elif key in self._active:
                    counts["active"] += 1
                elif node.warmed:
                    counts["warming"] += 1
                else:
                    counts["dormant"] += 1
            return counts
