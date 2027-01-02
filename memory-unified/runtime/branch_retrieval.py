"""Bounded local candidate search on a pre-authorized immutable projection.

The caller retains the ledger, confirms scope and supplies a page reader.
This module cannot grant permission, call a model or return a quotation.
"""
from array import array
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import ctypes as c
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from heapq import nlargest
import math
from multiprocessing import get_context
import os
import re
from struct import Struct
import sys
from time import perf_counter_ns
from unicodedata import normalize

VEC = Struct('<640f')
ID = re.compile(r'(?<![a-z0-9_-])[a-z][a-z0-9]*(?:[-_./][a-z0-9]+)*[-_./]\d+(?![a-z0-9_-])')
MONTH = re.compile(r'(?<![0-9零〇一二两三四五六七八九十第])([0-9]{1,2}|十[一二]?|[一二两三四五六七八九])月(?!份?数)')


class Expired(RuntimeError):
    """A projection or event no longer authorizes this read."""


def normalize_text(text):
    return normalize('NFKC', text).casefold()


def terms(text):
    return {part[j:j+k] for part in re.findall('[一-鿿]+|[a-z]+',normalize_text(text))
            for k in (2,3) for j in range(len(part)-k+1)}


def event_dates(text):
    from tree3 import date_parts, number
    rest, dates = date_parts(text)
    keys = set()
    for y,m,d in dates:
        if m and d:
            keys.add(f'{m:02d}-{d:02d}')
            if y:
                keys.add(f'{y:04d}-{m:02d}-{d:02d}')
            keys.add(f'm{m:02d}')
    for token in MONTH.findall(rest):
        month = number(token)
        if 1 <= month <= 12:
            keys.add(f'm{month:02d}')
    return keys


def _vector(raw):
    vals = VEC.unpack(raw)
    if not abs(math.fsum(x*x for x in vals)-1.) < .0002:
        raise ValueError('invalid local embedding')
    return vals


def _fingerprint(row):
    return sha256(repr((row['id'],row['text'],row['summary'],row['group'],
                       row['categories'],row.get('neighbors',[]),row.get('blocked',[]),
                       row.get('ambient'),row.get('at'),row.get('source_date'))).encode()).digest()


def _shared(ctx, raw):
    buf = ctx.RawArray('B',len(raw))
    memoryview(buf).cast('B')[:] = raw
    return buf


@lru_cache(maxsize=1)
def _matvec():
    if sys.platform != 'darwin':
        return None
    library = c.CDLL('/System/Library/Frameworks/Accelerate.framework/Accelerate')
    op = library.cblas_sgemv
    integer, scalar, ptr = c.c_int, c.c_float, c.POINTER(c.c_float)
    op.argtypes = [integer,integer,integer,integer,scalar,ptr,integer,ptr,integer,scalar,ptr,integer]
    op.restype = None
    return op


def _dot(a,b):
    return math.sumprod(a,b) if hasattr(math,'sumprod') else math.fsum(i*j for i,j in zip(a,b))


def _similar(matrix, query, limit):
    n = len(matrix)//VEC.size
    if not n:
        return []
    vector = _vector(query)
    op = _matvec()
    if op:
        y = (c.c_float*n)()
        op(101,111,n,640,1.,c.cast(matrix,c.POINTER(c.c_float)),640,
           (c.c_float*640)(*vector),1,0.,y,1)
    else:
        y = [_dot(v, vector) for v in VEC.iter_unpack(matrix)]
    return [(i,y[i]) for i in nlargest(limit,range(n),key=y.__getitem__)]


@dataclass
class _Shared:
    postings: object
    summaries: object
    bitmaps: object
    width: int
    group_starts: object
    generation: object
    signals: object
    lock: object


def _connect(shared):
    global _worker_index
    _worker_index = shared


def _worker(task):
    return _branch(_worker_index,task)


