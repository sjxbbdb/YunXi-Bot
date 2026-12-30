import unittest
from unittest.mock import patch
from context import Stale
from match3 import joint,verify_response
class Joint(unittest.TestCase):
    q='再次经过风筝铺，打算进去挑一只。'
    candidates=['经过风筝铺总想买一只纸鸢。','以前我常到风筝铺。']
    base=dict(choice=1,relation='shared_detail')
    check=dict(base,use='recurring_scene',current='经过风筝铺',prior='经过风筝铺')
    def test_empty_first_result_does_not_trigger_review(self):
        with patch('match3.first_choice',return_value=dict(choice=0,relation='none')),patch('match3.classify') as judge:
            self.assertEqual(joint(self.q,self.candidates)['choice'],0)
            judge.assert_not_called()
    def test_disagreement_must_not_replace_first_memory(self):
        with patch('match3.first_choice',return_value=self.base),patch('match3.classify',return_value=dict(self.check,choice=2,prior='风筝铺')):
            a=joint(self.q,self.candidates)
            self.assertEqual(verify_response(a,self.q,self.candidates),0)
    def test_agreement_requires_valid_quotes(self):
        with patch('match3.first_choice',return_value=self.base),patch('match3.classify',return_value=self.check):
            self.assertEqual(joint(self.q,self.candidates),self.check)
        with patch('match3.first_choice',return_value=self.base),patch('match3.classify',return_value=dict(self.check,prior='并不存在的原话')):
            self.assertRaises(Stale,joint,self.q,self.candidates)
    def test_revoked_while_first_decision_pending_aborts_second(self):
        with patch('match3.first_choice',return_value=self.base),patch('match3.classify') as judge:
            def changed():raise Stale('stale')
            self.assertRaises(Stale,joint,self.q,self.candidates,changed)
            judge.assert_not_called()
