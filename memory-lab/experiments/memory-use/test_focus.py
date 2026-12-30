import unittest
from unittest.mock import patch
from context import Stale
from match3 import grounded

class Focus(unittest.TestCase):
    q = '我下午再去长廊画花，带哪盒色粉？'
    m = ['长廊写生时我只带短色粉，盒盖能当调色板。']
    yes = dict(choice=1, relation='personal_routine',use='changes_action',current='带哪盒色粉',prior='只带短色粉')
    def test_valid_concrete_constraint(self):
        self.assertEqual(grounded(self.yes,self.q,self.m),self.yes)
    def test_link_between_different_actions_or_missing_proof_cannot_pass(self):
        for change in [dict(current='没说过'),dict(prior='写生时才带的'),dict(choice=2),dict(choice=True),
                       dict(use='same_place'),dict(use='recurring_scene'),dict(use='unknown'),dict(prior='带'),dict(current=''),
                       dict(relation='none'),dict(explanation='additional'),dict(current=['色粉'])]:
            with self.subTest(change=change),self.assertRaises(Stale):
                grounded(dict(self.yes,**change),self.q,self.m)
    def test_no_match_carries_no_past_text(self):
        no=dict(choice=0,relation='none',use='different_task',current='',prior='')
        self.assertEqual(grounded(no,self.q,self.m),no)
        for edit in [dict(prior='长廊'),dict(use='changes_action'),dict(choice=False),dict(relation='shared_detail')]:
            self.assertRaises(Stale,grounded,dict(no,**edit),self.q,self.m)
