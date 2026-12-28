"""NARRATIVE PLACEMENT (Round 27).  Some stretches of the Qur'an SOUND the same in several places: a phrase of three words ('awla laka fa-awla' ends 75:34 and is the last three words of 75:35), a whole verse that is the tail of
another ('tilka ayatu l-kitabi l-hakim' is 31:2 and the end of 10:1), a first word that opens two verses ('wa-fi' 51:19 / 51:20).  The sound cannot tell which place the reciter is at - the decoder takes one of them - but the
STORY of the recitation can: a reciter goes on from the word he has just said, he finishes a verse before he leaves it, he starts a verse at its first word.  A reading in which every run of words goes on from the
one before it is far more likely than one in which the same sound makes two jumps, and a run that is a whole verse is more likely than the same words as the end of another verse whose beginning was never heard.

`place` takes the decoded words in time order, cuts them into RUNS (consecutive words of the text, close in time), finds for every run the other places of the text that spell the same letters (the alternatives), and
chooses the placement of every run that makes the cheapest story: a break in the text's flow costs JUMP, leaving a verse unfinished before a break costs ABANDON, starting inside a verse after a break costs MIDSTART.
Only places that are LETTER-FOR-LETTER the same sound are alternatives, so the audio cannot prefer one of them; a run is only moved when the cheaper story gains ADOPT.  A short run (one or two words) has too many look-alikes
to search: it can only move to the place that makes it GO ON from the run before it or lead INTO the run after it ('wa-fi' labelled 51:20:1 before 51:19:2 is 51:19:1).

A place that differs from the decoded one only in weak letters (a waw, a ya, an alif: 'al-kitabi l-mubin' / 'wa-l-kitabi l-mubin') is an alternative too when the sound of the run fits it as well (the alignment score over the run's
own window loses at most ACOU nats), and the runs are placed together: the place of one run is a neighbour of the places of the runs around it ('inna anzalnahu' that opens 44:3 pulls 'al-kitabi l-mubin' to 44:2)."""
import numpy as np
from quran_engine.core import probe as PB,twins as TW
from quran_engine.core.qtext import WORDS,VERSE_START,Q
JUMP=5.0            # a break in the flow of the text (the decoder's own enter_pen, tools/realign.LAM)
ABANDON=2.0         # a verse left unfinished before a break
MIDSTART=2.0        # a verse entered after a break at a word other than its first
FRAG=1.0            # one word standing alone
ADOPT=1.5           # what the cheaper story must gain before a run is moved
RUN_GAP_S=1.0       # words that follow each other in the text INSIDE one verse within this many seconds are ONE run (a breath inside a phrase: 13:7 'wa-yaqulu alladhina kafaru | law-la unzila' has 0.72 s between its 3rd and 4th word; cut there,
#                     the one-word piece was never moved and kept the label of the look-alike verse); a longer pause ends a run (the cheaper story may move the part after it)
VERSE_GAP_S=0.5     # ... and ACROSS a verse boundary within this many seconds (the end of one verse and the start of the next are placed on their own when the reciter pauses longer)
MAX_ALT=8           # more look-alike places than this: the phrase is too common to place by its sound (only places that connect to a neighbour count)
SHORT=2             # runs of this many words or fewer are only moved to a place that connects them to a neighbour
SKIPW=1.5           # a word of the verse left out between two runs (the reciter went on, or the decoder missed the word)
SKIPMAX=2           # ... at most this many
SKIPFAR=6           # a longer skip inside one verse (the reciter jumps over a few words and goes on: 13:27 words 5-7) still costs less than leaving the verse and entering another in its middle; each word beyond SKIPMAX costs SKIPFARW
SKIPFARW=1.0
ACOU=4.0            # nats a place that differs in weak letters may lose against the decoded one on the run's own sound
ACOU_PAD=0.4        # seconds around the run that the sound is asked over (a weak letter the decode left out sits just before it)
MAXC=12             # places per run
FLOW_S=0.5          # words that follow each other within this many seconds are one flow: a break of the text there is a real one
MIN_RUN=2           # a run of one word is a matter for repair.relabel_orphans, never moved here (a one-word 'move' made a breath a second word of the next verse)
MOVABLE={'q','B','M','D'}      # words of the decode itself: nothing but the sound put their label there
READER={'W','U','R','O','S','E','H','G','C','T'}      # words a reader (Whisper, the second model) or a repair pass found BY THEIR LETTERS: letter-for-letter twins are equally well supported, they may move between those (never to a place that differs in a weak letter)
FIXED={'quote','alike','open','rep','skip','L','RD','RA','V','P','K','Y','readers'}      # words whose label is the evidence (a quotation, a repeat copied by example, the structure of the text)
_LET=None; _VEND={}
def _tables():
    """exact letters (bytes) and weak-letter-free spelling of every real word, with the indexes letters -> [g] and spelling -> [g]"""
    global _LET
    if _LET is None:
        L={}; idx={}; R={}; ridx={}
        for g in range(len(WORDS)):
            s_,a,w=WORDS[g]
            if s_<=0: continue
            try: b=PB.word_letters(g).tobytes()
            except Exception: continue
            r=''.join(c for c in TW._skel(Q[str(s_)]['verses'][a-1]['words'][w-1]['u']) if c not in TW.WEAK)
            L[g]=b; idx.setdefault(b,[]).append(g); R[g]=r; ridx.setdefault(r,[]).append(g)
        _LET=(L,idx,R,ridx)
    return _LET
