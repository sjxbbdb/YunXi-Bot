"""Regression requirements for the isolated, rebuildable index."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import native_nl
from context import Stale
from mv_store import Nodes, build, similarities, scaled


def record(key, text, group=None, summary=None):
    return dict(id=key, text=text, summary=summary or text, group=group or key,
                categories=['经验记忆'], neighbors=[], ambient=True, retention=.6)


class VectorTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.view = {'k': record('k', '做糕点我用小烤盘，大烤盘上次烤出来边缘太干。')}

    def get(self, book='demo', view=None, check=lambda: True):
        return build(self.root, book, self.view if view is None else view, check)

    def test_distinguishes_two_high_scores(self):
        self.assertLess(scaled(.970693), scaled(.974642))
        self.assertLess(scaled(.974642), scaled(.985))

    def test_every_layer_owns_multiple_vectors_and_restarts(self):
        first = self.get()
        self.assertEqual({1, 2, 3}, {n.layer for n in first.nodes.values()})
        for n in first.nodes.values():
            self.assertGreaterEqual(len(n.vectors), 2)
            self.assertTrue(all(len(v) == 640 for v in n.vectors.values()))
        with patch('mv_store.analyze', side_effect=AssertionError('re-encoded')):
            second = self.get()
        self.assertEqual(first.nodes, second.nodes)
        self.assertEqual(second.stats['rebuilt'], 0)
        self.assertEqual(second.stats['reused'], 3)
        self.assertNotIn(self.view['k']['text'], second.path.read_text())
        self.assertEqual(second.path.stat().st_mode & 0o777, 0o600)

    def test_corruption_and_model_change_rebuild_without_authority(self):
        first = self.get()
        first.path.write_bytes(b'{broken')
        x = self.get()
        self.assertEqual(x.nodes, first.nodes)
        self.assertIn('invalid_cache', x.stats['degraded'])
        with patch('mv_store.model_id', return_value='new-model'):
            self.assertEqual(self.get().stats['reused'], 0)

    def test_no_foreign_book_or_hidden_node(self):
        self.get()
        x = self.get('other', {})
        self.assertFalse(x.nodes)
        self.assertEqual(x.stats['reused'], 0)

    def test_revoke_while_building(self):
        with self.assertRaises(Stale):
            self.get(check=lambda:False)
        self.assertFalse(list(self.root.glob('*.mvindex')))

    def test_changed_group_and_expired_member_invalidate_parents(self):
        view = {s:record(s, t, 'g', '出发前检查行李。') for s,t in
              [('x','我出发前会检查门锁。'), ('y','我带相机时会检查电池。')]}
        x = self.get(view=view)
        del view['x']
        y = self.get(view=view)
        self.assertEqual(y.stats['reused'], 1)
        self.assertEqual(y.stats['rebuilt'], 2)
        self.assertTrue(all('x' not in n.sources for n in y.nodes.values()))
        self.assertNotEqual(x.nodes, y.nodes)
        self.assertFalse(self.get(view={}).nodes)

    def test_symlinks_fail_closed(self):
        fp = self.get().path
        fp.unlink()
        target = self.root/'elsewhere'
        target.write_text('untouched')
        fp.symlink_to(target)
        with self.assertRaises((OSError,Stale)):
            self.get()
        self.assertEqual(target.read_text(),'untouched')

class RoleRanking(unittest.TestCase):
    def test_more_relevant_action_wins_when_full_text_ties(self):
        from mv_match import Query
        x={'a':dict(roles=dict(full=.97,action=.83)),
           'b':dict(roles=dict(full=.97,action=.93)),
           'n':dict(roles=dict(full=.97,condition=.99))}
        Query.fuse(x)
        self.assertGreater(x['b']['facet_delta'],x['a']['facet_delta'])
        self.assertEqual(x['n']['facet_delta'],0.)
        self.assertTrue(all(abs(row['facet_delta'])<=.025 for row in x.values()))

    def test_equal_cosine_is_not_ordered_by_record_id(self):
        from mv_match import Query, sentence_score
        x={k:dict(roles=dict(full=.98,scope=.96,condition=.87)) for k in 'cba'}
        Query.fuse(x)
        self.assertEqual([0.]*3,[s['facet_delta'] for s in x.values()])
        self.assertGreater(sentence_score(.974642),sentence_score(.970693))

    def test_checksum_failure_does_not_authorize_reusing_corrupt_data(self):
        import json
        from context import digest
        with tempfile.TemporaryDirectory() as tmp:
            v={'a':record('a','我周末去老城看木偶戏。')}
            root=Path(tmp)
            original=build(root,'case',v,lambda:True)
            corrupt=json.loads(original.path.read_bytes())
            corrupt['index']['nodes']['d:a'][3]['full']='AAAA'
            corrupt['checksum']=digest(corrupt['index'])
            original.path.write_text(json.dumps(corrupt))
            restored=build(root,'case',v,lambda:True)
            self.assertEqual(original.nodes,restored.nodes)
            self.assertEqual(restored.stats['degraded'],['invalid_cache'])

class PrimaryRanking(unittest.TestCase):
    def test_phrase_cannot_reverse_primary_evidence_alone(self):
        from mv_match import Query
        primary={'x':.80,'y':.81}
        scores={'x':dict(facet_delta=.018),'y':dict(facet_delta=-.017)}
        self.assertEqual(Query.top(primary, primary.get, scores, 2), ['y','x'])
        self.assertEqual(Query.top(primary, lambda k:.8, scores, 2), ['x','y'])
        self.assertEqual(Query.top(primary, lambda k:.8, scores, 1), ['x'])

    def test_detailed_inspection_keeps_graph_order_and_exposes_action(self):
        from wake import rank
        with tempfile.TemporaryDirectory() as d:
            rows={'p':record('p','我在家用浅陶杯做布丁。'),
                  'q':record('q','我在家用玻璃杯喝水。')}
            nodes=build(Path(d),'lookup',rows,lambda:True)
            args=('我在家用浅陶杯做什么？',[],dict(kind='',cue=''),rows)
            fast, _=rank(*args,nodes=nodes)
            detail, signals=rank(*args,nodes=nodes,explain=True)
            self.assertEqual(fast,detail)
            self.assertIn('action',signals['p']['roles'])
