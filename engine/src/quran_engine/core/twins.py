"""IDENTICAL VERSES (and verses that SOUND identical: they differ only in a letter a reciter may not pronounce, 17 more pairs).  74 verse texts (>= 4 words) and many shorter ones occur in more than one place of the Qur'an (3:89 = 24:5, 2:162 = 3:88, ...).  The audio cannot tell the twins apart, so the decoder's pick is arbitrary: 11a5cc40 recites An-Nur 24:4, 24:5, 24:6
and was labelled 24:4, 3:89, 24:6 (a wrong surah name and a wrong translation under it).  The neighbouring recitation decides: a run of words that belongs to a verse with identical twins is moved to the twin when the nearest recited verse before or after it is
the twin's neighbour (same surah, ayah +-1) and neither neighbour is next to the verse that was picked.  Exactly one twin must fit.  The words are the same words, so only the label moves: the timing and every audio-based decision are untouched.
  relabel(seq)   (single runs, then CHAINS of neighbouring verses)   seq = the time-ordered word dicts of boundary_data.seq_of (key 'g' = global word index); returns the number of runs moved"""
import unicodedata,collections
from quran_engine.core.qtext import WORDS,VERSE_START,Q
def _skel(w): return ''.join(c for c in unicodedata.normalize('NFD',w) if unicodedata.category(c)[0]=='L')
WEAK='اويى'          # letters that a reciter may not pronounce (an elided ya, a lengthening alef / waw): two verses that differ only in them SOUND the same (27:81 'bi-hadi l-umyi' and 30:53 'bi-hadi l-umyi', 3:51 and 19:36, ...)
SOUND_MIN_WORDS=6          # (a short verse that differs in a weak letter is a different verse: the rule is for verses long enough that nothing else could differ)
def _twins():
    idx=collections.defaultdict(list); snd=collections.defaultdict(list)
    for s in Q:
        for v in Q[s]['verses']:
            sk=[_skel(w['u']) for w in v['words']]; idx[' '.join(sk)].append((int(s),v['ayah']))
            if len(sk)>=SOUND_MIN_WORDS: snd[' '.join(''.join(c for c in w if c not in WEAK) for w in sk)].append((int(s),v['ayah']))
    out={x:[y for y in g if y!=x] for g in idx.values() if len(g)>1 for x in g}
    for g in snd.values():
        for x in g:
            for y in g:
                if y!=x and y not in out.get(x,[]): out.setdefault(x,[]).append(y)
    return out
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
    # CHAINS.  A refrain pair (26:8-9 = 26:103-104 = 26:121-122 ...) is a chain of verses that are each other's neighbours, so no single run is 'out of place': 26:8 is next to 26:9.  The whole chain (consecutive runs, each
    # the same verse or the next one) is moved to the twin chain (every verse shifted by the same number of ayahs and identical to the verse it replaces) when the chain is not next to its outside neighbours and exactly one
    # twin chain is.
    keys=[]
    for k,w in enumerate(seq):
        s_,a_,i_=WORDS[w['g']]; keys.append(None if s_<1 else (s_,a_))
    runs=[]
    for k,key in enumerate(keys):
        if runs and runs[-1][0]==key: runs[-1][2]=k
        else: runs.append([key,k,k])
    n=0
    def _near(nb,blk0,blk1,before):
        if nb[2]-nb[1]+1<2: return False
        if 'start' in seq[nb[1]] and 'end' in seq[nb[2]]:
            gap=(seq[blk0[1]]['start']-seq[nb[2]]['end']) if before else (seq[nb[1]]['start']-seq[blk1[2]]['end'])
            return gap<=3.0
        return True
    while n<len(runs):
        m=n
        while m+1<len(runs) and runs[m][0] is not None and runs[m+1][0] is not None and runs[m+1][0][0]==runs[m][0][0] and runs[m+1][0][1]-runs[m][0][1] in (0,1): m+=1
        blk=runs[n:m+1]
        if len(blk)>=2 and blk[0][0] is not None and len({r[0] for r in blk})>=2:
            f=blk[0][0]; l=blk[-1][0]; pr=runs[n-1] if n>0 else None; nr=runs[m+1] if m+1<len(runs) else None
            prev=pr[0] if pr else None; nxt=nr[0] if nr else None
            before=lambda t: prev is not None and prev==(t[0],t[1]-1) and _near(pr,blk[0],blk[-1],True)          # DIRECTIONAL: the run before the chain is the verse before its first verse
            after=lambda t: nxt is not None and nxt==(t[0],t[1]+1) and _near(nr,blk[0],blk[-1],False)
            if not (before(f) or after(l)) and f in TWINS:
                fit=[]
                for t in TWINS[f]:
                    shift=t[1]-f[1]; tv=[(t[0],r[0][1]+shift) for r in blk]
                    if (pr is not None and prev in tv and pr[2]-pr[1]+1>=2) or (nr is not None and nxt in tv and nr[2]-nr[1]+1>=2): continue          # a SUBSTANTIAL neighbour run that is itself a member of the target chain means the chain already stands where it belongs (a single stray word of that verse does not)
                    if all(v_ in TWINS.get(r[0],[]) or v_==r[0] for v_,r in zip(tv,blk)) and (before(tv[0]) or after(tv[-1])): fit.append(tv)
                if len(fit)==1 and all(v_ in VERSE_START for v_ in fit[0]):
                    for v_,r in zip(fit[0],blk):
                        base=VERSE_START[v_]
                        for w in seq[r[1]:r[2]+1]: w['g']=base+WORDS[w['g']][2]-1
                    moved+=len(blk)
        n=m+1
    return moved
