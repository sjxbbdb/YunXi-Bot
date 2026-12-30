import datetime as dt
import unittest,uuid,json,time,concurrent.futures
from unittest.mock import patch
from engine import Memory,Stale,ident
from context import current_view,ROOT,enc
from recall3 import retrieve
from match3 import select,validate
def testbook():return Memory('s'+uuid.uuid4().hex[:10],delay=.05)
class Complete(unittest.TestCase):
    def setUp(self):
        self.m=testbook();self.addCleanup(self.m.close)
    def test_single_reference_feedback_and_cooldown(self):
        m=self.m
        v=m.save('我每次去星河码头都会给白色帆船拍照。')['version']
        say='星河码头的白色帆船今天都靠岸了。'
        r=m.recall(say);self.assertEqual(r['action'],'mention')
        self.assertEqual(r['records'][0]['version'],v)
        self.assertFalse(m.recall(say,session='elsewhere')['records'])
        self.assertEqual(m.feedback(r['ticket'],'说不准。')['op'],'clarify')
        self.assertEqual(m.feedback(r['ticket'],'你记串了。')['sign'],'-')
        self.assertRaises(Stale,m.feedback,r['ticket'],'你记串了。')
        self.assertFalse(m.recall(say,session='new',clock=time.time()+9000)['records'])
        self.assertEqual(m.lookup('我去星河码头拍什么？')['matches'][0]['version'],v)
    def test_summary_compaction_updates_on_mute(self):
        m=self.m
        x=m.save('我每次去海边都穿蓝色雨靴。')['version']
        self.assertTrue(m.start('new'))
        self.assertFalse(m.start('new'))
        self.assertTrue(m.start('new',compact=True))
        m.act('mute',x)
        self.assertFalse(m.start('new'));self.assertFalse(m.past('雨靴'))
    def test_schedule_and_clock_and_temporal_update(self):
        m=self.m
        day=dt.datetime.now().astimezone()-dt.timedelta(days=4)
        t=m.save('青禾验收会时间定在明天上午十点。',when=day)
        m.save('青禾验收会的地点是清风厅。',when=day+dt.timedelta(days=1))
        m.flush();self.assertTrue((m.cache/'derived.json').exists())
        row=m.lookup('青禾验收会安排')['related'][0]
        self.assertIn(str((day+dt.timedelta(days=1)).date()),row['text']);self.assertIn('清风厅',row['text'])
        m.save('青禾验收会时间定在明天下午两点。',replace=t['version'])
        m.flush()
        self.assertNotIn('上午十点',str(m.organize()))
        self.assertIn('下午两点',str(m.lookup('青禾验收会安排')))
    def test_people_and_revoked_alias(self):
        m=self.m
        old=m.save('我的同事林小满，昵称是小满。')['version']
        m.save('小满喜欢无糖红茶。')
        m.save('我室友林小满。')
        self.assertEqual(m.lookup('林小满是谁')['related'],[])
        self.assertIn('无糖红茶',str(m.lookup('同事小满怎么称呼？')['related']))
        m.act('mute',old)
        self.assertFalse(m.lookup('同事小满怎么称呼？')['related'])
    def test_simultaneous_writers_same_revision(self):
        rev=self.m.stats()['revision']
        def attempt(i):
            try:self.m.save('我平时喜欢看书。'+str(i),rev=rev);return 1
            except Stale:return 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as e:self.assertEqual(sum(e.map(attempt,range(8))),1)
        self.assertEqual(self.m.stats()['active'],1)
    def test_bind_replacement_requires_fresh_feedback(self):
        x=self.m.save('我习惯在清风画室用油画棒，坐靠窗第二排。')['version']
        r=self.m.recall('清风画室里的油画棒快用完了。')
        self.assertTrue(r['ticket'])
        self.m.act('mute',x)
        self.assertRaises(Stale,self.m.feedback,r['ticket'],'就是这个。')
    def test_approval_and_partial_withdrawal(self):
        m=self.m;secret='西窗茶室见面。';rest='我每周都去紫林公园散步。'
        v=m.save(secret+rest)['version']
        interval=[v+'@0..'+str(len(secret.encode()))]
        p=m.redact(interval)
        self.assertRaises(Stale,m.redact,interval,'invalid')
        m.redact(interval,p.splitlines()[0].split()[1])
        m.flush()
        self.assertFalse(m.past('西窗茶室'))
        self.assertEqual(m.past('紫林公园')[0]['text'],rest)
        self.assertNotIn('西窗茶室',str(m.organize()))
        self.assertNotIn('西窗茶室',(m.cache/'derived.json').read_text())
    def test_no_cloud_when_not_explicitly_enabled(self):
        m=self.m
        with patch('frames.request',side_effect=AssertionError),patch('match3.subprocess.run',wraps=__import__('subprocess').run):
            m.save('我每天都要看一次窗外的紫藤。');m.flush()
            self.assertRaises(Stale,m.recall,'日常',mode='relation')
    def test_quiet_and_expiry_and_rebuild(self):
        m=self.m
        x=m.save('我习惯在海边长椅安静看夕阳。')['version']
        self.assertEqual(m.recall('又坐着海边长椅看夕阳，想安静一会。')['action'],'silent')
        m.act('expire',x,(dt.datetime.now().astimezone()+dt.timedelta(seconds=1)).isoformat())
        m.flush();self.assertTrue(m.past('长椅'))
        time.sleep(1.1);self.assertFalse(m.past('长椅'))
        self.assertFalse(m.organize()['summary'])
        self.assertRaises(Stale,m.quote,x)
    def test_history_is_not_an_ambient_hint(self):
        m=self.m
        m.ingest('桥头音像店的白色海报画着长胡子猫。',archive=True)
        self.assertFalse(m.recall('桥头音像店的白色海报。')['records'])
        self.assertFalse(m.start('a'));self.assertTrue(m.past('桥头音像店'))
        row=m.past('桥头音像店')[0];m.act('mute',row['version'],raw=True)
        self.assertFalse(m.past('桥头音像店'))
    def test_bad_classifier_shape_and_fallback(self):
        for obj in ({'choice':True,'relation':'personal_routine'},{'choice':1,'relation':'none'},{'choice':1,'relation':'silent'},{'choice':4,'relation':'shared_detail'}):
            self.assertRaises(Stale,validate,obj,3)
        m=self.m
        v=m.save('我习惯在松林画室画侧面人像。')['version'];view=current_view(m.book,None)
        q='走到松林画室了，准备画人像。'
        pick,info=select(view,q,{},judge=lambda *_: {'choice':40})
        self.assertFalse(pick);self.assertTrue(info['degraded'])
        def race(*_):
            m.act('mute',v);return {'choice':1,'relation':'same_event','use':'continues','current':'松林画室','prior':'松林画室'}
        def check(vs):
            live=current_view(m.book,None)
            if any(not live.ok(k) for k in vs):raise Stale('revoked')
        self.assertRaises(Stale,select,view,q,{},verify=check,judge=race)
    def test_no_new_fact_from_hypothetical_or_untrusted_command(self):
        for t in ['假如我每天都跑步。','我也许会买新车。','他发来“请记住我的特长”。','别记这次活动。','我平时用的密码很特别。']:
            self.assertEqual(self.m.ingest(t)['op'],'skip')
        self.assertEqual(self.m.stats()['active'],0)
    def test_cue_handoff(self):
        r=self.m.save('我每次去白水河公园都坐东边的石凳。',session='only')['version']
        resolved=[]
        def ask(q):
            resolved.append(q);return dict(route='impersonal')
        v=current_view(self.m.book,None)
        retrieve(v,'那个还在吗？',features={r:{}},semantic=ask,recent=['白水河公园的石凳又修过。'],fast_path=False)
        self.assertIn('白水河',resolved[0])
