"""Quran-constrained CTC Viterbi on a sub-graph of candidate verses (+garbage state, jumps to any word start in the set)."""
import sys,time,numpy as np
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import ctcdec as C
import qdecode as QD
from qtext import WORDS,VERSE_START,Q
SEP=C.WORD_SEP
NEG=np.float32(-1e9)
import align_spans as A
class Sub:
    def __init__(self,verses,formulas=True):
        verses=sorted(set(verses),key=lambda v:VERSE_START[v])
        toks=[];wordof=[];noadv=[];wst=[]
        for vi,(s,a) in enumerate(verses):
            g0=VERSE_START[(s,a)]; n=len(Q[str(s)]['verses'][a-1]['words'])
            for g in range(g0,g0+n):
                wst.append(len(toks))
                a0=QD.WSTART[g]; a1=QD.WEND[g]+2   # include SEP
                seg=QD.TOK[a0:a1]; toks.extend(seg.tolist()); wordof.extend([g]*len(seg)); noadv.extend([False]*len(seg))
            # block advance if next verse in list is not the successor
            if vi+1<len(verses):
                nxt=verses[vi+1]; 
                if VERSE_START[nxt]!=g0+n: noadv[-1]=True
            else: noadv[-1]=True
        if formulas:
            import retrieve as _R
            for name,(g0,n) in _R.FORM_IDS.items():
                for g in range(g0,g0+n):
                    wst.append(len(toks))
                    mw=A.model_word(g); tk=[C.VOCAB[c] for c in mw if c in C.VOCAB and c not in ('|',' ')]
                    toks.extend(tk+[SEP]); wordof.extend([g]*(len(tk)+1)); noadv.extend([False]*(len(tk)+1))
                noadv[-1]=True
        self.TOK=np.array(toks,np.int32); self.WORDOF=np.array(wordof,np.int64); self.NOADV=np.array(noadv,bool)
        self.WST=np.array(wst,np.int64); self.P=len(self.TOK); self.verses=verses
        # first four non-sep tokens of each word for look-ahead
        t4=np.zeros((len(wst),4),np.int32)
        for i,p in enumerate(self.WST):
            q=[]; j=p
            while j<self.P and len(q)<4 and self.TOK[j]!=SEP: q.append(self.TOK[j]); j+=1
            while len(q)<4: q.append(q[-1])
            t4[i]=q
        self.T4=t4
