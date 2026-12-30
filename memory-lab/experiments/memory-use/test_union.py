import unittest,uuid
from context import Stale
from union import Lab, verdict, eligible, authorize, commit
from plan import REJECT
def point(i,msg):
    return dict(no=i,text=msg,at=f'2026-12-01T12:{i:02d}:00+08:00')
def decision(action,span='',target=0,proof='',pick=0,evidence=''):
    return dict(action=action,span=span,target=target,proof=proof,pick=pick,evidence=evidence,reason='说明')
class Joint(unittest.TestCase):
    def setUp(self):
        self.m=Lab('case'+uuid.uuid4().hex)
        self.addCleanup(self.m.close)
        self.r=point(1,'搬完了，我的球鞋在西柜。今天累了。')
        self.s='我的球鞋在西柜'
        self.rev=self.m.view(self.r)['revision']
        self.p=dict(REJECT,write='fact',span=self.s,kind='位置')
    def insert(self):
        return commit(self.m,self.r,self.rev,[],decision('add',self.s),approval=self.m.approval)
    def test_source_span_correct_in_bytes_and_stale_or_unapproved_writes_fail(self):
        with self.assertRaises(Stale):commit(self.m,self.r,self.rev,[],decision('add',self.s),approval=None)
        self.insert()
        with self.assertRaises(Stale):self.insert()
        self.assertEqual(self.m.quote('turn1')['text'],self.s)
        self.assertEqual(len(self.m.view(self.r)['records']),1)
    def test_binding_and_non_executable_operations(self):
        for ans in (decision('add','球鞋在东柜'),decision('revise',self.s,1,'西柜'),decision('destroy'),decision('trash'),decision('add','球鞋')):
            with self.assertRaises(Stale):verdict(ans,self.r,self.p,[])
    def test_scopes(self):
        self.insert()
        nxt=point(2,'昨天球鞋已经换到东柜')
        row=self.m.view(nxt)['records'][0]
        muted=dict(row,muted=True,ambient=False)
        for mode in ('none','advice','ambient','lookup'):
            self.assertFalse(eligible(muted,nxt['text'],mode,False))
        self.assertFalse(eligible(dict(row,ambient=False),'球鞋在哪儿？','ambient',False))
        self.assertFalse(eligible(dict(row,ambient=False),'球鞋在哪儿？','advice',True))
        self.assertFalse(eligible(dict(row,ambient=False),'球鞋在哪儿？','lookup',True))
    def test_revise_only_bound_version_and_readback(self):
        self.insert()
        nxt=point(2,'我的球鞋现在已经换到东柜')
        snap=self.m.view(nxt)
        row=snap['records'][0]
        rows=[dict(row,readable=False)]
        d=decision('revise',nxt['text'],1,'球鞋在西柜')
        for bad in [dict(d,proof='无此证据'),dict(d,target=0),dict(d,pick=1,evidence='球鞋'),dict(d,target=True)]:
            with self.assertRaises(Stale):verdict(bad,nxt,dict(self.p,span=nxt['text']),rows)
        verdict(d,nxt,dict(self.p,span=nxt['text']),rows)
        commit(self.m,nxt,snap['revision'],rows,d,approval=self.m.approval)
        self.assertEqual([r['id'] for r in self.m.view(nxt)['records']],['turn2'])
        self.assertEqual(self.m.quote('turn2')['text'],nxt['text'])
    def test_no_automatic_replay_after_retract(self):
        self.insert()
        old=self.m.view(self.r)
        self.m.cli('--at',point(2,'')['at'],'trash','evt','turn1')
        with self.assertRaises(Stale):authorize(self.m,point(3,''),old['revision'],old['records'])
