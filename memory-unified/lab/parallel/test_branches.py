"""Deterministic coverage in addition to the macOS semantic replay."""
import math
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
for part in ('runtime', 'runtime/work', 'lab/activation'):
    sys.path.insert(0, str(ROOT / part))
from branch_retrieval import CandidateIndex, QueryEngine, Expired
from residency import Residency


def rows():
    return [dict(id=str(i), text=t, group=str(i), summary=t, ambient=True, retention=.75,
                 categories=['事件'], neighbors=[])
            for i, t in enumerate(('夜班排练', '乙组改期', '东门钥匙', '小陶工期', '蓝色纸盒', '登山日记', '桥头', '河滩'))]


def vector(position):
    return struct.pack('<640f', *(float(j == position) for j in range(640)))


def build(data, check=lambda: True):
    source = {r['id']:r for r in data}
    return CandidateIndex(data, lambda r: vector(int(r['id'])), lambda k: source[k], check)


class BranchTests(unittest.TestCase):
    def test_exact_semantic_recall_no_shared_words_parallel_agrees(self):
        index = build(rows())
        for count in (1, 4):
            with QueryEngine(index, count, Residency) as search:
                result = search.find('露营手册', vector(5))
                self.assertEqual(result.ids[0], '5')
                self.assertTrue(result.reads)
                self.assertEqual(search.unload(), len(result.ids))
                self.assertEqual(search.resident.stats()['active'], 0)
                self.assertEqual(search.find('露营手册', vector(5)).ids, result.ids)

    def test_weighted_edges_keep_counterevidence_and_block_denied_links(self):
        data = rows()
        data[0]['neighbors'] = [dict(id='7',layer=1,weight=.91),dict(id='6',layer=2,weight=.8)]
        data[0]['blocked'] = ['6']
        with QueryEngine(build(data), 1, Residency) as search:
            result = search.find('夜班排练', vector(0))
            self.assertGreater(result.gain['7'], 0)
            self.assertNotIn('6',result.gain)
            self.assertIn('7',result.ids)
            self.assertEqual(result.ids[0], '0')

    def test_draft_cancel_or_eligibility_change_releases_view(self):
        ok = [True]
        with QueryEngine(build(rows(),lambda:ok[0]), 1, Residency) as search:
            result = search.preview('夜班排练')
            self.assertTrue(result)
            self.assertEqual(search.reads,0)
            self.assertEqual(search.preview(''), ())
            ok[0] = False
            with self.assertRaises(Expired):
                search.find('夜班排练', vector(0))
            self.assertFalse(search.warm)

    def test_invalid_page_and_nonfinite_vector_fail_closed(self):
        data = rows()
        with QueryEngine(build(data), 1, Residency) as search:
            with self.assertRaises(ValueError):
                search.find('夜班排练',struct.pack('<640f', *([math.nan]*640)))
        with QueryEngine(build(data), 1, Residency) as search:
            data[0]['text'] = 'changed underneath'
            with self.assertRaises(Expired):
                search.find('夜班排练',vector(0))

    def test_no_text_forbidden_at_index_boundary(self):
        data = rows()
        data[0]['ambient'] = False
        with self.assertRaises(ValueError):
            build(data)




class EventPaths(unittest.TestCase):
    def test_month_support_is_separate_from_recorded_at_and_incomplete_dates(self):
        data = rows()
        for j, r in enumerate(data):
            r.update(text=f'{j+5}月在海滩复查',summary='海滩工作',at='2026-01-01')
        index = build(data)
        self.assertTrue(index.paths('十一月海滩')[2])
        self.assertFalse(index.paths('一月海滩')[2])
        self.assertFalse(index.paths('十三月海滩')[2])
        with QueryEngine(index, 1, Residency) as engine:
            self.assertEqual(engine.find('十一月海滩',vector(40)).ids[0],'6')

    def test_strong_intersection_survives_large_uninformative_postings(self):
        data = [dict(id=str(j),group=str(j),text=('月光' if j%2==0 else '大地')+
                     ('湖水' if j%3==0 else '海洋')+('11月' if j==4092 else '7月'),
                     summary='风景',ambient=True,categories=[]) for j in range(4100)]
        with QueryEngine(CandidateIndex(data,lambda r:vector(0),lambda k:data[int(k)],lambda:True), 4, Residency) as engine:
            self.assertEqual(engine.find('十一月的月光与湖水',vector(30)).ids[0],'4092')


if __name__=='__main__':
    unittest.main()
