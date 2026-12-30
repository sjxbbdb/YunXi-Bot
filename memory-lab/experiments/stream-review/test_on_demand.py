import unittest
from unittest.mock import patch
from applicable import CueSession
from graph_first import chat
from test_graph_first import A,ONE,TWO,Store
from test_scope_policy import Oracle,NO,OK,ASK
from on_demand import decide,weighted

class Routing(unittest.TestCase):
    def decision(self,text='我平时在书房练毛笔字用哪支笔？',note='我平时在书房练毛笔字用兔毫小楷笔。',mode='lookup',reason='unique',**kw):
        tr=dict(id='x',value=3.3,anchors=3,context=0,support=True,conflict=False,cue=6.4,gain=0.,paths=['tree','lex','sim'])
        tr.update(kw)
        return decide(text,mode,reason,[dict(ONE,text=note)],[tr],{'x':dict(sim=.98,degraded=False)},[])
    def test_independent_current_support(self):
        x=self.decision()
        self.assertEqual(x['route'],'direct',x)
        self.assertGreaterEqual(x['R'],.78)
        self.assertLessEqual(x['U'],.25)
    def test_missing_dimension_is_not_a_zero(self):
        self.assertAlmostEqual(weighted({'S':.8,'O':None}),.8)
    def test_weak_single_background_can_go_without_memory(self):
        x=self.decision('院子里那盏灯还挺好看的。','工作室有一盏台灯。','ambient','indirect',anchors=0,cue=.57)
        self.assertEqual(x['route'],'plain',x)
    def test_single_candidate_never_suffices_on_its_own(self):
        self.assertEqual(self.decision(anchors=1)['route'],'review')
        self.assertEqual(self.decision(context=1)['route'],'review')
        self.assertEqual(self.decision(paths=['tree','lex'])['route'],'review')
    def test_change_and_condition_cannot_be_bypassed_by_high_scores(self):
        for t in ('上次在书房练毛笔字用哪支笔？','如果今天去书房练毛笔字，应该用哪支笔？','她在书房练毛笔字用哪支笔？'):
            x=self.decision(t)
            self.assertEqual(x['route'],'review',x)
        self.assertNotEqual(self.decision(conflict=True)['route'],'direct')
        self.assertEqual(self.decision(reason='rivals')['route'],'review')
        self.assertEqual(self.decision(reason='linked_detail')['route'],'review')
    def test_ambient_request_stays_under_review(self):
        self.assertEqual(self.decision('准备去书房练毛笔字了。',mode='ambient')['route'],'review')
    def test_no_record_no_review(self):
        c=Oracle(NO)
        x=chat(Store(),'今天怎么样',A,'s',[],c,CueSession(),demand=True)
        self.assertEqual(c.jobs,['reply'])
        self.assertEqual(x['gate']['route'],'plain')
    def test_duplicate_or_blocked_actions_still_stop(self):
        c=Oracle(OK)
        x=chat(Store(ONE),'别再提毛笔字了',A,'s',[],c,CueSession(),demand=True)
        self.assertTrue(x['blocked'])
        self.assertFalse(c.jobs)
    def test_competing_candidates_must_be_reviewed(self):
        c=Oracle(NO)
        x=chat(Store(ONE,TWO),ASK,A,'s',[],c,CueSession(),demand=True)
        self.assertEqual(c.jobs,['review','reply'])
        self.assertFalse(x['deliver'] or c.data[-1]['evidence'])
    def test_direct_does_not_override_reply_or_source_checks(self):
        c=Oracle(OK)
        m=Store(ONE)
        def change(*args):
            out=c(*args)
            m.rev='changed'
            return out
        with patch('on_demand.decide',return_value=dict(route='direct',time='past')):
            x=chat(m,ASK,A,'s',[],change,CueSession(),demand=True)
        self.assertEqual(c.jobs,['reply'])
        self.assertTrue(x['degraded'])
        self.assertFalse(x['deliver'] or x['response'])
    def test_declining_locally_shows_no_record(self):
        c=Oracle(OK)
        with patch('on_demand.decide',return_value=dict(route='plain')):
            x=chat(Store(ONE),ASK,A,'s',[],c,CueSession(),demand=True)
        self.assertEqual(c.jobs,['reply'])
        self.assertFalse(c.data[-1]['evidence'] or x['deliver'] or x['offered'])