def _nw(s,a):
    k=(s,a)
    if k not in _VEND: _VEND[k]=len(Q[str(s)]['verses'][a-1]['words'])
    return _VEND[k]
def is_vstart(g): return WORDS[g][2]==1
def is_vend(g): s,a,w=WORDS[g]; return w==_nw(s,a)
def seam(e,s):
    """the price of going from the word e (the last of one run) to the word s (the first of the next)"""
    if WORDS[s][0]==WORDS[e][0] and s==e+1: return 0.0
    if WORDS[s][:2]==WORDS[e][:2] and 0<s-e-1<=SKIPMAX: return SKIPW*(s-e-1)          # a word or two of the verse left out
    if WORDS[s][:2]==WORDS[e][:2] and SKIPMAX<s-e-1<=SKIPFAR: return SKIPW*SKIPMAX+SKIPFARW*(s-e-1-SKIPMAX)          # a few more
    return JUMP+(0.0 if is_vend(e) else ABANDON)+(0.0 if is_vstart(s) else MIDSTART)
def runs_of(words):
    """-> [[word dicts]] of consecutive text, in time order (real words only; a formula word ends a run)"""
    out=[]; cur=[]
    for w in sorted(words,key=lambda w:w['start']):
        if WORDS[w['g']][0]<=0:
            if cur: out.append(cur); cur=[]
            continue
        if cur and w['g']==cur[-1]['g']+1 and WORDS[w['g']][0]==WORDS[cur[-1]['g']][0] and w['start']-cur[-1]['end']<=(RUN_GAP_S if WORDS[w['g']][:2]==WORDS[cur[-1]['g']][:2] else VERSE_GAP_S): cur.append(w)
        else:
            if cur: out.append(cur)
            cur=[w]
    if cur: out.append(cur)
    return out
def alternatives(run,prev_ends,next_starts,dominant=None,score=None,exact_only=False):
    """the places (first word g) where the run can stand, the decoded place first.  prev_ends: the places the run before it may end at (g of its last word); next_starts: the places the run after it may start at.
    `score(run,p)` -> the alignment score of the run's own sound with the words at p (None: no sound to ask: only letter-for-letter places count)"""
    L,idx,R,ridx=_tables(); g0=run[0]['g']; k=len(run); lets=[L.get(w['g']) for w in run]; rels=[R.get(w['g']) for w in run]
    if any(b is None for b in lets) or k<MIN_RUN: return [g0]
    def same(p,exact):
        if p<0 or p+k>len(WORDS) or WORDS[p][0]<=0 or WORDS[p+k-1][0]!=WORDS[p][0]: return False
        return all((L.get(p+j)==lets[j]) if exact else (R.get(p+j)==rels[j]) for j in range(k))
    alts=[g0]; seen={g0}; base=[None]
    def add(p):
        if p in seen or p<0 or len(alts)>=MAXC: return
        if dominant is not None and WORDS[p][0]!=dominant and WORDS[g0][0]==dominant: return
        if same(p,True): seen.add(p); alts.append(p); return
        if score is not None and not exact_only and same(p,False):
            if base[0] is None: base[0]=score(run,g0)
            if score(run,p)>=base[0]-ACOU: seen.add(p); alts.append(p)
    for e in prev_ends:
        for j in range(0,SKIPFAR+1): add(e+1+j)                 # goes on from the run before it (a few words left out)
    for q in next_starts:
        for j in range(0,SKIPFAR+1): add(q-k-j)                 # leads into the run after it
    if k>SHORT:
        for ix,key in ((idx,lets[0]),(ridx,rels[0])):
            cand=[p for p in ix.get(key,()) if p!=g0 and (same(p,True) or (score is not None and not exact_only and same(p,False)))]
            if len(cand)<=MAX_ALT:
                for p in cand: add(p)
    return alts
