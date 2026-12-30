import unittest
from delivery import ReplyWindow
class Delivery(unittest.TestCase):
    def test_prior_question_does_not_turn_a_continuation_into_another_request(self):
        w=ReplyWindow()
        self.assertEqual(w.take('s','下周送她什么合适？',{'pick':'a'}),'a')
        self.assertFalse(w.take('s','那就等她回来再说。',{'pick':'a','decision':{'mode':'advice'}}))
        self.assertEqual(w.take('s','刚才我问的那家店几点关？',{'pick':'a','decision':{'mode':'lookup'}}),'a')
    def test_independent_follow_up_other_memory_and_reset(self):
        w=ReplyWindow()
        self.assertEqual(w.take('s','问问她',{'pick':'a'}),'a')
        self.assertEqual(w.take('s','那麻烦你再帮我核对一下',{'pick':'a','decision':{'mode':'advice'}}),'a')
        self.assertEqual(w.take('s','再安排晚饭',{'pick':'b'}),'b')
        self.assertEqual(w.take('next','继续安排晚饭',{'pick':'b'}),'b')
        self.assertFalse(w.take('next','随便聊聊',{'pick':'a','degraded':True}))
    def test_never_upgrades_missing_authority_or_reheats_on_suppression(self):
        w=ReplyWindow()
        self.assertFalse(w.take('s','还记得吗？',{'pick':'','proposed':'a'}))
        self.assertEqual(w.take('s','要去取件',{'pick':'a'}),'a')
        self.assertFalse(w.take('s','那就好',{'pick':'a'}))
        self.assertFalse(w.take('s','那么我先去',{'pick':'a'}))
        self.assertEqual(w.take('s','又要去取件了',{'pick':'a'}),'a')
