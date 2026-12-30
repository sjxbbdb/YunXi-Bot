"""Local inspection of one synthetic notebook, with no chat provider."""
import json
from pathlib import Path
from context import require, ROOT
from facets import extract
from native_nl import tokenize
from vector_memory import VectorMemory

EXAMPLES = [
    ('厨房笔记', '做那款布丁我用浅陶杯，深玻璃杯那次中间老是不凝。'),
    ('实验记录', '昨天在实验室用那台净化器，如果滤网没有装好就先关电源，结果机器没有启动。'),
    ('取件说明', '我在展厅取预约的画册时，用的是蓝色领取卡。'),
]
LABELS = dict(full='全文', scope='类别范围', object='对象', action='动作', scene='情景',
              condition='条件', outcome='结果', experience='经验', summary='概括',
              details='下层详情中心', label='类别名', events='类别内事件中心')


def demo():
    with VectorMemory('mv_demo_isolated') as m:
        existing={t['text'] for t in m.data('snapshot')['records']}
        require(existing <= {t for _,t in EXAMPLES}, 'unexpected records in demo namespace')
        for title, text in EXAMPLES:
            if text not in existing:
                receipt=m.save(text)
                require(not receipt.get('degraded'),'demo unavailable')
        idx=m.index_at()
        print('本地多向量记忆实验 · 仅演示虚构内容')
        print('各层节点数（详情、概括、类别）',idx.stats['layers'])
        print('本次检查复用节点',idx.stats['reused'],'新编码文本',idx.stats['encoded'])
        print('本地索引大小',idx.path.stat().st_size,'字节')
        records=m.data('snapshot')['records']
        for title, text in EXAMPLES:
            record=next(r for r in records if r['text']==text)
            vs=idx.detail(record['id'])
            phrases=extract(text,tokenize(text))
            print('\n'+title+'　'+text)
            for k in ['full','scope','object','action','scene','condition','outcome','experience']:
                if k in vs:
                    v=vs[k]
                    print('  ',LABELS[k],len(v),'维',phrases.get(k,''),' ',[round(x,4) for x in v[:3]],'…')
        query='我之前做布丁用什么杯子？'
        status,items,signals=m.search(query)
        print('\n本地检索　'+query)
        print('排序第一　'+items[0]['text'])
        require(items[0]['text']==EXAMPLES[0][1],'unexpected top result')
        print('检索时重新编码的历史片段',status['encoded'])
        print('本地候选只用于检查。未发起模型请求。')


if __name__=='__main__':
    demo()
