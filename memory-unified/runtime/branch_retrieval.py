"""Bounded local candidate search on a pre-authorized immutable projection.

The caller retains the ledger, confirms scope and supplies a page reader.
This module cannot grant permission, call a model or return a quotation.
"""
from array import array
from bisect import bisect_left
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


# A month attached to a speech act scopes its source. A second month in
# the same sentence may still describe the event itself.
_SPOKEN_MONTH = re.compile(
    r'(?<!你)' + MONTH.pattern + r'份?(?=(?:的?时候|里)?(?:我|咱们?)?'
    r'(?:还|曾经?|有|又|就)?(?:跟你|和你|给你|对你)?'
    r'(?:提[到过及起]|说|聊|记[得下过的]|告诉|讲|发[过给]|留言))')


def query_dates(text):
    from tree3 import number
    text = normalize_text(text)
    source = set()
    def spoken(match):
        month = number(match[1])
        if 1 <= month <= 12:
            source.add(f'@m{month:02d}')
        return ' '
    rest = _SPOKEN_MONTH.sub(spoken,text)
    return event_dates(rest) | source


def _vector(raw):
    vals = VEC.unpack(raw)
    if not abs(math.fsum(x*x for x in vals)-1.) < .0002:
        raise ValueError('invalid local embedding')
    return vals


def _fingerprint(row):
    return sha256(repr((row['id'],row['text'],row['summary'],row['group'],
                       row['categories'],row.get('neighbors',[]),row.get('blocked',[]),
                       row.get('ambient'),row.get('at'),row.get('source_date'),row.get('ordinal'))).encode()).digest()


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
    event_width: int
    group_starts: object
    generation: object
    signals: object
    lock: object


def _connect(shared):
    global _worker_index
    _worker_index = shared


def _worker(task):
    return _branch(_worker_index,task)


def _planes(masks):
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
    return levels


def _leaders(masks, width, cap=192):
    return _top_groups(_planes(masks),width,cap)


def _top_groups(levels,width,cap):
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


def _bitmap(shared,ids,item,width):
    a,b,_,offset = item
    if offset >= 0:
        raw = memoryview(shared.bitmaps).cast('B')
        return int.from_bytes(raw[offset:offset+width],'little')
    buf = bytearray(width)
    for i in ids[a:b]:
        buf[i>>3] |= 1 << (i&7)
    return int.from_bytes(buf,'little')


def _branch(shared,task):
    seq,slot,slices,query,dates,event_paths = task
    start = perf_counter_ns()
    ids = memoryview(shared.postings).cast('B').cast('I').toreadonly()
    with shared.lock:
        if shared.generation.value != seq:
            raise Expired()
    # Every branch publishes its first hits before final joining. Peer hints
    # affect work order only. No loss of evidence from scheduler timing.
    # Distinct cues vote once per event, even when several children repeat a cue.
    event_votes = _planes(_bitmap(shared,ids,item,shared.event_width) for item in event_paths)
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
        masks = [_bitmap(shared,ids,item,width) for item in slices]
        # Offer an early, selective frontier while peers process their own
        # lists. No peer may veto a path on the basis of scheduling.
        for i in _leaders(masks[:2],width,8):
            hits[i] = 1
        peers = announce()
        hits.clear()
        shortlist = _leaders(masks,width)
        if dates:
            shortlist.extend(_leaders(masks+[_bitmap(shared,ids,d,width) for d in dates],width,64))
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
    return slot, best, matched, os.getpid(), start, perf_counter_ns(), event_votes


