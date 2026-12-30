"""Classify paired changes before and during the final model call."""
import csv
from collections import Counter
from demand_stats import ROOT,CORE,EXTRA,read_index,load_pairs,LABELS

def main():
    summary=Counter()
    with (ROOT/'results/source-changes.csv').open('w',encoding='utf-8-sig',newline='') as f:
        out=csv.writer(f)
        out.writerow(['组','题号','输入','上轮判定','本轮判定','复核请求相同','上轮复核','本轮复核','最终请求内容相同','上轮回答','本轮回答'])
        for tag in CORE+EXTRA:
            a=read_index(ROOT/'old'/f'scope-{tag}.jsonl')
            b=read_index(ROOT/'graph/out'/f'demand-{tag}.jsonl')
            for p in load_pairs(tag,False):
                q=p['q']
                old,new=a[q],b[q]
                summary['total']+=1
                summary['route_changed']+=p['route_changed']
                reviews=old['route']==new['route']=='review'
                same_review=reviews and old['events'][0]['key']==new['events'][0]['key']
                same_reply=old['events'][-1]['key']==new['events'][-1]['key']
                summary['both_review']+=reviews
                summary['same_review_key']+=same_review
                summary['same_logical_reply_key']+=same_reply
                if not p['verdict_changed']:continue
                summary['changed']+=1
                summary['changed_after_different_review_selection_with_same_key']+=same_review and old['review']['i']!=new['review']['i']
                out.writerow([tag,q,p['question'],LABELS[p['scope']['verdict']],LABELS[p['demand']['verdict']],
                              ('是' if same_review else '否') if reviews else '不适用',
                              old.get('review',''),new.get('review',''),'是' if same_reply else '否',old['response'],new['response']])
    assert summary['total']==768
    print(dict(summary))
if __name__=='__main__':main()
