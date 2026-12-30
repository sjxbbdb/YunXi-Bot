import unittest
from context import Stale
from applicable import evaluate, verify, apply, check_review, CueSession
from unittest.mock import patch

Q=dict(at="2026-11-05T14:00:00+08:00",text='刚到场地',recent=[],pool=['a'],trigger=True,
       revision='r0',context=[],signals={'a':dict(g=0,lex=.5,sim=.7)})
ROW=dict(id='a',at='2026-10-05T11:00:00+08:00',text='门口箱子留给同事收纸',retention=.07)
D=dict(i=1,quote='箱子留给同事收纸',basis='fact',role='same',timing='now',value='solve',reason='解决眼前问题')
F=dict(mode='ambient',step='acting',anchor='刚到场地',goal='入场',subject='本人',plain='正常入场')
class TestEvidence(unittest.TestCase):
    def test_valid_quote_is_not_proof_of_a_transfer(self):
        self.assertEqual(evaluate(F,dict(D,role='other'))['level'],0)
        self.assertEqual(evaluate(F,dict(D,basis='analogy'))['level'],0)
        self.assertEqual(evaluate(F,dict(D,value='none'))['level'],0)
    def test_report_is_not_permission_to_project_distant_stages(self):
        self.assertEqual(evaluate(dict(F,step='progress'),D)['level'],0)
        self.assertEqual(evaluate(F,dict(D,timing='later'))['level'],0)
        self.assertEqual(evaluate(F,dict(D,timing='before'))['level'],2)
    def test_useful_capability_requires_qualification(self):
        d=dict(D,role='resource',basis='property',value='narrow')
        self.assertEqual(evaluate(dict(F,step='gap'),d)['level'],1)
        self.assertEqual(evaluate(dict(F,step='closed'),d)['level'],0)
    def test_lookup_bounds_cannot_upgrade_a_habit_to_single_event(self):
        self.assertEqual(evaluate(dict(F,mode='lookup',step='asking'),dict(D,basis='bounded'))['level'],1)
    def test_reject_unverified_anchors_and_ambiguous_choices(self):
        for data in [dict(D,i=True),dict(D,i=-1),dict(D,quote='没有这句话'),dict(D,value='yes'),dict(D,role='unknown')]:
            with self.assertRaises(Stale):verify(data,[ROW])
        self.assertEqual(evaluate(F,dict(D,role='ambiguous'))['level'],0)
        with self.assertRaises(Stale):check_review(dict(approve=True))
    def test_closes_on_stale_read_and_rejects_prompt_injection(self):
        with patch('applicable.inspect',return_value=('r2',{})):
            with self.assertRaises(Stale):apply(None,Q,None,F)
        self.assertFalse(apply(None,dict(Q,text='别翻旧账'),None,F)['pick'])
    def test_reviewer_never_grants_a_rejected_use(self):
        def answer(job,policy,data,check):
            self.assertEqual(job,'use')
            return check(dict(D,timing='later',value='none'))
        with patch('applicable.inspect',return_value=('r0',{'a':ROW})):
            x=apply(None,Q,answer,F)
            self.assertFalse(x['pick'])
            self.assertNotIn('quote',x.get('allowed',{}))
    def test_block_repeat_and_never_promote_silence(self):
        window=CueSession()
        o=dict(pick='a',decision=dict(mode='advice'),allowed=dict(quote='片段'))
        self.assertEqual(window.filter('s',Q,o)['deliver'],'a')
        self.assertFalse(window.filter('s',Q,o)['deliver'])
        self.assertFalse(window.filter('s',Q,dict(o,pick=''))['deliver'])

class EmptyTests(unittest.TestCase):
    def test_empty_first_turn_does_not_require_retrieval_signals(self):
        query=dict(Q,pool=[],trigger=False)
        query.pop('signals')
        with patch('applicable.inspect',return_value=('r0',{})):
            self.assertFalse(apply(None,query,None,F)['pick'])
