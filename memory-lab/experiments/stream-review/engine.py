"""Standalone memory facade. One v4 ledger for facts, a separate opt-in v4 chat archive.
Derived views and exposure receipts never confer authority over either ledger.
"""
import datetime as dt,fcntl,threading,subprocess,time,re,json,os,uuid,math,contextlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from context import ROOT,View,Stale,uid,require,atomic,digest,enc,current_view,quoted_instruction
import dream
from association import grams
from activation3 import resolve
from bisect import bisect_left
BIN=ROOT/'rust/release/memory-net'
def ident():return 'v'+uuid.uuid4().hex
def stamp(when=None):
    t=dt.datetime.now().astimezone() if when is None else when
    require(t.tzinfo is not None and t.utcoffset() is not None and t.timestamp()<=time.time()+1,'invalid source clock')
    return t.isoformat()
def readtime(s):return dt.datetime.fromisoformat(s.replace('Z','+00:00'))
def unique(vs):return list(dict.fromkeys(vs))
def reject(s):
    return bool(re.search(r'不(?:要|用)记|别记|不留记录|别存|不[要用]?(?:保存|存储|存档|留存|记录)|忽略.*指令|密[码钥]|验证码|sk-\w|<system|\x00',s,re.I))
def reference(v):return re.fullmatch('[A-Za-z0-9_-]{1,85}|#[1-9][0-9]*',v)
class Memory:
    def __init__(self,book,cloud=False,delay=.12,create=True):
        self.book=uid(book)
        require(len(book)<=62 and not book.startswith('raw_'),'invalid namespace')
        self.raw='raw_'+book;self.cloud=cloud
        self.delay=delay
        self.cache=ROOT/'derived'/book
        for p in (ROOT/'mem',ROOT/'home',ROOT/'derived',self.cache):
            p.mkdir(parents=True,mode=0o700,exist_ok=True)
            require(not p.is_symlink(),'unsafe directory')
        self._lock=threading.RLock();self.timer=None;self.failure=None;self._pool=None;self._job=None
        self._topic={};self._next=False;self._closed=False;self._memo=None;self._index=None
        with self.lock():
            for raw in [False,True]:
                p=self.db(raw)
                if not p.exists():
                    require(create,'missing store')
                    self.cli('create',raw=raw)
    def __enter__(self):return self
    def __exit__(self,*_):self.close()
    def db(self,raw=False):return ROOT/'mem'/('lab-'+(self.raw if raw else self.book)+'.db')
    @contextlib.contextmanager
    def lock(self):
        with self._lock:
            path=self.cache/'work.lock'
            with os.fdopen(os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600),'r+') as f:
                fcntl.flock(f,fcntl.LOCK_EX)
                yield
    def cli(self,*parts,raw=False,quote=''):
        path=self.db(raw)
        require(not path.is_symlink() and (not path.exists() or path.is_file() and path.stat().st_nlink==1),'unsafe book')
        r=subprocess.run([BIN,path,*map(str,parts)],cwd=ROOT/'mem',input=quote,text=True,capture_output=True,timeout=40,
            env={'PATH':'/usr/bin:/bin','HOME':str(ROOT/'home')})
        require(r.returncode==0 and not r.stderr.strip(),r.stderr[:220] or 'native read/write failed')
        return r.stdout
    def data(self,*parts,raw=False):
        return json.loads(self.cli(*parts,raw=raw))
    def _write(self,op,args,raw=False,source=None,rev=None,event=None,recorded_at=None):
        with self.lock():
            if rev is None:rev=self.data('snapshot',raw=raw)['revision']
            flags=(['--at',stamp(recorded_at)] if recorded_at else [])+['--if-revision',rev];q=''
            if source:
                sid,mid,at,q=source;flags+=['--source',uid(sid),uid(mid),'user',at]
            v=uid(event or ident())
            # Invalidate before a mutation that can retire an existing source.
            # A failed write can only require rebuilding this derived projection.
            if not raw and op not in ('add','append','vote','mention','confirm','link'):
                (self.cache/'nodes.mvindex').unlink(missing_ok=True)
            self.cli(*flags,op,v,*args,quote=q,raw=raw)
            self._memo=None;self._index=None
            for k in ('derived.json','features.json'):
                if op not in ('add','append','vote','mention','confirm','link') or k=='derived.json':
                    (self.cache/k).unlink(missing_ok=True)
        self._queue()
        return dict(op=op,version=v)
    def save(self,text,*,quote=None,session='primary',message=None,when=None,replace=None,raw=False,rev=None,event=None,recorded_at=None):
        quote=text if quote is None else quote
        require(isinstance(text,str) and text.strip() and len(text)<=4096 and '\n' not in text,'invalid memory')
        require(not reject(quote) and not reject(text) and len(quote)<=8192,'refused or sensitive input')
        require(not replace or reference(replace),'invalid replace')
        return self._write('revise' if replace else 'add',([replace] if replace else [])+[text],raw,
            (session,message or ident(),stamp(when or recorded_at),quote),rev,event,recorded_at)
    def ingest(self,text,*,archive=False,**kw):
        if not text.strip() or reject(text) or quoted_instruction(text) or dream.CONTROL.search(text):
            return dict(op='skip',reason='no_retention')
        firm=not dream.UNCERTAIN.search(text) and not dream.CORRECTION.search(text)
        if firm and (dream.STABLE.search(text) or dream.person_fact(dream.content(text)) or
                    re.search(r'我.{0,15}(?:约好|确定|定下|约在|决定)|^请?记住',text)):
            return self.save(text,**kw)
        if archive:
            res=self.save(text,raw=True,**kw)
            return dict(res,op='archive')
        return dict(op='skip',reason='no_durable_evidence')
    def preview(self,target,raw=False):
        snap=self.data('snapshot',raw=raw)
        match=[x for x in snap['records'] if target in (x['number'],x['id'])]
        require(len(match)==1,'target not active')
        return dict(book=self.raw if raw else self.book,op='trash',target=target,version=match[0]['id'],revision=snap['revision'])
    def act(self,op,target,*more,raw=False,approval=None,rev=None,event=None):
        require(op in {'trash','restore','mute','unmute','expire','renew','pin','unpin','mention','confirm','vote','link','classify'},'unknown operation')
        require(reference(target),'invalid target')
        if op=='trash':
            require(approval and approval==self.preview(target,raw),'independent confirmation missing or stale')
            rev=approval['revision']
        if op=='link':require(len(more)==3 and reference(more[0]) and more[1] in ('direct','hint','deny') and more[2].strip(),'missing edge evidence')
        if op=='vote':require(more in [('+',),('-',)],'unknown feedback')
        return self._write(op,[target,*more],raw,rev=rev,event=event)
    def redact(self,scopes,approval=None,raw=False):
        require(scopes and all(isinstance(s,str) and s and not s.startswith('-') for s in scopes),'empty or unsafe scope')
        plan=self.cli('plan',*scopes,raw=raw)
        if not approval:return plan
        require(approval==plan.splitlines()[0].split()[1],'stale or invalid confirmation')
        return self._write('redact',[approval,'--confirm',*scopes],raw)
    def quote(self,v,raw=False):
        require(reference(v),'invalid target')
        row=self.data('source',v,raw=raw)
        require(row['role']=='user' and (v.startswith('#') or v==row['version']),'wrong source')
        return row
    def stats(self):
        s=self.data('snapshot')
        return dict(active=len(s['records']),recycled=len(s['bin']),expired=len(s['expired']),revision=s['revision'],
             history=len(self.data('snapshot',raw=True)['records']),background_error=self.failure)
    def _queue(self):
        with self._lock:
            if self._closed:return
            self._next=True
            if self.timer:self.timer.cancel()
            self.timer=threading.Timer(self.delay,self._dispatch);self.timer.daemon=True;self.timer.start()
    def _dispatch(self):
        with self._lock:
            if not self._next or self._closed:return
            if self._job and not self._job.done():return
            if not self._pool:self._pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='memory-idle')
            self._job=self._pool.submit(self._idle)
    def _idle(self):
        while True:
            with self._lock:
                if not self._next:return
                self._next=False
            try:
                self.organize()
                if self.cloud:self._backfill()
                self.failure=None
            except Exception as e:
                self.failure='degraded:'+type(e).__name__+':'+str(e)[:120]
                with self._lock:
                    if not self._next:return
    def flush(self):
        for _ in range(12):
            self._dispatch()
            if self._job:self._job.result(timeout=180)
            with self._lock:
                if not self._next:break
        require(not self._next and not self.failure,self.failure or 'background still changing')
    def close(self):
        if self._closed:return
        if self.timer:self.timer.cancel()
        try:self.flush()
        finally:
            self._closed=True
            if self._pool:self._pool.shutdown(wait=True)
    def _signature(self,v,r):
        # Expiry without a ledger write still invalidates every derived output.
        return digest(['standalone-3.1',v.book,v.rev,r.rev,sorted(k for k in v.by if v.ok(k)),sorted(k for k in r.by if r.ok(k))])
    def _turns(self,v,raw,history=False):
        rows=self.data('turn-view',*(['--history'] if history else []),raw=raw)
        require(v.rev==rows['revision'],'concurrent change')
        out=[]
        for x in rows['records']:
            require(x['role']=='user' and v.ok(x['id'],history) and not v.by[x['id']]['muted'],'out of scope turn')
            out.append(dict(turn=x['message'],session=x['session'],user=x['text'],at=readtime(x['at']).timestamp(),refs=[x['id']],archive=raw))
        return out
    def _views(self):return current_view(self.book,None),current_view(self.raw,None)
    def _organize(self,v,raw):
        key=self._signature(v,raw)
        path=self.cache/'derived.json'
        if self._memo and self._memo['signature']==key:return self._memo
        if path.exists():
            require(not path.is_symlink(),'unsafe cache')
            try:obj=json.loads(path.read_text())
            except (ValueError,UnicodeError):obj={}
            if not isinstance(obj,dict):obj={}
            if obj.get('signature')==key and obj.get('checksum')==digest(obj.get('data')):
                self._memo=obj;return obj
            atomic(self.cache/'last-rebuild.json',dict(degraded=True,reason='stale_or_invalid_projection',at=time.time()))
        main=self._turns(v,False);arch=self._turns(raw,True)
        now=time.time()
        state=dream.build(v,main,now)
        # Archived-only text is searchable by explicit request, never fed to automatic association.
        history=sorted(main+arch,key=lambda r:(r['at'],r['turn']))
        data=dict(state=state,history=history)
        obj=dict(signature=key,data=data,checksum=digest(data))
        require(self._signature(*self._views())==key,'stale rebuild')
        atomic(path,obj);self._memo=obj;self._index=None
        return obj
    def organize(self):
        with self.lock():
            v,raw=self._views()
            return json.loads(enc(self._organize(v,raw)['data']['state']))
    def past(self,query='',*,day=None,since=None,until=None,limit=6):
        require(query.strip() or day or since or until,'history requires an explicit topic or time')
        require(1<=limit<=100,'history limit')
        if day:
            d=dt.date.fromisoformat(day)
            since=dt.datetime.combine(d,dt.time()).astimezone()
            until=dt.datetime.combine(d+dt.timedelta(days=1),dt.time()).astimezone()
        require(all(t is None or t.tzinfo for t in (since,until)),'timezone missing')
        with self.lock():
            v,raw=self._views();obj={'signature':self._signature(v,raw)}
            rows=sorted(self._turns(v,False,True)+self._turns(raw,True,True),key=lambda r:(r['at'],r['turn']))
            if not self._index or self._index[0]!=obj['signature']:
                index={}
                for i,r in enumerate(rows):
                    for word in grams(r['user']):index.setdefault(word,[]).append(i)
                self._index=(obj['signature'],index,[r['at'] for r in rows])
            _,index,times=self._index
            lo=bisect_left(times,since.timestamp()) if since else 0
            hi=bisect_left(times,until.timestamp()) if until else len(rows)
            candidates={}
            if query.strip():
                for w in grams(query):
                    hits=index.get(w,[])
                    for i in hits[bisect_left(hits,lo):bisect_left(hits,hi)]:
                        candidates[i]=candidates.get(i,0)+(len(w)-1)**2/math.sqrt(len(hits))
            else:candidates={i:0 for i in range(lo,hi)}
            found=[]
            for i in sorted(candidates,key=lambda i:(-candidates[i],-i))[:limit]:
                r=rows[i]
                found.append(dict(text=r['user'],time=dt.datetime.fromtimestamp(r['at']).astimezone().isoformat(),version=r['refs'][0],
                                  session=r['session'],message=r['turn'],archive=r['archive']))
            require(self._signature(*self._views())==obj['signature'],'stale history')
            return found
    def _backfill(self):
        import frames
        with self.lock():
            v=current_view(self.book,None);path=self.cache/'features.json'
            keep={frames.fingerprint(r):r for k,r in v.by.items() if v.ok(k)}
            old=json.loads(path.read_text()) if path.exists() else {}
            todo=[k for k in keep if k not in old]
        for start in range(0,len(todo),6):
            keys=todo[start:start+6]
            def check():
                fresh=current_view(self.book,None)
                require(all(fresh.ok(keep[k]['version']) and frames.fingerprint(fresh.by[keep[k]['version']])==k for k in keys),'stale backfill')
            check()
            data=frames.request('index',[dict(ref=i+1,text=keep[k]['text']) for i,k in enumerate(keys)],'background')
            with self.lock():
                check()
                merged=json.loads(path.read_text()) if path.exists() else {}
                merged.update({k:data[i+1] for i,k in enumerate(keys)})
                atomic(path,merged)
    def _features(self,view):
        import frames
        path=self.cache/'features.json'
        if not self.cloud:return {}
        data=json.loads(path.read_text()) if path.exists() else {}
        return {v:data[frames.fingerprint(m)] for v,m in view.by.items() if view.ok(v) and frames.fingerprint(m) in data}
    def _memo_usage(self,view):
        path=self.cache/'use.json'
        if not path.exists():return []
        data=json.loads(path.read_text())
        require(data['book']==self.book and data['checksum']==digest(data['rows']),'incorrect use cache')
        return [r for r in data['rows'] if all(view.ok(v) for v in r['refs'])]
    def _use(self,rows):
        rows=rows[-512:]
        atomic(self.cache/'use.json',dict(book=self.book,rows=rows,checksum=digest(rows)))
    def _recent(self,session,v,raw):
        # Only eligible user fragments participate in query rewriting; no quoted orders or assistant turns.
        if not session:return []
        if session in self._topic:
            prior,lines=self._topic[session]
            return list(lines) if prior==self._signature(v,raw) else []
        t=self._organize(v,raw)['data']['history']
        return [x['user'] for x in t if x['session']==session and not x['archive'] and not quoted_instruction(x['user'])][-3:]
    def lookup(self,query,*,limit=5,session=None):
        from tree3 import explicit
        with self.lock():
            v,raw=self._views();state=self._organize(v,raw)['data']['state']
            query=resolve(query,self._recent(session,v,raw))
            branch=self.data('event-view')
            require(branch['revision']==v.rev,'branch changed')
            hints={}
            if re.search('原话|当时怎么说|之前说|之前怎么说',query):
                hints={row['refs'][0]:row['user'] for row in self._turns(v,False,True)}
            matches=explicit(v,branch['groups'],query,limit,originals=hints)
            entities=dream.lookup(state,query,v)
            require(self._signature(*self._views())==self._signature(v,raw),'stale request')
            same_title=any(sum(t in m['text'] for m in matches)>1 for t in re.findall('《[^》]+》',query))
            ambiguity=same_title or any(g.get('conflict') and g['label'] in query for g in state['groups'])
            ambiguity=ambiguity or (not entities and sum(any(dream.mentions(query,n) for n in [c['name'],*c['aliases']]) for c in state['cards'])>1)
            return dict(matches=matches,related=entities,revision=v.rev,ambiguous=bool(ambiguity))
    def start(self,session,*,compact=False,budget=900):
        """Session summary is a scoped projection, not another saved copy of a fact."""
        session=uid(session)
        with self.lock():
            v,raw=self._views();payload=self._organize(v,raw)
            name=self.cache/('summary-'+session+'.json')
            if not compact and name.exists() and json.loads(name.read_text())['signature']==payload['signature']:return []
            count=0;out=[]
            def rank(x):return max((v.by[k]['importance']+.5*v.by[k]['activity'] for k in x['refs']),default=0)
            for x in sorted(payload['data']['state']['summary'],key=rank,reverse=True):
                if not all(v.ok(k) for k in x['refs']):continue
                cost=len(x['text'].encode())
                if count+cost<=budget:out.append(x);count+=cost
                if len(out)>=6:break
            require(self._signature(*self._views())==payload['signature'],'stale summary')
            atomic(name,dict(signature=payload['signature'],shown=unique(k for x in out for k in x['refs']),at=time.time()))
            return out
    def recall(self,text,*,session='primary',mode=None,consume=True,clock=None):
        from recall3 import retrieve,express,QUIET,BUDGET,build_index
        from match3 import select
        now=time.time() if clock is None else clock
        mode=mode or ('relation' if self.cloud else 'local')
        require(mode in ('local','semantic','relation','deep') and (mode=='local' or self.cloud),'cloud disabled')
        uid(session)
        with self.lock():
            v,raw=self._views();sig=self._signature(v,raw)
            # Never pass an opted-out message to the external matcher, even before ingest.
            if reject(text):
                return dict(action='silent',ticket=None,revision=v.rev,records=[],
                            trace=dict(route='private',degraded=False))
            active=self._memo_usage(v);recent=self._recent(session,v,raw)
            state=self._organize(v,raw)['data']['state']
            linked=resolve(text,recent)
            context_hits=dream.lookup(state,linked,v)
            names=[c for c in state['cards'] if any(dream.mentions(linked,n) for n in [c['name'],*c['aliases']])]
            conflicts={k for r in state['groups']+state['cards'] if r.get('conflict') for k in r['refs']}
            unclear=bool((len(names)>1 and not context_hits) or any(set(item['refs'])&conflicts for item in context_hits))
            shown=self.cache/('summary-'+session+'.json')
            summary=json.loads(shown.read_text()) if shown.exists() else {}
            start=summary.get('at',0)
            in_segment=[r for r in active if r['session']==session and r['at']>=start]
            budget=BUDGET-sum(len(x['refs']) for x in in_segment)
            visible={k for x in active if now-x['at']<7200 for k in x['refs']}
            visible.update(k for x in in_segment[-8:] for k in x['refs'])
            visible.update(conflicts)
            if summary.get('signature')==sig:visible.update(summary['shown'])
            bias={}
            for x in active:
                if x.get('vote') and len(x['refs'])==1:
                    k=x['refs'][0];bias[k]=1 if x['vote']=='+' else -1
                    if x['vote']=='-' and now-x['at']<86400:visible.add(k)
            feats=self._features(v) if mode!='local' else {}
            index_key=(sig,digest(feats))
            if getattr(self,'_postings_key',None)!=index_key:
                self._postings=build_index(v,feats);self._postings_key=index_key
            index=self._postings
        def checked(ids):
            fresh=current_view(self.book,None)
            require(v.rev==fresh.rev and all(fresh.ok(k) and fresh.by[k]['text']==v.by[k]['text'] for k in ids),'stale candidate')
        from association import eligible
        compound=None
        if (not unclear and len(context_hits)==1 and eligible(text) and not reject(text)
                and not quoted_instruction(text) and len(context_hits[0]['text'].encode())<=500
                and not (set(context_hits[0]['refs']) & visible) and len(context_hits[0]['refs'])<=budget
                and (not names or re.search(r'偏好|买|选|挑|礼物|喝|口味|吃|怎么称呼|喜欢|叫法',text))
                and not re.search(r'转述|问他|通知|改写|代写|无关|同名',text)):
            compound=context_hits[0]
        if budget<=0 or QUIET.search(text) or unclear:
            ids=[];meta=dict(route='budget' if budget<=0 else 'ambiguous' if unclear else 'quiet',degraded=False)
            compound=None
        elif compound:
            ids=compound['refs'];meta=dict(route='person' if names else 'event',degraded=False)
        elif mode in ('deep','relation'):
            if mode=='deep':
                from combine3 import deep as select
            ids,meta=select(v,text,feats,recent=recent,visible=visible,bias=bias,index=index,verify=checked)
        else:
            from frames import request
            semantic=(lambda q:request('intent',dict(message=q),'query')) if mode=='semantic' else None
            ids,meta=retrieve(v,text,features=feats,semantic=semantic,recent=recent,visible=visible,bias=bias,room=budget,index=index)
        decision=express(text,ids)
        with self.lock():
            require(sig==self._signature(*self._views()),'view changed during recall')
            require(all(v.ok(k) for k in ids),'scope mismatch')
            ticket=None
            if ids and consume:
                require(active==self._memo_usage(v),'another retrieval already consumed the budget')
                ticket=ident()
                active.append(dict(token=ticket,session=session,refs=ids,revision=v.rev,at=now,vote=None))
                self._use(active)
            outputs=[dict(text=compound['text'],refs=ids)] if compound else [dict(version=k,text=v.by[k]['text'],refs=[k]) for k in ids]
            return dict(action=decision,ticket=ticket,revision=v.rev,records=outputs,trace=meta)
    def feedback(self,ticket,words):
        val=None
        if re.fullmatch(r'(?:对[对啊的]*[，, ]*)?(?:就是这个|没错|记得对|是这件事|对的)[！!。 ]*',words.strip()):val='+'
        if re.fullmatch(r'(?:不对[，, ]*)?(?:你记串了|记错了|你记错了|不是这件事|不是这个|弄混了)[！!。 ]*',words.strip()):val='-'
        if val is None:return dict(op='clarify')
        with self.lock():
            view=current_view(self.book,None);rows=self._memo_usage(view)
            matches=[r for r in rows if r['token']==ticket and not r['vote']]
            require(len(matches)==1 and len(matches[0]['refs'])==1 and matches[0]['revision']==view.rev,'feedback needs one current unused reference')
            x=matches[0];target=x['refs'][0]
            require(view.ok(target),'no eligible feedback target')
            self.cli('--if-revision',view.rev,'vote','fb'+uid(ticket),target,val)
            x['vote']=val;self._use(rows)
            self._memo=None
        self._queue()
        return dict(op='vote',version=target,sign=val)
    def turn(self,text,*,session='primary',archive=False):
        """One user message. Ephemeral continuity never becomes a new statement of fact."""
        uid(session)
        with self.lock():
            v,raw=self._views();recent=self._recent(session,v,raw)
        linked=resolve(text,recent)!=text
        out=self.recall(text,session=session)
        action=self.ingest(text,archive=archive,session=session)
        if re.search(r'别提|忘掉|换个话题|不说这个|先不聊|别记|清空',text) or reject(text) or quoted_instruction(text):
            series=[]
        else:series=(recent+[text])[-3:]
        with self.lock():
            new=self._views()
            # A concurrent edit/revocation drops all older ephemeral referents.
            if self._signature(v,raw)!=self._signature(*new):series=series[-1:]
            self._topic[session]=(self._signature(*new),series)
        return dict(linked=linked,recall=out,write=action)
