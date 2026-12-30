import unittest
from need import validate, frame
from context import Stale

class FrameTests(unittest.TestCase):
    def test_only_user_lines_and_clock_go_to_frame(self):
        def call(job,policy,payload,check):
            self.assertEqual(set(payload),{'now','text','recent'})
            self.assertEqual(payload['recent'],['先把卡收好'])
            return check(dict(mode='ambient',step='acting',anchor='准备出门',goal='出门',plain='确认出门',subject='本人'))
        out=frame(dict(at='2026-11-09T12:34:00+08:00',text='准备出门',book='hidden',pool=['hidden']),['先把卡收好'],call)
        self.assertEqual(out['step'],'acting')
    def test_recent_words_cannot_replace_current_evidence(self):
        with self.assertRaises(Stale):
            validate(dict(mode='ambient',step='acting',anchor='另起炉灶',goal='回家',plain='招呼',subject='本人'),'我要回家')
    def test_quiet_exits_before_model(self):
        with self.assertRaises(Stale):
            frame(dict(at='',text='别翻旧账'),[],None)
