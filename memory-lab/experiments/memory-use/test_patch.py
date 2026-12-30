from test_union import point, decision
import unittest,uuid
from context import Stale
from union import Lab, commit, patch_text, expand

class Revisions(unittest.TestCase):
    def setUp(self):
        self.m=Lab('qa')
        self.addCleanup(self.m.close)
    def test_revise_keeps_other_fields_but_never_forges_quote(self):
        a=point(1,'下周四中午十一点在咖啡厅读书。')
        b=point(2,'改到下午两点读书。')
        commit(self.m,a,self.m.view(a)['revision'],[],decision('add',a['text']),approval=self.m.approval)
        old=self.m.view(b);row=old['records'][0]
        d=decision('revise',b['text'],1,'十一点')
        d['patch']={'old':'中午十一点','new':'下午两点'}
        commit(self.m,b,old['revision'],[row],d,approval=self.m.approval)
        self.assertEqual(self.m.get_at(b,'snapshot')['records'][0]['text'],'下周四下午两点在咖啡厅读书。')
        self.assertEqual(self.m.quote('turn2')['text'],b['text'])
        self.assertIn('turn1',self.m.cli('--at',b['at'],'evidence','turn2'))
    def test_only_unique_exact_value_can_change(self):
        for old,new in (('旧地址','二层'),('北院','四层'),('办公室','二层'),('','二层')):
            with self.assertRaises(Stale):
                patch_text('北院办公室和南院办公室','改去二层',{'old':old,'new':new})
    def test_multifield_lookup_stays_in_eligible_current_group(self):
        a=point(1,'我在西岸运动场参加夜跑。')
        b=point(2,'夜跑要带反光贴。')
        commit(self.m,a,self.m.view(a)['revision'],[],decision('add',a['text']),approval=self.m.approval)
        view=self.m.view(b)
        commit(self.m,b,view['revision'],view['records'],decision('append',b['text'],1,'夜跑'),approval=self.m.approval)
        r=point(3,'夜跑在哪，带什么？')
        pick=expand(self.m,r,self.m.view(r),['turn1'],lambda job,instructions,req,check:check({'also':[{'i':1,'quote':'反光贴'}]}))
        self.assertEqual(pick,['turn1','turn2'])
        self.m.cli('--at',r['at'],'mute','mt','turn2')
        self.assertEqual(expand(self.m,r,self.m.view(r),['turn1'],lambda *a:self.fail()),['turn1'])
    def test_explicit_lookup_has_access_to_current_revision_with_historical_dependency(self):
        from union import runone
        from plan import REJECT
        m=self.m
        a=point(1,'我明天九点在停车场集合。')
        b=point(2,'停车场集合改到十点。')
        c=point(3,'停车场集合是几点？')
        commit(m,a,m.view(a)['revision'],[],decision('add',a['text']),approval=m.approval)
        v=m.view(b)
        d=decision('revise',b['text'],1,'九点')
        d['patch']={'old':'九点','new':'十点'}
        commit(m,b,v['revision'],v['records'],d,approval=m.approval)
        def call(job,instructions,data,check):
            if job=='plan':return check(dict(REJECT,read='lookup',cue='停车场 集合'))
            return check(decision('skip',pick=1,evidence='十点'))
        res=runone(m,c,set(),call)
        self.assertFalse(res['selected'])
        self.assertEqual(res['complete'],['turn2'])