def place(words,formulas=(),dominant=None,only=None,lp=None):
    """-> (the words with the cheaper story's labels, [(old first word, new first word, n words, time)]).  `formulas`: times of the basmala / isti'adha words (a run after one opens a surah);
    `dominant`: the surah almost all of the file belongs to (a place in another surah is not an alternative); `only`: a predicate on a run (list of word dicts) -> may it be moved;
    `lp`: the acoustic log-probabilities (frames of 0.02 s) that tell whether a place that differs in weak letters fits the run's sound"""
    out=[dict(w) for w in words]; R=runs_of(out)
    if len(R)<2: return out,[]
    n=len(R); alts=[]
    def score(run,p):
        from quran_engine.core import realign as RA
        f0=max(0,int((run[0]['start']-ACOU_PAD)/0.02)); f1=min(len(lp),int((run[-1]['end']+ACOU_PAD)/0.02)+1)
        if f1-f0<4: return -1e9
        return float(RA.align(lp[f0:f1],[p+j for j in range(len(run))],lam=1e6)['score'])
    sc=score if lp is not None else None
    movable=[all(w.get('src','q') not in FIXED for w in r) and (only is None or only(r)) for r in R]
    exact=[any(w.get('src','q') not in MOVABLE for w in r) for r in R]          # a run with words that a reader found by their letters moves only between places that spell the same letters
    alts=[[r[0]['g']] for r in R]
    for _round in range(2):          # the places of a run are neighbours of the places of the runs around it: the second round chains through the places the first one found
        new=[]
        for i,r in enumerate(R):
            if not movable[i]: new.append([r[0]['g']]); continue
            pe=[a+len(R[i-1])-1 for a in alts[i-1]] if i>0 else []; ns=list(alts[i+1]) if i+1<n else []
            new.append(alternatives(r,pe,ns,dominant,sc,exact[i]))
        if new==alts: break
        alts=new
    if all(len(a)==1 for a in alts): return out,[]
    def after_formula(i): return i>0 and any(R[i-1][-1]['end']-0.05<=t<=R[i][0]['start']+0.05 for t in formulas)
    indep=[any(w.get('src','q') not in MOVABLE for w in r) for r in R]          # a run with evidence of its own (Whisper heard it, a quotation, a repeat)
    def edge(i,e,s):
        if after_formula(i) and is_vstart(s) and WORDS[s][1]==1: return 0.0          # a surah opens with its first verse after the basmala
        c=seam(e,s)
        if c==0.0 and not is_vend(e) and R[i][0]['start']-R[i-1][-1]['end']>FLOW_S and not (indep[i] or indep[i-1]):
            return JUMP+ABANDON          # going on INSIDE a verse after a pause is no evidence by itself (a montage of fragments jumps there too: it costs what a jump to a verse start costs, no less - and no more: a reciter who stops and goes on is the usual thing, 48:4:12-14 after four seconds); only a verse boundary, a flow of words or a run that the other models heard counts
        return c
    EPS=0.01
    # Viterbi over the runs: state = the placement of the run
    best=[{p:(0.0 if p==alts[0][0] else EPS)+(0.0 if is_vstart(p) else MIDSTART)+(FRAG if len(R[0])==1 else 0.0) for p in alts[0]}]; back=[]
    for i in range(1,n):
        cur={}; bk={}
        for p in alts[i]:
            k_i=len(R[i]); c0=(0.0 if p==alts[i][0] else EPS)+(FRAG if k_i==1 else 0.0)
            bc=None
            for q,v in best[-1].items():
                e=q+len(R[i-1])-1; c=v+edge(i,e,p)
                if bc is None or c<bc[0]: bc=(c,q)
            cur[p]=bc[0]+c0; bk[p]=bc[1]
        best.append(cur); back.append(bk)
    p=min(best[-1],key=best[-1].get); pick=[p]
    for bk in reversed(back): p=bk[p]; pick.append(p)
    pick.reverse()
    def total(starts):
        t=(0.0 if is_vstart(starts[0]) else MIDSTART)+(FRAG if len(R[0])==1 else 0.0)
        for i in range(1,n): t+=edge(i,starts[i-1]+len(R[i-1])-1,starts[i])+(FRAG if len(R[i])==1 else 0.0)
        return t
    orig=[r[0]['g'] for r in R]; gain=total(orig)-total(pick)
    if gain<ADOPT: return out,[]
    moved=[]
    for i,r in enumerate(R):
        if pick[i]!=orig[i]:
            # each moved run must itself pay: put it back alone and see what the story loses
            alone=list(pick); alone[i]=orig[i]
            if total(alone)-total(pick)<ADOPT: continue
            if WORDS[pick[i]][:2]==WORDS[orig[i]][:2]: continue          # (a word of the same verse is a matter for the passes that read words; this pass settles which VERSE the sound is)
            for j,w in enumerate(r): w['g']=pick[i]+j
            moved.append((orig[i],pick[i],len(r),round(r[0]['start'],2)))
    return out,moved
def pass_place(an,words,diag,dominant=None,lp=None):
    """the pass: move the runs whose sound has a cheaper story elsewhere.  -> words (diag p='NP')"""
    form=[0.5*(w['start']+w['end']) for w in words if WORDS[w['g']][0]<=0]
    if dominant is None:
        c={}
        for w in words:
            s=WORDS[w['g']][0]
            if s>0: c[s]=c.get(s,0)+1
        tot=sum(c.values()); top=max(c,key=c.get) if c else None
        dominant=top if top is not None and c[top]>=0.75*tot and tot>=20 else None
    new,moved=place(words,form,dominant,lp=lp)
    for o,n_,k,t in moved:
        diag.append(dict(p='NP',unit=(t,t),added=[],removed=[],moved=[list(WORDS[o][:3]),list(WORDS[n_][:3]),k]))
    return sorted(new,key=lambda w:w['start'])
