import unittest,threading
from unittest.mock import patch
from types import SimpleNamespace
import optimize as opt
from context import Stale
from test_applicable import F,D,Q,ROW
from applicable import CueSession
class Gate(unittest.TestCase):
    def setupcase(self):
        r=dict(Q,text='我之前说钥匙放在哪里？',signals={'a':dict(lex=.91,routes=['tree','lex','direct'],g=0)},recent=[])
        x=dict(pick='a',need=dict(F,mode='lookup',step='asking'),level=2,decision=dict(D,mode='lookup'),pool=['a'],E=2,T=2,V=2,proposed='a')
        return r,x
    def test_only_explicit_direct_and_uncontested(self):
        r,x=self.setupcase()
        self.assertTrue(opt.simple(r,x))
        self.assertFalse(opt.simple(r,dict(x,review={'result':'allow'})))
        self.assertFalse(opt.simple(r,dict(x,need=F)))
        self.assertFalse(opt.simple(r,dict(x,level=1)))
        self.assertFalse(opt.simple(dict(r,text='我上次是在哪儿等她的？'),x))
        r['signals']['b']=dict(r['signals']['a'])
        self.assertFalse(opt.simple(r,x))
    def test_block_before_network(self):
        def deny(*args):raise AssertionError()
        x=opt.turn(None,'不用再提这件事',Q['at'],'a',[],deny,CueSession(),'selective')
        self.assertTrue(x['blocked']);self.assertFalse(x['deliver'])
    def test_expired_previous_does_not_enter_need(self):
        seen=[]
        def call(job,p,data,check):
            if job=='need':seen.append(data['recent'])
            raise Stale('upstream')
        with patch('optimize.inspect',return_value=('v',{})):
            x=opt.turn(None,'我准备回去了',Q['at'],'s',[('暗示','revoked')],call,CueSession(),'parallel')
        self.assertEqual(seen,[[]]);self.assertTrue(x['degraded']);self.assertFalse(x['deliver'])
    def test_mixed_stays_on_full_path(self):
        self.assertFalse(opt.merge_ok('准备出门了，想顺手捎点什么。'))
        self.assertFalse(opt.merge_ok('我把开会的时间改了。'))
    def test_need_and_plan_overlap_even_if_each_waits_for_other(self):
        barrier=threading.Barrier(2)
        def branch(*args):
            barrier.wait(timeout=3)
            return {}
        with patch('optimize.frame',side_effect=branch),patch('optimize.classify',side_effect=branch), \
             patch('optimize.reconsider',return_value=dict(read='none')),patch('optimize.local_rank',return_value=([],{})):
            self.assertEqual(opt.retrieve(None,Q,{'a':ROW},[],None,'parallel'),([],{},False,{},False))
    def test_route_disagreement_restores_planner(self):
        with patch('optimize.frame',return_value=F),patch('optimize.classify',return_value={}) as planner, \
             patch('optimize.reconsider',return_value=dict(read='none')), \
             patch('optimize.local_rank',side_effect=[([ROW],{}),([],{}),([],{})]):
            self.assertFalse(opt.retrieve(None,Q,{'a':ROW},[],None,'merged')[-1])
            planner.assert_called_once()
    def test_revision_change_suppresses_presentation(self):
        with patch('optimize.inspect',side_effect=[('one',{}),('two',{})]), \
             patch('optimize.retrieve',return_value=([],{},False,F,False)),patch('optimize.resolve',return_value={'pick':'a'}):
            x=opt.turn(None,Q['text'],Q['at'],'s',[],None,CueSession(),'selective')
            self.assertTrue(x['degraded']);self.assertFalse(x['deliver'])
    def test_shortcut_keeps_condition_and_verifies_again(self):
        from optimized_check import resolve
        r,x=self.setupcase()
        x.update(revision='r0',allowed={'quote':D['quote'],'conditional':False})
        view=('r0',{'a':ROW})
        with patch('optimized_check.apply',return_value=x),patch('optimized_check.inspect',return_value=view) as inspect:
            y=resolve(None,r,None,shortcut=opt.simple)
            self.assertTrue(y['shortcut'] and y['allowed']['conditional'])
            self.assertEqual(y['level'],1);self.assertEqual(inspect.call_count,2)
        x['level']=2
        with patch('optimized_check.apply',return_value=x),patch('optimized_check.inspect',side_effect=[view,('r1',{})]):
            with self.assertRaises(Stale):resolve(None,r,None,shortcut=opt.simple)
    def test_on_missing_receipt_no_implicit_cloud_fallback(self):
        from speed_io import Calls
        with patch('speed_io.channel',side_effect=AssertionError()),self.assertRaises(Stale):
            Calls('new',force=True)('need','test',{},lambda d:d)
    def test_one_pipe_per_worker_never_shares_two_parallel_branches(self):
        from speed_io import channel
        self.assertIs(channel(),channel())
        self.assertIsNot(channel(),opt.pool.submit(channel).result())
