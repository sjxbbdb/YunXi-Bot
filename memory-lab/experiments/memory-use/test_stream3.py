from engine import *
import unittest
from unittest.mock import patch
class Ongoing(unittest.TestCase):
    def setUp(self):
        self.m=Memory('z'+ident())
        self.addCleanup(self.m.close)
    def test_commit_only_durable_user_facts_and_switch_topics(self):
        m=self.m
        first=m.turn('我习惯把小相机放在黄色背包内侧的暗袋里。')
        self.assertEqual(first['write']['op'],'add')
        q=m.turn('那个还在吗？')
        self.assertTrue(q['linked'])
        self.assertEqual(q['write']['op'],'skip')
        self.assertFalse(m.turn('换个话题，路上有点堵。')['linked'])
        self.assertFalse(m.turn('那个还在吗？')['linked'])
        self.assertFalse(m.turn('那个还在吗？',session='other')['linked'])
        self.assertEqual(m.stats()['active'],1)
    def test_ordinary_nonstored_anchor_lives_only_in_session(self):
        m=self.m
        m.turn('白石书院门外那棵树真好看。')
        self.assertTrue(m.turn('它还会长高吗？')['linked'])
        self.assertFalse(m.past('白石书院'))
        self.assertFalse(m.turn('它还会长高吗？',session='other')['linked'])
    def test_idle_index_and_resume(self):
        m=self.m;m.save('我每天习惯散步回来浇花。')
        for i in range(80):
            if (m.cache/'derived.json').exists():break
            time.sleep(.025)
        self.assertTrue((m.cache/'derived.json').exists())
        with Memory(m.book,create=False) as n:
            self.assertTrue(n.start('session2'))
            self.assertTrue(n.past('浇花'))
    def test_alias_context_with_evidence_and_revocation(self):
        m=self.m
        k=m.save('我同事沈青也叫青禾。')['version'];h=m.save('青禾喜欢早上喝淡茶。')['version']
        row=m.recall('想给同事沈青选个小礼物，什么合适？')
        self.assertIn('淡茶',str(row['records']))
        self.assertEqual(set(row['records'][0]['refs']),{k,h})
        m.act('mute',k)
        self.assertNotIn('淡茶',str(m.recall('想给同事沈青选个小礼物，什么合适？')['records']))
    def test_conflict_not_promoted_by_lookup(self):
        m=self.m
        m.save('北风项目负责人是明月。')
        m.save('北风项目负责人是钟书。')
        self.assertTrue(m.lookup('北风项目负责人是谁？')['ambiguous'])
        self.assertFalse(m.recall('北风项目负责人找我谈工作。')['records'])
    def test_delayed_computation_cannot_reheat_a_muted_fact(self):
        m=self.m;m.cloud=True
        started=threading.Event();released=threading.Event()
        def delayed(*args):
            started.set();released.wait(3);return {1:dict(keys=['香芋'],domains=['餐饮'],event='点餐')}
        with patch('frames.request',side_effect=delayed):
            v=m.save('我平时喜欢喝香芋奶茶。')['version']
            self.assertTrue(started.wait(4))
            m.act('mute',v);released.set();m.flush()
            self.assertFalse(m._features(current_view(m.book,None)))
            self.assertNotIn('香芋',(m.cache/'derived.json').read_text())
    def test_state_after_invalid_cache(self):
        m=self.m;m.save('我养了一盆小薄荷。');m.flush()
        (m.cache/'derived.json').write_text('{corrupt')
        with Memory(m.book) as fresh:self.assertTrue(fresh.past('薄荷'));self.assertIn('薄荷',str(fresh.organize()))
    def test_do_not_retain_or_transmit_sensitive_message(self):
        m=self.m
        m.save('我每次去河心岛都会给外婆寄一张水鸟明信片。');m.flush()
        m.cloud=True
        with patch('match3.select',return_value=([],{'route':'relation','degraded':False})) as remote,patch('frames.request') as semantic:
            for text in ('到河心岛了，取件验证码是示例。','别存这条，我正在河心岛找邮局。'):
                r=m.turn(text,archive=True)
                self.assertEqual(r['write']['op'],'skip')
                self.assertFalse(r['recall']['records'])
                self.assertFalse(m.recall(text,mode='semantic')['records'])
            remote.assert_not_called()
            semantic.assert_not_called()
            self.assertFalse(m.past('取件'))