def decode(sub,lp,delta=0.35,enter_pen=5.0,exit_pen=0.5,beam=14.0,maxact=3000,topk=300,sep_skip_pen=0.7):
    T=lp.shape[0]; lp=lp.astype(np.float32); P=sub.P; TOK=sub.TOK
    g_emit=lp.max(1)-delta
    ids=np.zeros(0,np.int64); sc=np.zeros(0,np.float32); G=np.float32(0.0)
    hist_ids=[];hist_prev=[];G_prev=np.full(T,-2,np.int64)
    SEPNEXT=np.zeros(P+2,bool); SEPNEXT[:P-1]=(TOK[1:]==SEP); SEPNEXT[:P]&=~sub.NOADV
    lpp=np.vstack([lp,np.full((12,lp.shape[1]),-30,np.float32)])
    t1,t2,t3,t4=sub.T4[:,0],sub.T4[:,1],sub.T4[:,2],sub.T4[:,3]
    for t in range(T):
        l=lp[t]; ci=[];cs=[];cp=[]
        if len(ids):
            p=ids>>1; isB=(ids&1)==1
            ci.append(ids); cs.append(sc+np.where(isB,l[0],l[TOK[p]])); cp.append(ids)
            mT=~isB
            ci.append(ids[mT]|1); cs.append(sc[mT]+l[0]); cp.append(ids[mT])
            p1=p+1; ok=(p1<P)&~sub.NOADV[p]
            tp1=TOK[np.minimum(p1,P-1)]
            adv=ok&(isB|(tp1!=TOK[p]))
            ci.append(p1[adv]<<1); cs.append(sc[adv]+l[tp1[adv]]); cp.append(ids[adv])
            sk=SEPNEXT[p]&(p+2<P)
            if sk.any():
                p2=p[sk]+2; tt2=TOK[p2]; allow=isB[sk]|(tt2!=TOK[p[sk]])
                ci.append(p2[allow]<<1); cs.append(sc[sk][allow]+l[tt2[allow]]-sep_skip_pen); cp.append(ids[sk][allow])
        gs_stay=G+(lp.max(1)[t]-delta); best_q=sc.max() if len(sc) else NEG
        gs_from=best_q-exit_pen+(lp.max(1)[t]-delta)
        if gs_from>gs_stay: Gn=gs_from; Gp=int(ids[np.argmax(sc)])
        else: Gn=gs_stay; Gp=-1
        # look-ahead ranking of word starts
        la=lpp[t:t+3][:,t1].max(0)+lpp[t+1:t+6][:,t2].max(0)+lpp[t+2:t+9][:,t3].max(0)+lpp[t+3:t+12][:,t4].max(0)
        k=min(topk,len(la)); top=np.argpartition(-la,k-1)[:k]
        ci.append(sub.WST[top]<<1); cs.append(G-enter_pen+l[t1[top]]); cp.append(np.full(k,-1,np.int64))
        ci=np.concatenate(ci);cs=np.concatenate(cs);cp=np.concatenate(cp)
        order=np.lexsort((-cs,ci)); ci=ci[order];cs=cs[order];cp=cp[order]
        first=np.concatenate(([True],ci[1:]!=ci[:-1])); ids=ci[first];sc=cs[first];prev=cp[first]
        mx=max(sc.max(),Gn); keep=sc>=mx-beam
        if keep.sum()>maxact:
            thr=-np.partition(-sc[keep],maxact-1)[maxact-1]; keep&=sc>=thr
        ids=ids[keep];sc=sc[keep];prev=prev[keep]
        hist_ids.append(ids.astype(np.int32));hist_prev.append(prev.astype(np.int32)); G_prev[t]=Gp
        G=Gn-mx; sc=sc-mx
    final=-1 if (len(sc)==0 or G>=sc.max()) else int(ids[np.argmax(sc)])
    states=np.full(T,-2,np.int64); cur=final
    for t in range(T-1,-1,-1):
        states[t]=cur
        if cur==-1: cur=int(G_prev[t])
        else:
            arr=hist_ids[t]; i=int(np.searchsorted(arr,cur)); cur=int(hist_prev[t][i])
        if cur==-2: break
    return states
def to_words_v2(sub,states,lp):
    """stretches with word emission frames and acoustic deficit vs greedy"""
    T=len(states); best=lp.max(1); out=[]; cur=None; lastw=None
    for t in range(T):
        s=states[t]
        if s<0:
            if cur: out.append(cur); cur=None; lastw=None
            continue
        p=int(s>>1); isT=(s&1)==0; g=int(sub.WORDOF[p])
        if cur is None: cur=dict(words=[],f0=t,f1=t,loss=0.0,n=0)
        tokp=sub.TOK[p]
        em=lp[t,tokp] if isT else lp[t,0]
        cur['loss']+=best[t]-em; cur['n']+=1; cur['f1']=t
        if lastw is None or lastw['g']!=g:
            lastw=dict(g=g,f0=None,f1=None); cur['words'].append(lastw)
        if isT and tokp!=SEP:
            if lastw['f0'] is None: lastw['f0']=t; lastw['c0']=None
            lastw['f1']=t
            if lp[t,tokp]>-1.9:       # confident emission (p>0.15)
                if lastw.get('c0') is None: lastw['c0']=t
                lastw['c1']=t
    if cur: out.append(cur)
    for st in out:
        st['words']=[w for w in st['words'] if w['f0'] is not None]
        for w in st['words']:
            if w.get('c0') is not None: w['f0']=w['c0']; w['f1']=w['c1']
        st['deficit']=st['loss']/max(1,st['n'])
    return [st for st in out if st['words']]
def to_words(sub,states):
    """-> list of stretches: each a list of (global_word, frame_first, frame_last) for contiguous Quran stretches"""
    out=[];cur=None;lastw=None;T=len(states)
    for t in range(T):
        s=states[t]
        if s<0:
            if cur: out.append(cur); cur=None; lastw=None
            continue
        p=int(s>>1); g=int(sub.WORDOF[p]); isT=(s&1)==0
        if cur is None: cur=[]
        if lastw is None or lastw[0]!=g:
            # new word (could be same word restarted: check position jump)
            cur.append([g,t,t]); lastw=cur[-1]
        else: lastw[2]=t
    if cur: out.append(cur)
    return out
