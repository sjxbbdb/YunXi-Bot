import unittest
from test_applicable import Q,ROW,D
from context import Stale
from unittest.mock import patch
from sample_response import respond

class TestOutput(unittest.TestCase):
    def setUp(self):
        self.out=dict(deliver='a',pick='a',level=1,decision=D,revision='r0',
                      allowed=dict(quote=D['quote'],at=ROW['at'],conditional=True))
        self.good=('r0',{'a':ROW})
    def test_nondisclosure(self):
        def reply(job,policy,data,check):
            self.assertEqual(set(data),{'now','text','recent','evidence'})
            self.assertEqual(data['evidence'],{})
            self.assertNotIn(D['quote'],str(data))
            return check(dict(reply='好呀'))
        with patch('sample_response.inspect',return_value=self.good):
            respond(None,Q,dict(self.out,deliver='',allowed={}),reply)
            with self.assertRaises(Stale):respond(None,Q,dict(self.out,deliver=''),reply)
    def test_change_after_generation_discards_reply(self):
        def reply(job,policy,data,check):return check(dict(reply='好呀'))
        with patch('sample_response.inspect',side_effect=[self.good,('r2',{})]):
            with self.assertRaises(Stale):respond(None,Q,self.out,reply)
    def test_must_preserve_qualification(self):
        with patch('sample_response.inspect',return_value=self.good):
            with self.assertRaises(Stale):
                respond(None,Q,dict(self.out,allowed=dict(self.out['allowed'],conditional=False)),None)
