"""Quran-constrained CTC Viterbi decoding with a garbage state and word-start jumps.
Input: log-probs (T x V). Output: list of recited stretches with word-level frame times."""
import sys,json,time,numpy as np
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import ctcdec as C
from qtext import WORDS,Q
import align_spans as A
NQ=77429
SEP=C.WORD_SEP
# ---- token graph over the whole Quran ----
def build_graph():
    toks=[];wstart=np.zeros(NQ,np.int64);wend=np.zeros(NQ,np.int64);wordof=[]
    for g in range(NQ):
        mw=A.model_word(g)
        t=[C.VOCAB[c] for c in mw if c in C.VOCAB and c not in ('|',' ')]
        if not t: t=[C.VOCAB['ا']]
        wstart[g]=len(toks); toks.extend(t); wend[g]=len(toks)-1; wordof.extend([g]*len(t))
        toks.append(SEP); wordof.append(g)
    return np.array(toks,np.int32),wstart,wend,np.array(wordof,np.int64)
import os,pickle
GP=_ENGINE_ROOT+'/data/qgraph.pkl'
if os.path.exists(GP): TOK,WSTART,WEND,WORDOF=pickle.load(open(GP,'rb'))
else:
    TOK,WSTART,WEND,WORDOF=build_graph(); pickle.dump((TOK,WSTART,WEND,WORDOF),open(GP,'wb'))
P=len(TOK)
FIRST_TOK=TOK[WSTART]
NEG=np.float32(-1e9)
def decode(lp,delta=0.35,enter_pen=5.0,exit_pen=0.5,beam=14.0,maxact=3500,topk_enter=250,sep_skip_pen=0.7,verbose=False):
    T=lp.shape[0]; lp=lp.astype(np.float32)
    gbest=lp.max(1)                      # greedy per-frame
    g_emit=gbest-delta
    # state ids: 2p = Token state T(p), 2p+1 = Blank state B(p)
    ids=np.zeros(0,np.int64); sc=np.zeros(0,np.float32)
    G=np.float32(0.0)
    hist_ids=[];hist_prev=[];G_hist=np.zeros(T,np.float32);G_prev=np.full(T,-2,np.int64)  # prev: -1 = G, >=0 state id
    SEPNEXT=np.zeros(P+2,bool); SEPNEXT[:P-1]=(TOK[1:]==SEP)   # SEPNEXT[p] True if TOK[p+1]==SEP
    for t in range(T):
        l=lp[t]
        cand_ids=[];cand_sc=[];cand_prev=[]
        if len(ids):
            p=ids>>1; isB=(ids&1)==1
            # stay
            e_stay=np.where(isB,l[0],l[TOK[p]])
            cand_ids.append(ids);cand_sc.append(sc+e_stay);cand_prev.append(ids)
            # T(p) -> B(p)
            mT=~isB
            cand_ids.append(ids[mT]|1);cand_sc.append(sc[mT]+l[0]);cand_prev.append(ids[mT])
            # advance: T(p)->T(p+1) if token differs; B(p)->T(p+1)
            p1=p+1; ok=p1<P
            tp1=TOK[np.minimum(p1,P-1)]
            adv=ok&(isB|(tp1!=TOK[p]))
            cand_ids.append((p1[adv])<<1);cand_sc.append(sc[adv]+l[tp1[adv]]);cand_prev.append(ids[adv])
            # skip separator: from T/B(p) with TOK[p+1]==SEP -> T(p+2)
            sk=SEPNEXT[p]&(p+2<P)
            if sk.any():
                p2=p[sk]+2; t2=TOK[p2]
                allow=isB[sk]|(t2!=TOK[p[sk]])
                cand_ids.append((p2[allow])<<1);cand_sc.append(sc[sk][allow]+l[t2[allow]]-sep_skip_pen);cand_prev.append(ids[sk][allow])
        # garbage: stay or from best Quran state
        gs_stay=G+g_emit[t]
        best_q=sc.max() if len(sc) else NEG
        gs_from=best_q-exit_pen+g_emit[t]
        if gs_from>gs_stay:
            Gn=gs_from; Gp=int(ids[np.argmax(sc)])
        else: Gn=gs_stay; Gp=-1
        # enter from garbage (previous G) into word starts
        enter=G+enter_pen*-1+l[FIRST_TOK]
        k=min(topk_enter,len(enter))
        top=np.argpartition(-enter,k-1)[:k]
        cand_ids.append(WSTART[top]<<1);cand_sc.append(enter[top]);cand_prev.append(np.full(k,-1,np.int64))
        # merge
        ci=np.concatenate(cand_ids);cs=np.concatenate(cand_sc);cp=np.concatenate(cand_prev)
        order=np.lexsort((-cs,ci)); ci=ci[order];cs=cs[order];cp=cp[order]
        first=np.concatenate(([True],ci[1:]!=ci[:-1]))
        ids=ci[first];sc=cs[first];prev=cp[first]
        # prune
        mx=max(sc.max(),Gn)
        keep=sc>=mx-beam
        if keep.sum()>maxact:
            thr=np.partition(-sc[keep],maxact-1)[maxact-1]*-1
            keep&=sc>=thr
        ids=ids[keep];sc=sc[keep];prev=prev[keep]
        hist_ids.append(ids.astype(np.int32));hist_prev.append(prev.astype(np.int32))
        G=Gn;G_hist[t]=Gn;G_prev[t]=Gp
        # renormalize to avoid drift
        off=mx; sc=sc-off; G=G-off
        G_hist[t]=G  # note: stored after offset not used for traceback scoring
        if verbose and t%500==0: print(t,len(ids),file=sys.stderr)
    # final: best between G and best Quran state
    final_state=-1 if (len(sc)==0 or G>=sc.max()) else int(ids[np.argmax(sc)])
    # traceback
    states=np.full(T,-2,np.int64)   # -1 garbage, else state id
    cur=final_state
    for t in range(T-1,-1,-1):
        states[t]=cur
        if cur==-1: cur=int(G_prev[t])
        else:
            arr=hist_ids[t]; i=int(np.searchsorted(arr,cur)); cur=int(hist_prev[t][i])
        if cur==-2: break
    return states
def stretches(states,min_words=1):
    """convert per-frame states to recited stretches: list of dict(words=[(g,f0,f1)],f0,f1)"""
    T=len(states); out=[];cur=None;lastw=None
    for t in range(T):
        s=states[t]
        if s<0 or (s&1)==1 and False:
            if s<0:
                if cur: out.append(cur); cur=None; lastw=None
                continue
        if s<0: continue
        p=s>>1; isT=(s&1)==0
        g=int(WORDOF[p])
        if TOK[p]==SEP and isT:
            # separator emission: belongs to word g end
            pass
        if cur is None: cur=dict(words=[],f0=t,f1=t)
        cur['f1']=t
        if isT or True:
            if lastw is None or lastw[0]!=g:
                # new word started; contiguous in graph?
                cur['words'].append([g,t,t]); lastw=cur['words'][-1]
            else: lastw[2]=t
    if cur: out.append(cur)
    return out
