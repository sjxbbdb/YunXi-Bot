import datetime as dt,uuid,unittest,time
from engine import Memory,Stale
class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.m=Memory('x'+uuid.uuid4().hex[:9]);self.addCleanup(self.m.close)
    def test_history_is_distinct_from_a_fact(self):
        m=self.m
        self.assertEqual(m.ingest('那张风筝的照片像小帆船。',archive=True)['op'],'archive')
        self.assertEqual(m.stats()['active'],0)
        self.assertIn('小帆船',m.past('风筝')[0]['text'])
        self.assertFalse(m.past('摩天轮'))
        self.assertEqual(m.ingest('风筝配色先别记。',archive=True)['op'],'skip')
        self.assertEqual(len(m.past('风筝')),1)
        self.assertEqual(m.ingest('我每次坐船都会买一张明信片。')['op'],'add')
    def test_change_invalidates_views(self):
        m=self.m
        r=m.save('我每天都用蓝色钢笔。');v=r['version']
        self.assertTrue(m.past('钢笔'))
        p=m.organize();self.assertIn('蓝色',str(p['summary']))
        m.act('mute',v)
        self.assertFalse(m.past('钢笔'));self.assertNotIn('蓝色',str(m.organize()))
        self.assertIn('钢笔',m.quote(v)['text'])
        m.act('unmute',v)
        new=m.save('我每天都用黑色钢笔。',replace=v)['version']
        self.assertNotIn('蓝色',str(m.past('钢笔')))
        self.assertRaises(Stale,m.quote,v)
        self.assertRaises(Stale,m.act,'trash',new)
        approval=m.preview(new)
        m.act('pin',new)
        self.assertRaises(Stale,m.act,'trash',new,approval=approval)
        m.act('trash',new,approval=m.preview(new))
        self.assertFalse(m.past('钢笔'))
        m.act('restore','#1')
        self.assertIn('黑色',str(m.past('钢笔')))
    def test_timestamps_history_scope(self):
        m=self.m
        day=dt.date.today()-dt.timedelta(days=5)
        then=dt.datetime.combine(day,dt.time(10)).astimezone()
        m.save('我平时出门会带速写本。',when=then)
        self.assertEqual(len(m.past('速写本',day=str(day))),1)
        self.assertEqual(len(m.past('速写本',day=str(day+dt.timedelta(days=1)))),0)
        with Memory('x'+uuid.uuid4().hex[:9]) as other:self.assertFalse(other.past('速写本'))
if __name__=='__main__':unittest.main()
