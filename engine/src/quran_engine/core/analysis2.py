"""v2 analysis: structure from audio (voice-flow units) x content from CTC (Quran-constrained decode per unit).

Differences to v1 (analyze_video.analyze_core), each tied to a diagnosed root cause (docs/DIAGNOSIS_1.md):
  RC1/RC2  the constrained Viterbi runs per sound unit (units are separated by real pauses found by voiceflow), so a
           word can no longer be stretched across a pause and a restart after a pause is a genuine repeat;
           clean2() no longer drops 'overlap duplicates' that are separated by a pause.
  later passes (repair.py): probes for unexplained sound, letter-name openings, partial basmala, gap filling.
Output has the same structure as v1 ('spans' with words dict(g,id,start,end), 'feats', 'dur', 'rwords') plus 'vf', 'diag'.
"""
import sys,os,json,pickle,numpy as np,soundfile as sf
sys.path.insert(0,'/home/ubuntu/quran_exp/engine1-fork/tools')
import ctcdec as C,retrieve as R,align_spans as A,qpass as QP,qdecode2 as Q2,qdecode3 as Q3,qdecode4 as Q4
import analyze_video as AV,voiceflow as VFM,twins as TW
from qtext import WORDS,VERSE_START,Q
ROOT='/home/ubuntu/quran_exp/engine1-fork'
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
    import fuzzy as FZ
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
def analyze2(k,lp=None,wav=None,extra=None,feats=None,second_pass=True,verbose=False,only_verses=None):
    lp=(np.load(f'{ROOT}/work/ctc/{k}.npy') if lp is None else lp).astype(np.float32)
    feats=feats or AV.audio_feats(k,wav)
    vf=VFM.VoiceFlow(feats['db'],feats['f0'])
    rw=C.greedy(lp); lpq=lp
    RS,rmap=R.rec_stream(rw); fspans=[]
    for name,a,b,ratio in R.detect_formulas(RS,rmap):          # formulae (isti'adha/basmala), same as v1
        rw0,rw1=int(rmap[a]),int(rmap[b-1]); f0=max(0,rw[rw0]['f0']-10); f1=min(len(lp),rw[rw1]['f1']+10)
        if lpq is lp: lpq=lp.copy()
        lpq[f0:f1]=-30.0; lpq[f0:f1,0]=0.0
        g0=R.FORM_IDS[name][0]; n=R.FORM_IDS[name][1]
        spn=dict(rw0=rw0,rw1=rw1,qw0=g0,qw1=g0+n-1,frac=ratio)
        res,sc=A.align_span(lp,rw,spn,margin=0.25)
        ws=[dict(g=r['g'],id=WORDS[r['g']],start=r['start'],end=r['end']) for r in res if r]
        if ws: fspans.append(dict(qw0=g0,qw1=g0+n-1,frac=ratio,score=sc,words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end'],formula=name))
    # v2: letter-level fuzzy nominations (sliding ~12 s windows over the greedy output) complement word n-gram retrieval
    import fuzzy as FZ
    fz=set(); dur_=len(lp)*0.02; t_=0.0
    while t_<dur_:
        wl=[w['text'] for w in rw if t_<=w['f0']*0.02<t_+12.0]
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
        sub=Q2.Sub(vs); st=Q4.decode(sub,lpq,pause=pause_mask(vf,len(lpq))); S=Q2.to_words_v2(sub,st,lpq); sp=clean2(S,vf); sp=QP.extend_edges(sp,lpq)
        for ws in sp:
            words=[dict(g=g,id=WORDS[g],start=a,end=b) for g,a,b in ws]
            spans.append(dict(qw0=ws[0][0],qw1=ws[-1][0],frac=1.0,score=0.0,words=words,rt0=ws[0][1],rt1=ws[-1][2]))
    spans=sorted(fspans+spans,key=lambda x:x['words'][0]['start'])
    res=dict(k=k,dur=len(lp)*0.02,rwords=[(w['text'],w['f0']*0.02,w['f1']*0.02) for w in rw],spans=spans,feats=feats,vf=vf,verses=vs,lpq=lpq,lpraw=lp)
    return res
RESCUE_MIN_WORDS=3; RESCUE_MIN_FRAC=0.8; RESCUE_MIN_SCORE=-0.3; RESCUE_MIN_NEW_SECONDS=0.6
def rescue_spans(an):
    """RECALL RESCUE for recitation that the decode could not make: slow, held words (a drawn-out tarannum recitation of 4 words: the decoder recovers 2 and the clean-up needs an anchor of 4) leave NO span or only part of one.  The letter-stream
    retrieval of the recognised words (retrieve.decode) followed by a forced alignment of the retrieved verse text (align_spans.align_span) finds them.  A retrieved span is taken when at least RESCUE_MIN_WORDS words align, all the words of its
    text align, at least RESCUE_MIN_FRAC of it is in the recognised stream and the forced alignment scores at least RESCUE_MIN_SCORE per frame; where no span exists it is added, where spans exist it replaces them only when it contains all their
    words (same verse text, in order, inside its time range) and adds at least RESCUE_MIN_NEW_SECONDS of aligned speech.  Calibrated on 180 short recitations (the correct spans score -0.14 or better; the single span that 160 clips of ordinary Arabic speech gave had 2 words and scored -1.54).
    Returns the new list of spans (docs/VERIFY.md)."""
    lp=an['lpraw']; rw=C.greedy(lp); spans=list(an['spans'])
    for s in R.decode(rw):
        if s.get('formula'): continue
        res,sc=A.align_span(lp,rw,s,margin=0.25); ws=[r for r in res if r]
        if len(ws)<RESCUE_MIN_WORDS or len(ws)<len(res) or s['frac']<RESCUE_MIN_FRAC or sc<RESCUE_MIN_SCORE: continue
        t0,t1=ws[0]['start'],ws[-1]['end']; g0,g1=ws[0]['g'],ws[-1]['g']
        over=[sp for sp in spans if t0-0.3<sp['words'][-1]['end'] and t1+0.3>sp['words'][0]['start']]
        if over:
            inside=all(g0<=w['g']<=g1 and t0-0.3<=w['start'] and w['end']<=t1+0.3 for sp in over for w in sp['words'])
            if not inside or sum(len(sp['words']) for sp in over)>=len(ws): continue
            had={w['g'] for sp in over for w in sp['words']}
            if sum(r['end']-r['start'] for r in ws if r['g'] not in had)<RESCUE_MIN_NEW_SECONDS: continue          # a forced alignment squeezes a neighbouring word into a few frames at a span's edge although the recogniser emitted nothing there (3 of 101 videos: one word of 0.2-0.3 s): only a substantial extension counts
        words=[dict(g=r['g'],id=WORDS[r['g']],start=r['start'],end=r['end']) for r in ws]
        spans=[sp for sp in spans if sp not in over]+[dict(qw0=g0,qw1=g1,frac=float(s['frac']),score=float(sc),words=words,rt0=t0,rt1=t1)]
    return sorted(spans,key=lambda x:x['words'][0]['start'])
PRIOR_SHARE=0.6; PRIOR_BACK=3; PRIOR_FWD_S=2.0; PRIOR_FWD_PLUS=3
def surah_prior_verses(an,dur):
    """A recitation is, far more often than not, a passage of ONE surah: the verses of the dominant surah from a little before its first decoded verse to as far after its last as the undecoded tail can hold are the likely candidates.
    Dominant = the surah that most DISTINCT decoded words support (a surah recited three times must not look dominant by repetition alone), and only if it supports at least PRIOR_SHARE of them.  A word of a verse whose whole
    text occurs in another surah too supports BOTH surahs (the audio cannot tell them apart: a noisy recording of 35:1 was decoded as its twin 24:45 and then no surah looked dominant)."""
    import collections
    ws=[w for sp in an['spans'] for w in sp['words'] if WORDS[w['g']][0]>0]
    if not ws: return None
    dw=collections.defaultdict(set); occ=collections.defaultdict(list)
    for w in ws:
        s_,a_,i_=WORDS[w['g']]
        for (s2,a2) in [(s_,a_)]+list(TW.TWINS.get((s_,a_),[])): dw[s2].add(w['g']); occ[s2].append((a2,w['end']))
    total=len({w['g'] for w in ws}); s=max(dw,key=lambda x:(len(dw[x]),-x))
    if len(dw[s])/total<PRIOR_SHARE: return None
    vs=[a for a,e in occ[s]]; tl=max(e for a,e in occ[s])
    lo=max(1,min(vs)-PRIOR_BACK); hi=max(vs)+int(np.ceil(max(0,dur-tl)/PRIOR_FWD_S))+PRIOR_FWD_PLUS
    return [(s,a) for a in range(lo,hi+1) if (s,a) in QP.VIDX]
ARB_MARGIN=2.0; ARB_ANCHOR=4; ARB_JOIN=0.3
def arbitrate_prior(an0,an1,lp,pv):
    """The first decode (verses nominated from what was heard) and the decode restricted to the prior verses are compared where they DIFFER.  Words both found at the same time are kept as they are; the rest are grouped into
    stretches (words closer than ARB_JOIN s).  A stretch only the prior decode has becomes words when it is a real anchor on its own (ARB_ANCHOR words at a speaking rate, and not inside what the first decode explains: a hole there
    is a skipped word, which the repair passes fill from evidence).  A stretch both decodes read differently goes to the prior reading when it explains the sound better by ARB_MARGIN nats of CTC log-likelihood
    (speech a reading leaves out is paid for by the blank frames), or when both read the same letters and the first decode's verse lies outside the prior set (a verse text that occurs elsewhere too: the context decides the tie).  Formulae are never touched."""
    import probe as PB,ctcll as CL
    FR=0.02; mid=lambda w:(w['start']+w['end'])/2
    w0=[w for sp in an0['spans'] if not sp.get('formula') for w in sp['words']]; w1=[w for sp in an1['spans'] if not sp.get('formula') for w in sp['words'] if WORDS[w['g']][0]==pv[0][0]]       # the prior decode pads its verses with neighbours across the surah border: only the prior surah's words count
    ovl=lambda a,b: min(a['end'],b['end'])-max(a['start'],b['start'])
    com0=set(); com1=set()
    for a in w0:
        for b in w1:
            if a['g']==b['g'] and ovl(a,b)>0.5*min(a['end']-a['start'],b['end']-b['start']): com0.add(id(a)); com1.add(id(b))
    d=sorted([(w,0) for w in w0 if id(w) not in com0]+[(w,1) for w in w1 if id(w) not in com1],key=lambda x:x[0]['start'])
    comps=[]
    for w,side in d:
        if comps and w['start']<=comps[-1]['hi']+ARB_JOIN: comps[-1]['w'].append((w,side)); comps[-1]['hi']=max(comps[-1]['hi'],w['end'])
        else: comps.append(dict(w=[(w,side)],hi=w['end']))
    take1=set(); drop0=set(); cands=[]; pvs=set(pv); hull=[(sp['words'][0]['start'],sp['words'][-1]['end']) for sp in an0['spans'] if not sp.get('formula')]
    for c in comps:
        A0=[w for w,s_ in c['w'] if s_==0]; A1=[w for w,s_ in c['w'] if s_==1]
        if not A1: continue
        lo=min(w['start'] for w,_ in c['w']); hi=max(w['end'] for w,_ in c['w'])
        if not A0:
            nl=len(PB.letters_of([w['g'] for w in A1]))
            if len(A1)>=ARB_ANCHOR and SPOT_RATE[0]<=nl/max(hi-lo,0.05)<=SPOT_RATE[1] and not any(a<=lo and hi<=b for a,b in hull) and not any(ovl(dict(start=lo,end=hi),w)>0 for w in w0 if id(w) in com0): take1|={id(w) for w in A1}
            continue
        common=[w for w in w0 if id(w) in com0 and lo-0.1<=mid(w)<=hi+0.1]
        s0=sorted(A0+common,key=lambda w:w['start']); s1=sorted(A1+common,key=lambda w:w['start'])
        L0=[int(t) for t in PB.letters_of([w['g'] for w in s0])]; L1=[int(t) for t in PB.letters_of([w['g'] for w in s1])]
        win=lp[max(0,int((lo-0.1)/FR)):int((hi+0.1)/FR)+1]
        if len(L0)<2 or len(L1)<2 or len(win)<max(len(L0),len(L1)): continue
        l0,l1=CL.ll_batch(win,[L0,L1])
        if not ((L0==L1 and any(WORDS[w['g']][:2] not in pvs for w in A0)) or (L0!=L1 and l1>l0+ARB_MARGIN)): continue
        A1s=sorted(A1,key=lambda w:w['start']); cands.append((A0,A1s,len(A1s)>=3 and all(b['g']==a['g']+1 for a,b in zip(A1s,A1s[1:]))))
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
SPOT_Z=4.0; SPOT_MARGIN=1.0; SPOT_MIN_S=1.5; SPOT_COVER=0.3; SPOT_JOIN=0.8; SPOT_RATE=(2.0,20.0)
def spot_prior(an0,lp,pv):
    """A stretch (>= SPOT_MIN_S) of voiced units that the decode explains with less than SPOT_COVER of their time is scored against EVERY verse of the prior set by relative evidence: the CTC likelihood per letter of the verse text in the
    unit's window against random Quran letter strings of the same length in the same window (z, as probe / ctcll use it).  The best verse is taken when z >= SPOT_Z, it leads the runner-up by SPOT_MARGIN, and its letters fit the
    unit at a human speaking rate (SPOT_RATE letters per second).  Its words (times from a monotone letter alignment) replace the few words the decode had there.  Noisy audio flattens the posteriors the constrained decoder
    needs (its jump penalty is an absolute number); the likelihood ratio against a null does not depend on their scale."""
    import probe as PB,ctcll as CL
    FR=0.02; vf=an0['vf']; words=[w for sp in an0['spans'] if not sp.get('formula') for w in sp['words']]
    toks={v:[int(t) for t in PB.letters_of(list(range(VERSE_START[v],VERSE_START[v]+len(Q[str(v[0])]['verses'][v[1]-1]['words']))))] for v in pv}
    drop=set(); add=[]; poor=[]
    for (b0,b1) in vf.units(0.25):
        ins=[w for w in words if b0-0.05<=(w['start']+w['end'])/2<=b1+0.05]
        if sum(min(w['end'],b1)-max(w['start'],b0) for w in ins)>=SPOT_COVER*(b1-b0): continue
        if poor and b0-poor[-1][1]<=SPOT_JOIN: poor[-1]=(poor[-1][0],b1)          # the pauses between the WORDS of a slow verse are shorter than the pause between verses
        else: poor.append((b0,b1))
    for (u0,u1) in poor:
        if u1-u0<SPOT_MIN_S: continue
        inside=[w for w in words if u0-0.05<=(w['start']+w['end'])/2<=u1+0.05]
        a=max(0,int((u0-0.1)/FR)); lpw=lp[a:int((u1+0.1)/FR)+1]; sc=[]
        for v,t in toks.items():
            n=len(t)
            if n<4 or len(lpw)<n or not (SPOT_RATE[0]<=n/(u1-u0)<=SPOT_RATE[1]): continue
            sc.append((CL.z_rel(lpw,t),v))
        if len(sc)<2: continue
        sc.sort(reverse=True); z,v=sc[0]
        if z<SPOT_Z or z-sc[1][0]<SPOT_MARGIN: continue
        _,fr=PB.spot(lpw,toks[v])
        if len(fr)!=len(toks[v]): continue
        g0=VERSE_START[v]; i0=0; ws=[]
        for g in range(g0,g0+len(Q[str(v[0])]['verses'][v[1]-1]['words'])):
            c=len(PB.word_letters(g)); ts=(a+fr[i0])*FR; te=(a+fr[i0+c-1])*FR+0.06; i0+=c; ws.append(dict(g=g,id=WORDS[g],start=ts,end=max(te,ts+0.06),src='P'))
        if any(w['end']>ws[0]['start']-0.05 and w['start']<ws[-1]['end']+0.05 for w in words if id(w) not in {id(x) for x in inside}): continue         # the stretch is only PARTLY unexplained: a verse laid over words that are already decoded would double them
        drop|={id(w) for w in inside}; add.append(dict(qw0=g0,qw1=ws[-1]['g'],frac=1.0,score=float(z),words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end']))
    if not add and not drop: return an0
    kept=[]
    for sp in an0['spans']:
        ws=[w for w in sp['words'] if id(w) not in drop]
        if ws: kept.append(dict(sp,words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end']))
    an0['spans']=sorted(kept+add,key=lambda sp:sp['words'][0]['start']); return an0
def decode_pass(k,lp,wav,feats,extra=None,pv=None):
    """ONE decode of the whole audio: the verses nominated from what is heard (+ `extra`), then the CONTEXT PRIOR: a recitation is a passage of one surah, so the verses of the dominant surah are decoded again
    and compared / spotted where the first decode is weak (surah_prior_verses, arbitrate_prior, spot_prior).  `pv` = the prior of an earlier pass over the same audio (the surah is a property of the recording, not of
    one decode).  Returns (analysis, prior verses)"""
    an0=analyze2(k,lp=lp,wav=wav,feats=feats,extra=extra)
    pv=pv or surah_prior_verses(an0,len(lp)*0.02)
    if pv:
        an1=analyze2(k,lp=lp,wav=wav,feats=feats,only_verses=pv)
        if an1['spans']: an0=arbitrate_prior(an0,an1,lp,pv); an0['verses']=sorted(set(an0['verses'])|set(pv))
        an0=spot_prior(an0,lp,pv)
    return an0,pv
def analyze_full(k,lp,wav,feats=None,second_pass=True,extra=None):
    """production entry: decode + repair, then (if sound remains unexplained) nominate verses with Whisper and decode once more.  The second decode REPLACES the first, so it carries the first one's context prior: without
    it a real noisy recording lost 6 of its 10 verses to a second decode nominated from Whisper's wrong readings (F1 0.455 -> 0.245)"""
    import repair as RP
    feats=feats or AV.audio_feats(k,wav)
    an0,pv=decode_pass(k,lp,wav,feats,extra); an=RP.repair(an0,k,wav=wav)
    if second_pass:
        first=[dict(words=[dict(start=sp['words'][0]['start'],end=sp['words'][-1]['end'])]) for sp in an['spans']]
        reg=AV.unexplained_regions(an['lpq'],first)
        if reg:
            ex=AV.whisper_verses(k,reg,wav)
            if ex and not set(ex)<=set(an['verses']): an=RP.repair(decode_pass(k,lp,wav,feats,ex,pv)[0],k,wav=wav)
    an['spans']=rescue_spans(an)          # recall rescue for slow / held recitation
    if 'lpq' in an: an['pnb']=(1-np.exp(an['lpq'][:,0])).astype(np.float16)       # 'a letter is emitted' probability per 20 ms frame (held-tail detection, caption builder)
    an.pop('lpq',None); an.pop('lpraw',None); an['wav']=wav; return an

def analyze_prod(k,lp=None,wav=None,feats=None,extra=None):
    """production path (no v1 information).  1) decode; 2) every sound unit that NO decoded word touches (>=1 s) is transcribed by Whisper and its
    text nominates verses by letter-level fuzzy retrieval over the whole Quran; 3) a second decode against the nominated verses ALONE supplies words
    for those untouched units only (the first result is never reshuffled); 4) repair passes on the merged result."""
    import repair as RP,fuzzy as FZ
    wav=wav or f'{ROOT}/data/audio/{k}.wav'; feats=feats or AV.audio_feats(k,wav)
    lp=(np.load(f'{ROOT}/work/ctc/{k}.npy') if lp is None else lp).astype(np.float32)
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
