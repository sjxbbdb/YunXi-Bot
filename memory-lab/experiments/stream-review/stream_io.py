"""Private pipes for an isolated AppKit window and a single signed stream client."""
from pathlib import Path
import json,queue,threading,subprocess,os,time,re,unicodedata
from context import require,Stale,atomic,digest,enc
from graph_bench import G,MODEL,now
from stream_decoder import ReplyDecoder
ROOT=G.parent

class Pipe:
    def __init__(self,*command):
        self.lock=threading.Lock()
        self.queues={}
        self.p=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        self.ready=queue.Queue()
        self.reader=threading.Thread(target=self.read,daemon=True)
        self.reader.start()
        try:
            # The user controls authorization in the native dialog. EOF and
            # refusal resolve this wait via read(); never auto-open another dialog.
            r=self.ready.get(timeout=None if '--stream' in command else 30)
            require(r.get('ready') or r.get('event')=='ready','helper unavailable')
        except (Exception,KeyboardInterrupt):
            self.close()
            raise
    def read(self):
        try:
            for line in self.p.stdout:
                z=json.loads(line)
                if 'ready' in z or z.get('event')=='ready':self.ready.put(z);continue
                with self.lock:q=self.queues.get(z.get('id'))
                if q is not None:q.put(z)
        finally:
            self.ready.put({})
            with self.lock:
                for q in self.queues.values():q.put({'event':'closed'})
    def register(self,id):
        with self.lock:
            require(id not in self.queues and self.p.poll() is None,'inactive channel')
            self.queues[id]=queue.Queue()
    def release(self,id):
        with self.lock:self.queues.pop(id,None)
    def send(self,**z):
        msg=(enc(z)+'\n').encode()
        with self.lock:
            self.p.stdin.write(msg);self.p.stdin.flush()
    def get(self,id,timeout=80):
        try:msg=self.queues[id].get(timeout=timeout)
        except queue.Empty:raise Stale('missing receipt')
        require(msg.get('id')==id and msg['event']!='closed','closed channel')
        return msg
    def close(self):
        if self.p.stdin:
            try:self.p.stdin.close()
            except OSError:pass
        try:self.p.wait(timeout=3)
        except subprocess.TimeoutExpired:self.p.terminate();self.p.wait(timeout=5)
        self.reader.join(2)
        self.p.stdout.close()
    def __enter__(self):return self
    def __exit__(self,*exc):self.close()

def visible(text):
    return any(not ch.isspace() and unicodedata.category(ch)[0] not in 'CM' for ch in text)

class Turn:
    def __init__(self,wire,ui,lane,run,slot,*,output=True):
        self.wire=wire; self.ui=ui; self.lane=lane; self.id=run+'-'+slot
        self.run=run; self.slot=slot; self.events=[]; self.out=output
        self.timeline={}; self.frames=[]; self.text=''; self.attempts=[]
        self.verify=None
    def paint(self,op,text=''):
        self.ui.send(op=op,lane=self.lane,id=self.id,text=text)
    def display_time(self,event):
        x=self.ui.get(self.id,10)
        require(x['event']==event,'display order')
        return x['ms']
    def start(self,text):
        self.ui.register(self.id)
        self.paint('send',text)
        self.origin=self.display_time('sent')
        require(-1<=now()-self.origin<=3000,'clock bases do not match')
    def show(self,partial):
        if not visible(partial) or partial==self.text:return
        require(partial.startswith(self.text),'partial reply changed')
        if not self.frames:
            self.timeline['ready_ms']=now()-self.origin
            # Check the live source version at first disclosure. Frozen books
            # must then stay byte-identical for every subsequent fragment.
            if self.verify:self.verify()
        self.unchanged()
        at=now()-self.origin
        self.paint('partial',partial)
        self.frames.append([round(at,3),len(partial)])
        self.text=partial
        if len(self.frames)==1:self.timeline['first_ms']=self.display_time('first')-self.origin
    def finish(self,answer):
        require(self.text==answer and self.frames,'unrendered text')
        self.unchanged()
        self.paint('commit',answer)
        t=self.timeline
        t['complete_ms']=self.display_time('complete')-self.origin
        t['text_ms']=self.frames[-1][0]
        t['early']=t['first_ms']<t['model_done_ms']
        t['frames']=len(self.frames);t['chars']=len(answer)
        require(0<=t['first_delta_ms']<=t['ready_ms']<=t['first_ms']<=t['complete_ms']
                and t['model_done_ms']<=t['complete_ms'],'bad timestamps')
        return {k:round(v,3) if isinstance(v,float) else v for k,v in t.items()}
    def __call__(self,job,policy,data,check):
        require([e['job'] for e in self.events]+[job] in (['review'],['reply'],['review','reply']),'budget exceeded')
        req=dict(model=MODEL,instructions=policy,input='请仅输出 JSON。\n'+enc(data),store=False,
                 max_output_tokens=720,reasoning={'effort':'low'},text={'format':{'type':'json_object'}})
        require(len(req['input'])<7200 and not re.search('sk-proj-|/Users/|<system-reminder>',req['input']),'unsafe payload')
        streaming=job=='reply'
        key=digest(req)
        wirekey=digest(dict(req,stream=True)) if streaming else key
        path=G/'receipts'/self.run/(self.slot+'-'+job+'.json')
        if self.out:require(not path.exists() and os.environ.get('SYNTHETIC_RUN')=='1','sealed transport')
        e=dict(job=job,key=key,wire_key=wirekey,via='live' if self.out else 'simulation',stream=streaming,t=now()-self.origin)
        self.events.append(e)
        start=now()
        try:
            for attempt in range(2):
                dec=ReplyDecoder(bool(data.get('evidence'))) if streaming else None
                rid=self.id+'-'+job+'-'+str(attempt)
                events=[]
                self.wire.register(rid)
                request_start=now()
                try:
                    self.wire.send(id=rid,lane=self.lane,stream=streaming,request=req)
                    while True:
                        msg=self.wire.get(rid)
                        if msg['event']=='end':break
                        require(streaming and msg['event']=='delta' and msg['seq']==len(events)+1,'bad sequence')
                        if not events:self.timeline['first_delta_ms']=msg['at']-self.origin
                        events.append([msg['at']-self.origin,msg['delta']])
                        self.show(dec.feed(msg['delta']))
                finally:self.wire.release(rid)
                body=msg.get('body',{});status=msg.get('status')
                if not attempt and not events and not msg.get('blocked') and not body.get('usage') and (
                        status in (500,502,503,504) or status is None and msg.get('failure') in ('network','timeout')):
                    self.attempts.append(dict(job=job,key=wirekey,ms=now()-request_start,status=status,
                        failure=msg.get('failure','upstream'),t=request_start-self.origin))
                    time.sleep(.4)
                    continue
                e.update(status=status,usage=body.get('usage',{}),timing=msg.get('timing',{}))
                require(not msg.get('blocked') and status==200 and body.get('status')=='completed' and
                        body.get('model')==MODEL,'provider failure')
                final=''.join(c['text'] for m in body['output'] for c in m.get('content',[]) if c['type']=='output_text')
                if streaming:
                    self.timeline['model_done_ms']=msg['timing']['completed_at']-self.origin
                    require(events and len(events)==msg['timing']['fragments'],'fragment loss')
                    obj=check(dec.finish(final))
                else:obj=check(json.loads(final))
                if self.out:atomic(path,dict(key=key,wire_key=wirekey,obj=obj,deltas=events))
                return obj
            raise Stale('transport unavailable')
        finally:e['ms']=now()-start
