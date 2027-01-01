"""v2 analysis: structure from audio (voice-flow units) x content from CTC (Quran-constrained decode per unit).

Differences to v1 (analyze_video.analyze_core), each tied to a diagnosed root cause (docs/DIAGNOSIS_1.md):
  RC1/RC2  the constrained Viterbi runs per sound unit (units are separated by real pauses found by voiceflow), so a
           word can no longer be stretched across a pause and a restart after a pause is a genuine repeat;
           clean2() no longer drops 'overlap duplicates' that are separated by a pause.
  later passes (repair.py): probes for unexplained sound, letter-name openings, partial basmala, gap filling.
Output has the same structure as v1 ('spans' with words dict(g,id,start,end), 'feats', 'dur', 'rwords') plus 'vf', 'diag'.
"""
from quran_engine.places import DATA,WORK
from quran_engine import marks
import sys,os,json,pickle,numpy as np,soundfile as sf
from quran_engine.core import ctcdec as C,retrieve as R,align_spans as A,qpass as QP,qdecode2 as Q2,qdecode3 as Q3,qdecode4 as Q4
from quran_engine.core import analyze_video as AV,voiceflow as VFM,twins as TW
from quran_engine.core.qtext import WORDS,VERSE_START,Q
UNIT_GAP=0.25
PAUSE_MIN=float(os.environ.get('V2_PAUSE_MIN','0.45'))         # s: pauses at least this long are hard structure (no word may span their core)
PAUSE_SHRINK=int(os.environ.get('V2_PAUSE_SHRINK','10'))
# REJECTED (default OFF): union of candidate verses over perturbed copies -- measured: the unperturbed output then differs from the delivered baseline in 10 files (4 structural) and stability got worse (docs/PORTABILITY.md B)
ROBUST_K=int(os.environ.get('QURAN_ROBUST_K','0')); ROBUST_SIGMA=float(os.environ.get('QURAN_ROBUST_SIGMA','0.01'))
def robust_candidates(lp,vs0,extra,K=4,sigma=0.01):
    """STABILITY (see docs/PORTABILITY.md B): the candidate-verse set is chosen with hard cut-offs (top-40 cap, 0.7 x best votes tie threshold): a one-vote change moves tens to hundreds of
    verses in or out, and the constrained decode can only find words of candidate verses.  Tiny numeric differences (GPU/CPU/library) flip those cut-offs.  We therefore take the UNION of the
    candidate sets of the actual log-probs and of K slightly perturbed copies (fixed seeds, sigma >> any machine difference): only ever ADDS candidates, so it cannot lose a word the plain decode could find,
    and a verse is missed only if it is below the cut-off in ALL K+1 variants."""
    from quran_engine.core import fuzzy as FZ
    out=set(vs0); T=len(lp)
    for i in range(K):
        l=lp+np.random.default_rng(1000+i).normal(0,sigma,lp.shape).astype(np.float32); l=l-np.log(np.exp(l).sum(1,keepdims=True))
        rw=C.greedy(l); fz=set(); t_=0.0; dur_=T*0.02
        while t_<dur_:
            wl=[w['text'] for w in rw if t_<=w['f0']*0.02<t_+12.0]
            for v,c in FZ.nominate(wl,min_votes=8)[:3]: fz.add(v)
            t_+=6.0
        out|=set(QP.candidate_verses(rw,extra=list(set(extra or [])|fz)))
    return sorted(out,key=lambda v:QP.VIDX[v])
def pause_mask(vf,T,min_dur=PAUSE_MIN,shrink=PAUSE_SHRINK):
    m=np.zeros(T,bool)
    for p in vf.pauses:
        if p['dur']>=min_dur:
            a=int(p['t0']/0.02)+shrink; b=int(p['t1']/0.02)-shrink
            if b>a: m[a:min(T,b)]=True
    return m
def decode_units(lp,vf,sub,pad=0.10,min_unit=0.3,**kw):
    S=[]; T=len(lp)
    for (u0,u1) in vf.units(UNIT_GAP):
        a=max(0,int((u0-pad)/0.02)); b=min(T,int((u1+pad)/0.02)+1)
        if (b-a)*0.02<min_unit: continue
        seg=np.ascontiguousarray(lp[a:b]); st=Q3.decode(sub,seg,**kw)
        for s in Q2.to_words_v2(sub,st,seg):
            s['f0']+=a; s['f1']+=a
            for w in s['words']:
                for key in ('f0','f1','c0','c1'):
                    if w.get(key) is not None: w[key]+=a
            s['unit']=(u0,u1); S.append(s)
    return S
def clean2(S,vf,min_anchor=4,adj_words=8,adj_time=4.0):
    """v1 clean() with one change: a short backward re-entry is dropped as 'overlap duplicate' only when no pause lies
    between it and the previous stretch (decoder jitter); across a pause it is a real repeat and is kept."""
    fr=0.02; anchors=[]
    for i,st in enumerate(S):
        n=len(st['words']); g0=st['words'][0]['g']; formula=WORDS[g0][0]<=0
        if n>=min_anchor or (formula and n>=2): anchors.append(i)
    keep=set(anchors); changed=True
    while changed:
        changed=False
        for i,st in enumerate(S):
            if i in keep: continue
            gi0,gi1=st['words'][0]['g'],st['words'][-1]['g']; ti0,ti1=st['f0']*fr,st['f1']*fr
            for j in list(keep):
                o=S[j]; go0,go1=o['words'][0]['g'],o['words'][-1]['g']
                near_t=(ti0-o['f1']*fr<=adj_time and o['f0']*fr-ti1<=adj_time)
                near_g=(gi0<=go1+adj_words and gi1>=go0-adj_words) and WORDS[gi0][0]>0 and WORDS[go0][0]>0
                if near_t and near_g: keep.add(i); changed=True; break
    spans=[]
    for i in sorted(keep):
        st=S[i]; ws=[(w['g'],w['f0']*fr,(w['f1']+1)*fr) for w in st['words']]
        if spans:
            prev=spans[-1]; pg=prev[-1][0]; g0=ws[0][0]
            if g0==pg+1 and WORDS[g0][0]>0 and WORDS[pg][0]>0 and ws[0][1]-prev[-1][2]<=6.0:
                prev.extend(ws); continue
            miss=g0-pg-1
            if 1<=miss<=5 and WORDS[g0][0]>0 and WORDS[pg][0]>0 and WORDS[g0][:2]==WORDS[pg][:2] and 0<=ws[0][1]-prev[-1][2]<=0.9*(miss+1)+0.4:
                t0=prev[-1][2]; t1=ws[0][1]; dt=(t1-t0)/(miss+1)
                for ii,g in enumerate(range(pg+1,g0)): prev.append((g,t0+ii*dt+0.02,t0+(ii+1)*dt))
                prev.extend(ws); continue
            if g0<=pg and g0>=pg-2 and ws[0][1]-prev[-1][2]<=1.0 and WORDS[g0][0]>0:
                if not vf.pauses_in(prev[-1][1],ws[0][1],0.2):       # <-- v2: only jitter, not a restart after a pause
                    ws=[w for w in ws if w[0]>pg]
                    if ws: prev.extend(ws)
                    continue
        spans.append(list(ws))
    return spans