def _resolve_event(index,leaders,levels,text):
    """Break equal event votes with row-level co-occurrence, never ID order."""
    def support(g):
        return sum(((plane>>g)&1)<<j for j,plane in enumerate(levels))
    if not leaders:
        return ()
    top = support(leaders[0])
    tied = [index.members[index.event_keys[g]] for g in leaders if support(g)==top]
    # An unexamined tie may be equally valid. Leave that ambiguity to the Router.
    if len(tied)>=24 or any(len(group)>16 or any(index.blocked[i] for i in group)
                            for group in tied):
        return ()
    if len(tied)==1:
        return tied[0] if len(tied[0])>1 else ()
    from wake import NOISE
    parts = []
    # Retain a speaking month across a pause, up to the next time cue
    # or sentence boundary. This only breaks a tie, never filters a row.
    scope = set()
    for clause in re.split(r'([。;!?\n])|[,、:]',normalize_text(text)):
        if not clause:
            continue
        if clause in '。;!?\n':
            scope = set()
            continue
        dates = query_dates(clause)
        if dates:
            scope = {key for key in dates if key.startswith('@m')}
        cues = [index.catalog[0,word] for word in sorted(terms(_SPOKEN_MONTH.sub(' ',clause)))
                if (0,word) in index.catalog and not set(word).issubset(NOISE)]
        for key in dates | scope:
            if (2,key) in index.catalog:
                cues.append(index.catalog[2,key])
        if len(cues)>1:
            parts.append(cues)
    if not parts:
        return ()
    table = memoryview(index.shared.postings).cast('B').cast('I')
    def clause_hits(i,cues):
        total = 0
        for a,b,_ in cues:
            pos = bisect_left(table,i,a,b)
            if pos < b and table[pos]==i:
                total += 1
        return total
    def match(group):
        return sum(max(clause_hits(i,cues) for i in group) for cues in parts)
    scores = [match(group) for group in tied]
    high = max(scores)
    if scores.count(high)!=1:
        return ()
    winner = tied[scores.index(high)]
    return winner if len(winner)>1 else ()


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
            for char in set(re.findall('[一-鿿]',row['text'])):
                lists[3,char].append(i)
            for term in terms(row['text']):
                lists[0,term].append(i)
            for term in terms(row['summary']) | set().union(*(terms(s) for s in row['categories'])):
                lists[1,term].append(i)
            days = event_dates(row['text'])
            if row.get('ordinal'):
                days.add('#'+str(row['ordinal']))
            if row.get('source_date'):
                # Keep source-day postings distinct from dates mentioned in a fact.
                days.update(('@'+row['source_date'],'@'+row['source_date'][5:],'@m'+row['source_date'][5:7]))
                days.update((row['source_date'],row['source_date'][5:]))
            for day in days:
                lists[2,day].append(i)
        self.members = dict(grouped)
        self.event_keys = tuple(grouped)
        group_ids = array('I',[0])*len(self.keys)
        for j,group in enumerate(grouped.values()):
            for i in group:
                group_ids[i] = j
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
        event_width = (len(grouped)+7)//8
        self.event_catalog = {}
        def append(posting, width):
            a = len(packed)
            packed.extend(posting)
            offset = -1
            if len(posting)*4 >= width:
                offset = len(dense)
                buf = bytearray(width)
                for i in posting:
                    buf[i>>3] |= 1<<(i&7)
                dense.extend(buf)
            return a,len(packed),offset
        for key,posting in lists.items():
            item = self.catalog[key] = append(posting,width)
            if key[0] in (0,2):
                parents = sorted({group_ids[i] for i in posting})
                a,b,offset = append(parents,event_width)
                self.event_catalog[item[0]] = (a,b,0.,offset)
        self.shared = _Shared(_shared(self.ctx,packed.tobytes()),_shared(self.ctx,centers),
            _shared(self.ctx,dense),width,event_width,self.ctx.RawArray('I',offsets),self.ctx.RawValue('Q',0),
            self.ctx.RawArray('i',32),self.ctx.Lock())
        if not current():
            raise Expired()

    def detail(self,i):
        return VEC.unpack_from(self.vectors,i*VEC.size)

    def paths(self, text, *, extra=()):
        paths = [[],[],[]]
        words = terms(_SPOKEN_MONTH.sub(' ',normalize_text(text)))
        dates = query_dates(text).union(extra)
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
    event_support: int = 0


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
        levels = []
        for slot,best,peers,pid,a,b,votes in receipts:
            # Merge the carry planes as soon as a worker returns. A late lane
            # may add evidence, but cannot delete a competing direct match.
            for n,plane in enumerate(votes):
                carry = plane
                while carry:
                    if n >= len(levels):
                        levels.extend([0]*(n+1-len(levels)))
                    levels[n],carry = levels[n]^carry,levels[n]&carry
                    n += 1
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
        return parts,traces,seeds,staged,levels

    def find(self,text,query,*,as_of=None):
        from activation import PRIVATE
        if not text.strip() or len(text)>480 or PRIVATE.search(text):
            self.unload()
            return Result((),{},0,(),0,0)
        self._next()
        try:
            return self._find(text,query,as_of)
        except Exception:
            self.resident.invalidate()
            self._clear_draft()
            self.warm.clear()
            raise

    def _find(self,text,query,as_of):
        idx = self.index
        v = _vector(query)
        start_reads, start_bytes = self.reads,self.bytes_read
        from calendar_cues import ordinal, resolve
        dates = resolve(text,as_of)
        special = {'@'+d for d in dates}
        occurrence = ordinal(text)
        if occurrence:
            special.add('#'+str(occurrence))
        paths = idx.paths(text,extra=special)
        exact_coordinate = {idx.catalog[2,d][0] for d in special if (2,d) in idx.catalog}
        tasks = []
        for j,items in enumerate(paths):
            events = []
            if j in (0,2):
                for item in items:
                    weight = 5 if item[0] in exact_coordinate else (3 if j==2 else 1)
                    events.extend([idx.event_catalog[item[0]]]*weight)
            tasks.append((self.seq,j,items,None,paths[2] if j<2 else (),events))
        tasks.append((self.seq,3,(),query,(),()))
        parts,traces,seeds,staged,levels = self._collect(tasks)
        literal = idx.exact(text)
        pool = set().union(literal,*parts.values())
        leaders = _top_groups(levels,idx.shared.event_width,24)
        best_group = ()
        if leaders and not literal:
            for g in leaders:
                pool.update(idx.members[idx.event_keys[g]][:16])
            best_group = _resolve_event(idx,leaders,levels,text)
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
        for lane in range(3):
            for i in pool - parts[lane].keys():
                vote = 0.
                for a,b,weight,_ in paths[lane]:
                    pos = bisect_left(table,i,a,b)
                    if pos < b and table[pos] == i:
                        vote += weight
                if vote:
                    parts[lane][i] = vote
        def contains(item,i):
            a,b,_,off = item
            pos = bisect_left(table,i,a,b)
            return pos < b and table[pos]==i

        specific = [item for item in paths[2] if item[0] in exact_coordinate]
        # A leftover character in an otherwise unindexed word may distinguish
        # near-ties. It can never add a candidate or act as a group link.
        covered = {c for t in terms(text) if (0,t) in idx.catalog for c in t}
        residual = []
        for ch in sorted(set(text)-covered):
            if (3,ch) in idx.catalog:
                a,b,off = idx.catalog[3,ch]
                rarity = math.log(len(idx.keys)/(b-a))
                if rarity>2:
                    residual.append(((a,b,0,off),min(rarity,4.0)))
        residual = sorted(residual,key=lambda x:-x[1])[:6]
        # A coordinate may qualify a sibling. Require independent support
        # spread over more than one row before lifting the whole event.
        bridge = set()
        focus = {}
        if best_group:
            matches = {i:{item[0] for item in paths[0]+paths[2] if contains(item,i)}
                       for i in best_group}
            all_matches = set.union(*matches.values())
            if len(all_matches) > max(map(len,matches.values())) and len(all_matches)>=3:
                bridge = set(best_group)
                from wake import NOISE
                sentences = [part for part in re.split('[。！？!?；;]',text) if part.strip()]
                tail = terms(sentences[-1]) if sentences else set()
                last_terms = {idx.catalog[0,t][0] for t in tail if (0,t) in idx.catalog
                              and not set(t).issubset(NOISE)}
                for item in paths[0]:
                    if item[0] not in last_terms:
                        continue
                    local = [i for i in bridge if item[0] in matches[i]]
                    if 0 < len(local)<len(bridge):
                        for i in local:
                            focus[i] = focus.get(i,0.)+item[2]/len(local)
        def base(i):
            feature = staged.get(i) or self.warm.get(idx.keys[i])
            cos = _dot(v,feature if feature is not None else idx.detail(i))
            lexical = parts[0].get(i,0)/scale[0]
            group = parts[1].get(i,0)/scale[1]
            semantic = max(0.,min(1.,(cos-.90)*10))
            weak = sum(w for posting,w in residual if contains(posting,i)) if lexical else 0.
            return (.48*lexical+.18*group+.34*semantic+.35*(i in parts[2])
                    + .78*any(contains(item,i) for item in specific)
                    + .018*min(weak,5.) + 2.*(i in literal)), cos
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
        if bridge:
            # Selection changes only the bounded prefetch. Authority and
            # disclosure still pass through the Router's original review.
            children = sorted(bridge,key=lambda i:(-focus.get(i,0.),-scores[i][0],idx.keys[i]))
            # A calendar match belongs to its own speaker and detail.
            # Neighbours can supplement it but cannot take its coordinate.
            distinct = len(children)==1 or focus.get(children[0],0.)>focus.get(children[1],0.)
            prefix = [children[0]] if focus and distinct and not specific else []
            best = list(dict.fromkeys(prefix+best[:2]+children[:5]+best))[:6]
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
                      tuple(traces),len(scores),self.bytes_read-start_bytes,len(bridge))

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
