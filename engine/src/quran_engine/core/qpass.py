import sys,collections,time,numpy as np
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import ctcdec as C,retrieve as R,qdecode2 as Q2,qdecode3 as Q3
from qtext import WORDS,VERSE_START,Q
VERSE_LIST=[(s,a) for s in range(1,115) for a in range(1,len(Q[str(s)]['verses'])+1)]
VIDX={v:i for i,v in enumerate(VERSE_LIST)}
LOCAL=dict(block=240,step=120,top=6,frac=0.5)          # per-window nomination (skeleton letters of the transcript) when the recording-wide cap binds
def local_nominations(cands,W,min_votes,G=None):
    """THE CAP MUST NOT BE PER RECORDING.  The `cap` most voted verses of a whole recording are the candidates; a long recording (a juz holds hundreds of verses) or a recording with much speech loses most of its verses
    to that cap, and a verse that is not a candidate cannot be decoded (a 58 minute recording lost the whole of surah al-Falaq although the model transcribes it letter by letter; a verse quoted once inside speech was
    52nd).  So the verses that lead the vote of any stretch of the transcript are candidates too."""
    G=G or LOCAL; out=set(); per={}
    for r0,cd in cands:
        for d,c in cd:
            if c<2: continue
            p=min(len(R.QW)-1,max(0,r0+d+W//2)); g=int(R.QW[p]); s,a,_=WORDS[g]
            for b in range(max(0,(r0-G['block'])//G['step']+1),r0//G['step']+1): per.setdefault(b,collections.Counter())[(s,a)]+=c
    for b,v in per.items():
        mx=max(v.values())
        for x,c in v.most_common(G['top']):
            if x[0]>0 and c>=min_votes and c>=G['frac']*mx: out.add(x)
    return out
def candidate_verses(rw,nb=2,min_votes=3,cap=40,extra=None,tie_frac=0.7,tie_cap=300,local=None):          # local: per-window nomination when the cap binds (default: only for the recording-wide nomination, never for a caller that asks for a tiny cap on a text)
    RS,rmap=R.rec_stream(rw); W=24
    votes=collections.Counter(); cands_=R.candidates(RS,W=W,S=8,topk=8)
    for r0,cd in cands_:
        for d,c in cd:
            if c>=2:
                p=min(len(R.QW)-1,max(0,r0+d+W//2)); g=int(R.QW[p]); s,a,_=WORDS[g]; votes[(s,a)]+=c
    top=[v for v,c in votes.most_common(cap) if c>=min_votes]
    if votes and tie_frac:                    # v2: verses that tie with the best votes (shared endings/phrases) must not be cut by the cap
        mx=max(votes.values()); thr=max(min_votes,tie_frac*mx)
        for v,c in votes.most_common(tie_cap):
            if c>=thr and v not in top: top.append(v)
    if (cap>=40 if local is None else local) and sum(1 for c in votes.values() if c>=min_votes)>cap:          # the recording-wide cap binds
        for v in sorted(local_nominations(cands_,W,min_votes)):
            if v not in top: top.append(v)
    cnt98=0
    for sp in R.decode(rw,formulas=True):
        if sp.get('formula'): continue
        for g in (sp['qw0'],sp['qw1']):
            s,a,_=WORDS[g]
            if s>0 and (s,a) not in top: top.append((s,a))
        a0=WORDS[sp['qw0']];a1=WORDS[sp['qw1']]
        if a0[:2]==(16,98) and a1[:2]==(16,98): cnt98=max(cnt98,a1[2]-a0[2]+1)
    # the istiadha formula is a sub-string of 16:98: only keep that verse when clearly recited beyond the formula
    if cnt98<7: top=[v for v in top if v!=(16,98)]
    for v in (extra or []):
        if v not in top: top.append(v)
    vs=set()
    for v in top:
        i=VIDX[v]
        for j in range(i-nb,i+nb+1):
            if 0<=j<len(VERSE_LIST) and VERSE_LIST[j]!=(16,98) : vs.add(VERSE_LIST[j])
    if cnt98>=7: vs.add((16,98))
    return sorted(vs,key=lambda v:VIDX[v])
def run(lp,rw=None,extra=None,**kw):
    if rw is None: rw=C.greedy(lp)
    vs=candidate_verses(rw,extra=extra)
    if not vs: return [],0,[]
    sub=Q2.Sub(vs); st=Q3.decode(sub,lp,**kw)
    return Q2.to_words_v2(sub,st,lp),len(vs),vs

def clean(S,min_anchor=4,adj_words=8,adj_time=4.0):
    """filter spurious stretches; merge contiguous ones. returns list of spans: dict(words=[(g,start_s,end_s)])"""
    fr=0.02
    anchors=[]
    for i,st in enumerate(S):
        n=len(st['words']); g0=st['words'][0]['g']
        formula=WORDS[g0][0]<=0
        if n>=min_anchor or (formula and n>=2): anchors.append(i)
    keep=set(anchors)
    changed=True
    while changed:
        changed=False
        for i,st in enumerate(S):
            if i in keep: continue
            gi0,gi1=st['words'][0]['g'],st['words'][-1]['g']; ti0,ti1=st['f0']*fr,st['f1']*fr
            for j in list(keep):
                o=S[j]; go0,go1=o['words'][0]['g'],o['words'][-1]['g']
                near_t=(ti0-o['f1']*fr<=adj_time and o['f0']*fr-ti1<=adj_time)
                near_g=(gi0<=go1+adj_words and gi1>=go0-adj_words) and WORDS[gi0][0]>0 and WORDS[go0][0]>0
                if near_t and near_g: keep.add(i); changed=True; break
    spans=[]
    for i in sorted(keep):
        st=S[i]; ws=[(w['g'],w['f0']*fr,(w['f1']+1)*fr) for w in st['words']]
        if spans:
            prev=spans[-1]; pg=prev[-1][0]; g0=ws[0][0]
            if g0==pg+1 and WORDS[g0][0]>0 and WORDS[pg][0]>0 and ws[0][1]-prev[-1][2]<=6.0:
                prev.extend(ws); continue
            # short unexplained gap inside the same verse: the skipped words were almost surely recited -> interpolate
            miss=g0-pg-1
            if 1<=miss<=5 and WORDS[g0][0]>0 and WORDS[pg][0]>0 and WORDS[g0][:2]==WORDS[pg][:2] and 0<=ws[0][1]-prev[-1][2]<=0.9*(miss+1)+0.4:
                t0=prev[-1][2]; t1=ws[0][1]; dt=(t1-t0)/(miss+1)
                for i,g in enumerate(range(pg+1,g0)):
                    prev.append((g,t0+i*dt+0.02,t0+(i+1)*dt))
                prev.extend(ws); continue
            if g0<=pg and g0>=pg-2 and ws[0][1]-prev[-1][2]<=1.0 and WORDS[g0][0]>0:   # overlap duplicate
                ws=[w for w in ws if w[0]>pg]
                if ws: prev.extend(ws)
                continue
        spans.append(list(ws))
    return spans

import align_spans as _A
def _word_peak_alignment(lp,g,t0,t1):
    """align single Quran word g inside [t0,t1] (s); returns (start,end,mean_peak_prob) or None"""
    f0=int(max(0,t0)/0.02); f1=min(len(lp),int(t1/0.02))
    if f1-f0<10: return None
    mw=_A.model_word(g); ids,sl=C.tokens_for([mw])
    if not ids or f1-f0<len(ids)//2: return None
    first,last,score,path=C.forced_align(lp[f0:f1],ids)
    toks=[(j,first[j]) for j in range(len(ids)) if first[j]>=0 and ids[j]!=C.WORD_SEP]
    if not toks: return None
    peaks=[float(np.exp(lp[f0+fr,ids[j]])) for j,fr in toks]
    a,b=sl[0]
    return (f0+first[a])*0.02,(f0+last[b-1]+1)*0.02,float(np.mean(peaks)),float(np.min(peaks))
def extend_edges(spans,lp,max_words=6,thr=0.35,max_span=2.0):
    """spans: list of lists of (g,start,end). try to prepend/append neighbouring words supported by acoustics."""
    dur=len(lp)*0.02
    for si,sp in enumerate(spans):
        if WORDS[sp[0][0]][0]<=0: continue
        prev_end=spans[si-1][-1][2] if si>0 else 0.0
        next_start=spans[si+1][0][1] if si+1<len(spans) else dur
        for _ in range(max_words):                      # backward
            g=sp[0][0]-1
            if g<0 or WORDS[g][0]<=0 or WORDS[g][:2]!=WORDS[sp[0][0]][:2]: break
            r=_word_peak_alignment(lp,g,max(prev_end+0.05,sp[0][1]-max_span),sp[0][1]-0.02)
            if not r or r[2]<thr or r[1]-r[0]>2.0: break
            sp.insert(0,(g,r[0],r[1]))
        for _ in range(max_words):                      # forward
            g=sp[-1][0]+1
            if g>=77429 or WORDS[g][0]<=0 or WORDS[g][:2]!=WORDS[sp[-1][0]][:2]: break
            r=_word_peak_alignment(lp,g,sp[-1][2]+0.02,min(next_start-0.05,sp[-1][2]+max_span))
            if not r or r[2]<thr or r[1]-r[0]>2.0: break
            sp.append((g,r[0],r[1]))
    return spans