FR_S=0.02          # seconds per CTC frame
def analyze2(k,lp=None,wav=None,extra=None,feats=None,second_pass=True,verbose=False,only_verses=None):
    lp=(np.load(f'{WORK}/ctc/{k}.npy') if lp is None else lp).astype(np.float32)
    feats=feats or AV.audio_feats(k,wav)
    vf=VFM.VoiceFlow(feats['db'],feats['f0'])
    rw=C.greedy(lp); lpq=lp
    RS,rmap=R.rec_stream(rw); fspans=[]
    for name,a,b,ratio in R.detect_formulas(RS,rmap):          # formulae (isti'adha/basmala), same as v1
        rw0,rw1=int(rmap[a]),int(rmap[b-1]); f0=max(0,rw[rw0]['f0']-10); f1=min(len(lp),rw[rw1]['f1']+10)
        cl=R.formula_frames(rw,rmap,a,b,pause=lambda t0,t1: bool(vf.pauses_in(t0,t1,0.45)))          # the mask hides the formula's own letters: a recognized word that fuses the formula with the recitation next to it must not hide that recitation (a misread edge letter of the formula itself, < 0.4 s, stays masked)
        if cl:
            if (cl[0]-10-f0)*FR_S>0.4: f0=cl[0]-10
            if (f1-cl[1]-10)*FR_S>0.4: f1=cl[1]+10
        if lpq is lp: lpq=lp.copy()
        lpq[f0:f1]=-30.0; lpq[f0:f1,0]=0.0
        g0=R.FORM_IDS[name][0]; n=R.FORM_IDS[name][1]
        spn=dict(rw0=rw0,rw1=rw1,qw0=g0,qw1=g0+n-1,frac=ratio)
        res,sc=A.align_span(lp,rw,spn,margin=0.25)
        ws=[dict(g=r['g'],id=WORDS[r['g']],start=r['start'],end=r['end']) for r in res if r]
        if ws: fspans.append(dict(qw0=g0,qw1=g0+n-1,frac=ratio,score=sc,words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end'],formula=name))
    # v2: letter-level fuzzy nominations (sliding ~12 s windows over the greedy output) complement word n-gram retrieval
    from quran_engine.core import fuzzy as FZ
    fz=set(); dur_=len(lp)*0.02; t_=0.0
    while t_<dur_:
        marks.alive(); wl=[w['text'] for w in rw if t_<=w['f0']*0.02<t_+12.0]
        for v,c in FZ.nominate(wl,min_votes=8)[:3]: fz.add(v)
        t_+=6.0
    if only_verses is not None:                    # decode against the nominated verses (+ neighbours) only
        vs=set()
        for v in only_verses:
            i=QP.VIDX[v]
            for j in range(i-2,i+3):
                if 0<=j<len(QP.VERSE_LIST) and QP.VERSE_LIST[j]!=(16,98): vs.add(QP.VERSE_LIST[j])
        vs=sorted(vs,key=lambda v:QP.VIDX[v])
    else:
        vs=QP.candidate_verses(rw,extra=list(set(extra or [])|fz))
        if ROBUST_K>0: vs=robust_candidates(lp,vs,extra,K=ROBUST_K,sigma=ROBUST_SIGMA)
    spans=[]
    if vs:
        marks.alive(); sub=Q2.Sub(vs); st=Q4.decode(sub,lpq,pause=pause_mask(vf,len(lpq))); marks.reached(); S=Q2.to_words_v2(sub,st,lpq); marks.alive(); sp=clean2(S,vf); marks.alive(); sp=QP.extend_edges(sp,lpq)
        for ws in sp:
            words=[dict(g=g,id=WORDS[g],start=a,end=b) for g,a,b in ws]
            spans.append(dict(qw0=ws[0][0],qw1=ws[-1][0],frac=1.0,score=0.0,words=words,rt0=ws[0][1],rt1=ws[-1][2]))
    spans=sorted(fspans+spans,key=lambda x:x['words'][0]['start'])
    res=dict(k=k,dur=len(lp)*0.02,rwords=[(w['text'],w['f0']*0.02,w['f1']*0.02) for w in rw],spans=spans,feats=feats,vf=vf,verses=vs,lpq=lpq,lpraw=lp)
    return res
WORD_MAX_S_PER_LETTER=1.5; WORD_MAX_FLOOR_S=2.0; RESCUE_MAX_GAP_S=4.0          # gaps between consecutive words of correct rescued spans: p99 2.8 s, max 3.6 s (448 words, slowed recitation)
def implausible_words(ws):
    """A forced alignment can stretch a word over sound that is not it (a spoken 'bismillah' inside a sentence became words of 7.6 and 10.3 s).  A recited word lasts at most WORD_MAX_S_PER_LETTER seconds per letter (the slowest
    held words measured, slowed mujawwad: 1.35 s per letter over 448 words of correct spans) and at least WORD_MAX_FLOOR_S seconds are always allowed.  ws = aligned word dicts (g,start,end)."""
    from quran_engine.core import probe as PB
    return any(w['end']-w['start']>max(WORD_MAX_FLOOR_S,WORD_MAX_S_PER_LETTER*len(PB.word_letters(w['g']))) for w in ws)
RESCUE_MIN_WORDS=3; RESCUE_MIN_FRAC=0.8; RESCUE_MIN_SCORE=-0.3; RESCUE_MIN_NEW_SECONDS=0.6; RESCUE_MOVE_S=0.75
RESCUE_MAX_RATE=14.0          # letters per second: the fastest recitation measured (the slowest plausible one is the lower bar of pass J); no run of words is squeezed into more
def rescue_room(an,ws,run,decoded):
    """True when the words ws[run] (new words between two decoded ones, laid by the forced alignment of the retrieved text) have ROOM: the voiced sound between the neighbours that the neighbours do not own (a held tail of the word
    before, the sung opening of the word after: tail.owned_spans) holds their letters at no more than RESCUE_MAX_RATE per second.  A reciter who leaves words out leaves no sound for them: the neighbours abut or the gap is the
    held vowel of the word before (Round 26: 66:3:19-21 cut out, the rescue put them over the held 'ta' of 66:3:18).  Without the neighbours' decoded times or the voice-flow layer there is nothing to measure: True."""
    from quran_engine.core import probe as PB,tail as TL
    vf=an.get('vf'); i0,i1=run[0],run[-1]
    if vf is None: return True
    pa=[w for w in decoded if w['g']==ws[i0-1]['g']]; nb=[w for w in decoded if w['g']==ws[i1+1]['g']]
    if not pa or not nb: return True
    a=min(pa,key=lambda w:abs(w['start']-ws[i0-1]['start'])); b=min(nb,key=lambda w:abs(w['start']-ws[i1+1]['start']))
    if b['start']<=a['end']: return False
    iv=[(max(x,a['end']),min(y,b['start'])) for x,y in vf.units(0.25) if y>a['end'] and x<b['start']]
    for o0,o1 in TL.owned_spans(an,a,b):
        iv=[seg for x,y in iv for seg in ((x,min(y,o0)),(max(x,o1),y)) if seg[1]-seg[0]>0.0]
    free=sum(y-x for x,y in iv); n=sum(len(PB.word_letters(ws[i]['g'])) for i in run)
    return free>0.0 and n/free<=RESCUE_MAX_RATE
def rescue_keeps(ws,have):
    """True when the forced alignment `ws` (dicts g,start,end) puts every word that the decode already has where the decode has it (within RESCUE_MOVE_S s).  The alignment of a retrieved verse text is monotone over the whole
    stretch and knows no deletions: where the reciter left words out and the verse has the same words twice ('wa-ma unzila' 5:59:12-13 and 15-16), it gives the sound of the later words to the earlier labels and squeezes
    the rest (Round 26: the words 15-20 on screen as 12-17 and a few squeezed ones).  The words the decode has are evidence the alignment must not contradict."""
    for w in have:
        mine=[r for r in ws if r['g']==w['g']]
        if mine and not any(abs(r['start']-w['start'])<=RESCUE_MOVE_S and abs(r['end']-w['end'])<=RESCUE_MOVE_S for r in mine): return False
    return True
def rescue_spans(an):
    """RECALL RESCUE for recitation that the decode could not make: slow, held words (a drawn-out tarannum recitation of 4 words: the decoder recovers 2 and the clean-up needs an anchor of 4) leave NO span or only part of one.  The letter-stream
    retrieval of the recognised words (retrieve.decode) followed by a forced alignment of the retrieved verse text (align_spans.align_span) finds them.  A retrieved span is taken when at least RESCUE_MIN_WORDS words align, all the words of its
    text align, at least RESCUE_MIN_FRAC of it is in the recognised stream and the forced alignment scores at least RESCUE_MIN_SCORE per frame; where no span exists it is added, where spans exist it replaces them only when it contains all their
    words (same verse text, in order, inside its time range) and adds at least RESCUE_MIN_NEW_SECONDS of aligned speech.  Calibrated on 180 short recitations (the correct spans score -0.14 or better; the single span that 160 clips of ordinary Arabic speech gave had 2 words and scored -1.54).
    Returns the new list of spans (docs/VERIFY.md)."""
    from quran_engine.core import probe as PB,ctcll as CL
    lp=an['lpraw']; rw=C.greedy(lp); spans=list(an['spans'])
    for s in A.bounded_decode(lp,rw,margin=0.25):
        if s.get('formula') or A.cells_of(lp,rw,s,margin=0.25)>A.ALIGN_MAX_CELLS: continue          # (a span that cannot be cut at a pause any further is not rescued)
        res,sc=A.align_span(lp,rw,s,margin=0.25); ws=[r for r in res if r]
        if len(ws)<RESCUE_MIN_WORDS or len(ws)<len(res) or s['frac']<RESCUE_MIN_FRAC or sc<RESCUE_MIN_SCORE: continue
        parts=[[ws[0]]]                      # a recitation does not stop for seconds between two consecutive words: the forced alignment bridges a stretch of speech with blank frames (a spoken 'bismillah' and the Fatiha 8 s later were ONE span of 28 words)
        for w in ws[1:]:
            if w['start']-parts[-1][-1]['end']>RESCUE_MAX_GAP_S: parts.append([w])
            else: parts[-1].append(w)
        for ws in parts:
            if len(ws)<RESCUE_MIN_WORDS: continue
            if implausible_words(ws) or all(WORDS[r['g']][:2]==(1,1) for r in ws): continue          # stretched words are no recitation; the basmala text alone is the formula machinery's business (pass C), not a verse to rescue
            over=[sp for sp in spans if ws[0]['start']-0.3<sp['words'][-1]['end'] and ws[-1]['end']+0.3>sp['words'][0]['start']]
            had={w['g'] for sp in over for w in sp['words']}
            # WHAT THE RESCUE ADDS must be evidenced: a run of new words BETWEEN two decoded words of the same text is a hole in a recitation that exists (continuity is the evidence); a run at an edge, or a span with no
            # decoded word at all, needs the likelihood test every word the prior adds needs (its letters far more likely in their sound than random Quran letters: z >= SPOT_Z, at least ARB_LETTERS letters).  A word of the next
            # surah appended over a spoken 'amen': z 2.5 on 3 letters; the genuine rescues: z 6.5 to 15.2 on 9 to 37 letters.
            runs=[]; 
            for i,r in enumerate(ws):
                if r['g'] in had: continue
                if runs and runs[-1][-1]==i-1: runs[-1].append(i)
                else: runs.append([i])
            ok_idx=set()
            for run in runs:
                i0,i1=run[0],run[-1]
                if i0>0 and i1<len(ws)-1 and ws[i0-1]['g'] in had and ws[i1+1]['g'] in had:
                    if rescue_room(an,ws,run,[w for sp in over for w in sp['words']]): ok_idx.update(run)          # continuity is the evidence, ROOM is the check: sound for the words that the neighbours do not own
                    continue
                L_=[int(t) for t in PB.letters_of([ws[i]['g'] for i in run])]; a_i,b_i=max(0,int((ws[i0]['start']-0.1)/0.02)),int((ws[i1]['end']+0.1)/0.02)+1
                if len(L_)>=ARB_LETTERS and b_i-a_i>=len(L_) and _zx(lp,an.get('ear'),a_i,b_i,L_,SPOT_Z)>=SPOT_Z: ok_idx.update(run)
            ws=[r for i,r in enumerate(ws) if r['g'] in had or i in ok_idx]
            if len(ws)<RESCUE_MIN_WORDS: continue
            t0,t1=ws[0]['start'],ws[-1]['end']; g0,g1=ws[0]['g'],ws[-1]['g']
            over=[sp for sp in spans if t0-0.3<sp['words'][-1]['end'] and t1+0.3>sp['words'][0]['start']]
            if over:
                inside=all(g0<=w['g']<=g1 and t0-0.3<=w['start'] and w['end']<=t1+0.3 for sp in over for w in sp['words'])
                if not inside or sum(len(sp['words']) for sp in over)>=len(ws): continue
                if not rescue_keeps(ws,[w for sp in over for w in sp['words']]): continue          # the rescue adds words, it never moves the ones the decode has
                had={w['g'] for sp in over for w in sp['words']}
                if sum(r['end']-r['start'] for r in ws if r['g'] not in had)<RESCUE_MIN_NEW_SECONDS: continue          # a forced alignment squeezes a neighbouring word into a few frames at a span's edge although the recogniser emitted nothing there (3 of 101 videos)
            words=[dict(g=r['g'],id=WORDS[r['g']],start=r['start'],end=r['end']) for r in ws]
            spans=[sp for sp in spans if sp not in over]+[dict(qw0=g0,qw1=g1,frac=float(s['frac']),score=float(sc),words=words,rt0=t0,rt1=t1)]
    return sorted(spans,key=lambda x:x['words'][0]['start'])
PRIOR_SHARE=0.75; PRIOR_BACK=3; PRIOR_FWD_S=2.0; PRIOR_FWD_PLUS=3
def prior_dominance(an):
    """(dominant surah, share, occurrences) of the decoded words.  Dominant = the surah that most DISTINCT decoded words support (a surah recited three times must not look dominant by repetition alone); share = its
    distinct words over all distinct decoded words.  A word of a verse whose whole text occurs in another surah too supports BOTH surahs (the audio cannot tell them apart: a noisy recording of 35:1 was decoded as its twin 24:45
    and then no surah looked dominant).  occurrences = [(ayah, start, end)] of the dominant surah's words."""
    import collections
    ws=[w for sp in an['spans'] for w in sp['words'] if WORDS[w['g']][0]>0]
    if not ws: return None
    dw=collections.defaultdict(set); occ=collections.defaultdict(list)
    for w in ws:
        s_,a_,i_=WORDS[w['g']]
        for (s2,a2) in [(s_,a_)]+list(TW.TWINS.get((s_,a_),[])): dw[s2].add(w['g']); occ[s2].append((a2,w['start'],w['end']))
    total=len({w['g'] for w in ws}); s=max(dw,key=lambda x:(len(dw[x]),-x))
    return s,len(dw[s])/total,occ[s]
def coherent_words(an):
    """{surah: number of distinct decoded words that lie in its COHERENT PASSAGE}: the decoded stretches (runs of consecutive words, in time order) of a surah, and the heaviest set of them whose positions in the surah never go
    backwards as time goes on (a recitation moves through its surah; a repeat that steps back is dropped, not a cause of doubt).  A recitation of one surah is one long coherent passage whatever noise scatters around it
    (the first decode of a noisy 18 minute recording: 10 stretches of 35:2 ... 35:44 in order, and 9 stretches of nine other surahs, none of them a passage); a second surah that is really recited is a passage of its own."""
    res={}; ws=[w for sp in an['spans'] for w in sp['words'] if WORDS[w['g']][0]>0]
    by={}
    for w in sorted(ws,key=lambda w:w['start']): by.setdefault(WORDS[w['g']][0],[]).append(w)
    for t,lst in by.items():
        runs=[]
        for w in lst:
            if runs and w['g']==runs[-1][-1]['g']+1: runs[-1].append(w)
            else: runs.append([w])
        best=[0]*len(runs)
        for i,r in enumerate(runs):
            best[i]=len({w['g'] for w in r})+max([best[j] for j in range(i) if runs[j][-1]['g']<=r[0]['g']]+[0])          # (heaviest chain of runs that never steps back in the text)
        res[t]=max(best)
    return res
PRIOR_COHERENCE=0.35; PRIOR_COH_MIN=25
def surah_prior_verses(an,dur):
    """A recitation is, far more often than not, a passage of ONE surah: the verses of the dominant surah from as far before its first decoded verse as the undecoded head can hold to as far after its last as the undecoded tail
    can hold are the likely candidates.  Applied only when the dominant surah supports at least PRIOR_SHARE of the decoded words: a recording of SEVERAL surahs (a montage, a recitation with quoted verses, letter openers of
    four surahs) must not be pulled into one.  Measured on the engine's outputs of 400 samples: the dominant share is >= 0.86 in every single-surah recording and <= 0.67 in every multi-surah one.
    Returns None when there is no dominant surah, else the candidate verses."""
    d=prior_dominance(an)
    if d is None: return None
    if d[1]<PRIOR_SHARE:          # a share under the bar is not yet 'several surahs': noise decodes verses of every surah (a noisy 18 minute recitation of Fatir: 0.58), a second surah that is really recited is a passage of its own
        coh=coherent_words(an); dom=coh.get(d[0],0); other=max([v for k,v in coh.items() if k!=d[0]]+[0])
        if dom<PRIOR_COH_MIN or other>PRIOR_COHERENCE*dom: return None
    s,_,occ=d; vs=[a for a,b,e in occ]; t0=min(b for a,b,e in occ); tl=max(e for a,b,e in occ)
    # the audio BEFORE the first decoded verse can hold as many verses as the audio after the last one (a noisy recording whose first 98 s were not decoded: the verses before it were never candidates)
    lo=max(1,min(vs)-int(np.ceil(max(0.0,t0)/PRIOR_FWD_S))-PRIOR_BACK); hi=max(vs)+int(np.ceil(max(0,dur-tl)/PRIOR_FWD_S))+PRIOR_FWD_PLUS
    return [(s,a) for a in range(lo,hi+1) if (s,a) in QP.VIDX]
ARB_MARGIN=2.0; ARB_ANCHOR=4; ARB_JOIN=0.3; ARB_GAP=6.0; ARB_Z=4.0; ARB_LETTERS=8; ARB_PHRASE=3
def arbitrate_prior(an0,an1,lp,pv,ear=None):
    """The first decode (verses nominated from what was heard) and the decode restricted to the prior verses are compared where they DIFFER.  Words both found at the same time are kept as they are; the rest are grouped into
    stretches (words closer than ARB_JOIN s).  A stretch only the prior decode has becomes words when it is a real anchor on its own (ARB_ANCHOR words at a speaking rate, and not inside what the first decode explains: a hole there
    is a skipped word, which the repair passes fill from evidence).  A stretch both decodes read differently goes to the prior reading when it explains the sound better by ARB_MARGIN nats of CTC log-likelihood
    (speech a reading leaves out is paid for by the blank frames), or when both read the same letters and the first decode's verse lies outside the prior set (a verse text that occurs elsewhere too: the context decides the tie).  Formulae are never touched."""
    from quran_engine.core import probe as PB,ctcll as CL
    FR=0.02; mid=lambda w:(w['start']+w['end'])/2
    w0=[w for sp in an0['spans'] if not sp.get('formula') for w in sp['words'] if WORDS[w['g']][0]>0]; w1=[w for sp in an1['spans'] if not sp.get('formula') for w in sp['words'] if WORDS[w['g']][0]==pv[0][0]]       # Quran words only: a decoded basmala / isti'adha word has no letters of its own in the verse tables       # the prior decode pads its verses with neighbours across the surah border: only the prior surah's words count
    ovl=lambda a,b: min(a['end'],b['end'])-max(a['start'],b['start'])
    # IDENTICAL PHRASES: a run of >= ARB_PHRASE consecutive words of the first decode whose verse lies OUTSIDE the prior set, and that the prior decode reads as a run of the SAME letters on the same sound (same words, other verse:
    # the tail of 35:11 is word for word the whole of 22:70), is the prior's verse: the audio cannot tell them apart and the context (the surah the recitation is in) decides
    pvs_=set(pv); w1s=sorted(w1,key=lambda w:w['start']); i=0; w0s=sorted(w0,key=lambda w:w['start'])
    def edge_ok(a,gg):          # the edge word of the phrase belongs to the prior's verse when it reads the same letters, or when the prior decode itself read that very word of its verse at this spot (29:8 'li-tushrika' / 31:15 'tushrika': the verses differ in one letter at the edge of an identical phrase)
        return PB.word_letters(a['g']).tobytes()==PB.word_letters(gg).tobytes() or any(b['g']==gg and b['start']<=a['end']+ARB_JOIN and b['end']>=a['start']-ARB_JOIN for b in w1s)
    while i<len(w0s):
        j=i
        while j+1<len(w0s) and w0s[j+1]['g']==w0s[j]['g']+1 and WORDS[w0s[j+1]['g']][:2]==WORDS[w0s[i]['g']][:2]: j+=1
        run=w0s[i:j+1]; i=j+1
        if len(run)<ARB_PHRASE or WORDS[run[0]['g']][:2] in pvs_: continue
        mate=[next((b for b in w1s if ovl(a,b)>0.5*min(a['end']-a['start'],b['end']-b['start']) and PB.word_letters(a['g']).tobytes()==PB.word_letters(b['g']).tobytes()),None) for a in run]
        seg=[]
        for a,b in list(zip(run,mate))+[(None,None)]:          # maximal segments of matched words whose prior verse words are consecutive too
            if a is not None and b is not None and WORDS[b['g']][:2] in pvs_ and (not seg or b['g']==seg[-1][1]['g']+1): seg.append((a,b)); continue
            if len(seg)>=ARB_PHRASE:
                k0=run.index(seg[0][0]); k1=run.index(seg[-1][0]); tr=[(a_,b_['g']) for a_,b_ in seg]
                for k in range(k0-1,-1,-1):          # the words of the same phrase at its edges follow the same correspondence (one word of the phrase may be heard differently by the two decodes)
                    gg=seg[0][1]['g']-(k0-k)
                    if gg<0 or WORDS[gg][:2] not in pvs_ or not edge_ok(run[k],gg): break
                    tr.append((run[k],gg))
                for k in range(k1+1,len(run)):
                    gg=seg[-1][1]['g']+(k-k1)
                    if gg>=len(WORDS) or WORDS[gg][:2] not in pvs_ or not edge_ok(run[k],gg): break
                    tr.append((run[k],gg))
                for a_,gg in tr: a_['g']=gg; a_['id']=WORDS[gg]
            seg=[(a,b)] if (a is not None and b is not None and WORDS[b['g']][:2] in pvs_) else []
    com0=set(); com1=set()
    for a in w0:
        for b in w1:
            if a['g']==b['g'] and ovl(a,b)>0.5*min(a['end']-a['start'],b['end']-b['start']): com0.add(id(a)); com1.add(id(b))
    d=sorted([(w,0) for w in w0 if id(w) not in com0]+[(w,1) for w in w1 if id(w) not in com1],key=lambda x:x[0]['start'])
    comps=[]
    for w,side in d:
        if comps and w['start']<=comps[-1]['hi']+ARB_JOIN: comps[-1]['w'].append((w,side)); comps[-1]['hi']=max(comps[-1]['hi'],w['end'])
        else: comps.append(dict(w=[(w,side)],hi=w['end']))
    take1=set(); drop0=set(); cands=[]; only1=[]; pvs=set(pv); hull=[(sp['words'][0]['start'],sp['words'][-1]['end']) for sp in an0['spans'] if not sp.get('formula')]
    for c in comps:
        A0=[w for w,s_ in c['w'] if s_==0]; A1=[w for w,s_ in c['w'] if s_==1]
        if not A1: continue
        lo=min(w['start'] for w,_ in c['w']); hi=max(w['end'] for w,_ in c['w'])
        if not A0:
            only1.append((lo,hi,sorted(A1,key=lambda w:w['start']))); continue
        common=[w for w in w0 if id(w) in com0 and lo-0.1<=mid(w)<=hi+0.1]
        s0=sorted(A0+common,key=lambda w:w['start']); s1=sorted(A1+common,key=lambda w:w['start'])
        L0=[int(t) for t in PB.letters_of([w['g'] for w in s0])]; L1=[int(t) for t in PB.letters_of([w['g'] for w in s1])]
        win=lp[max(0,int((lo-0.1)/FR)):int((hi+0.1)/FR)+1]
        if len(L0)<2 or len(L1)<2 or len(win)<max(len(L0),len(L1)): continue
        l0,l1=CL.ll_batch(win,[L0,L1])
        if not ((L0==L1 and any(WORDS[w['g']][:2] not in pvs for w in A0)) or (L0!=L1 and l1>l0+ARB_MARGIN)): continue
        A1s=sorted(A1,key=lambda w:w['start']); cands.append((A0,A1s,len(A1s)>=3 and all(b['g']==a['g']+1 for a,b in zip(A1s,A1s[1:]))))
    # STRETCHES ONLY THE PRIOR DECODE HAS: consecutive words of the verse text (a word and the next one of the same recitation, closer than ARB_GAP s, the decoder's own continuation window in clean2) are ONE stretch; it becomes words when it is an anchor of
    # ARB_ANCHOR words at a speaking rate, or on EVIDENCE: its letters are far more likely in the sound than random Quran letters of the same length are (z >= ARB_Z, at least ARB_LETTERS letters).  A short verse
    # recited three times (69:27, 3 words) is never an anchor by its word count, and it is no less real for that.  Not inside what the first decode explains (a hole there is a skipped word, the repair passes fill it)
    com_w=[w for w in w0 if id(w) in com0]
    flat=sorted([w for _,_,ws_ in only1 for w in ws_ if not any(ovl(w,c)>0 for c in com_w)],key=lambda w:w['start'])        # a word that lies on sound the first decode explains with a word of its own is contested: not the prior's to add
    merged=[]
    for w in flat:
        if merged and w['g']==merged[-1][2][-1]['g']+1 and w['start']-merged[-1][1]<=ARB_GAP: merged[-1]=(merged[-1][0],w['end'],merged[-1][2]+[w])
        else: merged.append((w['start'],w['end'],[w]))
    for lo_,hi_,ws_ in merged:
        nl=len(PB.letters_of([w['g'] for w in ws_])); rate=nl/max(hi_-lo_,0.05)
        if any(a<=lo_ and hi_<=b for a,b in hull) or rate>SPOT_RATE[1]: continue
        ok=len(ws_)>=ARB_ANCHOR and rate>=SPOT_RATE[0]
        z=None
        if not ok and nl>=ARB_LETTERS:
            L_=[int(t) for t in PB.letters_of([w['g'] for w in ws_])]; a_i,b_i=max(0,int((lo_-0.1)/FR)),int((hi_+0.1)/FR)+1
            if b_i-a_i>=len(L_):
                z=_zx(lp,ear,a_i,b_i,L_,ARB_Z); ok=z>=ARB_Z
                if ok and ear and CL.z_rel(lp[a_i:b_i],L_)<ARB_Z and _ear_suspect(ws_,WORDS[ws_[0]['g']][:2],w0,an0['vf']): ok=False          # lifted over the bar by the second ear alone: the structural guards of such an addition
        if ok:
            take1.update(id(w) for w in ws_)
            for w in ws_: w['pf']=True          # a prior FRAGMENT: the spotting step may complete it with the whole verse
    cur=list(w0)+[w for w in w1 if id(w) in take1]
    def _take(A0,A1s): 
        a0ids={id(w) for w in A0}; take1.update(id(w) for w in A1s); drop0.update(a0ids); cur[:]=[w for w in cur if id(w) not in a0ids]+list(A1s)
    for A0,A1s,run in cands:
        if run: _take(A0,A1s)
    todo=[c for c in cands if not c[2]]
    for _ in range(2):         # a word of the prior reading must continue the verse sequence of the words around it AS THEY ARE NOW (next / previous word, or a repeat): an island of another verse is not a reading
        left=[]
        for A0,A1s,run in todo:
            a0ids={id(w) for w in A0}; rest=sorted([w for w in cur if id(w) not in a0ids]+A1s,key=lambda w:w['start']); bad=False
            for a in A1s:
                i=next(j for j,x in enumerate(rest) if x is a); pn=rest[i-1] if i>0 else None; nn=rest[i+1] if i+1<len(rest) else None
                if not ((pn is not None and pn['g'] in (a['g']-1,a['g'])) or (nn is not None and nn['g'] in (a['g']+1,a['g']))): bad=True; break
            if bad: left.append((A0,A1s,run))
            else: _take(A0,A1s)
        if len(left)==len(todo): break
        todo=left
    kept=[]
    for sp in an0['spans']:
        ws=[w for w in sp['words'] if id(w) not in drop0]
        if ws: kept.append(dict(sp,words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end']))
    add=[]
    for sp in an1['spans']:
        ws=[w for w in sp['words'] if id(w) in take1]
        if ws: add.append(dict(sp,words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end']))
    an0['spans']=sorted(kept+add,key=lambda sp:sp['words'][0]['start']); return an0
SPOT_Z=4.0; SPOT_MARGIN=1.0; SPOT_MIN_S=1.5; SPOT_SHORT_S=0.9; SPOT_COVER=0.3; SPOT_JOIN=0.8; SPOT_RATE=(2.0,20.0)
def _zx(lp,ear,a,b,t,need):
    """z_rel of the letters t over frames [a,b) of lp; when it is below `need` and a second ear is at hand, the second ear's z minus EAR2_PEN if that is higher (the second ear is asked only when the first does not settle it)"""
    from quran_engine.core import ctcll as CL
    a=max(0,a); b=min(b,len(lp))
    if b-a<len(t): return -9.0          # the window (clipped to the audio) cannot hold the letters
    z=CL.z_rel(lp[a:b],t)
    if z>=need or not ear: return z
    l2=ear()
    return z if l2 is None else max(z,CL.z_rel(l2[a:b],t)-EAR2_PEN)
EAR2_MAXRATE=11.0          # letters per second over three words in a row: recitation never runs faster (repair.Q_RATE, corpus p99 7.7)
def _ear_suspect(ws,v,words,vf,own=()):
    """An addition that only the SECOND ear vouches for is rejected when it is physically or structurally impossible (the likelihood ratio does not separate a sung HELD TAIL read as words from real words: round 18, and again here):
    (1) a group of three words faster than EAR2_MAXRATE letters / s (a long verse squeezed over a sung stretch: its words come out 0.1 s each);
    (2) it starts within a second of a decoded word of the same surah, with no pause between, and reads a verse TWO OR MORE verses further on (a breath does not skip whole verses: 36:14 then 36:16 over a held last word)"""
    from quran_engine.core import probe as PB
    nl=[len(PB.word_letters(w['g'])) for w in ws]
    for i in range(len(ws)-2):
        if sum(nl[i:i+3])/max(ws[i+2]['end']-ws[i]['start'],0.05)>EAR2_MAXRATE: return True
    prev=[w for w in words if WORDS[w['g']][0]>0 and w['end']<=ws[0]['start']+0.05 and id(w) not in own]
    if prev:
        p=max(prev,key=lambda w:w['end'])
        if ws[0]['start']-p['end']<1.0 and not vf.pauses_in(p['end'],ws[0]['start'],0.25) and WORDS[p['g']][0]==v[0] and v[1]>=WORDS[p['g']][1]+2: return True
    return False
def spot_prior(an0,lp,pv,ear=None):
    """A stretch (>= SPOT_SHORT_S, and >= SPOT_MIN_S unless the verse has >= ARB_LETTERS letters) of voiced units that the decode explains with less than SPOT_COVER of their time is scored against EVERY verse of the prior set by relative evidence: the CTC likelihood per letter of the verse text in the
    unit's window against random Quran letter strings of the same length in the same window (z, as probe / ctcll use it).  The best verse is taken when z >= SPOT_Z, it leads the runner-up by SPOT_MARGIN, and its letters fit the
    unit at a human speaking rate (SPOT_RATE letters per second).  Its words (times from a monotone letter alignment) replace the few words the decode had there.  Noisy audio flattens the posteriors the constrained decoder
    needs (its jump penalty is an absolute number); the likelihood ratio against a null does not depend on their scale."""
    from quran_engine.core import probe as PB,ctcll as CL
    FR=0.02; vf=an0['vf']; words=[w for sp in an0['spans'] if not sp.get('formula') for w in sp['words']]; base=[w for w in words if not w.get('pf')]          # coverage is judged WITHOUT the prior's own fragments (arbitrate_prior): a stretch of which only a few words were found is still to be completed
    toks={v:[int(t) for t in PB.letters_of(list(range(VERSE_START[v],VERSE_START[v]+len(Q[str(v[0])]['verses'][v[1]-1]['words']))))] for v in pv}
    drop=set(); add=[]; poor=[]
    for (b0,b1) in vf.units(0.25):
        ins=[w for w in base if b0-0.05<=(w['start']+w['end'])/2<=b1+0.05]
        if sum(min(w['end'],b1)-max(w['start'],b0) for w in ins)>=SPOT_COVER*(b1-b0): continue
        if poor and b0-poor[-1][1]<=SPOT_JOIN: poor[-1]=(poor[-1][0],b1)          # the pauses between the WORDS of a slow verse are shorter than the pause between verses
        else: poor.append((b0,b1))
    for (u0,u1) in poor:
        if u1-u0<SPOT_SHORT_S: continue
        inside=[w for w in words if u0-0.05<=(w['start']+w['end'])/2<=u1+0.05]
        a=max(0,int((u0-0.1)/FR)); b=int((u1+0.1)/FR)+1; lpw=lp[a:b]; sc=[]
        cand=[(v,t) for v,t in toks.items() if not (len(t)<4 or len(lpw)<len(t) or not (SPOT_RATE[0]<=len(t)/(u1-u0)<=SPOT_RATE[1]) or (u1-u0<SPOT_MIN_S and len(t)<ARB_LETTERS))]          # a stretch shorter than SPOT_MIN_S needs a verse of >= ARB_LETTERS letters
        zs=[CL.z_rel(lpw,t) for v,t in cand]; lp2w=None
        o_=sorted(zs,reverse=True)
        if ear and len(cand)>=2 and (o_[0]<SPOT_Z or o_[0]-o_[1]<SPOT_MARGIN):          # the first ear does not settle the stretch: ask the second (ear2.py)
            l2=ear(); lp2w=l2[a:b] if l2 is not None else None
        zf=[CL.z_rel(lp2w,t) for v,t in cand] if lp2w is not None else [None]*len(cand)
        sc=[(z1 if z2 is None else max(z1,z2-EAR2_PEN),v,z2 is not None and z2-EAR2_PEN>z1) for (v,t),z1,z2 in zip(cand,zs,zf)]
        if len(sc)<2: continue
        # what the FIRST ear alone would have decided (the second ear only counts as the cause of an addition when it changed the decision: it lifted the verse over the bar, or settled a tie)
        eo=sorted(((z1,v) for (v,t),z1 in zip(cand,zs)),reverse=True); eng_pick=eo[0][1] if eo and eo[0][0]>=SPOT_Z and (len(eo)<2 or eo[0][0]-eo[1][0]>=SPOT_MARGIN) else None
        sc.sort(reverse=True); z,v,by2=sc[0]
        if z<SPOT_Z: continue
        if z-sc[1][0]<SPOT_MARGIN:          # two verses fit about equally well, typically one inside the other ('al-qari3a' 101:1 / 'ma al-qari3a' 101:2): the raw likelihood decides - the longer text must explain the sound better, the blank frames of the shorter one pay for the sound it leaves out
            close=[(z_,v_,b_) for z_,v_,b_ in sc if z-z_<SPOT_MARGIN and z_>=SPOT_Z]; ll_=CL.ll_batch(lpw,[toks[v_] for _,v_,_ in close])
            if lp2w is not None: ll_=ll_+0.5*CL.ll_batch(lp2w,[toks[v_] for _,v_,_ in close])          # the second ear's 40 ms frames are each counted twice on the 20 ms grid
            o=sorted(range(len(close)),key=lambda j:-ll_[j])
            if len(o)<2 or ll_[o[0]]-ll_[o[1]]<ARB_MARGIN: continue
            z,v,by2=close[o[0]]
        if lp2w is not None and v!=eng_pick and inside:          # an addition the second ear carried REPLACES the words the decode had there: it must read the sound clearly better than they do (a verse laid over a held tail must not wipe out correct words)
            t_old=[int(x) for x in PB.letters_of([w['g'] for w in sorted(inside,key=lambda w:w['start'])])]
            if len(t_old)>=3 and len(lpw)>=len(t_old) and z<_zx(lp,ear,a,b,t_old,SPOT_Z)+SPOT_REPLACE: continue
        _,fr=PB.spot(lp2w if by2 else lpw,toks[v])          # the word times come from the ear that hears the verse better
        if len(fr)!=len(toks[v]): continue
        g0=VERSE_START[v]; i0=0; ws=[]
        for g in range(g0,g0+len(Q[str(v[0])]['verses'][v[1]-1]['words'])):
            c=len(PB.word_letters(g)); ts=(a+fr[i0])*FR; te=(a+fr[i0+c-1])*FR+0.06; i0+=c; ws.append(dict(g=g,id=WORDS[g],start=ts,end=max(te,ts+0.06),src='P'))
        if implausible_words(ws): continue
        if lp2w is not None and v!=eng_pick and _ear_suspect(ws,v,words,vf,{id(x) for x in inside}): continue          # accepted by the second ear alone: the structural guards of an addition the first ear cannot confirm
        if any(w['end']>ws[0]['start']-0.05 and w['start']<ws[-1]['end']+0.05 for w in words if id(w) not in {id(x) for x in inside}): continue         # the stretch is only PARTLY unexplained: a verse laid over words that are already decoded would double them
        drop|={id(w) for w in inside}; add.append(dict(qw0=g0,qw1=ws[-1]['g'],frac=1.0,score=float(z),words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end']))
    if not add and not drop: return an0
    kept=[]
    for sp in an0['spans']:
        ws=[w for w in sp['words'] if id(w) not in drop]
        if ws: kept.append(dict(sp,words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end']))
    an0['spans']=sorted(kept+add,key=lambda sp:sp['words'][0]['start']); return an0
SPOT_REPLACE=2.0          # z a verse must have over the words it replaces
EAR2_PEN=1.0          # the second ear (ear2.py) counts when its z is this much HIGHER than the first ear's would have to be (QAB: 393 true verses vs 4 716 wrong ones of the same length in the same windows: accepted at z >= 4 98.7 % instead of 96.7 %, the same 8 false acceptances)
ENH_MIN_UNEXPLAINED_S=12.0; ENH_UNEXPLAINED_FRAC=0.5; ENH_COMPLETE=0.875
ENH_WORD_S=0.25
def _completeness(ws0,vf,pv):
    """share of the words a recitation of the prior surah must have said that the decode found: the decoded words D of the surah over D plus the words MISSING between two decoded words that follow each other in time (the next one reads the text
    further on).  A clip may cut the beginning of its first verse and the end of its last one (8 words of 2:255 are a complete recording), so only what lies BETWEEN decoded words counts - holes inside a verse included - and
    only as much of it as the SOUND between them can hold (ENH_WORD_S per word): a reciter who SELECTS verses (Al-Kahf 1-10, then 101-110) leaves no sound for the verses he skips, a failing recognition leaves sound with no word.
    Measured first-pass values: the three noisy QAB recordings that gain from the fallback 0.72 - 0.85, a held recitation 0.87, a very noisy own video 0.90, clean recordings 1.0."""
    if not pv: return 1.0
    s_=pv[0][0]; ds=sorted((w for w in ws0 if WORDS[w['g']][0]==s_),key=lambda w:w['start'])
    if not ds: return 1.0
    D={w['g'] for w in ds}; miss=0.0
    for x,y in zip(ds,ds[1:]):
        m=sum(1 for g in range(x['g']+1,y['g']) if g not in D)          # a word that is decoded elsewhere (a repeat) is not missing
        if m<=0 or y['start']<x['end']: continue
        snd=(y['start']-x['end'])-sum(min(p['t1'],y['start'])-max(p['t0'],x['end']) for p in vf.pauses_in(x['end'],y['start'],0.25))
        miss+=min(m,max(0.0,snd)/ENH_WORD_S)
    return len(D)/(len(D)+miss)
def enhance_fill(an0,k,lp,wav,feats,pv,cache):
    """the fallback must never cost the recording its first result: any failure (memory, a signal-processing error) leaves the analysis as it was"""
    if cache.get('failed'): return an0
    try: return _enhance_fill(an0,k,lp,wav,feats,pv,cache)
    except Exception as e:
        marks.failed(e); cache['failed']=True; sys.stderr.write(f'enhancement fallback failed ({type(e).__name__}: {str(e)[:120]}): first analysis kept\n'); return an0
def _enhance_fill(an0,k,lp,wav,feats,pv,cache):
    """FALLBACK for a recording the first decode explains little of (a reverberant hall, loud background: a real recording with RT60 2 s returned NO caption).  When at least ENH_MIN_UNEXPLAINED_S seconds of sound and at
    least ENH_UNEXPLAINED_FRAC of all the sound are further than 0.3 s from every decoded word, the audio is dereverberated and denoised (enhance.py), decoded again (decode_pass, the same prior), and the runs of words
    that the enhanced decode has on UNEXPLAINED sound are added to the first analysis - never replacing a word it has - when each run is evidenced like every word the prior adds (its letters far more likely in their sound
    than random Quran letters of the same length: z >= SPOT_Z, at least ARB_LETTERS letters, a speaking rate, plausible word lengths) and, when a prior surah exists, lies in it (otherwise it is an anchor of ARB_ANCHOR
    words).  Measured on real recordings: enhancement helps the noisiest (QAB luhaidan-fatir F1 0.72 -> 0.90) and hurts clean ones (0.98 -> 0.87): it is never applied to the sound the first decode explains."""
    import soundfile as sf,tempfile; from quran_engine.core import probe as PB,ctcll as CL
    vf=an0['vf']; ws0=[w for sp in an0['spans'] for w in sp['words']]
    sound,un=vf.sound_audit([(w['start'],w['end']) for w in ws0])
    # two ways a recording is seen to be failing: much of its sound has no decoded word near it, or the verses it IS found in are far from complete (a recitation says every word of its verses: with a surah in hand, one word in eight
    # of the verses between the first and the last decoded one missing is recognition failing, not the reciter skipping; measured first-pass values: the three noisy QAB recordings that gain from the fallback 0.72 - 0.85, a held recitation 0.87, a very noisy own video 0.90, clean recordings 1.0)
    complete=_completeness(ws0,vf,pv)
    an0['failing']=bool((un>=ENH_MIN_UNEXPLAINED_S and un>=ENH_UNEXPLAINED_FRAC*sound) or complete<ENH_COMPLETE)          # a recording the first decode is seen to fail on: the third ear may be asked for edges as well (pass L)
    # TALK, decided once, on the first decode of the whole recording (a later decode restricted to a few verses leaves clearly heard RECITATION unexplained): the sound it cannot explain is written by the first ear at a normal
    # pace - the ear is following it, and no de-echoing makes speech Quran.  The second pass of the acoustic model over an enhanced copy is then not made (Round 25: it was a quarter of a talk's CPU time and added nothing)
    if 'talk' not in cache:
        rate=unexplained_rate(lp,vf,[(w['start'],w['end']) for w in ws0]) if an0['failing'] else 0.0
        cache['talk']=rate>=EAR3_HEARD_RATE
        if cache['talk']: sys.stderr.write(f'enhancement fallback not needed: the unexplained sound is heard at {rate:.1f} letters/s\n')
    if not an0['failing'] or cache['talk']: return an0
    if 'enh' not in cache:
        from quran_engine.core import quran_timeline as QT,enhance as EN
        x,sr=sf.read(wav,dtype='float32'); y=EN.enhance(x if x.ndim==1 else x.mean(1)); kE=k+'_enh'
        with tempfile.TemporaryDirectory() as td:
            wE=td+'/e.wav'; sf.write(wE,y,sr); lpE=QT.ctc_logprobs(wE); fE=AV.audio_feats(kE,wE)
        anE,_=decode_pass(kE,lpE,None,fE,None,pv); cache['enh']=(lpE,anE)
    lpE,anE=cache['enh']; FR=0.02; pset=set(pv) if pv else None
    own=sorted((w['start']-0.15,w['end']+0.15) for w in ws0)
    cand=sorted([w for sp in anE['spans'] if not sp.get('formula') for w in sp['words'] if WORDS[w['g']][0]>0 and not any(a<w['end'] and w['start']<b for a,b in own)],key=lambda w:w['start'])
    runs=[]
    for w in cand:
        if runs and w['g']==runs[-1][-1]['g']+1 and w['start']-runs[-1][-1]['end']<=ARB_GAP: runs[-1].append(w)
        else: runs.append([w])
    add=[]
    ow=sorted(ws0,key=lambda w:w['start'])
    for r in runs:
        if pset is not None and any(WORDS[w['g']][:2] not in pset for w in r): continue
        a_,b_=r[0]['start'],r[-1]['end']
        # a run BETWEEN two decoded words of the same text (the previous one is the word before it, the next one the word after it, each within 3 s) is a hole in a recitation that exists: continuity is its evidence
        pw=[w for w in ow if w['end']<=a_+0.15]; nw=[w for w in ow if w['start']>=b_-0.15]
        bridge=bool(pw and nw and pw[-1]['g']==r[0]['g']-1 and nw[0]['g']==r[-1]['g']+1 and a_-pw[-1]['end']<=3.0 and nw[0]['start']-b_<=3.0)
        if not bridge:          # a run that touches a decoded word with no pause between and READS AGAINST THE TEXT ORDER (a verse later than the NEXT decoded word, or earlier than the previous one: the held tail of a sung last word read as words of another verse) is that word's own sound
            if pw and nw and not vf.pauses_in(pw[-1]['end'],a_,0.25) and WORDS[r[-1]['g']][:2]>WORDS[nw[0]['g']][:2]: continue
            if nw and not vf.pauses_in(b_,nw[0]['start'],0.25) and WORDS[r[-1]['g']][:2]>WORDS[nw[0]['g']][:2]: continue
            if pw and not vf.pauses_in(pw[-1]['end'],a_,0.25) and WORDS[r[0]['g']][:2]<WORDS[pw[-1]['g']][:2]: continue
        if pset is None and len(r)<ARB_ANCHOR and not bridge: continue
        if implausible_words(r): continue
        if bridge: add.append(dict(qw0=r[0]['g'],qw1=r[-1]['g'],frac=1.0,score=0.0,words=[dict(g=w['g'],id=WORDS[w['g']],start=w['start'],end=w['end']) for w in r],rt0=a_,rt1=b_)); continue
        L_=[int(t) for t in PB.letters_of([w['g'] for w in r])]; a_i,b_i=max(0,int((a_-0.1)/FR)),int((b_+0.1)/FR)+1
        if len(L_)<ARB_LETTERS or b_i-a_i<len(L_) or len(L_)/max(b_-a_,0.05)>SPOT_RATE[1] or _zx(lpE,an0.get('ear'),a_i,b_i,L_,SPOT_Z)<SPOT_Z: continue
        add.append(dict(qw0=r[0]['g'],qw1=r[-1]['g'],frac=1.0,score=0.0,words=[dict(g=w['g'],id=WORDS[w['g']],start=w['start'],end=w['end']) for w in r],rt0=a_,rt1=b_))
    sys.stderr.write(f'enhancement fallback: {un:.0f} s of {sound:.0f} s of sound unexplained, verses {100*complete:.0f} % complete: {sum(len(a_["words"]) for a_ in add)} words added in {len(add)} runs\n')
    if add: an0['spans']=sorted(an0['spans']+add,key=lambda sp:sp['words'][0]['start'])
    return an0
def _ear(k,lp,wav):
    """the second ear (ear2.py) as a lazy getter, or None when its files are absent / the audio file is not at hand (the enhanced pass has none: its audio is a derived one)"""
    from quran_engine.core import ear2 as E2
    if not wav or not E2.available(): return None
    st={}
    def get():
        # the second ear must never cost the recording its first result: a failure (memory, a runtime error of the onnx session) is logged once and the engine goes on with one ear
        if 'lp' not in st:
            try: st['lp']=E2.logprobs(k,wav,len(lp))
            except Exception as e: st['lp']=None; sys.stderr.write(f'second ear failed ({type(e).__name__}: {str(e)[:120]}): one ear\n')
        return st['lp']
    return get
EAR3_BUDGET_S=240.0          # seconds of audio the third ear may be asked for per recording (about one second of CPU per second asked): a recording that needs more is too far gone for it to settle
_EAR3_USED={}          # audio key -> seconds asked so far (the first and the second decode of one recording share the budget)
_EAR3_SKIPPED=set(); _EAR3_DUR={}
EAR3_HEARD_RATE=4.0          # letters per second of the stretch: where the FIRST ear writes this many it is following the sound (a recitation runs at 5 - 12), and what it does not hold is not missing for want of hearing - the third ear is for sound the others barely hear (Round 25: every stretch where its answer was ever used had at most 2.7; a talk with quotes has 4.5 and more everywhere and waited minutes of CPU for nothing)
def heard_rate(lp,t0,t1):
    """letters per second the main model writes between t0 and t1"""
    from quran_engine.core import fuzzy as FZ,ctcdec as C
    w=lp[max(0,int(t0/0.02)):int(t1/0.02)+1]
    return sum(len(FZ.letters_of_text([x['text']])) for x in C.greedy(w))/max(t1-t0,0.1) if len(w) else 0.0
def unexplained_rate(lp,vf,intervals):
    """letters per second the main model writes over the sound that no caption word explains"""
    from quran_engine.core import fuzzy as FZ,ctcdec as C,voiceflow as VFM
    m=vf.unexplained(intervals)          # one value per voice-flow frame (10 ms); the model's frames are 20 ms
    if not m.any(): return 0.0
    step=int(round(0.02/VFM.FR))
    n=sum(len(FZ.letters_of_text([x['text']])) for x in C.greedy(lp) if x['f0']*step<len(m) and m[x['f0']*step])
    return n/(float(m.sum())*VFM.FR)
def _ear3(k,wav,lp=None):
    """the third ear (ear3.py) as a getter of one stretch's posteriors, or None when its files / the audio file are absent; a failure is logged once and the ear is off for this recording; the stretches asked for are limited to
    EAR3_BUDGET_S seconds in all (the model costs about one second per second and 2.4 GB while it is loaded)"""
    from quran_engine.core import ear3 as E3,memguard as MG
    if not wav or not E3.available(): return None
    st={'dead':False}
    def get(t0,t1):
        if lp is not None and heard_rate(lp,t0,t1)>=EAR3_HEARD_RATE: return None          # (not asked, and nothing taken from the budget)
        if st['dead'] or _EAR3_USED.get(k,0.0)+(t1-t0)>EAR3_BUDGET_S*max(1.0,_EAR3_DUR.get(k,0.0)/600.0): return None          # (the budget grows with the recording: no cap per recording)
        if 'm' not in E3._S and not MG.third_ear_room():          # optional: never loaded when the memory for it is not there (the JSON says so)
            if k not in _EAR3_SKIPPED: print('third ear skipped: not enough free memory to load it',file=sys.stderr); _EAR3_SKIPPED.add(k)
            marks.failed(MemoryError('there is no room for the third model just now'))
            return None
        _EAR3_USED[k]=_EAR3_USED.get(k,0.0)+(t1-t0)+2.0
        try: return E3.logprobs(k,wav,t0,t1)
        except Exception as e: st['dead']=True; sys.stderr.write(f'third ear failed ({type(e).__name__}: {str(e)[:120]}): two ears\n'); return None
    return get
def decode_pass(k,lp,wav,feats,extra=None,pv=None):
    """ONE decode of the whole audio: the verses nominated from what is heard (+ `extra`), then the CONTEXT PRIOR: a recitation is a passage of one surah, so the verses of the dominant surah are decoded again
    and compared / spotted where the first decode is weak (surah_prior_verses, arbitrate_prior, spot_prior).  `pv` = the prior of an earlier pass over the same audio (the surah is a property of the recording, not of
    one decode).  Returns (analysis, prior verses)"""
    an0=analyze2(k,lp=lp,wav=wav,feats=feats,extra=extra)
    pv=pv or surah_prior_verses(an0,len(lp)*0.02)          # a poor first decode (noise) may show no dominant surah that the second, Whisper-nominated decode does show: the surah is decided again until one is found
    ear=_ear(k,lp,wav); an0['ear']=ear          # the second ear, asked only when the first does not settle a test
    ear3=_ear3(k,wav,lp); an0['ear3']=ear3          # the third ear (a stretch at a time): only pass L asks it, for words the text structure already makes likely
    if pv:
        an1=analyze2(k,lp=lp,wav=wav,feats=feats,only_verses=pv)
        if an1['spans']: an0=arbitrate_prior(an0,an1,lp,pv,ear); an0['verses']=sorted(set(an0['verses'])|set(pv))
        an0=spot_prior(an0,lp,pv,ear); an0['ear']=ear; an0['ear3']=ear3
    an0['prior_surah']=(pv[0][0] if pv else None)          # the surah the recitation is (pass_foreign asks for it)
    return an0,pv
def analyze_full(k,lp,wav,feats=None,second_pass=True,extra=None):
    """production entry: decode + repair, then (if sound remains unexplained) nominate verses with Whisper and decode once more.  The second decode REPLACES the first, so it carries the first one's context prior: without
    it a real noisy recording lost 6 of its 10 verses to a second decode nominated from Whisper's wrong readings (F1 0.455 -> 0.245)"""
    from quran_engine.core import repair as RP
    marks.within(0.0,0.05); feats=feats or AV.audio_feats(k,wav)
    _EAR3_DUR[k]=len(lp)*0.02; _EAR3_SKIPPED.discard(k)
    marks.within(0.05,0.2); cache={}; an0,pv=decode_pass(k,lp,wav,feats,extra); marks.within(0.2,0.3); an0=enhance_fill(an0,k,lp,wav,feats,pv,cache); marks.within(0.3,0.6); an=RP.repair(an0,k,wav=wav,finish=False)          # (the passes that complete what the sound holds run ONCE, on the final analysis: they must not change what decides the second pass)
    if second_pass:
        marks.within(0.6,0.8)
        first=[dict(words=[dict(start=sp['words'][0]['start'],end=sp['words'][-1]['end'])]) for sp in an['spans']]
        reg=AV.unexplained_regions(an['lpq'],first)
        if reg:
            ex=AV.whisper_verses(k,reg,wav)
            if ex and not set(ex)<=set(an['verses']):
                an2,pv2=decode_pass(k,lp,wav,feats,ex,pv); an=RP.repair(enhance_fill(an2,k,lp,wav,feats,pv2,cache),k,wav=wav,finish=False)
    marks.within(0.8,1.0); an=RP.finish_repair(an,k,wav=wav)
    an['spans']=rescue_spans(an)          # recall rescue for slow / held recitation
    if 'lpq' in an:
        from quran_engine.core import tail as TL; an['letters']=TL.heard_letters(an.get('lpraw',an['lpq']))          # what the first ear writes, for the word edges of the caption builder
    if 'lpq' in an: an['lpc']=an['lpq'].astype(np.float16)          # the evidence behind each caption's `confidence` (qjson2._confidence; popped by pipeline2 once the JSON is built)
    if 'lpq' in an: an['pnb']=(1-np.exp(an['lpq'][:,0])).astype(np.float16)       # 'a letter is emitted' probability per 20 ms frame (held-tail detection, caption builder)
    an.pop('lpq',None); an.pop('lpraw',None); an.pop('ear',None); an.pop('ear3',None); an['wav']=wav; _EAR3_USED.pop(k,None); _EAR3_DUR.pop(k,None)
    if k in _EAR3_SKIPPED: an['ear3_skipped']=True; _EAR3_SKIPPED.discard(k)
    try:
        from quran_engine.core import ear3 as E3
        if E3._device()=='cpu': E3.release()          # the 2.4 GB of the third ear go back before the next recording of a persistent worker (on a GPU it stays in GPU memory: loading it again cost every request 5 s)
    except Exception: pass
    return an

def analyze_prod(k,lp=None,wav=None,feats=None,extra=None):
    """production path (no v1 information).  1) decode; 2) every sound unit that NO decoded word touches (>=1 s) is transcribed by Whisper and its
    text nominates verses by letter-level fuzzy retrieval over the whole Quran; 3) a second decode against the nominated verses ALONE supplies words
    for those untouched units only (the first result is never reshuffled); 4) repair passes on the merged result."""
    from quran_engine.core import repair as RP,fuzzy as FZ
    wav=wav or f'{DATA}/audio/{k}.wav'; feats=feats or AV.audio_feats(k,wav)
    lp=(np.load(f'{WORK}/ctc/{k}.npy') if lp is None else lp).astype(np.float32)
    an=analyze2(k,lp=lp,wav=wav,feats=feats,extra=extra)
    words=[w for sp in an['spans'] for w in sp['words']]; ex=set(); free=[]
    for (u0,u1) in an['vf'].units(0.25):
        if u1-u0<1.0 or any(w['end']>u0-0.1 and w['start']<u1+0.1 for w in words): continue
        free.append((u0,u1)); txt=RP.whisper_text(k,wav,max(0.0,u0-0.4),u1+0.4)
        for v,c in FZ.nominate(txt.split(),min_votes=7)[:2]: ex.add(v)
    if ex:
        an2=analyze2(k,lp=lp,wav=wav,feats=feats,only_verses=sorted(ex))
        add=[sp for sp in an2['spans'] if any(u0-0.2<=sp['words'][0]['start']<=u1+0.2 or u0-0.2<=sp['words'][-1]['end']<=u1+0.2 for u0,u1 in free)]
        add=[dict(sp,words=[w for w in sp['words'] if any(u0-0.2<=w['start']<=u1+0.2 for u0,u1 in free)]) for sp in add]
        add=[sp for sp in add if len(sp['words'])>=3]            # a nominated verse must explain at least 3 words of the untouched unit
        if add: an['spans']=sorted(an['spans']+add,key=lambda sp:sp['words'][0]['start']); an['verses']=sorted(set(an['verses'])|set(ex))
    an=RP.repair(an,k,wav=wav); an['wav']=wav; return an
