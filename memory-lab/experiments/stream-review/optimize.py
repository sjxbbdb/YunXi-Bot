"""Isolated read-only alternatives. The write planner and its evidence checks stay unchanged."""
from concurrent.futures import ThreadPoolExecutor
import re
from context import Stale,require
from wake import inspect,rank,prior
from plan import classify
from union import reconsider
from optimized_check import blocked,resolve
from need import frame
from speed_io import now,local_rank
from applicable import apply
from functools import partial

# Separation by revision is checked again before any memory is used.
pool=ThreadPoolExecutor(8,thread_name_prefix='read-input')
def merge_ok(text):
    # Changes, mixed utterances and ambiguous temporal scopes retain separate planning.
    return not (re.search('改了|改成|更正|换成|记住|从现在|不再|以后|其实|上次|那次|那天|最近一次|刚才说错',text)
                or re.search('准备|打算|想要|我想|也许|还没|希望|考虑|暂时|犹豫',text) and re.search('[。；，]',text))

def simple(r,x):
    if (not x.get('pick') or 'review' in x or x['need']['mode']!='lookup' or x['need']['step']!='asking'
            or x['level']!=2 or min(x['E'],x['T'],x['V'])!=2 or x['pick']!=x['pool'][0]):return False
    if re.search('上次|最后|最近|昨天|那次|今天|明天|现在|还在|当时|哪次|今年|后来|有没有|是不是|大概|可能|第一回|第一次|改成|从前',r['text']):return False
    k=x['pick']; s=r['signals'][k]
    if not {'tree','lex'}<=set(s['routes']) or s['g'] or s['lex']<.7:return False
    if any(v['lex']>=s['lex']-.1 or v['g']>.25 for key,v in r['signals'].items() if key!=k):return False
    return True

def retrieve(m,r,view,recent,c,mode):
    def route(p):
        return local_rank(c,rank,r['text'],recent,p,view)
    def full():
        if not view:return [],{},False
        p=reconsider(r,classify(r['text'],r['at'],c),c)
        items,s=route(p)
        return items,s,bool(items and (p['read']!='none' or any(f['flags'] or f['cue']>=.8 for f in s.values())))
    # A separate thread with no memory fields sees user text only. Run graph work locally.
    future=pool.submit(frame,r,recent,c)
    try:
        if mode in ('merged','selective') and view and merge_ok(r['text']):
            raw,s=route(dict(kind='',cue=''))
            alt,altS=route(dict(kind='',cue=r['text']))
            if (raw and raw==alt and any(f['flags'] or f['cue']>=.8 for f in s.values())
                    and all(s[k]['g']==altS[k]['g'] for k in s) and not any(f['degraded'] for f in altS.values())):
                n=future.result()
                # Same frame as applicability. No outgoing model gets the store at this point.
                hinted,hs=route(dict(kind='',cue=n['anchor']))
                if raw==hinted and all(s[k]['g']==hs[k]['g'] for k in s) and not any(f['degraded'] for f in hs.values()):
                    return raw,s,True,n,True
        items,signals,trigger=full()
        return items,signals,trigger,future.result(),False
    finally:
        if not future.cancel() and not future.done():
            # Account for any already-started request even when the other branch fails.
            future.exception()

def select(m,r,previous,c,mode):
    if blocked(r['text']):return dict(pick='',blocked=True)
    revision,view=inspect(m,r)
    history=list(previous)[-3:]
    if any(k and k not in view for s,k in history):history=[]
    recent=prior([s for s,k in history])
    items,signals,trigger,need,merged=retrieve(m,r,view,recent,c,mode)
    require(not any(f['degraded'] for f in signals.values()),'semantic unavailable')
    payload=dict(r,recent=recent,revision=revision,pool=[x['id'] for x in items],signals=signals,trigger=trigger)
    def use_frame(job,policy,data,check):
        if job=='need':
            require(data==dict(now=r['at'],text=r['text'],recent=recent),'frame drift')
            return check(need)
        return c(job,policy,data,check)
    # resolve executes the original decision policy unless a verified explicit lookup qualifies.
    x=resolve(m,payload,use_frame,shortcut=simple if mode=='selective' else None)
    require(inspect(m,r)==(revision,view),'changed before presentation')
    return dict(x,merged=merged)

def turn(m,text,at,session,previous,c,window,mode):
    r=dict(text=text,at=at)
    try:result=select(m,r,previous,c,mode)
    except Stale as err:result=dict(error=str(err),pick='',degraded=True,pool=[])
    return window.filter(session,dict(r,context=[k for _,k in previous[-3:] if k]),result)
