"""CTC helpers: vocab, greedy decode with frame times, forced alignment (Viterbi)."""
import json,numpy as np
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
MP=_ENGINE_ROOT+'/data/models/w2v-quran-large'
VOCAB=json.load(open(MP+'/vocab.json')); INV={v:k for k,v in VOCAB.items()}
BLANK=0; WORD_SEP=VOCAB['|']
FRAME=0.02
def greedy(lp):
    """lp: T x V log-probs. returns list of words: dict(text, f0, f1, chars=[(ch,f0,f1)])"""
    ids=lp.argmax(1); words=[]; cur=[]; prev=-1; i=0; T=len(ids)
    runs=[]
    s=0
    for t in range(1,T+1):
        if t==T or ids[t]!=ids[s]:
            runs.append((int(ids[s]),s,t)); s=t
    for (c,a,b) in runs:
        if c==BLANK or c in (1,2,3): continue
        if c==WORD_SEP:
            if cur: words.append(cur); cur=[]
            continue
        cur.append((INV[c],a,b))
    if cur: words.append(cur)
    out=[]
    for w in words:
        out.append(dict(text=''.join(ch for ch,_,_ in w),f0=w[0][1],f1=w[-1][2],chars=w))
    return out
def tokens_for(words_text):
    """list of strings -> token id list with word separators between words; returns (ids, word_slices)"""
    ids=[]; slices=[]
    for wi,w in enumerate(words_text):
        a=len(ids)
        for ch in w:
            if ch in VOCAB and ch not in ('|',): ids.append(VOCAB[ch])
        slices.append((a,len(ids)))
        if wi<len(words_text)-1: ids.append(WORD_SEP)
    return ids,slices
FA_MAX_CELLS=int(1e9)          # frames x states of one forced alignment (1 byte each): never allocate more than ~1 GB for it (an 80 minute recording asked for 24 GB)
def forced_align(lp,ids):
    """lp T x V (float32 log-probs), ids token list. returns frame index (emission start) and end for each token."""
    T=lp.shape[0]; L=len(ids); S=2*L+1
    if T*S>FA_MAX_CELLS: raise MemoryError('forced alignment of %d tokens over %.0f s needs %.1f GB: the caller must align shorter pieces (align_spans.bounded_decode)'%(L,T*0.02,T*S/1e9))
    ext=np.full(S,BLANK,dtype=np.int64); ext[1::2]=ids
    NEG=-1e30
    dp=np.full(S,NEG,np.float32); dp[0]=lp[0,BLANK]; 
    if S>1: dp[1]=lp[0,ext[1]]
    back=np.zeros((T,S),dtype=np.int8)
    skip_ok=np.zeros(S,bool)
    for s in range(2,S):
        skip_ok[s]= (ext[s]!=BLANK) and (ext[s]!=ext[s-2])
    for t in range(1,T):
        a=dp
        b=np.concatenate(([NEG],dp[:-1]))
        c=np.concatenate(([NEG,NEG],dp[:-2])); c=np.where(skip_ok,c,NEG)
        stack=np.stack([a,b,c]); k=stack.argmax(0); best=stack.max(0)
        dp=best+lp[t,ext]; back[t]=k
    # end in last blank or last token
    s=S-1 if dp[S-1]>=dp[S-2] else S-2
    path=np.zeros(T,np.int64); 
    for t in range(T-1,-1,-1):
        path[t]=s
        s-=int(back[t,s])
    # token emission frames: states with odd index
    first=[-1]*L; last=[-1]*L
    for t in range(T):
        st=path[t]
        if st%2==1:
            j=st//2
            if first[j]<0: first[j]=t
            last[j]=t
    score=float(dp[S-1] if dp[S-1]>=dp[S-2] else dp[S-2])
    # confidence trimming: ignore weakly supported emissions when defining token spans
    for j in range(L):
        if first[j]<0: continue
        seg=[t for t in range(first[j],last[j]+1) if path[t]==2*j+1 and lp[t,ids[j]]>-1.9]
        if seg: first[j]=seg[0]; last[j]=seg[-1]
    return first,last,score,path
