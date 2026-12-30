import unittest
from unittest.mock import patch
from test_applicable import Q,F,D,ROW
from balanced import resolve,check,admit
from context import Stale
T=dict(link='same',delta='repair',window='open',support='bounded',anchor='到场地',why='提供处理的一步')
class TestBalance(unittest.TestCase):
    def test_reject_changed_actor_different_measure_or_unopened_step(self):
        for dim,invalid in [('link','proxy'),('window','future'),('window','closed'),
                            ('support','none'),('delta','background')]:
            self.assertFalse(admit(dict(T,**{dim:invalid})))
        self.assertEqual(admit(T),1)
    def test_ambiguity_no_positive_or_foreign_anchor(self):
        with self.assertRaises(Stale):check(dict(T,anchor='瞎编的'),[Q['text']])
        with self.assertRaises(Stale):check(dict(T,delta='approve'),[Q['text']])
        self.assertFalse(resolve(None,dict(Q,text='别再提了'),None)['pick'])
    def test_never_use_changed_source_during_resolution(self):
        def answer(job,policy,data,validator):
            return validator(T)
        v=('r0',{'a':ROW})
        proposal=dict(pick='',decision=dict(D,mode='ambient',value='none'),proposed='a',
                      pool=['a'],revision='r0',need=F,level=0)
        with patch('balanced.apply',return_value=proposal),patch('balanced.propose',return_value='a'),patch('balanced.inspect',side_effect=[v,v,('r2',{})]):
            with self.assertRaises(Stale):resolve(None,Q,answer)
