"""The named-vector experiment against a real, disposable Rust ledger."""
import datetime as dt
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import context, engine
from applicable import CueSession
from context import Stale
from engine import stamp
from graph_first import chat
from vector_memory import VectorMemory
from test_graph_first import Fake
from mv_store import build
from test_mv_store import record

class Live(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=context.ROOT)
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        (self.root/'rust').symlink_to(context.ROOT/'rust',target_is_directory=True)
        self.enterContext(patch.object(engine,'ROOT',self.root))
        self.enterContext(patch.object(context,'ROOT',self.root))
        self.m=self.enterContext(VectorMemory('test_current'))

    def send(self,call):
        return chat(self.m,'我练毛笔字一般用什么笔？',stamp(),'day1',[],call,CueSession())

    def test_add_and_restart_on_another_process(self):
        x=self.m.save('我练毛笔字一般用兔毫小楷笔。')
        self.assertFalse(x.get('degraded'))
        self.assertGreater(x['vectors']['rebuilt'],0)
        src='''import sys,engine,context,json
from pathlib import Path
from vector_memory import VectorMemory
engine.ROOT=context.ROOT=Path(sys.argv[1])
with VectorMemory("test_current",create=False) as m:
    s,hits,signals=m.search("我练毛笔字一般用什么笔？")
    print(json.dumps([s,hits[0]["id"],signals[hits[0]["id"]]["roles"]]))
'''
        raw=subprocess.check_output([sys.executable,'-B','-c',src,str(self.root)],cwd=Path(__file__).parent)
        meta,top,roles=json.loads(raw)
        self.assertEqual(top,x['version'])
        self.assertEqual(meta['encoded'],0)
        self.assertIn('full',roles)
        c=Fake()
        result=self.send(c)
        self.assertEqual(result['offered'],top)
        self.assertEqual(result['vector_status']['encoded'],0)
        self.assertEqual(c.jobs,['reply'])
        self.assertEqual(set(c.data[0]['evidence']),{'quote','at','conditional'})

    def test_change_mute_restore_and_archived_only(self):
        m=self.m
        archive=m.save('河谷边看见了一只白鹭。',raw=True)['version']
        first=m.save('我去湖边用长焦镜头。')['version']
        now=m.save('我去湖边用广角镜头。',replace=first)['version']
        def check(ids):
            idx=m.index_at()
            self.assertEqual({s for n in idx.nodes.values() for s in n.sources},set(ids))
            self.assertNotIn(archive,idx.path.read_text())
            self.assertNotIn(first,idx.path.read_text())
        check([now])
        m.act('mute',now)
        check([])
        m.act('unmute',now)
        check([now])
        with self.assertRaises(Stale):
            m.act('trash',now)
        m.act('trash',now,approval=m.preview(now))
        check([])
        m.act('restore','#1')
        check([now])

    def test_partial_withdrawal_invalidates_old_vectors(self):
        m=self.m
        secret='花圃东门见面。'
        rest='我们周末一起在河边野餐。'
        k=m.save(secret+rest)['version']
        scope=[k+'@0..'+str(len(secret.encode()))]
        plan=m.redact(scope)
        m.redact(scope,plan.splitlines()[0].split()[1])
        self.assertNotIn(k,m.index_at().path.read_text())
        self.assertEqual([r['text'] for r in m.search('野餐')[1]],[rest])

    def test_expiry_during_reply_supersedes_past_snapshot(self):
        m=self.m
        v=m.save('我练毛笔字一般用兔毫小楷笔。')['version']
        tomorrow=dt.datetime.now().astimezone()+dt.timedelta(days=1)
        m.act('expire',v,tomorrow.isoformat())
        old=stamp()
        future=(tomorrow+dt.timedelta(seconds=2)).isoformat()
        def advance(*args):
            out=Fake()(*args)
            mock.return_value=future
            return out
        with patch('vector_memory.stamp',return_value=old) as mock:
            result=self.send(advance)
            self.assertFalse(result['response'] or result['deliver'])
            self.assertTrue(result['degraded'])
            with self.assertRaises(Stale):
                m.index_at(old)
            self.assertFalse(m.index_at().nodes)

    def test_mutation_in_reply_discards_delivery(self):
        k=self.m.save('我练毛笔字一般用兔毫小楷笔。')['version']
        def callback(*args):
            reply=Fake()(*args)
            self.m.act('mute',k)
            return reply
        result=self.send(callback)
        self.assertFalse(result['response'] or result['deliver'])
        self.assertFalse(self.m.index_at().nodes)

    def test_categories_must_not_inherit_other_members_of_shared_group(self):
        view={k:record(k,t,'same','两项待办。') for k,t in [('a','租房交房租。'),('b','公司打印文件。')]}
        view['a']['categories']=['住房']
        view['b']['categories']=['工作']
        nodes=build(self.root,'demo',view,lambda:True)
        self.assertEqual(nodes.nodes['s:same'].sources,('a','b'))
        self.assertEqual(nodes.nodes['c:'+context.digest('住房')].sources,('a',))
        self.assertNotEqual(nodes.category('工作')['events'],nodes.category('住房')['events'])

    def test_hidden_sibling_cannot_seed_summary(self):
        gated='我的密钥在家里。'
        live=record('visible','可见记录在架子上。','hidden',gated)
        hidden=record('hidden',gated,'hidden',gated)
        from wake import inspect
        from test_graph_first import Store
        _,v=inspect(Store(live,hidden),{'at':stamp()})
        self.assertEqual(list(v),['visible'])
        self.assertNotIn(gated,v['visible']['summary'])
        self.assertNotEqual(v['visible']['group'],'hidden')

    def test_index_failure_after_commit_stays_explicit(self):
        with patch('vector_memory.build',side_effect=OSError('no space')):
            result=self.m.save('我每周五晚上去健身房。')
        self.assertTrue(result['degraded'])
        self.assertEqual(len(self.m.search('我周五晚上做什么？')[1]),1)

    def test_disallow_duplicate_and_cross_scope_chat(self):
        self.m.save('我练毛笔字一般用兔毫小楷笔。')
        c=Fake()
        result=chat(self.m,'别再提毛笔字了',stamp(),'day1',[],c,CueSession())
        self.assertTrue(result['blocked'])
        self.assertFalse(c.jobs)

    def test_focus_on_a_named_object_not_a_shared_prefix(self):
        from facets import extract
        self.assertEqual(extract('给同事用的电钻我会在哪儿归还？',
            ['给','同事','用','的','电钻','我会','在','哪儿','归还']).get('object'),'电钻')
        self.assertEqual(extract('放电钻时先关电源。',
            ['放','电钻','时','先','关','电源']).get('object'),'电钻')
        self.assertNotIn('experience',extract('我以前说过，几点集合？',
            ['我','以前','说','过','几点','集合']))
