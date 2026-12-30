from test_union import point,decision
from plan import REJECT
from context import Stale
from union import subject_check, reconsider
import unittest

class Scope(unittest.TestCase):
    def test_clipped_quantity_needs_its_subject(self):
        s='书房放着我收藏的钢笔，常用的有两支。'
        p=dict(REJECT,write='fact',span=s,kind='习惯')
        d=decision('add','常用的有两支')
        checked=subject_check(point(1,s),p,d,lambda job,rule,payload,check:check({'span':s}))
        self.assertEqual(checked['span'],s)
        with self.assertRaises(Stale):
            subject_check(point(1,s),p,d,lambda job,rule,payload,check:check({'span':'书桌上有两支钢笔'}))
    def test_denial_cannot_be_reopened(self):
        def denied(*x):self.fail()
        self.assertEqual(reconsider(point(1,'我不想存这些，别记了。'),dict(REJECT),denied),REJECT)
    def test_exclude_future_part_preserve_current_detail(self):
        fact='我的工具车有两个独立的抽屉。'
        s=fact+'我打算以后放钳子。'
        p=dict(REJECT,write='fact',span=s,kind='事实')
        out=reconsider(point(1,s),p,lambda job,rule,payload,check:check({'span':fact}))
        self.assertEqual(out['span'],fact)
    def test_no_unsupported_reference_in_standalone_memory(self):
        s='他家客厅放着一台很旧的唱片机'
        p=dict(REJECT,write='fact',span=s,kind='事实')
        d=decision('add',s)
        out=subject_check(point(1,s),p,d,lambda job,rule,payload,check:check({'span':''}))
        self.assertEqual(out['action'],'skip')
    def test_relative_date_with_subject_is_not_an_orphan_pronoun(self):
        s='这周日上午我带乐谱去北门排练。'
        p=dict(REJECT,write='fact',span=s,kind='约定')
        d=decision('add',s)
        self.assertEqual(subject_check(point(1,s),p,d,lambda *x:self.fail('date is not a pronoun')),d)
    def test_continuation_is_private_but_deliberate_lookup_can_surface(self):
        from union import context_only
        from test_union import decision
        d=decision('append','第二排多一张椅子',1,'第二排',1,'第二排')
        self.assertTrue(context_only(dict(read='ambient'),d))
        for mode in ('advice','lookup'):
            self.assertFalse(context_only(dict(read=mode),d))
        self.assertFalse(context_only(dict(read='ambient'),dict(d,pick=2)))
