"""Offline candidate benchmark. The fixture generator and score labels stay outside the engine."""
import argparse
from collections import Counter
import datetime
import hashlib
import itertools
import json
import math
import mmap
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'runtime'))
sys.path.insert(0,str(ROOT/'runtime/work'))
sys.path.insert(0,str(ROOT/'lab/activation'))
from branch_retrieval import CandidateIndex, QueryEngine, VEC
from residency import Residency
from activation import PRIVATE, Index
sys.path.insert(0,str(Path(__file__).resolve().parent))
import scale_fixture as fixture

BASE = datetime.datetime.fromisoformat('2026-12-30T07:00:00+08:00')
CLOCK = '2027-01-02T11:15:00+08:00'


def elapsed(start):
    return (perf_counter_ns()-start)/1e6


def encode_all(target, limit, native):
    """Build the same ordered, non-personal embedding matrix from scratch."""
    from concurrent.futures import ThreadPoolExecutor
    def batch(ids):
        args = [fixture.REVISED if i==2 else fixture.record(i)[2] for i in ids]
        proc = subprocess.run([sys.executable,'-IB','-c',
            "import sys,struct,json\nsys.path.insert(0,sys.argv[1])\nfrom native_nl import analyze\n"
            "for x in json.load(sys.stdin.buffer):sys.stdout.buffer.write(struct.pack('<640f',*analyze(x)[1]))",
            str(native)],input=json.dumps(args).encode(),stdout=subprocess.PIPE,timeout=90,
            check=True,env={'PATH':'/usr/bin:/bin'})
        if len(proc.stdout)!=len(ids)*VEC.size:
            raise ValueError('invalid local encoding')
        return proc.stdout
    chunks = [range(a,min(limit,a+250)) for a in range(0,limit,250)]
    with target.open('xb') as f,ThreadPoolExecutor(max_workers=6) as pool:
        for result in pool.map(batch,chunks):
            f.write(result)


def project(root, n, native):
    book = root/(str(n)+'.db')
    if not book.exists():
        with book.open('x') as f:
            f.write(fixture.CONTROL_HEADER)
            f.writelines(fixture.rows(n,BASE))
    expected = hashlib.sha256(fixture.CONTROL_HEADER.encode())
    for line in fixture.rows(n,BASE):
        expected.update(line.encode())
    if hashlib.sha256(book.read_bytes()).digest()!=expected.digest():
        raise ValueError('only the frozen synthetic corpus is allowed')
    path = book.with_suffix('.json')
    if not path.exists():
        pending = path.with_suffix('.pending')
        with pending.open('xb') as f:
            subprocess.run([native/'rust/release/memory-net',book.resolve(),'--at',CLOCK,'wake-view'],
                           stdout=f,check=True,timeout=900)
        pending.replace(path)
    view = json.loads(path.read_bytes())
    rows = view['records']
    turns = json.loads(subprocess.check_output(
        [native/'rust/release/memory-net',book.resolve(),'--at',CLOCK,'turn-view'],timeout=180))
    if turns['revision']!=view['revision']:
        raise ValueError('source revision changed')
    dates = {row['id']:row['at'][:10] for row in turns['records'] if row['role']=='user'}
    metadata = json.loads(subprocess.check_output(
        [native/'rust/release/memory-net',book.resolve(),'--at',CLOCK,'branch-meta'],timeout=180))
    if metadata['revision']!=view['revision']:
        raise ValueError('stale branch metadata')
    meta = {row['id']:row for row in metadata['records']}
    if len(meta)!=len(metadata['records']) or set(meta)!={row['id'] for row in rows}:
        raise ValueError('different branch scope')
    if len(rows)!=n-2 or len({r['id'] for r in rows})!=len(rows):
        raise ValueError('unexpected projection')
    for row in rows:
        i = origin(row['id'])
        if (not 2<=i<n or row['text']!=(fixture.REVISED if i==2 else fixture.record(i)[2])
                or not row['ambient']):
            raise ValueError('unverified synthetic row')
        row.update(meta[row['id']])
        if row['source_date'] != dates[row['id']]:
            raise ValueError('wrong source date')
        if row['source_date']!=fixture.times(BASE,i)[1][:10]:
            raise ValueError('unexpected source date')
    return rows,expected.hexdigest()


def origin(key):
    return 2 if key=='fixture_revision' else int(key.removeprefix('scale_'))


class Pages:
    """Keep document text out of the search directory and out of worker IPC."""
    def __init__(self,fp,rows):
        self.fp = fp
        self.index = {}
        self.total = 0
        self.count = 0
        for row in rows:
            data = json.dumps(row,ensure_ascii=False,separators=(',',':')).encode()
            self.index[row['id']] = (fp.tell(),len(data))
            fp.write(data)
        fp.flush()

    def read(self,key):
        start,n = self.index[key]
        self.count += 1
        data = os.pread(self.fp.fileno(),n,start)
        self.total += len(data)
        return json.loads(data)


