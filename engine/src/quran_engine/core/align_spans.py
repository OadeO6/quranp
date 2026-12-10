import sys,json,numpy as np
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import ctcdec as C,retrieve as R
from qtext import WORDS,Q
CT=json.load(open(_ENGINE_ROOT+'/data/ctc_text.json'))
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
ALIGN_MAX_CELLS=int(6e7)          # a retrieved span whose alignment table (frames x states) is larger than this - about 4.5 minutes of recitation in one piece - is looked for again in two halves of the recording
def cells_of(lp,rwords,sp,margin=1.5):
    """size of the alignment table of a retrieved span (without building it)"""
    f0=max(0,rwords[sp['rw0']]['f0']-int(margin/C.FRAME)); f1=min(len(lp),rwords[sp['rw1']]['f1']+int(margin/C.FRAME))
    n=sum(len(model_word(g))+1 for g in range(sp['qw0'],sp['qw1']+1))
    return max(0,f1-f0)*(2*n+1)
def bounded_decode(lp,rwords,margin=1.5,lo=0,hi=None,depth=0):
    """retrieve.decode, but no span is larger than the forced alignment can hold: where one is, the recognised words are cut at the longest pause in their middle half and each half is retrieved on its own (indices
    returned relative to the whole word list).  Recordings of a few minutes are untouched (their spans are far below the bound); a long recording is handled as a sequence of pieces instead of one table over all of it"""
    hi=len(rwords) if hi is None else hi; sub=rwords[lo:hi]
    spans=R.decode(sub); shifted=[dict(x,rw0=x['rw0']+lo,rw1=x['rw1']+lo) for x in spans]
    if depth>=12 or hi-lo<4 or all(x.get('formula') or cells_of(lp,rwords,x,margin)<=ALIGN_MAX_CELLS for x in shifted): return shifted
    a,b=lo+(hi-lo)//4,lo+3*(hi-lo)//4
    cut=max(range(max(a,lo+1),max(b,lo+2)),key=lambda i:rwords[i]['f0']-rwords[i-1]['f1'])
    return bounded_decode(lp,rwords,margin,lo,cut,depth+1)+bounded_decode(lp,rwords,margin,cut,hi,depth+1)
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
