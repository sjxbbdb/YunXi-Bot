import unittest
from stream_io import Turn,visible
from context import Stale,require
from stream_run import process,load,CueSession,Sim,now

class Sink:
    def __init__(self):self.ops=[]
    def register(self,id):pass
    def release(self,id):pass
    def send(self,**record):self.ops.append(record)
    def get(self,id,timeout):
        evt={'send':'sent','partial':'first','commit':'complete'}
        return dict(event=evt[self.ops[-1]['op']],ms=now())
class Truncated(Sim):
    def send(self,**kwargs):
        super().send(**kwargs)
        self.items.queue[-1]['body']['status']='incomplete'
class TestGuard(unittest.TestCase):
    def test_retract_partial_on_failure(self):
        sink=Sink()
        r=process(load('locked')[0],CueSession(),Turn(Truncated(),sink,0,'synthetic','1',output=False))
        self.assertTrue(r.get('error'))
        self.assertEqual(sink.ops[-1]['op'],'cancel')
        self.assertNotIn('commit',[m['op'] for m in sink.ops])
        self.assertFalse(r['response'] or r['deliver'])
    def test_first_visibility_requires_revalidation(self):
        sink=Sink()
        turn=Turn(Sim(),sink,0,'synthetic','1',output=False)
        turn.start('测试')
        turn.verify=lambda:require(False,'revoked')
        turn.unchanged=lambda:None
        with self.assertRaises(Stale):turn.show('中文')
        self.assertEqual([m['op'] for m in sink.ops],['send'])
    def test_subsequent_fragment_rechecks_ledger(self):
        sink=Sink()
        turn=Turn(Sim(),sink,0,'synthetic','1',output=False)
        turn.start('测试')
        turn.unchanged=lambda:None
        turn.show('你')
        turn.unchanged=lambda:require(False,'revoked')
        with self.assertRaises(Stale):turn.show('你好')
        self.assertEqual(sink.ops[-1]['text'],'你')
    def test_no_punctuation_wrapper_or_invisible_marker(self):
        self.assertFalse(visible(' \u200b\n\ufeff'))
        sink=Sink()
        r=process(load('locked')[2],CueSession(),Turn(Sim(),sink,0,'synthetic','3',output=False))
        self.assertEqual(sink.ops[1]['text'],'你')
        self.assertEqual(r['response'],'你好，测试。')
        self.assertEqual(r['events'][-1]['job'],'reply')
        self.assertTrue(all(e['stream']==(e['job']=='reply') for e in r['events']))
