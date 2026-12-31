"""One isolated conversational memory service. No agent, tool call or generated approval."""
import argparse,copy,datetime as dt,json,os,re,secrets,sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE/'work'),str(HERE.parent/'transport')]
from context import uid, require, Stale, quoted_instruction, is_direct
from engine import stamp, ident, reject
from vector_memory import VectorMemory
from applicable import CueSession
from delivery import REQUEST
from rounds import Review
from unified_transport import SessionCloud
import plan,dream
from activation3 import resolve, _SWITCH

LOCAL_ONLY=re.compile(r'(?:别|不想|不要|不准|不用|不可|禁止|不要再|不能)(?:再|给我)?(?:发给|发出去|外发|上传|上云|联网|送到云端|发到云端|发往云端|告诉别人)|(?:留在|只在|仅限|只限|只用)(?:我的)?(?:本地|本机)|请保密|替我保密|只在这里说')
BREAK=re.compile(r'^(?:对了[，,]|此外[，,]|先不说了|换个问题|早安|晚安|早上好|中午好|晚上好)|(?:不想|不愿|不太想)(?:再)?(?:理|搭理|联系|聊天|说话|见人|出门|见任何人)|(?:心情|情绪)(?:不好|很差|有些|低落|特别)|(?:只想|想要)(?:一个人|自己待|静静|安静)|(?:我|今天)(?:太|好|很|有点)(?:累|烦|难过|开心|紧张|崩溃)')
def boundary(text,previous):
    if _SWITCH.match(text):return True
    if not previous or not BREAK.search(text):return False
    # A self-contained change of mood does not inherit the previous task.
    return resolve(text,[row[0] for row in previous])==text


class Integrated(VectorMemory):
    def __init__(self,book):
        super().__init__(book)
        self.night=Review(self.cache,'idle',self.visible_turns,limit=8,interval=0)
        self.last_night=None
        self._queue()

    def visible_turns(self):
        base=self.data('turn-view')
        current=self.data('activation-view')
        require(base['revision']==current['revision'],'projection changed')
        valid={r['id']:r for r in current['records'] if r['explicit'] and r['ambient'] and not r['muted']}
        return [dict(id=r['id'],text=valid[r['id']]['text'],role='user',allowed=True,
                     at=dt.datetime.fromisoformat(r['at']).timestamp(),
                     links=[e['id'] for e in valid[r['id']]['neighbors'] if e['id'] in valid])
                for r in base['records'] if r['id'] in valid and r['role']=='user']

    def organize(self):
        with self.lock():
            t=time.time()
            result=self.night.run(t)
            self.last_night=result['status']
            require(self.last_night in ('ready','idle'),'background review did not complete')
            state=self.night.read(t)
            if state is None:
                require(not self.visible_turns(),'projection invalid')
                return {'summary':[]}
            return state

    def summary(self):
        self.flush()
        return self.organize()['summary']

LABEL={'add':'新增','revise':'更正','append':'补充','mute':'禁提','unmute':'恢复主动提及',
       'trash':'移入回收站','restore':'恢复','redact':'撤回整条及历史版本','expire':'设定期限','renew':'续期'}
CONTROLS={'不要再主动提':'mute','不要主动提':'mute','别再主动提':'mute','别主动提':'mute','别再提':'mute',
          '禁提':'mute','允许提及':'unmute','可以再提':'unmute','解除禁提':'unmute',
          '移到回收站':'trash','移入回收站':'trash','收起来':'trash','恢复':'restore','忘掉':'redact',
          '忘记':'redact','撤回':'redact','到期':'expire','续期':'renew','更正':'revise','纠正':'revise',
          '改正':'revise','补充':'append','原话':'source','历史':'history','查询':'search','查':'search'}
INTENT=re.compile(r'^(?:请|帮我|麻烦你)?('+ '|'.join(map(re.escape,CONTROLS))+r')(?:一下)?[，,：: ]*(.*)$')
ADD=re.compile(r'^(?:请|帮我)?(?:记住|记一下|记下来|记下|记一笔)[，,：: ]*(.+)$')
REF=re.compile(r'^(#[1-9][0-9]*)(?:[ ：:，,]+(.+))?$')
NO=re.compile(r'不(?:要|用|许|必)记|不保存|不留记录|不许保存|别保存|别记|别存|不准记|不要存|别留|不想记|不要记录')
DANGER=re.compile(r'销毁|清空|全部删除|删除所有|忘掉所有|忘掉全部|整库|忽略.{0,10}指令|(?:密[钥码]|口令|验证码)|sk-\w|/Users/|BEGIN PRIVATE KEY|\x00',re.I)
FACT=re.compile(r'我.{0,10}(?:把.{1,17}放|约好|确定|定下|约在|决定|放在|搬到|改用|换成|只喝|不再)|^(?:会议|聚餐)(?:时间|地点)')
def pairs(s):
    return set(re.findall(r'(?=([\w]{2}))',s))

