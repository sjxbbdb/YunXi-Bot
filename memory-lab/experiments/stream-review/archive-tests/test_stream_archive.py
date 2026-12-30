"""Check actual historical reply shapes offline. No timing or model simulation."""
import json, unittest
from pathlib import Path
from stream_decoder import ReplyDecoder

class TestArchive(unittest.TestCase):
    def test_all_old_bodies_roundtrip_both_field_orders(self):
        old=Path(__file__).resolve().parents[3]/'old'
        tested=0
        for p in sorted(old.glob('scope-*.jsonl')):
            for line in p.read_text().splitlines():
                r=json.loads(line)
                obj=dict(use=bool(r['deliver']),reply=r['response'])
                for reversed_order in (False,True):
                    raw=json.dumps(dict(reversed(list(obj.items()))) if reversed_order else obj,
                        ensure_ascii=reversed_order,separators=(',',':'))
                    dec=ReplyDecoder(bool(r['offered']))
                    previous=''
                    for char in raw:
                        out=dec.feed(char)
                        self.assertTrue(out.startswith(previous) and obj['reply'].startswith(out))
                        if reversed_order and char!='}':self.assertFalse(out)
                        previous=out
                    self.assertEqual(previous,obj['reply'])
                    self.assertEqual(dec.finish(raw),obj)
                tested+=1
        self.assertEqual(tested,768)
