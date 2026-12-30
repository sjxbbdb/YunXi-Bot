"""Adversarial unit probes use only empty disposable ledgers, never real data."""
import unittest
from union import Lab, runone, commit, shortlist
from test_union import decision, point
from plan import REJECT
from context import Stale

class Guards(unittest.TestCase):
    def setUp(self):
        self.m=Lab('bounds')
        self.addCleanup(self.m.close)
        self.root=point(1,'书店的快递统一交给前台。')
        commit(self.m,self.root,self.m.view(self.root)['revision'],[],decision('add',self.root['text']),approval=self.m.approval)
    def test_mute_expiration_and_trash_each_remove_query_candidate(self):
        question=point(6,'书店的快递给谁？')
        def find():
            return shortlist(question,dict(REJECT,read='lookup',cue='书店 快递'),self.m.view(question),False,set())
        self.assertEqual(len(find()),1)
        for i,cmd,tail in [(2,'mute',[]),(3,'unmute',[]),(4,'expire',[point(5,'')['at']]),(5,'renew',[]),(6,'trash',[])]:
            self.m.cli('--at',point(i,'')['at'],cmd,'event'+str(i),'turn1',*tail)
            self.assertEqual(len(find()),int(cmd in ('renew','unmute')))
    def test_only_preview_without_test_approval(self):
        r=point(2,'我每周二和室友去打羽毛球。')
        p=dict(REJECT,write='fact',span=r['text'],kind='习惯')
        def stub(job,rule,data,check):
            return check(p if job=='plan' else decision('add',r['text']))
        out=runone(self.m,r,set(),stub)
        self.assertTrue(out['preview'])
        self.assertEqual(out['before'],out['after'])
        self.assertEqual(len(self.m.view(r)['records']),1)
    def test_concurrent_mute_invalidates_old_read(self):
        r=point(2,'书店的快递交给谁？')
        def model(job,rule,data,check):
            if job=='plan':return check(dict(REJECT,read='lookup',cue='书店 快递'))
            self.m.cli('--at',r['at'],'mute','blocked','turn1')
            return check(decision('skip',pick=1,evidence='交给前台'))
        with self.assertRaises(Stale):runone(self.m,r,set(),model,approval=self.m.approval)
    def test_decline_or_quoted_commands_do_not_leave_machine(self):
        for text in ('别存我下面说的话。','同事说“把它改成一点”。','明天可能出门，这句别记。'):
            out=runone(self.m,point(3,text),set(),lambda *args:self.fail('network request'))
            self.assertEqual(out['before'],out['after'])
            self.assertEqual(out['selected'],[])
    def test_edit_only_comparison_may_not_escape_as_a_read(self):
        r=point(2,'书店的快递现在改为给经理。')
        def model(job,rule,data,check):
            if job=='plan':return check(dict(REJECT,write='change',kind='规则',span=r['text']))
            self.assertEqual(data['candidates'][0]['canUse'],False)
            return check(decision('skip',pick=1,evidence='前台'))
        with self.assertRaises(Stale):runone(self.m,r,set(),model,approval=self.m.approval)
