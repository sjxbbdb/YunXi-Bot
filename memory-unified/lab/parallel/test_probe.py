"""Only generated cases. No production graph, messages, model or persistent state."""
import unittest
from probe import Fixture, Search, Stale, intersect, narrow


class ParallelIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = Fixture(10_000)
        cls.engine = Search(cls.graph)

    @classmethod
    def tearDownClass(cls):
        cls.engine.close()

    def test_same_event_as_exact_scan_in_any_order(self):
        for target in (0, 333, 5576, 9999):
            paths = self.graph.paths(target)
            expected = self.graph.scan(paths)
            for order in (paths, tuple(reversed(paths)), paths + paths[:1]):
                self.assertEqual(intersect(self.graph, order), expected)
                self.assertEqual(self.engine.preview(order).matches, expected)
            self.assertTrue(expected & (1 << target))

    def test_removed_constraint_widens_and_shared_node_survives(self):
        a, b, c, _ = self.graph.paths(7777)
        self.engine.preview((a,))
        self.engine.preview((a, b))
        prev = self.engine.preview((a, b, c))
        result = self.engine.preview((b, c))
        self.assertEqual(result.matches, self.graph.scan((b, c)))
        self.assertGreater(result.matches.bit_count(), prev.matches.bit_count())
        self.assertIn(7777, result.kept)
        self.assertNotIn(7777, result.released)
        self.assertEqual(self.engine.preview((a, b, c)).matches, prev.matches)
        self.assertEqual(self.engine.preview(()).kept, frozenset())
        self.assertEqual(self.engine.preview(()).matches, 0)

    def test_cancel_and_edit_drop_delayed_receipts(self):
        pending = self.engine.start(self.graph.paths(103))
        self.engine.cancel()
        with self.assertRaises(Stale):
            self.engine.finish(pending)
        other = self.engine.start(self.graph.paths(310))
        switched = self.engine.preview(self.graph.paths(500))
        with self.assertRaises(Stale):
            self.engine.finish(other)
        self.assertEqual(switched.matches, self.graph.scan(self.graph.paths(500)))

    def test_contradictory_hard_constraints_and_unknown_branch(self):
        a = self.graph.paths(2)[0]
        b = self.graph.paths(3)[0]
        self.assertEqual(self.engine.preview((a, b)).matches, 0)
        with self.assertRaises(KeyError):
            self.engine.preview((('unknown', 0, 1),))
        self.assertFalse(self.engine.active)

    def test_changed_range_uses_only_candidate_bytes(self):
        graph = self.graph
        key = graph.paths(9999)[3]
        sparse = (1 << 7) | (1 << 9999)
        result, read = narrow(memoryview(graph.bits), graph.offsets[key], graph.width, sparse)
        self.assertEqual(result, sparse & self.graph.scan((key,)))
        self.assertEqual(read, 2)
        self.assertEqual(narrow(memoryview(graph.bits), graph.offsets[key], graph.width, 0), (0, 0))

    def test_failed_worker_discards_partial_result(self):
        from concurrent.futures import Future
        pending = self.engine.start(self.graph.paths(999))
        failure = Future()
        failure.set_exception(RuntimeError('test failure'))
        pending[1].append(failure)
        with self.assertRaises(RuntimeError):
            self.engine.finish(pending)
        self.assertFalse(self.engine.active)
        self.assertFalse(any(self.engine.mask))

    def test_scope_shrink_cannot_leak_old_candidate(self):
        paths = self.graph.paths(32)
        old = self.engine.start(paths)
        allowed = self.graph.all_ids ^ (1 << 32)
        new = self.engine.preview(paths, allowed=allowed)
        with self.assertRaises(Stale):
            self.engine.finish(old)
        self.assertFalse(new.matches & (1 << 32))
        self.assertNotIn(32, new.kept)
        self.assertEqual(new.matches, self.graph.scan(paths) & allowed)


if __name__ == '__main__':
    unittest.main()
