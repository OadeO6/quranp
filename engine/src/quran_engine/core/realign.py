"""VERSE REALIGNMENT WITH SKIPS (Round 26).  The decoder lays the words of the Quran over the sound one word at a time and, around a JOIN in a recitation (the reciter jumps over words, a cut), it can choose a locally wrong
sequence: a word of the verse that sounds like another word of the same verse takes the other's label (39:45:12 'dhukira' shown as 39:45:2), the first letters of a word are read as a short word ('alladhina' as 'la'),
a word at the join is left out.  The sound itself decides this, if it is asked the right question: of the words of the verse, in order, with WHOLE WORDS ALLOWED TO BE SKIPPED at a price, which are in the sound, and where?

`align` is that question: a CTC alignment (Viterbi, blanks between letters) of the verse's letters over the window, monotone, where a jump from the end of word j to the start of word j' > j+1 costs LAM nats (the decode's own price of a jump).
`pass_realign` asks it ONLY where the decode itself raises one: a cluster of consecutive decoded words of one surah in which the labels jump (a hole, a word that continues neither neighbour; NOT a repeated phrase), with two decoded
words on each side as anchors.  The answer replaces the cluster's words when it explains the sound better than the decode's own reading by ADOPT nats, keeps the anchors where they are, and removes no word that Whisper
added or that every clip reader writes.  Nothing else changes: a clean recitation has no cluster, a repeat (a step back that is the reciter's) is a reading the monotone alignment cannot beat."""
import numpy as np,numba
from quran_engine.core import probe as PB
from quran_engine.core.qtext import WORDS,VERSE_START,Q
NEG=-1e30; FR=0.02
LAM=5.0          # nats per JUMP over words (the decoder's own enter_pen): a word the sound does not hold costs 25 - 45 nats in the likelihood, so skipping it pays
ADOPT=15.0       # nats the skip-aware reading must gain over the decode's own reading of the same window
def skip_cost(gs):
    """what the decode's own reading pays for its text jumps at the price the alignment pays: LAM for every word that does not continue the one before it (forward or back)"""
    return LAM*sum(1 for a,b in zip(gs,gs[1:]) if b!=a+1)
@numba.njit(cache=True)
def _vit(lp,ext,wstart,wend,nw,lam,start_pen,end_pen):
    """Viterbi over the extended CTC states (blank between letters).  wstart[j] / wend[j]: the state of the blank before word j's first letter / after its last.  A JUMP from the end of word jj (or its last letter) to the
    start of word j2 >= jj+2 costs a flat `lam` (the decode's own price of entering a word that does not continue the one before: qdecode enter_pen, 5 nats - how many words a jump skips is the reciter's business).
    start_pen / end_pen: price per word skipped at the start / end of the window (the window cuts the verse; 0 lets the reading begin and end at any word)."""
    T=lp.shape[0]; S=ext.shape[0]
    dp=np.full((T,S),NEG); bp=np.zeros((T,S),np.int32)
    for j in range(nw):
        c=-start_pen*j
        dp[0,wstart[j]]=c+lp[0,0]; bp[0,wstart[j]]=-1
        dp[0,wstart[j]+1]=c+lp[0,ext[wstart[j]+1]]; bp[0,wstart[j]+1]=-1
    for t in range(1,T):
        for s in range(S):
            best=dp[t-1,s]; arg=s
            if s>0 and dp[t-1,s-1]>best: best=dp[t-1,s-1]; arg=s-1
            if s>1 and ext[s]!=0 and ext[s]!=ext[s-2] and dp[t-1,s-2]>best: best=dp[t-1,s-2]; arg=s-2
            dp[t,s]=best+lp[t,ext[s]]; bp[t,s]=arg
        run=NEG; runarg=-1
        for j2 in range(nw):
            jj=j2-2
            if jj>=0:
                mj=dp[t-1,wend[jj]]; aj=wend[jj]
                if dp[t-1,wend[jj]-1]>mj: mj=dp[t-1,wend[jj]-1]; aj=wend[jj]-1
                if mj>run: run=mj; runarg=aj
            if run>NEG/2:
                cand=run-lam+lp[t,0]
                if cand>dp[t,wstart[j2]]: dp[t,wstart[j2]]=cand; bp[t,wstart[j2]]=runarg
    best=NEG; bj=-1
    for j in range(nw):
        c=-end_pen*(nw-1-j)
        for k in range(2):
            s=wend[j]-k; v=dp[T-1,s]+c
            if v>best: best=v; bj=s
    path=np.zeros(T,np.int32); s=bj
    for t in range(T-1,-1,-1):
        path[t]=s; s=bp[t,s]
        if s<0: break
    return best,path
