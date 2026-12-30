import unittest
from test_graph_first import A, Store, ONE, TWO, Fake
from applicable import CueSession
from graph_first import chat
from context import Stale

ASK='我练毛笔字一般用什么笔？'
OK=dict(i=1,scope='same',time='habit',impact='answer')
NO=dict(i=0,why='different_goal')

class Oracle(Fake):
    def __init__(self, pick):
        super().__init__()
        self.pick=pick

    def __call__(self,job,policy,data,check):
        if job=='review':
            self.jobs.append(job)
            self.data.append(data)
            return check(self.pick)
        return super().__call__(job,policy,data,check)


class ScopeTests(unittest.TestCase):
    def run_chat(self,m,c,text=ASK):
        return chat(m,text,A,'s',[],c,CueSession(),assess=True)

    def test_single_candidate_can_be_declined_before_generation(self):
        c=Oracle(NO)
        result=self.run_chat(Store(ONE),c)
        self.assertEqual(c.jobs,['review','reply'])
        self.assertEqual(result['local_route'],'direct')
        self.assertEqual(result['route'],'review')
        self.assertEqual(c.data[-1]['evidence'],{})
        self.assertNotIn('兔毫',str(c.data[-1]))
        self.assertFalse(result['offered'] or result['deliver'])

    def test_bound_positive_and_no_other_candidates_exposed(self):
        c=Oracle(OK)
        x=self.run_chat(Store(ONE),c)
        self.assertEqual(x['deliver'],'x')
        self.assertEqual(c.data[-1]['evidence']['quote'],ONE['text'])
        self.assertEqual(c.data[-1]['evidence']['time'],'habit')
        self.assertEqual(set(c.data[0]['candidates'][0]),{'i','note','at'})
        self.assertNotIn('review',c.data[-1])

    def test_no_lookup_and_suppression(self):
        c=Oracle(NO)
        self.run_chat(Store(),c)
        self.assertEqual(c.jobs,['reply'])
        c=Oracle(OK)
        self.assertTrue(self.run_chat(Store(ONE),c,'不要再提毛笔字了')['blocked'])
        self.assertEqual(c.jobs,[])

    def test_invalid_result_cannot_authorize_a_reply(self):
        for value in [dict(OK,i=True),dict(OK,i=2),dict(OK,i=-1),dict(OK,why='x'),dict(OK,scope='other'),
                      dict(OK,time='future'),dict(OK,impact='similar'),dict(NO,why='invented'),None,[],dict(i=0)]:
            with self.subTest(value=value):
                c=Oracle(value)
                x=self.run_chat(Store(ONE),c)
                self.assertTrue(x['degraded'])
                self.assertFalse(x['offered'] or x['response'] or x['deliver'])
                self.assertEqual(c.jobs,['review'])

    def test_changed_during_review_aborts_reply(self):
        m=Store(ONE)
        c=Oracle(OK)
        def change(*args):
            out=c(*args)
            m.rev='v2'
            return out
        x=self.run_chat(m,change)
        self.assertTrue(x['degraded'])
        self.assertEqual(c.jobs,['review'])
        self.assertFalse(x['response'] or x['deliver'])

    def test_decline_cannot_be_overruled_by_reply(self):
        def call(job,prompt,data,check):
            return check(NO if job=='review' else dict(use=True,reply='越权'))
        x=self.run_chat(Store(ONE),call)
        self.assertTrue(x['degraded'])
        self.assertFalse(x['deliver'] or x['response'])

    def test_scope_does_not_allow_ambient_alternatives(self):
        from scope_policy import allowed
        self.assertFalse(allowed(dict(OK,scope='resource'),'ambient'))
        self.assertTrue(allowed(dict(OK,scope='resource'),'advice'))
        self.assertFalse(allowed(NO,'lookup'))

    def test_generator_may_refuse_approved_evidence(self):
        def call(job,prompt,data,check):
            return check(OK if job=='review' else dict(use=False,reply='先看看再说。'))
        x=self.run_chat(Store(ONE),call)
        self.assertEqual(x['offered'],'x')
        self.assertFalse(x['deliver'])