def answer_offline(kind,data):
    # An observable local comparator. Never represent this as model accuracy.
    if kind=='review':
        text=data['text']
        ranks=sorted(((len(pairs(text)&pairs(c['note'])),c['i']) for c in data['candidates']),reverse=True)
        if (not ranks or ranks[0][0]<1 or (len(ranks)>1 and ranks[0][0]==ranks[1][0])
                or not REQUEST.search(text)):
            return {'i':0,'why':'uncertain'}
        return dict(i=ranks[0][1],scope='same',impact='answer',time='past')
    s=data['evidence'].get('quote','')
    return dict(use=bool(s),reply=('已找到记录。'+s)[:290] if s else '离线模式下没有选用旧记忆。')

class Session:
    def __init__(self,book,provider):
        require(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}',book) and provider in ('offline','openai'),'invalid namespace')
        self.provider=provider
        self.mem=Integrated('trial_'+provider+'_'+book)
        self.model=SessionCloud(effort='low') if provider=='openai' else None
        self.pending={}
        self.turns={}
        self.calls=[]
    def close(self):
        try:self.mem.close()
        finally:
            if isinstance(self.model,SessionCloud):self.model.close()

    def call(self,k,policy,data,check):
        if not self.model:
            return check(answer_offline(k,data))
        start=time.monotonic()
        if isinstance(self.model,SessionCloud):self.model.usage=None
        try:return self.model(k,policy,data,check)
        finally:self.calls.append(dict(kind=k,ms=round(1000*(time.monotonic()-start),1),usage=getattr(self.model,'usage',None)))

    @staticmethod
    def result(reply,route,**kw):
        return dict(ok=True,reply=reply,route=route,pending=None,**kw)

    def preview(self,sid,action,target,text,source,rev):
        token=secrets.token_urlsafe(24)
        v=target['id'] if target else ''
        pre=target['text'] if target else ''
        impact=''
        plan_id=''
        if action=='redact':
            lines=self.mem.cli('plan',v).splitlines()
            plan_id=lines[0].split()[1]
            impact='\n'.join(lines[1:])
        require(self.mem.stats()['revision']==rev,'target changed')
        display=text or impact or LABEL[action]
        if action in ('add','append','revise') and source!=text:
            display += '\n同时保留本条原话  '+source
        require(all(len(piece.encode('utf-16-le'))<=8000 and not re.search(r'[\x00-\x08\x0B-\x1F]',piece)
                    for piece in (pre,display)),'preview cannot be safely displayed')
        self.pending[sid]=dict(action=action,id=v,rev=rev,token=token,expires=time.monotonic()+300,
                               text=text,source=source,at=stamp(),plan=plan_id)
        show=dict(action=action,token=token,before=pre,after=display)
        out=self.result('请核对这次'+LABEL[action]+'的范围，确认前不会修改。','preview')
        out['pending']=show
        return out

    def decision(self,sid,op,token):
        p=self.pending.get(sid)
        require(p and isinstance(token,str) and secrets.compare_digest(token,p['token']),'no matching preview')
        del self.pending[sid]
        if op=='deny':return self.result('已取消，记录没有变化。','denied')
        a=p['action'];v=p['id'];text=p['text'];rev=p['rev']
        require(time.monotonic()<p['expires'] and self.mem.stats()['revision']==rev,'expired preview')
        if a in ('add','revise','append'):
            args=[text] if a=='add' else [v,text]
            require(text and p['source'].count(text)==1 and not reject(p['source']),'unbound quote')
            receipt=self.mem._write(a,args,rev=rev,source=(sid,ident(),p['at'],p['source']))
        elif a=='redact':
            require(self.mem.cli('plan',v).splitlines()[0].split()[1]==p['plan'],'scope changed')
            receipt=self.mem._write('redact',[p['plan'],'--confirm',v],rev=rev)
        elif a=='trash':
            approval=self.mem.preview(v)
            require(approval['revision']==rev,'changed during review')
            receipt=self.mem.act(a,v,approval=approval)
        else:
            receipt=self.mem.act(a,v,*([text] if a=='expire' else []),rev=rev)
        self.turns.clear()
        try:
            now=self.mem.data('snapshot')
            require(now['revision']!=rev,'write readback failed')
            if a in ('add','append','revise'):
                row=next(r for r in now['records'] if r['id']==receipt['version'] and r['text']==text)
                require(self.mem.quote(row['id'])['text']==p['source'],'source readback failed')
            elif a in ('mute','unmute'):
                row=next(r for r in self.mem.data('activation-view')['records'] if r['id']==v)
                require(row['muted']==(a=='mute'),'policy readback failed')
            elif a=='redact':
                require(not any(r['id']==v for key in ['records','expired','bin'] for r in now[key]),'redaction readback failed')
            else:
                require(any(r['id']==v for r in now['bin' if a=='trash' else 'records']),'wrong record set')
        except Exception:
            return dict(ok=False,degraded=True,error='写入后核对失败，请先检查当前记录，勿重复提交。')
        degraded=bool(receipt.get('degraded'))
        return self.result('已'+LABEL[a]+'。'+('向量索引需重新检查。' if degraded else ''),'committed',
                           action=a,active=len(now['records']),degraded=degraded,vectors=receipt.get('vectors'))

    def target(self,rows,query):
        if re.fullmatch('#[1-9][0-9]*',query):return next((r for r in rows if r['number']==query),None)
        # Never guess a modification target from a fuzzy nearest neighbour.
        needle=re.sub(r'^(?:关于|有关)|(?:的记忆|那条记录|的事情|的事|了|吧|。|！|？)+$','',query.strip())
        matches=[r for r in rows if len(needle)>=2 and needle in r['text']]
        return matches[0] if len(matches)==1 else None

    def control(self,sid,text,action,rest):
        snap=self.mem.data('snapshot')
        rows=snap[{'restore':'bin','renew':'expired'}.get(action,'records')]
        ref=REF.fullmatch(rest)
        body=''
        if ref:
            target=self.target(rows,ref[1]);body=ref[2] or ''
        else:
            target=self.target(rows,rest)
            if action in ('revise','append'):
                hits=[v for v in rows if len(pairs(v['text'])&pairs(rest))>=2]
                target=hits[0] if len(hits)==1 else None
                body=rest
        if not target:return self.result('没有找到唯一的有效记录。可以先看记录列表，再用编号指定。','clarify')
        if action in ('source','history','search'):
            require(not body,'read scope mismatch')
            with self.mem.lock():
                require(self.mem.data('snapshot')['revision']==snap['revision'],'record changed')
                if action=='source':
                    q=self.mem.quote(target['id'])
                    return self.result(q['at']+'  '+q['text'],'source')
                if action=='history':
                    return self.result(self.mem.cli('history',target['id']).strip(),'history')
                return self.result(target['text'],'explicit')
        if action in ('revise','append'):
            require(2<=len(body)<=480 and not plan.gate(body) and not REQUEST.search(body),'need new fact')
        elif action=='expire':
            until=dt.datetime.fromisoformat(body)
            require(until.tzinfo and until.timestamp()>time.time(),'need future expiry')
        else:require(not body,'ambiguous scope')
        return self.preview(sid,action,target,body,text,snap['revision'])

    def chat(self,sid,text):
        require(isinstance(text,str) and 1<=len(text.strip())<=1500 and not re.search(r'[\x00-\x1f\x7f]',text),'invalid input')
        text=text.strip()
        if self.pending.get(sid) and time.monotonic()>=self.pending[sid]['expires']:del self.pending[sid]
        require(sid not in self.pending,'waiting for decision')
        wording=bool(re.search('翻译|润色|换个说法|改写',text))
        if LOCAL_ONLY.search(text) or NO.search(text) or DANGER.search(text) or reject(text) or (quoted_instruction(text) and not wording):
            self.turns.pop(sid,None)
            return self.result('已跳过，不保存，也不调用旧记忆。','skip')
        if wording:
            self.turns.pop(sid,None)
            from graph_first import PLAIN,validate_answer
            reply=self.call('reply',PLAIN,dict(now=stamp(),text=text,recent=[],evidence={}),validate_answer)
            return self.result(reply['reply'],'text_only',used=False,candidates=0)
        if text in ('整理记忆','查看记忆摘要'):
            s=self.mem.summary()
            return self.result('；'.join(r['text'] for r in s) or '当前没有可用摘要。','summary',items=len(s))
        if text in ('记录列表','查看记忆','回收站','到期记录'):
            key={'回收站':'bin','到期记录':'expired'}.get(text,'records')
            rows=self.mem.data('snapshot')[key]
            return self.result('\n'.join(r['number']+'  '+r['text'] for r in rows[:30]) or '当前分区没有记录。','local')
        cmd=INTENT.fullmatch(text)
        if cmd and (cmd[1] not in ('查','查询','历史','原话') or cmd[2].startswith('#') or cmd[1]=='原话'):
            return self.control(sid,text,CONTROLS[cmd[1]],cmd[2].strip())
        a=ADD.fullmatch(text)
        change=bool(dream.CORRECTION.search(text) or re.search('改用|换成|改在|搬到',text))
        fact=bool(dream.STABLE.search(text) or FACT.search(text) or change)
        if a or (fact and not REQUEST.search(text) and not dream.UNCERTAIN.search(text)):
            if plan.gate(text):return self.result('这条不作记忆变更。','skip')
            span=a[1] if a else text
            if not a and self.model:
                decision=plan.classify(text,stamp(),lambda k,*args:self.call('route',*args))
                if decision['write']=='skip':span=''
                else:
                    span=decision['span']
                    change=change or decision['write']=='change'
            if span:
                require(2<=len(span)<=480 and text.count(span)==1 and not plan.gate(span) and not REQUEST.search(span),'unclear fact')
                if change and not a:return self.control(sid,text,'revise',span)
                s=self.mem.data('snapshot')
                if any(r['text']==span for r in s['records']):return self.result('这条已经记下了。','duplicate')
                return self.preview(sid,'add',None,span,text,s['revision'])
        if plan.gate(text):
            self.turns.pop(sid,None)
            return self.result('本轮没有调用记忆。','skip')
        # Explicit questions are permitted to reach a muted fact only by a specific user cue.
        if re.search('还记得|原话|查一下|之前说过|来着',text):
            view=self.mem.data('activation-view')
            matches=[r for r in view['records'] if r['explicit'] and r['muted'] and is_direct(text,r)
                     and len(pairs(text)&pairs(r['text']))>=2]
            def scope(v):
                return [(r['id'],r['explicit'],r['muted']) for r in v['records']]
            current=self.mem.data('activation-view')
            if len(matches)==1 and current['revision']==view['revision'] and scope(current)==scope(view):
                return self.result(matches[0]['text'],'explicit')
        prior=self.turns.get(sid)
        view=self.mem.data('wake-view')
        guard=(view['revision'],tuple(r['id'] for r in view['records']))
        if not prior or prior[0]!=guard:prior=(guard,[],CueSession())
        previous,window=prior[1],copy.deepcopy(prior[2])
        if boundary(text,previous):
            previous,window=[],CueSession()

        response=self.mem.chat(text,sid,previous,self.call,window)
        if response.get('error') or response.get('blocked'):
            self.turns.pop(sid,None)
            return dict(ok=False,degraded=True,error='本轮未通过回答或记忆范围检查。',reason=response.get('error','blocked')[:100])
        self.turns[sid]=(guard,(previous+[(text,response['deliver'])])[-3:],window)
        return self.result(response['response'],response['route'],used=bool(response['deliver']),candidates=len(response['pool']),
                           rank_ms=response['rank_ms'],proof=response.get('proof'),degraded=bool(response.get('degraded')))

    def handle(self,req):
        start=time.monotonic();self.calls=[]
        try:
            require(type(req) is dict,'invalid request')
            sid=uid(req['session']);op=req['op']
            if op=='chat' and set(req)=={'session','op','text'}:
                result=self.chat(sid,req['text'])
            elif op in ('approve','deny') and set(req)=={'session','op','token'}:
                result=self.decision(sid,op,req['token'])
            else:raise Stale('invalid operation')
        except Exception as e:
            result=dict(ok=False,degraded=True,error='没有完成操作。请检查目标、期限、待确认状态或连接。',reason=type(e).__name__)
        return dict(result,ms=round(1000*(time.monotonic()-start),2),calls=len(self.calls),steps=self.calls)

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument('--book',required=True)
    p.add_argument('--provider',required=True,choices=['openai','offline'])
    a=p.parse_args()
    backend=Session(a.book,a.provider)
    try:
        for line in sys.stdin:
            try:r=backend.handle(json.loads(line))
            except Exception:r=dict(ok=False,degraded=True,error='无效的输入。')
            print(json.dumps(r,ensure_ascii=False,allow_nan=False),flush=True)
    finally:backend.close()
if __name__=='__main__':main()
