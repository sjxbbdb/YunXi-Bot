"""Controlled direct/denied edges, separate from unmodified retrieval scores."""
import argparse
import json
import mmap
from pathlib import Path
import subprocess
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from scale_replay import (CandidateIndex, CLOCK, Pages, QueryEngine, Residency,
                          VEC, fixture, origin, project)


def run(data,n,native,matrix):
    clean,_ = project(data,n,native)
    pairs = [(70+5*i,n-26-5*i,n-180-5*i) for i in range(12)]
    event = fixture.event_id
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/'control.db'
        with path.open('xb') as book:
            book.write((data/f'{n}.db').read_bytes())
            for src,target,blocked in pairs:
                for dest,kind in [(target,'direct'),(blocked,'deny')]:
                    book.write((f'-\t-\t{CLOCK}\tcase_{dest}\tlink\td-{event(src)}\t'
                                f'd-{event(dest)}\t{kind}\t合成关联对照\n').encode())
        linked = json.loads(subprocess.check_output([native/'rust/release/memory-net',path,
                           '--at',CLOCK,'wake-view'],timeout=120))['records']
    if [(r['id'],r['text']) for r in clean] != [(r['id'],r['text']) for r in linked]:
        raise AssertionError('projections do not match')
    def vector(i):
        return matrix[i*VEC.size:(i+1)*VEC.size]
    def sample(rows):
        with tempfile.TemporaryFile() as file:
            pages = Pages(file,rows)
            idx = CandidateIndex(rows,lambda r:vector(origin(r['id'])),pages.read,lambda:True)
            results = []
            for count in (1,4):
                group = []
                with QueryEngine(idx,count,Residency) as engine:
                    for src,target,blocked in pairs:
                        # Exact anchor and its known embedding isolate graph contribution.
                        result = engine.find(fixture.record(src)[2],vector(src))
                        assert result.ids[0] == event(src)
                        assert event(blocked) not in result.gain
                        group.append((result.ids, event(target) in result.ids,
                                      result.gain.get(event(target),0)))
                        engine.unload()
                        assert not engine.warm and not engine.resident.stats()['active']
                results.append(group)
            assert results[0] == results[1]
            return results[0]
    before = sample(clean)
    after = sample(linked)
    assert all(not gain for _,_,gain in before)
    assert all(gain>0 for _,_,gain in after)
    return dict(n=n,count=len(pairs),before=sum(b for _,b,_ in before),after=sum(b for _,b,_ in after),
                weight_positive=sum(g>0 for *_,g in after),denied_gain=0,order_changes_between_process_counts=0)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--native',required=True,type=Path)
    parser.add_argument('--data',required=True,type=Path)
    args=parser.parse_args()
    with (args.data/'full.bin').open('rb') as file,mmap.mmap(file.fileno(),0,access=mmap.ACCESS_READ) as mat:
        for size in (1000,10000,100000):
            print(json.dumps(run(args.data,size,args.native,mat)),flush=True)
