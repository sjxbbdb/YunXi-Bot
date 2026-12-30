"""Break down displayed latency without double-counting overlapping work."""
from demand_stats import ROOT,CORE,EXTRA,distribution
import json,statistics,collections
from pathlib import Path

def events():
    for tag in CORE+EXTRA:
        for line in (ROOT/'graph/out'/('demand-'+tag+'.jsonl')).read_text().splitlines():
            r=json.loads(line)
            assert r['stream'] and not r.get('error')
            yield tag,r

def stages(r):
    t=r['stream']
    req=r['events'][-1]
    assert req['job']=='reply'
    rev=sum(e['ms'] for e in r['events'] if e['job']=='review')
    out={
      'before_request_excluding_review':req['t']-rev,
      'review':rev,
      'request_to_delta':t['first_delta_ms']-req['t'],
      'delta_to_text':t['ready_ms']-t['first_delta_ms'],
      'text_to_first_paint':t['first_ms']-t['ready_ms'],
      'first_to_complete':t['complete_ms']-t['first_ms']}
    assert min(out.values())>=0
    assert abs(sum(out.values())-r['wall'])<0.001
    return out

def summarize(data):
    a=[r['stream'] for tag,r in data]
    def dist(k):return distribution([t[k] for t in a])
    legs=[stages(r) for tag,r in data]
    events=[e for _,r in data for e in r['events']]
    return dict(n=len(a),first=dist('first_ms'),complete=dist('complete_ms'),chars=dist('chars'),
                frames=dist('frames'),legs={k:distribution([s[k] for s in legs]) for k in legs[0]},
                before_model_done=sum(t['early'] for t in a),
                before_last_text=sum(t['first_ms']<t['text_ms'] for t in a),
                first_under_1s=sum(t['first_ms']<1000 for t in a),
                first_under_2s=sum(t['first_ms']<2000 for t in a),
                first_under_3s=sum(t['first_ms']<3000 for t in a),
                lead_500ms=sum(t['complete_ms']-t['first_ms']>=500 for t in a),
                lead_1000ms=sum(t['complete_ms']-t['first_ms']>=1000 for t in a),
                first_text_count=distribution([r['frames'][0][1] for _,r in data]),
                observed_reuse=dict(collections.Counter(str(e['timing'].get('reused')) for e in events)),
                total_attempts=len(events)+sum(len(r['attempts']) for _,r in data))

def main():
    rows=list(events())
    assert len(rows)==768
    summary={k:summarize([(tag,r) for tag,r in rows if test(r)]) for k,test in (
        ('all',lambda r:True),('simple',lambda r:r['route']!='review'),('review',lambda r:r['route']=='review'))}
    (ROOT/'results/phases.json').write_text(json.dumps(summary,indent=2)+'\n')
    print('All',summary['all']['n'],'turns checked. Durations in ms.')
    for key,s in summary.items():print(key,s['n'],{k:v['mean'] for k,v in s['legs'].items()})
if __name__=='__main__':main()