def align(lpw,gs,lam=LAM,start_pen=0.0,end_pen=0.0):
    """gs: the words (global numbers; in text order for a skip-aware reading, any labels with a huge lam for the decode's own reading) -> dict(score, present=[(g, first_frame, last_frame)]): the words the best monotone reading has in the window"""
    ext=[0]; wstart=[]; wend=[]; lstate=[]
    for g in gs:
        wstart.append(len(ext)-1); first=len(ext)
        for x in PB.word_letters(g): ext+=[int(x),0]
        wend.append(len(ext)-1); lstate.append((first,len(ext)-2))
    ext=np.array(ext,np.int32)
    best,path=_vit(np.ascontiguousarray(lpw,np.float32),ext,np.array(wstart,np.int32),np.array(wend,np.int32),len(gs),float(lam),float(start_pen),float(end_pen))
    pres=[]
    for j,(a,b) in enumerate(lstate):
        fr=np.nonzero((path>=a)&(path<=b)&(ext[path]!=0))[0]
        if len(fr): pres.append((gs[j],int(fr[0]),int(fr[-1])))
    return dict(score=float(best),present=pres)
INDEPENDENT={'rep','quote','alike','open','skip','L','RD','RA','W','U','R','O','S'}          # words whose evidence is not the main model's letters (a repeat copied by example, a quoted verse, the structure, Whisper): a cluster that holds one is not this pass's to judge
REALIGN=dict(pad=0.4,context=2,max_cluster=30,max_foreign=8,exc_verses=3,exc_gap=6.0,max_gap=3.0,max_words=160,span=14,min_letters=2,per_letter=0.045,anchor_move=0.4,max_window_s=45.0)
def _clusters(real,G):
    """index ranges [lo, hi] of the decoded words (time order) around every place where the labels jump or step back inside one surah, `context` words on each side as anchors; overlapping ranges merged"""
    seeds=[]
    for i in range(len(real)-1):
        a,b=real[i],real[i+1]
        if WORDS[a['g']][0]!=WORDS[b['g']][0] or b['start']-a['end']>G['max_gap'] or b['g']==a['g']+1: continue
        if b['g']<=a['g'] and i+2<len(real) and real[i+2]['g']==b['g']+1: continue          # a step back that goes on word after word is the reciter's REPEAT of a phrase (the degraded log-probabilities of a hall often do not hear the second copy, and a monotone reading then 'beats' it: a true repeat deleted at +146 nats); an ORPHAN - one word whose successor does not follow - is a twin-word confusion
        seeds.append((i,i+1))
    # an EXCURSION: one to three words of ANOTHER surah standing between words of one surah ('hiya hatta' of 97:5 inside 98:1 between its words 9 and 11): the decoder laid the sound of the continuing verse over words that
    # sound like it elsewhere.  The seed is the word before it and the word after it; the reading that keeps the verse going is one the sound can confirm or refuse.
    for i in range(1,len(real)-1):
        for n in range(1,G['max_foreign']+1):
            j=i+n
            if j>=len(real): break
            sa=WORDS[real[i-1]['g']][0]; sb=WORDS[real[j]['g']][0]
            if sa!=sb or any(WORDS[real[k]['g']][0]==sa for k in range(i,j)) or len({WORDS[real[k]['g']][0] for k in range(i,j)})!=1: continue
            if all(real[k+1]['start']-real[k]['end']<=G['exc_gap'] for k in range(i-1,j)): seeds.append((i-1,j)); break          # (an excursion sits in sound the decoder could not read: its words are further apart than words of a verse that goes on)
    seeds.sort()
    out=[]
    for i,j in seeds:
        lo=max(0,i-G['context']); hi=min(len(real)-1,j+G['context'])
        if out and lo<=out[-1][1]+1: out[-1][1]=max(out[-1][1],hi)
        else: out.append([lo,hi])
    def gaps_ok(c):
        cl=real[c[0]:c[1]+1]; lim=G['max_gap']+1.0 if len({WORDS[w['g']][0] for w in cl})==1 else G['exc_gap']+1.0
        return all(cl[k+1]['start']-cl[k]['end']<=lim for k in range(len(cl)-1))
    return [c for c in out if c[1]-c[0]+1<=G['max_cluster'] and _one_surah(real[c[0]:c[1]+1]) and gaps_ok(c)]
