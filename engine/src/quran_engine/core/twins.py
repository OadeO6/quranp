"""IDENTICAL VERSES.  74 verse texts (>= 4 words) and many shorter ones occur in more than one place of the Qur'an (3:89 = 24:5, 2:162 = 3:88, ...).  The audio cannot tell the twins apart, so the decoder's pick is arbitrary: 11a5cc40 recites An-Nur 24:4, 24:5, 24:6
and was labelled 24:4, 3:89, 24:6 (a wrong surah name and a wrong translation under it).  The neighbouring recitation decides: a run of words that belongs to a verse with identical twins is moved to the twin when the nearest recited verse before or after it is
the twin's neighbour (same surah, ayah +-1) and neither neighbour is next to the verse that was picked.  Exactly one twin must fit.  The words are the same words, so only the label moves: the timing and every audio-based decision are untouched.
  relabel(seq)   seq = the time-ordered word dicts of boundary_data.seq_of (key 'g' = global word index); returns the number of runs moved"""
import unicodedata,collections
from qtext import WORDS,VERSE_START,Q
def _skel(w): return ''.join(c for c in unicodedata.normalize('NFD',w) if unicodedata.category(c)[0]=='L')
def _twins():
    idx=collections.defaultdict(list)
    for s in Q:
        for v in Q[s]['verses']: idx[' '.join(_skel(w['u']) for w in v['words'])].append((int(s),v['ayah']))
    return {x:[y for y in g if y!=x] for g in idx.values() if len(g)>1 for x in g}
TWINS=_twins()
def _adj(v,t): return v is not None and v[0]==t[0] and abs(v[1]-t[1])==1
def relabel(seq):
    runs=[]; 
    for k,w in enumerate(seq):
        s,a,i=WORDS[w['g']]
        if s<1: key=None
        else: key=(s,a)
        if runs and runs[-1][0]==key: runs[-1][2]=k
        else: runs.append([key,k,k])
    moved=0
    for n,(v,k0,k1) in enumerate(runs):
        if v is None or v not in TWINS: continue
        prev=runs[n-1][0] if n>0 else None; nxt=runs[n+1][0] if n+1<len(runs) else None
        if _adj(prev,v) or _adj(nxt,v): continue
        fit=[t for t in TWINS[v] if _adj(prev,t) or _adj(nxt,t)]
        if len(fit)!=1: continue
        t=fit[0]; base=VERSE_START[t]
        for w in seq[k0:k1+1]: w['g']=base+WORDS[w['g']][2]-1
        moved+=1
    return moved
