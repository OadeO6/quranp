"""v2: qdecode3 + pause constraint. During frames flagged in PAUSE (real pauses from the voice-flow layer) the path may only
be in the garbage state or in a word-final state (after the last letter / separator), so a word cannot span a pause."""
import sys,numpy as np
from numba import njit
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import ctcdec as C
SEP=C.WORD_SEP
@njit(cache=True)
def _decode(lp,TOK,NOADV,SEPNEXT,WST,T4,delta,enter_pen,exit_pen,beam,maxact,topk,sep_pen,sep_id,PAUSE,FINAL):
    T=lp.shape[0]; V=lp.shape[1]; P=TOK.shape[0]; nW=WST.shape[0]
    NEG=np.float32(-1e9)
    sbuf=np.full(2*P+4,NEG,np.float32); pbuf=np.zeros(2*P+4,np.int32); mark=np.full(2*P+4,-1,np.int32)
    act_ids=np.zeros(0,np.int32); act_sc=np.zeros(0,np.float32)
    maxtouch=maxact*5+topk+16
    touched=np.zeros(maxtouch,np.int32)
    hist_ids=np.zeros(T*maxact,np.int32); hist_prev=np.zeros(T*maxact,np.int32); off=np.zeros(T+1,np.int64)
    Gprev=np.full(T,-2,np.int32)
    G=np.float32(0.0)
    la=np.zeros(nW,np.float32)
    for t in range(T):
        nt=0
        # greedy per-frame best
        gmax=lp[t,0]
        for c in range(1,V):
            if lp[t,c]>gmax: gmax=lp[t,c]
        best_q=NEG; best_id=-1
        for i in range(act_ids.shape[0]):
            s=act_ids[i]; p=s>>1; isB=(s&1)==1; sc=act_sc[i]
            if sc>best_q: best_q=sc; best_id=s
            # stay
            e=lp[t,0] if isB else lp[t,TOK[p]]
            tg=s; v=sc+e
            if mark[tg]!=t: mark[tg]=t; sbuf[tg]=v; pbuf[tg]=s; touched[nt]=tg; nt+=1
            elif v>sbuf[tg]: sbuf[tg]=v; pbuf[tg]=s
            if not isB:
                tg=s|1; v=sc+lp[t,0]
                if mark[tg]!=t: mark[tg]=t; sbuf[tg]=v; pbuf[tg]=s; touched[nt]=tg; nt+=1
                elif v>sbuf[tg]: sbuf[tg]=v; pbuf[tg]=s
            if p+1<P and not NOADV[p]:
                tp1=TOK[p+1]
                if isB or tp1!=TOK[p]:
                    tg=(p+1)<<1; v=sc+lp[t,tp1]
                    if mark[tg]!=t: mark[tg]=t; sbuf[tg]=v; pbuf[tg]=s; touched[nt]=tg; nt+=1
                    elif v>sbuf[tg]: sbuf[tg]=v; pbuf[tg]=s
            if SEPNEXT[p] and p+2<P:
                t2=TOK[p+2]
                if isB or t2!=TOK[p]:
                    tg=(p+2)<<1; v=sc+lp[t,t2]-sep_pen
                    if mark[tg]!=t: mark[tg]=t; sbuf[tg]=v; pbuf[tg]=s; touched[nt]=tg; nt+=1
                    elif v>sbuf[tg]: sbuf[tg]=v; pbuf[tg]=s
        # garbage
        gs_stay=G+gmax-delta; gs_from=best_q-exit_pen+gmax-delta
        if best_id>=0 and gs_from>gs_stay: Gn=gs_from; Gp=best_id
        else: Gn=gs_stay; Gp=-1
        # entries (look-ahead ranking of word starts); skip pure-silence frames
        if lp[t,0]<np.float32(-0.03):
            for w in range(nW):
                a1=NEG
                for f in range(t,min(T,t+3)):
                    if lp[f,T4[w,0]]>a1: a1=lp[f,T4[w,0]]
                a2=NEG
                for f in range(t+1,min(T,t+6)):
                    if lp[f,T4[w,1]]>a2: a2=lp[f,T4[w,1]]
                a3=NEG
                for f in range(t+2,min(T,t+9)):
                    if lp[f,T4[w,2]]>a3: a3=lp[f,T4[w,2]]
                a4=NEG
                for f in range(t+3,min(T,t+12)):
                    if lp[f,T4[w,3]]>a4: a4=lp[f,T4[w,3]]
                la[w]=a1+a2+a3+a4
            k=min(topk,nW)
            thr=np.partition(la,nW-k)[nW-k]
            cnt=0
            for w in range(nW):
                if la[w]>=thr and cnt<k:
                    cnt+=1
                    tg=WST[w]<<1; v=G-enter_pen+lp[t,T4[w,0]]
                    if mark[tg]!=t: mark[tg]=t; sbuf[tg]=v; pbuf[tg]=-1; touched[nt]=tg; nt+=1
                    elif v>sbuf[tg]: sbuf[tg]=v; pbuf[tg]=-1
        # prune
        mx=Gn; pz=PAUSE[t]
        for j in range(nt):
            if pz and not FINAL[touched[j]>>1]: continue
            if sbuf[touched[j]]>mx: mx=sbuf[touched[j]]
        cand=np.empty(nt,np.int32); csc=np.empty(nt,np.float32); n2=0
        for j in range(nt):
            tg=touched[j]
            if pz and not FINAL[tg>>1]: continue
            if sbuf[tg]>=mx-beam: cand[n2]=tg; csc[n2]=sbuf[tg]; n2+=1
        if n2>maxact:
            tmp=np.partition(csc[:n2],n2-maxact)[n2-maxact]
            m2=0
            for j in range(n2):
                if csc[j]>=tmp and m2<maxact: cand[m2]=cand[j]; csc[m2]=csc[j]; m2+=1
            n2=m2
        order=np.argsort(cand[:n2])
        o=off[t]; act_ids=np.empty(n2,np.int32); act_sc=np.empty(n2,np.float32)
        for j in range(n2):
            tg=cand[order[j]]; act_ids[j]=tg; act_sc[j]=sbuf[tg]-mx
            hist_ids[o+j]=tg; hist_prev[o+j]=pbuf[tg]
        off[t+1]=o+n2
        Gprev[t]=Gp; G=Gn-mx
    # final state
    final=-1; best=G
    for i in range(act_ids.shape[0]):
        if act_sc[i]>best: best=act_sc[i]; final=act_ids[i]
    states=np.full(T,-2,np.int64); cur=final
    for t in range(T-1,-1,-1):
        states[t]=cur
        if cur==-1:
            cur=Gprev[t]
            if cur==-2: break
        else:
            a=off[t]; b=off[t+1]
            lo=a; hi=b
            while lo<hi:
                mid=(lo+hi)//2
                if hist_ids[mid]<cur: lo=mid+1
                else: hi=mid
            cur=hist_prev[lo]
    return states
def decode(sub,lp,pause=None,delta=0.35,enter_pen=5.0,exit_pen=0.5,beam=14.0,maxact=3000,topk=300,sep_skip_pen=0.7):
    lp=np.ascontiguousarray(lp.astype(np.float32)); P=sub.P
    PAUSE=np.zeros(len(lp),np.bool_) if pause is None else np.asarray(pause,np.bool_)
    FINAL=np.zeros(P+2,np.bool_); FINAL[:P]=(sub.TOK==SEP); FINAL[:P-1]|=(sub.TOK[1:]==SEP); FINAL[P-1]=True
    SEPNEXT=np.zeros(P+2,np.bool_); SEPNEXT[:P-1]=(sub.TOK[1:]==SEP); SEPNEXT[:P]&=~sub.NOADV
    return _decode(lp,sub.TOK,sub.NOADV,SEPNEXT,sub.WST,sub.T4.astype(np.int32),np.float32(delta),np.float32(enter_pen),np.float32(exit_pen),np.float32(beam),maxact,topk,np.float32(sep_skip_pen),SEP,PAUSE,FINAL)
