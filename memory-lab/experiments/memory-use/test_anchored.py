import unittest
from unittest.mock import patch
from test_applicable import Q,F,D,ROW
from anchored import resolve,check,admit
from context import Stale
T=dict(link='same',delta='repair',window='open',support='bounded',scope='current',why='提供处理的一步')
class TestBalance(unittest.TestCase):
    def test_reject_changed_actor_different_measure_or_unopened_step(self):
        for dim,invalid in [('link','proxy'),('window','future'),('window','closed'),
                            ('support','none'),('delta','background'),('scope','previous'),('scope','downstream')]:
            self.assertFalse(admit(dict(T,**{dim:invalid})))
        self.assertEqual(admit(T),1)
    def test_ambiguity_no_positive_or_foreign_anchor(self):
        with self.assertRaises(Stale):check(dict(T,scope='future'))
        with self.assertRaises(Stale):check(dict(T,delta='approve'))
        self.assertFalse(resolve(None,dict(Q,text='别再提了'),None)['pick'])
    def test_never_use_changed_source_during_resolution(self):
        def answer(job,policy,data,validator):
            return validator(T)
        v=('r0',{'a':ROW})
        proposal=dict(pick='',decision=dict(D,mode='ambient',value='none'),proposed='a',
                      pool=['a'],revision='r0',need=F,level=0)
        with patch('anchored.apply',return_value=proposal),patch('anchored.propose',return_value=('a',False)),patch('anchored.inspect',side_effect=[v,v,('r2',{})]):
            with self.assertRaises(Stale):resolve(None,Q,answer)
    def test_do_not_promote_historical_inference_when_sources_agree(self):
        prop=dict(pick='a',decision=dict(D,mode='ambient'),allowed=dict(quote=D['quote'],at=ROW['at'],conditional=False),
                  proposed='a',pool=['a'],revision='r0',need=F,level=2)
        def call(job,policy,data,validate):
            self.assertEqual(job,'wake')
            return validate(dict(i=1,quote=D['quote'],mode='advice',anchor='到场地',match='exact',use='action',
                                time='past',ambiguity=False,rival=0,reason='只证明过去情况'))
        with patch('anchored.apply',return_value=prop),patch('anchored.inspect',return_value=('r0',{'a':ROW})):
            x=resolve(None,Q,call)
            self.assertEqual(x['pick'],'a')
            self.assertTrue(x['allowed']['conditional'])
            self.assertEqual(x['level'],1)
