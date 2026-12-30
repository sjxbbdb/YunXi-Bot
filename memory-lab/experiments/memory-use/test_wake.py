import unittest
from context import Stale
from wake import activate, grade, propagate, prior, Attention, decide, inspect
from union import Lab
AT='2026-05-01T18:00:00+08:00'
Q=dict(at='2026-11-01T18:00:00+08:00',text='我推着车到了楼下，发现前轮没气。')
def stub(job,policy,data,check):
    if job=='plan':
        return check(dict(read='none',cue='',kind='',write='skip',span=''))
    assert job=='wake' and all(set(x)=={'i','note','at'} for x in data['candidates'])
    return check(dict(i=1,quote='前轮没气',anchor='前轮没气',match='exact',use='action',
                      time='past',mode='ambient',ambiguity=False,rival=0,reason='有现成解决办法'))
class WakeTest(unittest.TestCase):
    def test_cold_and_none_can_wake_without_permanent_reinforcement(self):
        with Lab('trial') as m:
            m.cli('--at',AT,'add','a','自行车前轮没气，去门口传达室借气筒就行')
            original=m.db().read_bytes()
            self.assertFalse(m.view(Q)['records'][0]['ambient'])
            result=activate(m,Q,[],stub)
            self.assertEqual(result['pick'],'a')
            self.assertEqual(original,m.db().read_bytes())
            m.cli('--at',AT,'mute','z','a')
            self.assertFalse(activate(m,Q,[],stub)['pick'])
    def test_model_must_not_recover_muted_dependency(self):
        with Lab('proof') as m:
            for name in ('a','b','c','d'):
                m.cli('--at',AT,'add',name,'前轮没气去门口借气筒'+name)
            m.cli('--at',AT,'derive','dep','d','a+b|c')
            m.cli('--at',AT,'mute','ma','a')
            self.assertIn('d',inspect(m,Q)[1])
            m.cli('--at',AT,'mute','mc','c')
            self.assertNotIn('d',inspect(m,Q)[1])
    def test_revision_change_must_stop_before_using_answer(self):
        with Lab('race') as m:
            m.cli('--at',AT,'add','a','自行车前轮没气，去门口传达室借气筒就行')
            def stale(job,*args):
                if job=='wake':m.cli('--at',AT,'mute','m','a')
                return stub(job,*args)
            with self.assertRaises(Stale):activate(m,Q,[],stale)
    def test_graph_is_bounded_and_not_proof(self):
        self.assertAlmostEqual(propagate(.9,.8,1,1),.72)
        self.assertAlmostEqual(propagate(.9,.8,1,100),.072)
        self.assertEqual(propagate(.9,.8,3,1),0)
        self.assertAlmostEqual(grade(.74,0,.72,0),.79616)
    def test_window_never_reheats_its_own_hit_or_carries_across_session(self):
        a=Attention()
        a.advance('a',True,'s')
        self.assertEqual(a.peek('s'),{'a':.5})
        a.advance('a',False,'s')
        self.assertEqual(a.peek('s'),{'a':.25})
        a.advance('a',False,'s')
        self.assertFalse(a.peek('s'))
        a.advance('x',True,'s')
        self.assertFalse(a.peek('other'))
        self.assertEqual(prior(['有人叫我去买菜','不要记这个','这下一切都好了']),['这下一切都好了'])
    def test_missing_quote_or_unusable_condition_is_not_permission(self):
        data=dict(i=1,quote='不存在',anchor='前轮没气',match='exact',use='action',time='past',mode='ambient',ambiguity=False,rival=0,reason='合适')
        with self.assertRaises(Stale):decide(data,[{'text':'前轮没气'}],[Q['text']])
        with self.assertRaises(Stale):decide(dict(data,quote='前轮没气',i=True),[{'text':'前轮没气'}],[Q['text']])
    def test_quiet_turn_never_reaches_model(self):
        self.assertFalse(activate(None,dict(Q,text='别翻旧账'),[],None)['pick'])

class BoundaryTest(unittest.TestCase):
    def test_old_version_and_derived_links_do_not_bypass_denial(self):
        with Lab('deny') as m:
            for x in (('add','a','先到南城客运站接人'),('add','b','南城站侧门封了'),
                      ('link','yes','id:a','id:b','direct','上次一起确认'),
                      ('link','no','id:a','id:b','deny','实际地点不同')):
                m.cli('--at',AT,*x)
            self.assertFalse(inspect(m,Q)[1]['a']['neighbors'])
            m.cli('--at',AT,'revise','new','a','现在改到南城地铁站')
            self.assertNotIn('a',inspect(m,Q)[1])
            m.cli('--at',AT,'expire','gone','new','2026-05-03T09:00:00+08:00')
            self.assertNotIn('new',inspect(m,Q)[1])
    def test_repeat_100_reads_and_cool_boundary_are_observational(self):
        with Lab('age') as m:
            m.cli('--at',AT,'add','s','捡到的贝壳装在空饼干桶里')
            a=m.get_at({'at':'2026-05-12T18:00:00+08:00'},'wake-view')['records'][0]
            self.assertTrue(a['ambient'])
            original=m.db().read_bytes()
            for _ in range(100):
                b=inspect(m,Q)[1]['s']
                self.assertFalse(b['ambient'])
            self.assertEqual(original,m.db().read_bytes())
    def test_graph_can_add_new_candidate_not_just_boost_top_results(self):
        from wake import rank
        records={'a':dict(text='南山客运站南门乘车换乘',summary='南山客运站',group='g',categories=['地点'],
                           neighbors=[dict(id='b',layer=1,weight=.92)]),
                 'b':dict(text='登记出示证件',summary='出示证件',group='b',categories=['手续'],neighbors=[])}
        for n in range(20):
            records['d'+str(n)]=dict(text='南门车站附近买票'+str(n),summary='票',group=str(n),categories=['票'],neighbors=[])
        p=dict(cue='',kind='')
        _,trace=rank('南山客运站南门乘车换乘',[],p,records)
        self.assertIn('edge',trace['b']['routes'])
    def test_high_scores_do_not_bypass_purpose_conflict_or_ambiguity(self):
        from wake import score
        d=dict(match='exact',use='action',mode='advice',time='fit',ambiguity=False)
        for change in [dict(time='conflict'),dict(use='background'),dict(ambiguity=True),dict(match='none')]:
            self.assertFalse(score(dict(d,**change),{'retention':1},
                  dict(g=1,sim=1,degraded=False),.5)['accepted'])
