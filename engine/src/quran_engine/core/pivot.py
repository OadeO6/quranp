"""PIVOT CHANNEL: align a translation to the Arabic THROUGH a translation that is already aligned.

WHY.  The Arabic <-> translation lexicon (sahih_split2.build) is learned from 6 236 verses, so it is noisy where a translator paraphrases: function words ('but', 'for', 'of') link to everything, rare words get a
confident wrong link from a handful of verses, and a translator who reorders ('Muslim men and women' for muslimin wa-muslimat) leaves one or two words on the wrong side of a cut.  Two translations of the SAME verse
are far easier to align with each other than either is with Arabic (shared content words, the same clause structure, a few dozen thousand tokens of evidence per word pair instead of a handful), and one of them
(the default source, Sahih International) has already been aligned to the Arabic and checked against the editors' captions (English cut = editors' in 88 % of the pieces).  So every other source gets a SECOND, independent
reading of every token: the token's alignment to the pivot's tokens (monolingual / cross-lingual IBM-1 with a null source and a positional prior, learned from the 6 236 verse pairs), and from the pivot token to the
Arabic word that the pivot's alignment gave it.  The result is an affinity matrix like the direct one, added to it (weight QURAN_PIVOT_W); nothing else in the splitter changes (guards, DP, cuts all consume the sum).

Nothing here is specific to a language: the pivot lexicon is learned from the two texts; a new source needs no glosses (the French source has none).  Nothing is generated or translated: only the text of installed, published
translations is read; the channel is internal alignment evidence and never shown.
  data/pivot/<target>__<pivot>.npz   t(pivot token | target token) as a sparse-free dense array + vocabularies (built on first use, ~1 min)
env: QURAN_PIVOT=0/1 (default 1), QURAN_PIVOTS='id,id' (default: the default source), QURAN_PIVOT_W (weight), QURAN_PIVOT_RATE (positional prior of the monolingual EM)"""
from quran_engine.places import DATA
import os,sys,math,functools,collections
import numpy as np
ON=os.environ.get('QURAN_PIVOT','0')=='1'
W=float(os.environ.get('QURAN_PIVOT_W','1.0'))            # weight of the pivot affinity for CONTENT tokens
WF=float(os.environ.get('QURAN_PIVOT_WF',os.environ.get('QURAN_PIVOT_W','1.0')))   # ... for FUNCTION tokens (the direct lexicon is least reliable there)
DF=float(os.environ.get('QURAN_PIVOT_DF','1.0'))          # factor on the DIRECT affinity of function tokens
RATE=float(os.environ.get('QURAN_PIVOT_RATE','4.0'))
CLIP=(-1.5,3.0)
def pivots_for(tid):
    from quran_engine.core import translation as TRN
    spec=os.environ.get('QURAN_PIVOTS',TRN.DEFAULT)
    return [p for p in (x.strip() for x in spec.split(',')) if p and p!=tid]
def _tokens(tr,s,a):
    from quran_engine.core.sahih_split import etoks
    PF=tr.profile; return [PF.norm(PF.core(t)) or '<p>' for t in etoks(tr.text(s,a))]
def path(tid,pid): return f'{DATA}/pivot/{tid}__{pid}.npz'
def _prior(m,n,rate):
    """(m x n) positional prior between target token j and pivot token k: exp(-rate*|relative position difference|)"""
    return np.exp(-rate*np.abs((np.arange(m)[:,None]+0.5)/m-(np.arange(n)[None,:]+0.5)/n))
def build(tid,pid,rate=None,iters=6):
    """IBM-1 with a NULL source and a positional prior: P(pivot token | target token), from all verse pairs.  The identity of two tokens is a hint (shared names, numbers, English-English), not a rule."""
    from quran_engine.core import translation as TRN
    rate=RATE if rate is None else rate; tr=TRN.get(tid); pv=TRN.get(pid); keys=tr.verse_keys()
    FT=[_tokens(tr,s,a) for s,a in keys]; FP=[_tokens(pv,s,a) for s,a in keys]
    vt={'<null>':0}; vp={}
    for L in FT:
        for x in L: vt.setdefault(x,len(vt))
    for L in FP:
        for x in L: vp.setdefault(x,len(vp))
    NT,NP=len(vt),len(vp); print(f'pivot {tid} -> {pid}: vocab {NT} x {NP}',file=sys.stderr)
    pairs=[(np.array([0]+[vt[x] for x in a],dtype=np.int32),np.array([vp[x] for x in b],dtype=np.int32)) for a,b in zip(FT,FP) if a and b]
    t=np.full((NT,NP),0.0,dtype=np.float32)
    cooc=np.zeros((NT,NP),dtype=np.float32)
    for F,P in pairs: cooc[np.ix_(np.unique(F),np.unique(P))]+=1.0
    t=np.where(cooc>0,0.05,0.0).astype(np.float32)
    # identity hint: the same normalised token in both texts (English-English; names, numbers across languages)
    for x,i in vt.items():
        j=vp.get(x)
        if j is not None and x!='<p>' and x!='<null>': t[i,j]+=2.0
    t/=np.maximum(t.sum(axis=1,keepdims=True),1e-12)
    for it in range(iters):
        cnt=np.zeros_like(t)
        for F,P in pairs:
            m,n=len(F)-1,len(P); pr=np.concatenate([np.full((1,n),1.0/(m+1)),_prior(m,n,rate)*1.0],axis=0)       # NULL row: flat
            w=t[np.ix_(F,P)]*pr; z=w.sum(axis=0,keepdims=True)+1e-12; g=w/z
            np.add.at(cnt,(F[:,None].repeat(n,1),P[None,:].repeat(len(F),0)),g)
        t=cnt/np.maximum(cnt.sum(axis=1,keepdims=True),1e-12); print('  pivot EM iter',it,file=sys.stderr)
    os.makedirs(os.path.dirname(path(tid,pid)),exist_ok=True)
    np.savez_compressed(path(tid,pid),t=t.astype(np.float16),vt=np.array(list(vt.keys()),dtype=object),vp=np.array(list(vp.keys()),dtype=object),rate=rate)
