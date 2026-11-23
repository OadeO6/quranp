import sys,json,numpy as np
sys.path.insert(0,'/home/ubuntu/quran_exp/engine1-fork/tools')
import ctcdec as C,retrieve as R
from qtext import WORDS,Q
CT=json.load(open('/home/ubuntu/quran_exp/engine1-fork/data/ctc_text.json'))
from qtext import FORMULA_TEXT
def model_word(g):
    s,a,i=WORDS[g]
    if s<=0:
        nm='istiadha' if s==-1 else 'basmala'
        return ''.join(c for c in FORMULA_TEXT[nm][i-1].replace('ٱ','ا') if c in C.VOCAB and c!='|')
    ws=CT.get(f"{s}:{a}")
    if ws and len(ws)>=i and ws[i-1]:
        return ws[i-1]
    # fallback: strip out-of-vocab chars from uthmani
    u=Q[str(s)]['verses'][a-1]['words'][i-1]['u'].replace('ٱ','ا')
    return ''.join(c for c in u if c in C.VOCAB and c!='|')
def align_span(lp,rwords,sp,margin=1.5):
    qw=list(range(sp['qw0'],sp['qw1']+1))
    words=[model_word(g) for g in qw]
    f0=max(0,rwords[sp['rw0']]['f0']-int(margin/C.FRAME)); f1=min(len(lp),rwords[sp['rw1']]['f1']+int(margin/C.FRAME))
    ids,sl=C.tokens_for(words)
    first,last,score,path=C.forced_align(lp[f0:f1],ids)
    out=[]
    for g,(a,b) in zip(qw,sl):
        if b<=a or first[a]<0: out.append(None); continue
        out.append(dict(g=g,start=(f0+first[a])*C.FRAME,end=(f0+last[b-1]+1)*C.FRAME))
    nfr=f1-f0
    return out,score/ max(1,nfr)
