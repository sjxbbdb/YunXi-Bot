"""Standalone memory projections."""
import json, os, re, hashlib, subprocess, uuid, time
from dataclasses import dataclass
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def enc(o): return json.dumps(o,ensure_ascii=False,separators=(',',':'),sort_keys=True)
def digest(o): return hashlib.sha256(enc(o).encode()).hexdigest()
class Stale(RuntimeError): pass
def require(condition,msg):
    if not condition:raise Stale(msg)
def segment(start,end,dependencies):
    return dict(start=start,end=end,depends=sorted(set(dependencies)))
def atomic(file,data):
    tmp=file.with_suffix('.'+uuid.uuid4().hex)
    with tmp.open('x') as h:
        h.write(enc(data)); h.flush(); os.fsync(h.fileno())
    os.replace(tmp,file)
def uid(s):
    require(isinstance(s,str) and re.fullmatch('[A-Za-z0-9_-]{1,90}',s),'invalid namespace')
    return s

class View:
    def __init__(self,items,revision=None,book='test'):
        self.by={r['version']:r for r in items}
        self.rev=revision or digest(items)
        self.book=book
    def ok(self,v,direct=False):
        r=self.by.get(v)
        return bool(r and r['explicit'] and (direct or r['ambient']))
    def ticket(self,versions):
        return dict(book=self.book,revision=self.rev,
          deps={v:digest({k:x for k,x in self.by.get(v,{}).items() if k not in ('activity','importance','neighbors','categories','summaries')}) for v in sorted(set(versions))})
def validate_ticket(ticket,view):
    require(all(v in view.by and view.by[v]['explicit'] for v in ticket['deps'])
        and view.ticket(ticket['deps'])==ticket,'stale or revoked context')
def current_view(book,wanted):
    db=ROOT/'mem'/('lab-'+uid(book)+'.db')
    if not db.exists():return View([],'empty',book)
    require(db.is_file() and not db.is_symlink(),'invalid book')
    def cli(*args):
        r=subprocess.run([ROOT/'rust/release/memory-net',db,*args],capture_output=True,timeout=10,cwd=ROOT/'mem',
          env={'HOME':str(ROOT/'home'),'PATH':'/usr/bin:/bin'},text=True)
        require(not r.returncode and not r.stderr.strip(),'book unavailable')
        return r.stdout
    data=json.loads(cli('activation-view'))
    eligible=[]
    for rec in data['records']:
        if wanted is not None and rec['id'] not in wanted:continue
        require(rec['explicit'] is True and type(rec['muted']) is bool and type(rec['ambient']) is bool
            and not (rec['ambient'] and rec['muted']),'bad policy projection')
        eligible.append(dict(rec,version=rec['id'],id=int(rec['number'][1:])))
    return View(eligible,data['revision'],book)
def topic_anchors(text):
    # Remove reporting language before computing shared anchors, to avoid cross-boundary bigrams.
    filler=r'我喜欢|你喜欢|喜欢|不喜欢|最爱|习惯|用户|个人|时候|当时|还有|之前|现在|以前|刚刚|我的|你的|记得|什么|周末|这个|那个|帮我|查一下|时间|地点|我们|自己|我和|一直|的话|是我|出了|改成|改到|周[一二三四五六日天]|上午|下午|今天|明天|后天|昨天|原话'
    words=re.findall(r'[\w]+',re.sub(filler,' ',text.casefold()))
    return {word[i:i+2] for word in words for i in range(len(word)-1)}

def quoted_instruction(text):
    return bool(re.search(r'转述|听说|开玩笑|[他她]说|同事说|朋友说|[说写发讲][:： ]*[“「『"]|[“「『].+[”」』]',text))

def is_direct(prompt,record):
    # Neither a model-proposed query nor the word "recall" alone grants scope.
    if quoted_instruction(prompt) or re.search('随便|主动聊|随意聊|推荐个话题|找个话题',prompt):return False
    if record.get('muted') is False and re.search(r'哪|谁|什么|怎么|几|吗|[?？]|回忆|查|原话|改到|更正|忘|别提|别主动|删|移到|回收|取消',prompt):
        return bool(topic_anchors(prompt) & topic_anchors(record['text']))
    if re.search(r'推荐|怎么样|要不要|好不好|吃什么好|喝什么好|想试|打算|准备|要买|挺想|想去|适合|建议',prompt) and not re.search('回忆|查一下|还记得|来着|原话|我自己问',prompt):return False
    if not re.search(r'哪|谁|什么(?!样)|几[点号月时天]|来着|还记得|回忆|查一下|我自己问|原话|改到|更正|忘|别提|别主动|删|移到|回收|取消',prompt):return False
    return bool(topic_anchors(prompt) & topic_anchors(record['text']))
