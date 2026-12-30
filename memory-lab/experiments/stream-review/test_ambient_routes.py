"""Boundaries for the new implicit-only paths, without access to grading data."""
import unittest
from on_demand import decide
from context import Stale

class AmbientRoutes(unittest.TestCase):
    def entry(self, a=2, h=2, v=3.5, **kw):
        return dict(dict(anchors=a, context=h, value=v, paths=['lex','tree','sim'], gain=0, conflict=False, support=True),**kw)
    def run_gate(self,*tr,mode='ambient',reason='unique',links=(),text='桌上两个白瓷碗，碗底还画着圈。',note='我平时用白瓷碗，碗底有一个小圆圈。'):
        rows=[dict(z,id=str(i)) for i,z in enumerate(tr)]
        pool=[dict(id=z['id'],text=note) for z in rows]
        return decide(text,mode,reason,pool,rows,{z['id']:dict(degraded=False,sim=.96) for z in rows},links)
    def test_weak_all_candidates(self):
        r=self.run_gate(self.entry(1,0),self.entry(1,0,3.1),reason='rivals')
        self.assertEqual((r['route'],r['reason']),('plain','implicit_weak'))
        self.assertEqual(self.run_gate(self.entry(1,0),self.entry(0,1,3.1),reason='rivals')['route'],'review')
        self.assertEqual(self.run_gate(self.entry(1,0),self.entry(2,0,3.1),reason='rivals')['route'],'review')
    def test_strong_time_bound(self):
        r=self.run_gate(self.entry())
        self.assertEqual((r['route'],r['reason'],r['time']),('direct','implicit_strong','habit'))
        self.assertEqual(self.run_gate(self.entry(),self.entry(1,0,2.95))['route'],'direct')
    def test_rival_or_tie_stays_review(self):
        for second in [self.entry(1,1,2.4),self.entry(1,0,2.98)]:
            self.assertEqual(self.run_gate(self.entry(),second)['route'],'review')
        self.assertEqual(self.run_gate(self.entry(),reason='rivals')['route'],'review')
    def test_partial_evidence_stays_review(self):
        for z in [self.entry(2,1),self.entry(1,2),self.entry(paths=['lex','sim']),self.entry(support=False)]:
            self.assertEqual(self.run_gate(z)['route'],'review')
    def test_authorization_and_change_guards_precede_either_path(self):
        for a,h in [(2,2),(1,0)]:
            for extra in [dict(conflict=True),dict(gain=.25)]:
                self.assertEqual(self.run_gate(self.entry(a,h,**extra))['route'],'review')
            for opts in [dict(reason='time_or_change'),dict(links=[('x','y')]),dict(text='上次改成白瓷碗了。'),dict(note='只有客人来才用白瓷碗。')]:
                self.assertEqual(self.run_gate(self.entry(a,h),**opts)['route'],'review')
    def test_explicit_user_needs_are_unchanged(self):
        for mode in ('lookup','advice'):
            self.assertEqual(self.run_gate(self.entry(1,0),mode=mode)['route'],'review')
            self.assertEqual(self.run_gate(self.entry(),mode=mode)['route'],'review')
        self.assertEqual(self.run_gate(self.entry(0,0),reason='indirect')['reason'],'weak_background')
