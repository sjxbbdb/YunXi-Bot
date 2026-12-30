import unittest
from window import CurrentConversation

def event(txt,created=None,selected=(),mode='ambient',visible=(),blocked=False):
    return dict(text=txt,blocked=blocked,created=created,visible=list(visible),intent=dict(read=mode),
                selected=list(selected),direct=list(selected),degraded=False)

class ConversationScope(unittest.TestCase):
    def setUp(self):
        self.w=CurrentConversation()
        self.a=event('我的画笔放在抽屉里。','a')
        self.q=event('那里面还有一支红的。',selected=['a'],visible=['a'])
        self.w.present(self.a,'first')
    def test_same_record_already_in_context_is_not_reintroduced(self):
        x=self.w.present(self.q,'first')
        self.assertEqual(x['deliver'],[])
        self.assertEqual(x['in_context'],['a'])
        self.assertEqual(self.q['selected'],['a'])
    def test_explicit_question_still_uses_the_authorized_match(self):
        for mode in ('advice','lookup'):
            x=self.w.present(dict(self.q,intent=dict(read=mode)),'first')
            self.assertEqual(x['deliver'],['a'])
    def test_switch_or_delay_leaves_current_memory_use_unchanged(self):
        self.assertEqual(self.w.present(self.q,'second')['deliver'],['a'])
        self.w.present(self.a,'second')
        for _ in range(3):self.w.present(event('闲聊',visible=['a']),'second')
        self.assertEqual(self.w.present(self.q,'second')['deliver'],['a'])
    def test_current_context_does_not_grant_access(self):
        self.assertEqual(self.w.present(event('这条别记',blocked=True),'first')['deliver'],[])
        self.assertEqual(self.w.present(self.q,'first')['deliver'],['a'])
    def test_removed_source_is_dropped_before_deduplication(self):
        self.w.present(event('换一支','b',visible=[]),'first')
        self.assertEqual(self.w.present(self.q,'first')['deliver'],['a'])