def _one_surah(cl,max_foreign=8):
    """the cluster belongs to one surah: its first and last words (the anchors) are of it, and the only words of another surah are an excursion of at most `max_foreign` words"""
    s=WORDS[cl[0]['g']][0]
    return WORDS[cl[-1]['g']][0]==s and sum(1 for w in cl if WORDS[w['g']][0]!=s)<=max_foreign
def pass_realign(an,lp,words,diag,src=None,G=None,readers=None):
    """-> the words, the clusters that the skip-aware reading explains better replaced (diag p='RA').  `readers(a,b,gs,gone)` -> True when every clip reader writes the words at positions `gone` of gs (the guard of pass Z)."""
    G=G or REALIGN; out=sorted([dict(w) for w in words],key=lambda w:w['start']); real=[w for w in out if WORDS[w['g']][0]>0]; drop=set(); add=[]
    for lo,hi in _clusters(real,G):
        cl=real[lo:hi+1]; gl=[w['g'] for w in cl]; s_=WORDS[gl[0]][0]
        if any(w.get('src','q') in INDEPENDENT for w in cl): continue
        same=[g for g in gl if WORDS[g][0]==s_]; v0=min(WORDS[g][1] for g in same); v1=max(WORDS[g][1] for g in same)          # (the words of an excursion into another surah say nothing about which verses the sound belongs to)
        if v1-v0>(G['exc_verses'] if len(same)<len(gl) else 2): continue          # (a cluster with an excursion into another surah may span a verse more: the verses the excursion hides)
        g0=VERSE_START[(s_,v0)]; g1=VERSE_START[(s_,v1)]+len(Q[str(s_)]['verses'][v1-1]['words'])-1
        g0=max(g0,min(same)-G['span']); g1=min(g1,max(same)+G['span']); text=list(range(g0,g1+1))
        if len(text)>G['max_words']: continue
        t0=max(0.0,cl[0]['start']-G['pad']); t1=min(len(lp)*FR,cl[-1]['end']+G['pad'])
        if t1-t0>G['max_window_s']: continue
        lpw=lp[int(t0/FR):int(t1/FR)+1]
        if len(lpw)<8: continue
        cur=align(lpw,gl,lam=1e6,start_pen=1e6,end_pen=1e6)          # the decode's own reading of the window: ALL its words in its order, no skips (it may not drop the part it explains badly)
        new=align(lpw,text,lam=LAM)
        gain=new['score']-(cur['score']-skip_cost(gl))
        if gain<ADOPT: continue
        # the reading in words with times (the engine's convention: first letter frame .. last letter frame + 0.06 s)
        nw=[]
        for g,f0,f1 in new['present']:
            nw.append(dict(g=g,start=round(t0+f0*FR,3),end=round(t0+f1*FR+0.06,3),src='RA'))
        if len(nw)<2 or any(w['end']-w['start']<0.04 for w in nw): continue
        # the anchors (the outer decoded words) stay where they are, with their labels
        ok=True
        for a in (cl[0],cl[-1]):
            if not any(w['g']==a['g'] and abs(w['start']-a['start'])<=G['anchor_move'] and abs(w['end']-a['end'])<=G['anchor_move']+0.3 for w in nw): ok=False
        if not ok: continue
        inner=cl[1:-1]; lo_t=cl[0]['end']-0.05; hi_t=cl[-1]['start']+0.05
        new_inner=[w for w in nw if w['start']>=lo_t and w['end']<=hi_t+0.3 and not any(w['g']==a['g'] and abs(w['start']-a['start'])<=G['anchor_move'] for a in (cl[0],cl[-1]))]          # (between the anchors only)
        keep=[w for w in inner if any(w['g']==n['g'] and abs(w['start']-n['start'])<=0.5 for n in new_inner)]          # a word the new reading has where the decode has it stays as it is (its own times and evidence)
        removed=[w for w in inner if not any(w is k for k in keep)]
        added=[n for n in new_inner if not any(w['g']==n['g'] and abs(w['start']-n['start'])<=0.5 for w in keep)]
        if any(w.get('src','q') in {'W','U','R','O','S'} for w in removed): continue          # added because Whisper heard it: independent evidence
        if not removed and not added: continue          # the same reading: nothing to do
        # the added words sit between the words that STAY (the anchors and what the decode has right) on the decode's own timeline: in text order each starts after the word before it ends and ends before the next one starts, else the reading
        # is not adopted (a word placed after the next word's start is cleaned away as an isolated stub, and the word it was meant to complete is gone: a fast reciter's squeezed 38:79:5)
        stay=lambda w: next((c for c in (cl[0],cl[-1])+tuple(keep) if c['g']==w['g'] and abs(c['start']-w['start'])<=0.5),None)
        seq=[]
        for n_ in sorted(nw,key=lambda w:(w['start'],w['g'])):
            st=stay(n_); seq.append((st if st is not None else n_, st is None))
        fine=True
        for i,(w,is_new) in enumerate(seq):
            if not is_new: continue
            prv=seq[i-1][0] if i>0 else None; nxt=seq[i+1][0] if i+1<len(seq) else None
            if prv is not None and w['start']<prv['end']: w['start']=round(prv['end'],3)
            if nxt is not None and w['end']>nxt['start']: w['end']=round(nxt['start'],3)
            if w['end']-w['start']<max(0.04,G['per_letter']*len(PB.word_letters(w['g']))) : fine=False
        if not fine: continue
        if any((n['end']-n['start'])<G['per_letter']*len(PB.word_letters(n['g'])) for n in added if len(PB.word_letters(n['g']))>=G['min_letters']): continue          # a reading that squeezes a word below any recitation is no reading
        pure=[w for w in removed if not any(PB.word_letters(w['g']).tobytes()==PB.word_letters(a['g']).tobytes() for a in added)]          # (a word that comes back under another label of the same letters - 'dhukira' as 12 for 2 - is a relabel: the readers cannot object to its letters)
        if pure and readers is not None and src is not None:
            around=[cl[0]]+inner+[cl[-1]]; gone={q for q,x in enumerate(around) if any(x is r for r in pure)}
            if readers(around[0]['start'],around[-1]['end'],[x['g'] for x in around],gone): continue          # every clip reader writes them: said
        for w in removed: drop.add(id(w))
        add.extend(added)
        diag.append(dict(p='RA',unit=(round(t0,2),round(t1,2)),added=[('realign',[WORDS[w['g']][:3] for w in added])],removed=[WORDS[w['g']][:3] for w in removed],whisper='',gain=round(gain,1)))
    if not drop and not add: return out
    return sorted([w for w in out if id(w) not in drop]+add,key=lambda w:w['start'])