def benchmark(engine, item, vector, pages):
    question = item['question']
    before = pages.total
    t = perf_counter_ns()
    engine.preview(question[:max(1,len(question)//2)],month=CLOCK[:7])
    engine.preview(question,month=CLOCK[:7])
    preview_ms = elapsed(t)
    if before != pages.total:
        raise AssertionError('preview read a detail')
    t = perf_counter_ns()
    raw = None if PRIVATE.search(question) else vector(question)
    encode_ms = elapsed(t)
    result = engine.find(question,raw,as_of=CLOCK)
    actual_ms = elapsed(t)
    loaded = pages.total-before
    t = perf_counter_ns()
    freed = engine.unload()
    unload_ms = elapsed(t)
    if (engine.warm or engine.resident.stats()['active'] or freed!=len(result.ids)
            or result.reads!=len(result.ids) or len(result.ids)>6):
        raise AssertionError('unexpected dynamic page state')
    overlap = any(a[0]!=b[0] and max(a[1],b[1])<min(a[2],b[2])
                  for a,b in itertools.combinations(result.traces,2))
    return dict(name=item['name'],ids=result.ids,reads=result.reads,bytes_read=loaded,
                candidates=result.candidates,overlap=overlap,workers=len(set(t[0] for t in result.traces)),
                event_support=result.event_support,gains=len(result.gain),preview_ms=preview_ms,query_ms=actual_ms,encode_ms=encode_ms,
                unload_ms=unload_ms)


def stats(rows):
    return {key:dict(median=round(statistics.median(values),4),
                     p95=round(sorted(values)[math.ceil(len(values)*.95)-1],4))
            for key in ('query_ms','encode_ms','preview_ms','unload_ms','candidates','bytes_read')
            for values in [[r[key] for r in rows]]}


def replay(folder, native, n, matrix, fresh, repeats, out):
    fresh = [r for r in fresh if r.get("min_size",1000)<=n]
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location("replay_native",native/"native_nl.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    analyze = module.analyze
    def vector(text):
        return VEC.pack(*analyze(text)[1])
    cases = fixture.choose_cases(n,BASE)
    fixed = {r['name']:[r['version']] for r in cases if r.get('version')}
    blind = {r['name']:r['versions'] for r in fresh}
    batches = {}
    for r in fresh:
        batches.setdefault(r['batch'],{})[r['name']]=r['versions']
    assert not fixed.keys() & blind.keys()
    asks = [dict(name=r['name'],question=r['question']) for r in cases+fresh]
    assert len({r['name'] for r in asks})==len(asks)
    rows,ledger = project(folder,n,native)
    summary = dict(n=n,sha256=ledger,eligible=len(rows),edges=sum(len(r['neighbors']) for r in rows))
    answers = {}
    with tempfile.TemporaryFile() as file:
        pages = Pages(file,rows)
        t = perf_counter_ns()
        def emb(row):
            start = origin(row['id'])*VEC.size
            return matrix[start:start+VEC.size]
        # Scope and time are frozen for this immutable synthetic benchmark.
        draft = Index((dict(id=row['id'],ambient=True,at=row['at'],text=row['text']) for row in rows),ledger)
        summary['draft_ms'] = elapsed(t)
        t = perf_counter_ns()
        idx = CandidateIndex(rows,emb,pages.read,lambda:True,draft_index=draft)
        del rows
        summary.update(index_ms=elapsed(t),groups=len(idx.members))
        print('indexed',summary,flush=True)
        for processes in (1,4):
            t = perf_counter_ns()
            with QueryEngine(idx,processes,Residency) as engine:
                benchmark(engine,dict(name='init',question='前一阵准备去看展览'),vector,pages)
                first = elapsed(t)
                traces = []
                for j in range(repeats):
                    for item in (asks if j%2==0 else reversed(asks)):
                        row = benchmark(engine,item,vector,pages)
                        row.update(repeat=j,processes=processes)
                        key = item['name']
                        if answers.setdefault(key,row['ids'])!=row['ids']:
                            raise AssertionError('candidate order changed: '+key)
                        if any(k in row['ids'] for k in ('scale_000000000','scale_000000001','scale_000000002')):
                            raise AssertionError('ineligible row')
                        traces.append(row)
                path = out/f'{n}-{processes}.json'
                path.write_text(json.dumps(traces,ensure_ascii=False))
                timed = [r for r in traces if r['name'] in fixed or r['name'] in blind]
                result = dict(warmup_ms=first,timings=stats(timed),repeats=repeats,
                              turns=len(timed),overlap=sum(r['overlap'] for r in timed))
                summary[str(processes)] = result
                print(processes,result,flush=True)
    for name,truth in [('original',fixed),*batches.items()]:
        if truth:
            ranks = {key:next((j for j,item in enumerate(answers[key],1) if item in expected),0)
                     for key,expected in truth.items()}
            summary[name]=dict(count=len(truth),top1=sum(r==1 for r in ranks.values()),
                               top6=sum(r!=0 for r in ranks.values()),ranks=ranks)
    summary['negative_pool_sizes']={r['name']:len(answers[r['name']]) for r in cases if not r['expected']}
    print('recall',summary['original'],[(k,summary[k]['top1'],summary[k]['top6']) for k in batches],summary['negative_pool_sizes'],flush=True)
    (out/f'{n}-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--native',type=Path,default=ROOT/'runtime/work')
    parser.add_argument('--data',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--sizes',type=int,choices=(1000,10000,100000),nargs='+',default=[1000,10000,100000])
    parser.add_argument('--fresh',nargs='+',type=Path)
    parser.add_argument('--repeat',type=int,default=3)
    args = parser.parse_args()
    if args.repeat<1:
        parser.error('need at least one repetition')
    os.umask(0o077)
    args.data.mkdir(exist_ok=True,parents=True)
    args.out.mkdir(exist_ok=False,parents=True)
    matrix_path = args.data/'full.bin'
    if not matrix_path.exists():
        encode_all(matrix_path,max(args.sizes),args.native)
    fresh = [dict(r,batch=path.stem) for path in (args.fresh or []) for r in json.loads(path.read_bytes())]
    with matrix_path.open('rb') as f,mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as matrix:
        if len(matrix)<max(args.sizes)*VEC.size:
            raise ValueError('incomplete vector cache')
        for n in args.sizes:
            replay(args.data,args.native,n,matrix,fresh,args.repeat,args.out)


if __name__=='__main__':
    main()
