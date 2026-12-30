"""Isolated read path. No answer files, session outcomes or fixed candidate lists as inputs."""
from applicable import CueSession
from anchored import resolve,blocked
from wake import inspect,rank,prior
from context import Stale,require
from plan import classify
from union import reconsider

def select(m,text,at,previous,call):
    """previous is a chronological list of (user text, committed id or None) in this session."""
    if blocked(text):return dict(pick='',blocked=True)
    r=dict(text=text,at=at)
    revision,view=inspect(m,r)
    history=list(previous)[-3:]
    if any(k and k not in view for s,k in history):history=[]
    recent=prior([s for s,k in history])
    pool,signals,trigger=[],{},False
    if view:
        p=reconsider(r,classify(text,at,call),call)
        pool,signals=rank(text,recent,p,view)
        require(not any(f['degraded'] for f in signals.values()),'semantic unavailable')
        trigger=bool(pool and (p['read']!='none' or any(f['flags'] or f['cue']>=.8 for f in signals.values())))
    payload=dict(r,recent=recent,revision=revision,pool=[x['id'] for x in pool],signals=signals,trigger=trigger)
    x=resolve(m,payload,call)
    require(inspect(m,r)==(revision,view),'changed before presentation')
    return x

class MemoryUse:
    """One instance per conversation. Only the returned allowed fragment is for the responder."""
    def __init__(self):
        self.window=CueSession()
    def turn(self,m,text,at,session,previous,call):
        r=dict(text=text,at=at,context=[k for s,k in previous[-3:] if k])
        try:
            result=select(m,text,at,previous,call)
        except Stale as err:
            result=dict(error=str(err),pick='',degraded=True,pool=[])
        return self.window.filter(session,r,result)
