"""Optional model support for this standalone lab only. No keys or DSH dependency."""
from context import ROOT,enc,require
from pathlib import Path
import os,threading
VAULT=ROOT.parents[2]/'memory-lab/target/desk/YunXiOpenAI' if len(ROOT.parents)>2 else ROOT/'missing-helper'
LOCK=threading.Lock()
def append(name,record):
    # Keep raw requests only for explicitly synthetic QA; ordinary runs only log timing/status.
    require(name in ('side.jsonl','rank.jsonl'),'invalid sink')
    if os.environ.get('MEMORY_SYNTHETIC_AUDIT')!='1':
        record={k:record[k] for k in ('model','status','failure','ms','usage','job') if k in record}
    with LOCK, os.fdopen(os.open(ROOT/name,os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW,0o600),'a') as f:
        print(enc(record),file=f)
