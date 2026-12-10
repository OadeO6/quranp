"""CTC token-spotting probe with a null distribution (v2 core primitive).

Question answered: "is this word sequence really present in this stretch of sound?"
Why: the hard decode only trusts loud/confident letters; in long held notes (melisma) the model's letters are weak
(p 0.1-0.6) but still in the right place. Spotting the candidate's letters (in order) in the window and comparing the
score with the score of *random Quran letter sequences of the same length* in the same window gives a calibrated z-score
that does not depend on the absolute scale of the posteriors.
  spot(lp_window, toks)  -> (mean log-prob of the letters at their best monotone frames, frame indices)
  probe(lp, t0, t1, words) -> dict(z, score, mu, sd, times)   words = list of global word indices
Diacritics (harakat) and the word separator are ignored: they are frequent and uninformative.
"""
import sys,unicodedata,numpy as np
from numba import njit
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import ctcdec as C,qdecode as QD
SEP=C.WORD_SEP
_IS_LETTER=np.zeros(len(C.VOCAB)+8,bool)
for ch,i in C.VOCAB.items():
    if ch in ('|',' ') or len(ch)!=1: continue
    if unicodedata.category(ch).startswith('L'): _IS_LETTER[i]=True
LETTER_STREAM=QD.TOK[_IS_LETTER[QD.TOK]]            # all letters of the Quran in order
@njit(cache=True)
def _spot(lp,toks,minsp):
    T=lp.shape[0]; n=toks.shape[0]; NEG=np.float32(-1e9)
    dp=np.full((n+1,T+1),NEG,np.float32); bk=np.zeros((n+1,T+1),np.int8)
    for t in range(T+1): dp[0,t]=0.0
    for j in range(1,n+1):
        for t in range(1,T+1):
            skip=dp[j,t-1]
            mt=dp[j-1,t-1]+lp[t-1,toks[j-1]] if dp[j-1,t-1]>NEG/2 else NEG
            if mt>=skip: dp[j,t]=mt; bk[j,t]=1
            else: dp[j,t]=skip; bk[j,t]=0
    return dp,bk
@njit(cache=True)
def _frames(bk,n,T):
    """the frame of each of the n letters on the best path (backtrace of _spot's table)"""
    fr=np.empty(n,np.int64); j=n; t=T; c=n
    while j>0 and t>0:
        if bk[j,t]==1: c-=1; fr[c]=t-1; j-=1; t-=1
        else: t-=1
    return fr[c:]
@njit(cache=True)
def _scores(lp,stream,starts,n):
    """the spotting score (spot(...)[0]) of the letter slices stream[s:s+n] for every s in starts: the recursion of _spot letter by letter (a running maximum over the frames), two rows, no backtrace table"""
    T=lp.shape[0]; NEG=np.float32(-1e9); out=np.empty(starts.shape[0],np.float64)
    E=np.empty((lp.shape[1],T),np.float32)          # the emissions of one symbol side by side
    for t in range(T):
        for v in range(lp.shape[1]): E[v,t]=lp[t,v]
    prev=np.empty(T+1,np.float32); cur=np.empty(T+1,np.float32)
    for i in range(starts.shape[0]):
        s=starts[i]; k=min(n,stream.shape[0]-s)
        if k<=0 or T<k: out[i]=-99.0; continue
        for t in range(T+1): prev[t]=0.0
        for j in range(k):
            e=E[stream[s+j]]; best=NEG
            for t in range(j+1): cur[t]=best
            for t in range(j,T):
                mt=np.float32(prev[t]+e[t]) if prev[t]>NEG/2 else NEG
                if mt>=best: best=mt
                cur[t+1]=best
            prev,cur=cur,prev
        out[i]=np.float64(prev[T])/k
    return out
def spot(lpw,toks):
    """lpw: T x V window of log-probs; toks: letter token ids. returns (mean logp, frame idx array)"""
    toks=np.asarray(toks,np.int32); n=len(toks); T=len(lpw)
    if n==0 or T<n: return -99.0,np.zeros(0,int)
    dp,bk=_spot(np.ascontiguousarray(lpw,dtype=np.float32),toks,1)
    return float(dp[n,T])/n,_frames(bk,n,T)
def word_letters(g):
    a=QD.WSTART[g]; b=QD.WEND[g]+1; t=QD.TOK[a:b]; return t[_IS_LETTER[t]]
def letters_of(words):
    return np.concatenate([word_letters(g) for g in words]) if len(words) else np.zeros(0,np.int32)
_STREAM=np.ascontiguousarray(LETTER_STREAM,np.int32)
_RNG=np.random.RandomState(12345); _NSTART=_RNG.randint(0,len(LETTER_STREAM)-100,size=4000)
def null_stats(lpw,n,m=40):
    """mean/sd of the spotting score of m random Quran letter slices of length n in the same window"""
    sc=_scores(np.ascontiguousarray(lpw,dtype=np.float32),_STREAM,_NSTART[:m],n)          # (Round 25: one compiled call; the walk-back of every random string in Python was most of the time of a talk with quotes)
    return float(sc.mean()),float(sc.std())
def probe(lp,t0,t1,words,m=40,pad=0.0):
    f0=int(max(0,t0-pad)/0.02); f1=min(len(lp),int((t1+pad)/0.02)+1); lpw=lp[f0:f1]
    toks=letters_of(words)
    if len(toks)<2 or len(lpw)<len(toks): return dict(z=-9.0,score=-99.0,mu=0,sd=1,times=[],n=len(toks))
    sc,fr=spot(lpw,toks); mu,sd=null_stats(lpw,len(toks),m)
    return dict(z=(sc-mu)/max(sd,0.25),score=sc,mu=mu,sd=sd,times=[(f0+x)*0.02 for x in fr],n=len(toks))
