import json,uuid,subprocess,sys
from pathlib import Path
from time import monotonic
root=Path(__file__).resolve().parent.parent
mode=sys.argv[1]
book='ui'+uuid.uuid4().hex[:10]
child=subprocess.Popen(['node',root/'bridge/desktop.mjs',book,mode],text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE)
def send(text='',**args):
    req=dict(op='chat',session='ui',text=text) if text else dict(args,session='ui')
    print(json.dumps(req),file=child.stdin,flush=True)
    res=json.loads(child.stdout.readline())
    print(res.get('route'),res.get('ms'),res.get('reply','')[:125],flush=True)
    return res
try:
    a=send('记住，我的帆布包放在公寓西门的红柜子里。')
    t=a['pending']['token']
    assert a['pending']['action']=='add' and send(op='approve',token=t)['ok']
    assert not send(op='approve',token=t)['ok']
    assert '红柜子' in send('我的帆布包放在哪了？')['reply']
    assert '演示笔' in send('帮我查一下库存.json 里第二件是什么')['reply']
    c=send('别主动提 #1')
    assert c['pending']['action']=='mute'
    assert send(op='deny',token=c['pending']['token'])['ok']
    assert '红柜子' in send('查 #1')['reply']
    assert send('这是测试，只在本机说，不要上传。')['calls']==0
finally:
    child.stdin.close()
    assert child.wait(timeout=5)==0
