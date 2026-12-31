"""Bounded offline review scheduling over a synthetic source snapshot. No write API."""
import sys,fcntl,json,math,re
from pathlib import Path
from copy import deepcopy
from context import View,digest,atomic
import dream
class Review:
 def __init__(self,folder,book,reader,*,limit,interval):
  if not re.fullmatch(r'[A-Za-z0-9_-]{1,50}',book)or limit<1 or interval<0:raise ValueError()
  self.state=folder/(book+'.cache')
  self.book=book
  self.reader=reader
  self.limit=limit
  self.interval=interval
 def snapshot(self,t):
  if not math.isfinite(t):raise ValueError()
  a={}
  for r in deepcopy(self.reader()):
   if r.get('role')!='user' or r.get('allowed') is not True:continue
   if any(r.get(k,False) is not False for k in ('muted','withdrawn','archive')):continue
   if not (r['at']<=t<r.get('expires',float('inf'))):continue
   key=r['id']
   if key in a:raise ValueError('duplicate source')
   a[key]=r
  return dict(sorted(a.items(),key=lambda kv:(kv[1]['at'],kv[0])))
 def load(self):
  if not self.state.exists():return dict(book=self.book,seen={},done={},cursor='',stamp=None,last=None,projection=None,errors=0)
  envelope=json.loads(self.state.read_text())
  s=envelope['value']
  if s['book']!=self.book or envelope['hash']!=digest(s):raise ValueError('bad checkpoint')
  return s
 def save(self,s):
  atomic(self.state,dict(value=s,hash=digest(s)))
 def read(self,t):
  try:
   s=self.load();data=self.snapshot(t)
   if s['stamp']!=digest(data)or (s['last']is not None and s['last']>t):return None
   return s['projection']
  except (OSError,ValueError,KeyError,TypeError):return None
 def project(self,data,t):
  view=View([dict(id=k,version=k,ambient=True,explicit=True,text=r['text'])for k,r in data.items()],revision=digest(data),book=self.book)
  turns=[dict(turn=k,at=r['at'],user=r['text'],refs=[k])for k,r in data.items()]
  return dream.build(view,turns,t)
 def run(self,t,*,manual=False,hook=None,stop=None):
  reviews=[];done=[]
  def report(status,**kw):
   return dict(status=status,degraded=status in ('stale','retry','blocked','invalid'),done=done,reviews=reviews,**kw)
  with self.state.with_suffix('.lock').open('ab')as lock:
   try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
   except BlockingIOError:return report('busy')
   try:
    s=self.load();data=self.snapshot(t);stamp=digest(data)
    if s['last']is not None and t<s['last']:return report('invalid')
    current={k:digest(v)for k,v in data.items()}
    previous=s['seen']
    if s.get('work')!=stamp:
     s.update(work=stamp,errors=0,done={})
    if not manual and s['errors']>=3:return report('blocked')
    changed=[k for k in current if current[k]!=previous.get(k)]
    invalidated=any(current.get(k)!=v for k,v in previous.items())
    if not changed and not invalidated and not (manual and current):return report('idle')
    if not manual and not invalidated and s['last']is not None and t-s['last']<self.interval:return report('wait')
    olds=[k for k in current if k not in changed]
    pos=(olds.index(s['cursor'])+1)%len(olds) if s['cursor'] in olds else 0
    sweep=olds[pos] if olds else ''
    pending=[k for k in changed if current[k]!=s['done'].get(k)]
    batches=[pending[i:i+self.limit]for i in range(0,len(pending),self.limit)]or[[]]
    def review(k):
     near=list(dict.fromkeys(v for v in data[k].get('links',[])if v in olds and v!=k))[:3]
     items=self.project({j:data[j] for j in [k,*near]},t)
     return dict(id=k,near=near,conflict=any(g['conflict']for g in items['groups']),
                 duplicates=[v for v in near if dream.fact_key(data[k]['text'])==dream.fact_key(data[v]['text'])])
    for i,batch in enumerate(batches,1):
     try:
      candidates=[review(k)for k in batch]
      if hook:hook(i)
      if stop and stop(i):return report('stopped')
      if digest(self.snapshot(t))!=stamp:return report('stale')
     except Exception:
      s['errors']+=1;self.save(s)
      return report('blocked' if s['errors']>=3 else 'retry')
     s['errors']=0
     s['done'].update({k:current[k]for k in batch})
     self.save(s);reviews+=candidates;done+=batch
    # No partial projections. Rebuild all eligible facts for cross-batch corrections.
    projection=self.project(data,t)
    sampled=review(sweep)if sweep else None
    if digest(self.snapshot(t))!=stamp:return report('stale')
    self.save(dict(book=self.book,stamp=stamp,last=t,projection=projection,cursor=sweep,
                   seen=current,done={},errors=0))
    return report('ready',sweep=sweep,revisited=sampled)
   except (TypeError,KeyError,ValueError,OSError):return report('invalid')
