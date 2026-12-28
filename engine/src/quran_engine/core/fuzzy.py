"""Letter-level fuzzy retrieval (v2): nominate verses for garbled/glued recognition where word n-gram seeds fail.
The greedy output of a window is reduced to its consonant skeleton (letters only, word boundaries ignored); k-mers (k=5) are
looked up in an index of the whole Quran skeleton and vote for (position-offset) diagonals.  Verses under the winning
diagonals are returned.  Cheap (<50 ms per window) and independent of word segmentation."""
import sys,os,pickle,collections,numpy as np
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import probe as PB,qdecode as QD,ctcdec as C
from qtext import WORDS
K=5; GP=_ENGINE_ROOT+'/data/fuzzy_index.pkl'
def build():
    NQ=77429; letters=[];gof=[]
    for g in range(NQ):
        l=PB.word_letters(g); letters.extend(l.tolist()); gof.extend([g]*len(l))
    letters=np.array(letters,np.int32); gof=np.array(gof,np.int32)
    idx=collections.defaultdict(list)
    for i in range(len(letters)-K+1): idx[letters[i:i+K].tobytes()].append(i)
    idx={k:np.array(v,np.int32) for k,v in idx.items() if len(v)<=400}       # drop ultra-common k-mers
    return letters,gof,idx
if os.path.exists(GP): LET,GOF,IDX=pickle.load(open(GP,'rb'))
else: LET,GOF,IDX=build(); pickle.dump((LET,GOF,IDX),open(GP,'wb'))
def letters_of_text(words):
    ids=[]
    for w in words:
        for ch in w:
            i=C.VOCAB.get(ch)
            if i is not None and PB._IS_LETTER[i]: ids.append(i)
    return np.array(ids,np.int32)
def nominate(words,min_votes=6,bin_w=12,top=8):
    """words: list of recognized word strings (window). returns list of ((surah,ayah),votes) best first"""
    q=letters_of_text(words)
    if len(q)<K+4: return []
    votes=collections.Counter()
    for i in range(len(q)-K+1):
        pos=IDX.get(q[i:i+K].tobytes())
        if pos is None: continue
        for p in pos: votes[(int(p)-i)//bin_w]+=1
    out=collections.Counter()
    for b,c in votes.most_common(top*3):
        if c<min_votes: break
        p=min(len(GOF)-1,max(0,b*bin_w+len(q)//2)); g=int(GOF[p]); s,a,_=WORDS[g]
        if s>0: out[(s,a)]=max(out[(s,a)],c)
    return out.most_common(top)

def whisper_runs(words,gl,gh,k=3,min_hits=5,band=6):
    return [r[:3] for r in whisper_runs_cov(words,gl,gh,k,min_hits,band)]
def whisper_runs_cov(words,gl,gh,k=3,min_hits=5,band=6):
    """Map recognized words to contiguous Quran runs inside the LOCAL word range [gl,gh] (global indices).  Repeats give several runs.
    letter k-mers of the local stream vote on diagonals; hits that form a consistent diagonal band become a run."""
    q=letters_of_text(words)
    gl=max(0,gl); gh=min(len(WORDS)-1,gh)
    if len(q)<k+3 or gh<=gl: return []
    # local letter stream
    a=int(np.searchsorted(GOF,gl,side='left')); b=int(np.searchsorted(GOF,gh,side='right')); L=LET[a:b]; LG=GOF[a:b]
    if len(L)<k: return []
    idx=collections.defaultdict(list)
    for p in range(len(L)-k+1): idx[L[p:p+k].tobytes()].append(p)
    hits=[]
    for i in range(len(q)-k+1):
        for p in idx.get(q[i:i+k].tobytes(),()): hits.append((i,p))
    hits.sort(); used=[False]*len(hits); runs=[]
    for h0 in range(len(hits)):
        if used[h0]: continue
        i0,p0=hits[h0]; cl=[h0]; di=p0-i0; last_i=i0
        for h1 in range(h0+1,len(hits)):
            i1,p1=hits[h1]
            if used[h1]: continue
            if i1-last_i>10: break
            if i1==last_i: continue                      # one hit per query position (identical words must not both be chained)
            if abs((p1-i1)-di)<=band and p1>hits[cl[-1]][1]-1: cl.append(h1); last_i=i1; di=p1-i1
        if len(cl)>=min_hits:
            for h in cl: used[h]=True
            ps=[hits[h][1] for h in cl]; g0=int(LG[min(ps)]); g1=int(LG[min(len(L)-1,max(ps)+k-1)])
            # per-word coverage: a word at the edge of the run is kept only if >=50 % of its letters are matched (stops overshoot into the next word)
            covered=set()
            for p_ in ps: covered.update(range(p_,p_+k))
            def cov(g):
                idx=np.where(LG==g)[0]; return len(covered.intersection(idx.tolist()))/max(1,len(idx))
            while g0<=g1 and cov(g0)<0.5: g0+=1
            while g1>=g0 and cov(g1)<0.5: g1-=1
            if g1<g0: continue
            runs.append((g0,g1,len(cl),{g:round(cov(g),2) for g in range(g0,g1+1)}))
    return sorted(runs,key=lambda r:(r[0],r[1],r[2]))          # repeats are kept: the same run twice = recited twice
