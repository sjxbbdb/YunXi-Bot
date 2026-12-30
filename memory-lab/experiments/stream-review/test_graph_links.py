import unittest
from graph_links import expand
from test_graph_first import record

class LinkPolicy(unittest.TestCase):
    def test_seed_can_pull_a_valid_neighbor_outside_top_six(self):
        anchor=record('origin','我给我的小手推车起名叫星云车。')
        detail=record('detail','它推起来咯吱响时要先检查左轮的固定销。')
        def edge(target):return dict(id=target,weight=.94,layer=1)
        q='出门推星云车，突然听见咯吱响。'
        anchor['neighbors']=[edge('detail')]
        detail['neighbors']=[edge('origin')]
        view={x['id']:x for x in [anchor,detail]}
        rows,_,pairs=expand(q,[],view,[anchor],{},lambda k:True)
        self.assertEqual({r['id'] for r in rows},set(view))
        self.assertTrue(pairs)
        for v,ok in [(view,lambda k:k!='detail'),({'origin':anchor},lambda k:True)]:
            self.assertFalse(expand(q,[],v,[anchor],{},ok)[2])
        detail['neighbors']=[]
        self.assertFalse(expand(q,[],view,[anchor],{},lambda k:True)[2])
    def test_third_layer_or_pure_topical_similarity_cannot_prove_an_event(self):
        a=record('a','我把客厅那盆植物叫小树。')
        b=record('b','窗台的小树盆栽缺水时叶尖会泛黄。')
        a['neighbors']=[dict(id='b',weight=.99,layer=3)]
        b['neighbors']=[dict(id='a',weight=.99,layer=3)]
        self.assertFalse(expand('小树叶尖泛黄了',[],{'a':a,'b':b},[],{},lambda k:True)[2])
    def test_fragmented_terms_need_both_link_and_detail_signal(self):
        a=record('a','我给自己那辆单车起名叫云团号。')
        b=record('b','它要是刹不住，先看轮子那一边有没有沙石。')
        a['neighbors']=[dict(id='b',weight=.92,layer=1)]
        b['neighbors']=[dict(id='a',weight=.92,layer=1)]
        q='云团号轮上弄了沙，刹车时停不下来。'
        sig={k:dict(degraded=False,routes=['tree'],cue=1.1,g=.84) for k in ('a','b')}
        args=q,[],{'a':a,'b':b},[a,b]
        self.assertTrue(expand(*args,sig,lambda k:True)[2])
        self.assertFalse(expand(*args,dict(sig,b=dict(sig['b'],g=0)),lambda k:True)[2])