@functools.lru_cache(maxsize=None)
def _lex(tid,pid):
    if not os.path.exists(path(tid,pid)): build(tid,pid)
    z=np.load(path(tid,pid),allow_pickle=True)
    return z['t'].astype(np.float32),{x:i for i,x in enumerate(z['vt'])},{x:i for i,x in enumerate(z['vp'])},float(z['rate'])
def _pivot_spans(s,a,pid):
    """(tokens of the pivot, [start,end) token span of each Arabic word) from the pivot's own DIRECT alignment (the pivot channel is never used to align the pivot itself)"""
    from quran_engine.core import sahih_split2 as SS,translation as TRN
    if pid==TRN.DEFAULT: E,ends=SS.align_verse(s,a)
    else:
        E,En,Ef,aff,n,M=SS._affinity(s,a,pid,False); E,ends=SS._align_dp(E,Ef,aff,n,M)
    spans=[]; prev=0
    for e in ends: spans.append((prev,e)); prev=max(prev,e)
    return spans
def available(tid):
    """True when this source can be aligned through a pivot (pivot sources exist and differ from the source)"""
    return bool(pivots_for(tid))
@functools.lru_cache(maxsize=None)
def _aff_cached(s,a,tid,n): return affinity_raw(s,a,tid,n)
def affinity(s,a,tid,E,n): return _aff_cached(s,a,tid,n) if tid is not None else None
def affinity_raw(s,a,tid,n):
    """(M x n) pivot affinity of the M tokens E of verse (s,a) in translation tid to its n Arabic words (0 where the pivot has no evidence), or None when pivots are off"""
    return affinity_group([(s,a)],tid)
def affinity_group(verses,tid):
    """the same for a VERSE BRIDGE (tools/bridges.py): the text of a source that renders the consecutive verses `verses` as one sentence is read against the pivot's tokens of ALL those verses and the concatenated Arabic words of them
    ((M x total words), the pivot's own alignment of each verse gives the word spans); for one verse it is the plain per-verse affinity"""
    from quran_engine.core import translation as TRN
    if tid in (None,TRN.DEFAULT): return None                                                   # the default source is the pivot itself: its output never changes
    from quran_engine.core.qtext import Q
    s,a=verses[0]; tr=TRN.get(tid); toks=_tokens(tr,s,a); M=len(toks); n=sum(len(Q[str(x)]['verses'][y-1]['words']) for x,y in verses); out=np.zeros((M,n),dtype=np.float64); got=False
    for pid in pivots_for(tid):
        t,vt,vp,rate=_lex(tid,pid); pv=TRN.get(pid); P=[]; spans=[]; inbr=[]
        from quran_engine.core.sahih_split import etoks
        for (vs,va) in verses:
            Pi=_tokens(pv,vs,va); off=len(P); P+=Pi; spans+=[(lo+off,hi+off) for lo,hi in _pivot_spans(vs,va,pid)]
            depth=0                           # the translator's INSERTIONS ('[its being but]', '[i.e., ...]') translate no Arabic word: they are never an alignment target (found by Yusuf Ali 20:131: his 'but' matched Sahih's bracketed 'but' and kept it in the wrong caption)
            for t_ in etoks(pv.text(vs,va)):
                if pv.open in t_: depth+=t_.count(pv.open)
                inbr.append(depth>0)
                if pv.close in t_: depth=max(0,depth-t_.count(pv.close))
        if not P or not toks: continue
        F=np.array([0]+[vt.get(x,0) for x in toks],dtype=np.int32); K=np.array([vp.get(x,-1) for x in P],dtype=np.int32)
        if len(inbr)==len(K): K[np.array(inbr)]=-1
        ok=K>=0
        m,k=len(toks),len(P); pr=np.concatenate([np.full((1,k),1.0/(m+1)),_prior(m,k,rate)],axis=0)
        w=np.zeros((m+1,k)); w[:,ok]=t[np.ix_(F,K[ok])]; w=w*pr; g=w/(w.sum(axis=0,keepdims=True)+1e-12)             # g[j,k]: P(pivot token k is the translation of target token j) (row 0 = nobody)
        g=g[1:]; Z=g.sum(axis=1)                                                                         # Z[j] = how many pivot tokens token j explains
        for j in range(m):
            if toks[j]=='<p>' or Z[j]<=1e-6: continue
            conf=min(1.0,Z[j]/0.5)
            for i in range(n):
                lo,hi=spans[i]; q=float(g[j,lo:hi].sum()/Z[j]) if hi>lo else 0.0
                out[j,i]+=conf*float(np.clip(math.log((q+0.02)/(0.02+1.0/n)),*CLIP)); got=True
    return out if got else None