def _leaders(masks, width, cap=192):
    # Add a bit per matching cue in parallel across the ID space. A common
    # word traverses packed bits, never a Python object per matching row.
    levels = []
    for carry in masks:
        for i, plane in enumerate(levels):
            if not carry:
                break
            levels[i], carry = plane ^ carry, plane & carry
        if carry:
            levels.append(carry)
    left = 0
    for plane in levels:
        left |= plane
    selected = []
    while left and len(selected) < cap:
        winners = left
        for plane in reversed(levels):
            winners = winners & plane or winners
        left ^= winners
        for byte, bits in enumerate(winners.to_bytes(width,'little')):
            while bits:
                selected.append(8*byte+(bits & -bits).bit_length()-1)
                if len(selected) == cap:
                    return selected
                bits &= bits-1
    return selected


def _branch(shared,task):
    seq,slot,slices,query,dates = task
    start = perf_counter_ns()
    ids = memoryview(shared.postings).cast('B').cast('I').toreadonly()
    with shared.lock:
        if shared.generation.value != seq:
            raise Expired()
    # Every branch publishes its first hits before final joining. Peer hints
    # affect work order only. No loss of evidence from scheduler timing.
    hits = Counter()
    def announce():
        with shared.lock:
            if shared.generation.value != seq:
                raise Expired()
            for j,(i,_) in enumerate(hits.most_common(8)):
                shared.signals[slot*8+j] = i
            return {v for j,v in enumerate(shared.signals) if j//8 != slot and v >= 0}
    if query is not None:
        groups = _similar(shared.summaries,query,48)
        for j,(group,sim) in enumerate(groups):
            if j == 8:
                announce()
            a,b = shared.group_starts[group:group+2]
            for i in ids[a:b]:
                hits[i] = sim
    elif sum(b-a for a,b,_,_ in slices) > 4096:
        width = shared.width
        raw = memoryview(shared.bitmaps).cast('B')
        def bitmap(a,b,weight,offset):
            if offset >= 0:
                return int.from_bytes(raw[offset:offset+width],'little')
            buf = bytearray(width)
            for i in ids[a:b]:
                buf[i>>3] |= 1 << (i&7)
            return int.from_bytes(buf,'little')
        masks = [bitmap(*item) for item in slices]
        # Offer an early, selective frontier while peers process their own
        # lists. No peer may veto a path on the basis of scheduling.
        for i in _leaders(masks[:2],width,8):
            hits[i] = 1
        peers = announce()
        hits.clear()
        shortlist = _leaders(masks,width)
        if dates:
            shortlist.extend(_leaders(masks+[bitmap(*d) for d in dates],width,64))
        # Cross-path hints can move work forward without changing membership.
        ranked = sorted(set(shortlist),key=lambda i:(i not in peers,i))
        for mask,(_,_,weight,_) in zip(masks,slices):
            packed = mask.to_bytes(width,'little')
            for i in ranked:
                if packed[i>>3] & (1<<(i&7)):
                    hits[i] += weight
        # Time overlap reserves space in addition to the channel's own hits.
        hits = Counter(dict(sorted(hits.items())))
    else:
        for j,(a,b,weight,offset) in enumerate(slices):
            if j == 1:
                announce()
            for i in ids[a:b]:
                hits[i] += weight
    peers = announce()
    # Promote cross-branch hits for the coordinator's prefetch only. Score ties
    # and final top-k membership are always decided independently of arrival.
    matched = tuple(sorted(peers.intersection(hits)))
    limit = 192 if query is not None or dates else 64
    best = hits.most_common(limit)
    if dates and len(hits)>limit and sum(b-a for a,b,_,_ in slices)>4096:
        best.extend((i,hits[i]) for i in shortlist[192:] if i in hits and i not in dict(best))
    return slot, best, matched, os.getpid(), start, perf_counter_ns()


class CandidateIndex:
    """No detail text or user question is sent to the search processes."""
    def __init__(self, rows, vector, read, current, *, draft_index=None):
        self.draft_index = draft_index
        self.current,self.read = current,read
        if not current():
            raise Expired()
        self.ctx = get_context('spawn')
        self.keys, self.digests, self.groups, self.edges, self.blocked = [], [], [], [], []
        self.where = {}
        grouped = defaultdict(list)
        self.literals = defaultdict(list)
        lists = defaultdict(lambda:array('I'))
        self.vectors = bytearray()
        for i,row in enumerate(rows):
            k = row['id']
            if k in self.where or row['ambient'] is not True:
                raise ValueError('expected unique currently eligible rows')
            self.where[k] = i
            self.keys.append(k)
            self.digests.append(_fingerprint(row))
            grouped[row['group']].append(i)
            self.groups.append(row['group'])
            self.edges.append(tuple((e['id'],e['layer'],e['weight']) for e in row.get('neighbors',())))
            self.blocked.append(tuple(row.get('blocked',())))
            raw = vector(row)
            _vector(raw)
            self.vectors.extend(raw)
            for code in set(ID.findall(normalize_text(row['text']))):
                self.literals[code].append(i)
            for term in terms(row['text']):
                lists[0,term].append(i)
            for term in terms(row['summary']) | set().union(*(terms(s) for s in row['categories'])):
                lists[1,term].append(i)
            days = event_dates(row['text'])
            if row.get('source_date'):
                days.update((row['source_date'],row['source_date'][5:]))
            for day in days:
                lists[2,day].append(i)
        self.members = dict(grouped)
        packed = array('I')
        offsets = array('I',[0])
        centers = bytearray()
        for members in grouped.values():
            packed.extend(members)
            offsets.append(len(packed))
            vectors = [self.detail(i) for i in members]
            sums = [math.fsum(col) for col in zip(*vectors)]
            norm = math.sqrt(_dot(sums,sums))
            centers.extend(VEC.pack(*(x/(norm or 1.) for x in sums)))
        self.catalog = {}
        width = (len(self.keys)+7)//8
        dense = bytearray()
        for key,posting in lists.items():
            a = len(packed)
            packed.extend(posting)
            offset = -1
            if len(posting)*4 >= width:
                offset = len(dense)
                buf = bytearray(width)
                for i in posting:
                    buf[i>>3] |= 1<<(i&7)
                dense.extend(buf)
            self.catalog[key] = a,len(packed),offset
        self.shared = _Shared(_shared(self.ctx,packed.tobytes()),_shared(self.ctx,centers),
            _shared(self.ctx,dense),width,self.ctx.RawArray('I',offsets),self.ctx.RawValue('Q',0),
            self.ctx.RawArray('i',32),self.ctx.Lock())
        if not current():
            raise Expired()

    def detail(self,i):
        return VEC.unpack_from(self.vectors,i*VEC.size)

    def paths(self, text):
        paths = [[],[],[]]
        words = terms(text)
        dates = event_dates(text)
        for lane,tokens in enumerate((words,words,dates)):
            for term in sorted(tokens):
                start,end,offset = self.catalog.get((lane,term),(0,0,-1))
                if end>start:
                    weight = (len(term)-1)*math.log1p(len(self.keys)/(end-start))
                    paths[lane].append((start,end,weight,offset))
        return [sorted(path,key=lambda piece:piece[1]-piece[0]) for path in paths]

    def exact(self,text):
        return {i for code in ID.findall(normalize_text(text))
                for i in self.literals.get(code,())}


@dataclass(frozen=True)
class Result:
    ids: tuple
    gain: dict
    reads: int
    traces: tuple
    candidates: int
    bytes_read: int


class QueryEngine:
    """One owner, one projection, sequential edits. Workers share its generation."""
    def __init__(self,index,workers,residency):
        if workers not in (1,4):
            raise ValueError('expected 1 or 4 workers')
        self.index = index
        self.pool = None
        if workers > 1:
            self.pool = ProcessPoolExecutor(workers, mp_context=index.ctx,
                initializer=_connect,initargs=(index.shared,))
        self.reads = self.bytes_read = self.seq = 0
        self.warm = {}
        self.draft = None
        if index.draft_index is not None:
            from activation import Draft
            self.draft = Draft(index.draft_index)
        self.resident = residency(self._read,self._warm,self._evict,index.current,capacity=24)

    def _read(self,key):
        self._check()
        row = self.index.read(key)
        if _fingerprint(row)!=self.index.digests[self.index.where[key]]:
            raise Expired('source changed')
        self.reads += 1
        self.bytes_read += len(row['text'].encode())
        return row

    def _warm(self,key):
        self.warm[key] = self.index.detail(self.index.where[key])
        return True

    def _evict(self,key):
        self.warm.pop(key,None)

    def _check(self):
        if not self.index.current():
            self.resident.invalidate()
            self._clear_draft()
            raise Expired('scope changed')

    def _next(self):
        self._check()
        s = self.index.shared
        with s.lock:
            s.generation.value += 1
            self.seq = s.generation.value
            s.signals[:] = [-1]*len(s.signals)

    def seed(self,keys):
        """Reuse the live draft's authorized ID set without crossing revisions."""
        self._next()
        return self.resident.preview(self.seq,tuple(k for k in keys if k in self.index.where)[:8])

    def preview(self,text,*,month=None):
        self._next()
        from activation import PRIVATE
        if not text.strip() or len(text)>480 or PRIVATE.search(text):
            self._clear_draft()
            return self.resident.preview(self.seq,())
        idx = self.index
        if self.draft is not None:
            from time import monotonic
            result = self.draft.event(self.seq,'preview',text,scope=idx.draft_index.scope,
                                      now=monotonic(),month=month)
            keys = () if result is None or result.reason else tuple(
                k for k in result.ids if k in idx.where)[:8]
            return self.resident.preview(self.seq,keys)
        prefer = Counter({i:1000. for i in idx.exact(text)})
        postings = memoryview(idx.shared.postings).cast('B').cast('I')
        for a,b,w,_ in sorted(sum(idx.paths(text),[]),key=lambda r:r[1]-r[0])[:10]:
            # A common prefix must not cause an unbounded preview scan.
            if b-a <= 512:
                prefer.update({i:w for i in postings[a:b]})
        keys = [idx.keys[i] for i,_ in prefer.most_common(8)]
        return self.resident.preview(self.seq,keys)

    def _collect(self,tasks):
        s = self.index.shared
        if self.pool:
            work = [self.pool.submit(_worker,t) for t in tasks]
            receipts = (f.result() for f in as_completed(work,timeout=20))
        else:
            receipts = (_branch(s,t) for t in tasks)
        parts = {}
        traces = []
        seeds, staged = [], {}
        for slot,best,peers,pid,a,b in receipts:
            self._check()
            if self.seq != s.generation.value:
                raise Expired('old event')
            parts[slot] = dict(best)
            traces.append((pid,a,b,len(peers)))
            # The first available roots can already prime vector pages.
            seeds.extend(peers or [i for i,_ in best[:2]])
            for i in seeds:
                if len(staged) >= 8:
                    break
                if i not in staged:
                    cached = self.warm.get(self.index.keys[i])
                    staged[i] = cached if cached is not None else self.index.detail(i)
        return parts,traces,seeds,staged

    def find(self,text,query):
        from activation import PRIVATE
        if not text.strip() or len(text)>480 or PRIVATE.search(text):
            self.unload()
            return Result((),{},0,(),0,0)
        self._next()
        try:
            return self._find(text,query)
        except Exception:
            self.resident.invalidate()
            self._clear_draft()
            self.warm.clear()
            raise

    def _find(self,text,query):
        idx = self.index
        v = _vector(query)
        start_reads, start_bytes = self.reads,self.bytes_read
        paths = idx.paths(text)
        tasks = [(self.seq,j,items,None,paths[2] if j<2 else ()) for j,items in enumerate(paths)]
        tasks.append((self.seq,3,(),query,()))
        parts,traces,seeds,staged = self._collect(tasks)
        literal = idx.exact(text)
        pool = set().union(literal,*parts.values())
        if ID.search(normalize_text(text)) and not literal:
            # An unknown full identifier gives no license to use a nearby code.
            pool.clear()
        for i in list(pool):
            pool.update(idx.members[idx.groups[i]][:16])
        if not pool:
            self.resident.commit(self.seq,(),discard_inactive=True)
            return Result((),{},0,tuple(traces),0,0)
        scale = [max(chan.values(),default=1.) for chan in (parts[0],parts[1])]
        # Date and topic are independent paths. Corroboration can retrieve a
        # late record even when one broad branch's short list was truncated.
        table = memoryview(idx.shared.postings).cast('B').cast('I')
        from bisect import bisect_left
        for lane in range(3):
            for i in pool - parts[lane].keys():
                vote = 0.
                for a,b,weight,_ in paths[lane]:
                    pos = bisect_left(table,i,a,b)
                    if pos < b and table[pos] == i:
                        vote += weight
                if vote:
                    parts[lane][i] = vote
        def base(i):
            feature = staged.get(i) or self.warm.get(idx.keys[i])
            cos = _dot(v,feature if feature is not None else idx.detail(i))
            lexical = parts[0].get(i,0)/scale[0]
            group = parts[1].get(i,0)/scale[1]
            semantic = max(0.,min(1.,(cos-.90)*10))
            return (.48*lexical+.18*group+.34*semantic+.35*(i in parts[2])
                    + 1.*(i in literal)), cos
        scores = {i:base(i) for i in pool}
        gain = defaultdict(float)
        from wake import propagate
        for i in sorted(pool,key=lambda j:(-scores[j][0],j))[:8]:
            if not (i in parts[0] or i in literal or i in parts[1]):
                continue
            edges = [(idx.where[k],layer,w) for k,layer,w in idx.edges[i]
                     if k in idx.where and k not in idx.blocked[i] and
                     idx.keys[i] not in idx.blocked[idx.where[k]] and layer in (1,2)]
            degree = Counter(layer for _,layer,_ in edges)
            for j,layer,weight in edges:
                if not math.isfinite(weight) or not 0 < weight <= 1:
                    raise ValueError('invalid edge')
                if j not in scores:
                    scores[j] = base(j)
                gain[j] = max(gain[j],propagate(scores[i][0],weight,layer,degree[layer]))
        ordered = sorted(scores,key=lambda i:(-scores[i][0]-.25*gain.get(i,0.),-scores[i][1],idx.keys[i]))
        # Reserve a bounded complementary route. An edge cannot authorize text.
        best = ordered[:6]
        if gain:
            linked = max(gain,key=lambda i:(gain[i],-i))
            if linked not in best and gain[linked]>.15:
                best[-1] = linked
        keys = tuple(idx.keys[i] for i in best)
        hot = tuple(dict.fromkeys([*keys,*(idx.keys[i] for i in seeds)]))[:8]
        self.resident.preview(self.seq,hot)
        self.resident.commit(self.seq,keys,discard_inactive=True)
        for key in keys:
            self.resident.read(key)
        self._check()
        return Result(keys,{idx.keys[i]:x for i,x in gain.items()},self.reads-start_reads,
                      tuple(traces),len(scores),self.bytes_read-start_bytes)

    def _clear_draft(self):
        if self.draft is not None:
            from activation import Draft
            self.draft = Draft(self.index.draft_index)

    def unload(self):
        self._next()
        self._clear_draft()
        old = self.resident.stats()['active']
        self.resident.commit(self.seq,(),discard_inactive=True)
        self.resident.trim(0)
        return old

    def close(self):
        try:
            self.resident.invalidate()
            self._clear_draft()
            self.warm.clear()
        finally:
            if self.pool:
                self.pool.shutdown(wait=True,cancel_futures=True)

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.close()
