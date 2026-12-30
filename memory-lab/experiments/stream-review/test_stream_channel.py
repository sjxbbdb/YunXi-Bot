import sys, unittest, queue
from unittest.mock import patch
from context import Stale
from stream_io import Pipe

class TestAuthWait(unittest.TestCase):
    def test_only_interactive_startup_waits_for_native_resolution(self):
        timeouts=[]
        get=queue.Queue.get
        def inspect(q,*,timeout=None):
            timeouts.append(timeout)
            return get(q,timeout=timeout)
        helper=[sys.executable,'-c','print(\'{"ready":true}\', flush=True); input()']
        with patch.object(queue.Queue,'get',inspect):
            with Pipe(*helper,'--stream'): pass
            with Pipe(*helper): pass
        self.assertIsNone(timeouts[0])
        self.assertTrue(0<timeouts[1]<=60)
    def test_denial_and_eof_fail_closed(self):
        for code in ('print(\'{"ready":false}\')','pass'):
            with self.assertRaises(Stale):Pipe(sys.executable,'-c',code,'--stream')
