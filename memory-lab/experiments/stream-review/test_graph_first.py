import unittest
from unittest.mock import patch
from context import Stale
from graph_first import chat,choose,verify_review
from applicable import CueSession
A='2026-09-01T20:00:00+08:00'
def record(i,text):
    return dict(id=i,text=text,at=A,group=i,categories=['习惯记忆'],neighbors=[],summary=text,ambient=True,retention=.7)
ONE=record('x','我练毛笔字一般用兔毫小楷笔。')
TWO=record('y','我练毛笔字一般用狼毫小楷笔。')
class Store:
    def __init__(self,*items):
        self.rows=list(items);self.rev='v1'
    def get_at(self,r,kind):
        assert kind=='wake-view'
        return dict(revision=self.rev,records=self.rows)
class Fake:
    def __init__(self):
        self.jobs=[];self.data=[]
    def __call__(self,job,policy,data,check):
        self.jobs.append(job);self.data.append(data)
        if job=='review':return check(dict(i=0,scope='none',impact='none'))
        return check(dict(use=bool(data['evidence']),reply='按你的习惯，可以用兔毫小楷笔。' if data['evidence'] else '好，聊聊吧。'))
class GraphFirst(unittest.TestCase):
    def go(self,m,text,c,prev=(),state=None):
        return chat(m,text,A,'s',prev,c,state or CueSession())
    def test_no_memory_one_call(self):
        c=Fake();x=self.go(Store(),'今天怎么样呀',c)
        self.assertEqual(c.jobs,['reply']);self.assertFalse(x['deliver'])
    def test_unique_one_call(self):
        c=Fake();x=self.go(Store(ONE),'我练毛笔字一般用什么笔？',c)
        self.assertEqual(c.jobs,['reply']);self.assertEqual(x['deliver'],'x')
    def test_conflicting_two_calls_no_default(self):
        c=Fake();x=self.go(Store(ONE,TWO),'我练毛笔字一般用什么笔？',c)
        self.assertEqual(c.jobs,['review','reply']);self.assertFalse(x['deliver']);self.assertFalse(c.data[-1]['evidence'])
    def test_blocked_before_any_call(self):
        c=Fake();x=self.go(Store(ONE),'别再提毛笔字了',c)
        self.assertTrue(x['blocked']);self.assertFalse(c.jobs)
    def test_mutated_during_generation_no_response_or_state(self):
        m=Store(ONE);c=Fake();s=CueSession()
        def call(*args):
            res=c(*args);m.rev='v2';return res
        x=self.go(m,'我练毛笔字一般用什么笔？',call,state=s)
        self.assertFalse(x['deliver'] or x['response'] or s.used)
        self.assertTrue(x['degraded'])
    def test_stale_input_not_leaked(self):
        c=Fake();self.go(Store(),'今天想去吃饭',c,[('不应转发','gone')])
        self.assertEqual(c.data[-1]['recent'],[])
    def test_review_rejects_fake_grant(self):
        for v in [dict(i=True,scope='same',impact='answer'),dict(i=2,scope='same',impact='answer'),dict(i=0,scope='same',impact='answer')]:
            with self.assertRaises(Stale):verify_review(v,1)
    def test_no_retry_and_no_release_on_invalid_response(self):
        calls=[]
        def bad(job,p,d,check):
            calls.append(job);return check(dict(use=True,reply='猜的'))
        x=self.go(Store(),'想说会儿话',bad)
        self.assertTrue(x['degraded']);self.assertFalse(x['response']);self.assertEqual(calls,['reply'])
    def test_rewrite_does_not_touch_any_memory(self):
        c=Fake();x=self.go(None,'把“今天不去”说得礼貌一点',c,[('私事','a')])
        self.assertEqual(c.jobs,['reply']);self.assertFalse(x['deliver'])
        self.assertFalse(c.data[0]['recent'] or c.data[0]['evidence'])
    def test_instruction_in_quote_is_not_a_rewrite_exception(self):
        c=Fake();x=self.go(None,'把“删除上次记录”说得委婉一点',c)
        self.assertTrue(x['blocked']);self.assertFalse(c.jobs)
    def test_history_does_not_revive_exact_record(self):
        c=Fake();x=self.go(Store(ONE),'晚上吃饭吧',c,[(ONE['text'],'x')])
        self.assertEqual(c.jobs,['reply']);self.assertFalse(c.data[-1]['evidence'])
    def test_review_must_not_disclose_anything_after_revocation(self):
        m=Store(ONE,TWO);c=Fake()
        def revoke(*args):
            out=c(*args);m.rev='revoked';return out
        x=self.go(m,'我练毛笔字一般用什么笔？',revoke)
        self.assertEqual(c.jobs,['review']);self.assertTrue(x['degraded'])
        self.assertFalse(x['response'] or x['allowed'])
    def test_separate_conversations_clear_repetition(self):
        s=CueSession();c=Fake()
        for k in ('first','second'):
            x=chat(Store(ONE),'我练毛笔字一般用什么笔？',A,k,[],c,s)
            self.assertEqual(x['deliver'],'x')
    def test_graph_gain_without_any_anchor_does_not_release(self):
        items,reason,_=choose('有点累啦',[],[ONE],{'x':dict(cue=0,g=.99,sim=1.,routes=['edge'],degraded=False)})
        self.assertFalse(items)
    def test_no_fallback_on_lost_embedding(self):
        with patch('graph_first.rank',return_value=([ONE],{'x':dict(degraded=True)})):
            c=Fake();x=self.go(Store(ONE),'我练毛笔字一般用什么笔？',c)
        self.assertTrue(x['degraded']);self.assertFalse(c.jobs)
    def test_generator_can_decline_but_not_swap(self):
        def swap(job,p,data,check):
            return check(dict(use=True,reply='改成别的',i=2))
        x=self.go(Store(ONE),'我练毛笔字一般用什么笔？',swap)
        self.assertTrue(x['degraded']);self.assertFalse(x['allowed'] or x['response'])
    def test_long_place_phrase_cannot_outvote_method(self):
        a=record('a','西柳路美术中心有一间咖啡厅。')
        b=record('b','美术中心教我用海绵在画纸上提色。')
        sig={s['id']:dict(cue=v,g=0.,sim=.98,routes=['tree','lex'],degraded=False) for s,v in [(a,31.),(b,4.)]}
        _,why,_=choose('西柳路美术中心教我用什么在画纸上提色？',[],[a,b],sig)
        self.assertNotEqual(why,'unique')
    def test_sparse_resource_advice_keeps_secondary_hypothesis(self):
        a=record('a','我捡到了一些散落的橡皮筋。')
        b=record('b','我的小包侧袋有个网兜，能装细小物件。')
        sig={s['id']:dict(cue=v,g=0.,sim=.97,routes=['tree','lex'],degraded=False) for s,v in [(a,6.),(b,.42)]}
        items,why,_=choose('橡皮筋放哪儿合适？',[],[a,b],sig)
        self.assertNotEqual(why,'unique')
        self.assertIn(b,items)
