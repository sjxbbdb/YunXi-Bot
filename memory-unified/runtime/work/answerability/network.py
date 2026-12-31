"""Snapshot-scoped typed graph, constructed at write/refresh time. No external storage."""
from dataclasses import dataclass
from datetime import datetime
from collections import defaultdict
from math import isfinite,sqrt
from typing import NamedTuple
import hashlib,json,re
from native_nl import tokenize
from .relations import text_features,independent,PROVISION
from .frames import extract

def signature(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

class Edge(NamedTuple):
    start:tuple
    kind:str
    end:tuple
    weight:float
    source:int
    span:tuple

@dataclass
class Node:
    text:str
    at:str
    frame:dict
    features:dict
    summary:str
    categories:tuple
    group:str

def moment(value):
    date=datetime.fromisoformat(value)
    if date.tzinfo is None:raise ValueError('unbound clock')
    return date

class Graph:
    """All edges belong to a visible source. Replace the snapshot instead of mutating old evidence."""
    def __init__(self,now,revision,records):
        self.clock=moment(now)
        self.at=now
        if not revision:raise ValueError('no snapshot')
        self.rev=revision
        self.nodes={}
        self.adj=defaultdict(list)
        self.parents=defaultdict(set)
        self.tags=defaultdict(set)
        self.key=signature([revision,now,records])
        for i,rec in enumerate(records,1):
            if rec.get('authorized') is not True or rec.get('muted') or rec.get('withdrawn'):
                raise ValueError('access denied')
            if rec.get('expires') and moment(rec['expires'])<=self.clock:raise ValueError('expired')
            if moment(rec['at'])>self.clock:raise ValueError('future source')
            text=rec['text']
            if not text.strip() or len(text)>360:raise ValueError('invalid evidence')
            words=tokenize(text)
            frame=extract(text,rec['at'],words)
            self._write(i,rec,frame,text_features(text,words))
        for i,n in self.nodes.items():
            for j,layer,w in records[i-1].get('links',[]):
                if j not in self.nodes or layer not in (1,2) or i==j:continue
                if [i,layer,w] not in records[j-1].get('links',[]):continue
                self.add(('note',i),'related',('note',j),w*(1 if layer==1 else .7),i,(0,len(n.text)))
            for j,m in self.nodes.items():
                if i==j:continue
                if n.group==m.group:
                    self.add(('note',i),'same_event',('note',j),.9,i,(0,len(n.text)))
                # A newer correction is only a risk cue unless the same fact was
                # explicitly superseded in the authorized projection.
                if (moment(n.at)>moment(m.at) and re.search('改为|改到|改成|更正|不再',n.text)
                    and len(independent(n.features['terms'] & m.features['terms']))>=2):
                    self.add(('note',i),'possible_revision',('note',j),.65,i,(0,len(n.text)))
        self.verify()

    def add(self,head,kind,tail,w,owner,span):
        if not 0<w<=1 or not isfinite(w):raise ValueError('bad edge weight')
        event=Edge(head,kind,tail,w,owner,tuple(span))
        self.adj[head].append(event)

    def _write(self,i,rec,f,features):
        text=rec['text']
        grp=rec.get('group') or signature([i,text])
        tags=tuple(dict.fromkeys(rec.get('categories') or [f['kind']]))
        summary=re.split(r'[。；\n]',text,maxsplit=1)[0][:72] or text[:72]
        self.nodes[i]=Node(text,rec['at'],f,features,summary,tags,grp)
        child=('note',i);parent=('event',grp)
        self.parents[grp].add(i)
        for tag in tags:
            self.tags[tag].add(grp)
            self.add(('category',tag),'contains',parent,1.,i,(0,len(text)))
        self.add(parent,'evidence',child,1.,i,(0,len(text)))
        labels={'actor':'actor','beneficiary':'affects','object':'applies_to','action':'does',
                'purpose':'purpose','condition':'requires','outcome':'result','time':'when',
                'status':'state','negation':'negates','attribute':'property','resource':'resource'}
        for name,kind in labels.items():
            for span in f['spans'][name]:
                a,b=span
                self.add(child,kind,(name,text[a:b]),.82,i,span)
        for name,spans in features['actions'].items():
            a,b=spans[0]
            self.add(child,'activity',('act',name),.74,i,(a,b))
            if PROVISION.search(text):
                self.add(('need',name),'can_help',child,.61,i,(0,len(text)))
        for term in features['people']:
            self.add(child,'mentions',('person',term),.7,i,(0,len(text)))
        for cue,kind in [('除非|但|只有|仅限|除了','exception'),('改成|改到|改为|更正|不再','revision')]:
            for m in re.finditer(cue,text):
                self.add(child,kind,('clause',i,m.start()),.9,i,(m.start(),len(text)))

    def verify(self):
        for src,arcs in self.adj.items():
            for e in arcs:
                a,b=e.span
                if (src!=e.start or e.source not in self.nodes or not 0<=a<b<=len(self.nodes[e.source].text)
                    or any(k[0]=='note' and k[1] not in self.nodes for k in [src,e.end])):
                    raise ValueError('invalid edge or unbound evidence')
        for i,node in self.nodes.items():
            if not all(i in self.parents[node.group] and node.group in self.tags[t] for t in node.categories):
                raise ValueError('unbound source')
    def check(self,now,revision,records):
        if self.key!=signature([revision,now,records]):raise ValueError('changed snapshot')
    def follow(self,head,kind):
        return [e for e in self.adj.get(head,()) if e.kind==kind]
    def candidates(self):
        # Follow both vertical short links. Do not re-enable an omitted sibling.
        return sorted({b.end[1] for c in self.tags for a in self.follow(('category',c),'contains')
                       for b in self.follow(a.end,'evidence')})
    def bind(self,qfeat,active_terms,allow_links=True):
        """Attach query anchors; typed support can strengthen a candidate, never expose one by itself."""
        scores=defaultdict(float);paths=defaultdict(list)
        if not allow_links:return scores,paths
        for action in qfeat['actions']:
            aids=self.follow(('need',action),'can_help')
            for e in aids:
                scores[e.source]+=.25*e.weight/sqrt(len(aids))
                paths[e.source].append(('can_help',action))
        for i in self.candidates():
            node=('note',i)
            for e in self.adj[node]:
                if e.kind in ('activity','mentions'):
                    prop='actions' if e.kind=='activity' else 'people'
                    if e.end[1] in qfeat[prop]:
                        scores[i]+=e.weight*(.33 if e.kind=='activity' else .3)
                        paths[i].append((e.kind,e.end[1]))
                if e.kind in ('applies_to','does','purpose','resource','property','affects'):
                    term=e.end[1]
                    if 2<=len(term)<=16 and term in qfeat['terms']|qfeat['words']:
                        scores[i]+=e.weight*.26
                        paths[i].append((e.kind,term))
                if e.kind in ('related','same_event') and self.nodes[i].features['terms'] & active_terms:
                    j=e.end[1]
                    if self.nodes[j].features['terms'] & qfeat['terms']:
                        scores[j]+=.17*e.weight/sqrt(len(self.follow(node,e.kind)))
                        paths[j].append((e.kind,i))
        return scores,paths

class LocalIndex:
    """Volatile, session-scoped write projection. Replace/revoke invalidates all old decisions."""
    def __init__(self):
        self.generation=0
        self._sources={}
        self.graph=None
    def commit(self,now,put=None,remove=()):
        # Only pre-authorized projections enter. Drop expired records on clock advance.
        import copy
        last_clock=getattr(self,"last_clock",None)
        self.graph=None
        instant=moment(now)
        if last_clock and instant<last_clock:raise ValueError('clock moved backwards')
        staged=copy.deepcopy(self._sources)
        for source in remove:
            staged.pop(source,None)
        for source,note in (put or {}).items():
            if not source:raise ValueError('empty source')
            if note.get('links'):raise ValueError('positional links require a fixed snapshot')
            staged[source]=copy.deepcopy(note)
        staged={k:v for k,v in staged.items() if v.get('authorized') is True and not v.get('muted')
                and not v.get('withdrawn') and (not v.get('expires') or moment(v['expires'])>instant)}
        rev=signature([self.generation+1,now,staged])
        # Do not serve an older projection if validation of the replacement failed.
        self.graph=None
        updated=Graph(now,rev,list(staged.values()))
        self._sources=staged;self.graph=updated;self.generation+=1;self.last_clock=instant
        return rev
    def query(self,text,recent):
        if self.graph is None:raise ValueError('no valid projection')
        from copy import deepcopy
        return dict(text=text,recent=list(recent),at=self.graph.at,rev=self.graph.rev,
                    notes=deepcopy(list(self._sources.values())))
