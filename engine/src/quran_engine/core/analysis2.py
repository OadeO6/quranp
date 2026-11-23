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
import analyze_video as AV,voiceflow as VFM
from qtext import WORDS,VERSE_START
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
def analyze_full(k,lp,wav,feats=None,second_pass=True,extra=None):
    """production entry: decode + repair, then (if sound remains unexplained) nominate verses with Whisper and decode once more"""
    import repair as RP
    feats=feats or AV.audio_feats(k,wav)
    an=RP.repair(analyze2(k,lp=lp,wav=wav,feats=feats,extra=extra),k,wav=wav)
    if second_pass:
        first=[dict(words=[dict(start=sp['words'][0]['start'],end=sp['words'][-1]['end'])]) for sp in an['spans']]
        reg=AV.unexplained_regions(an['lpq'],first)
        if reg:
            ex=AV.whisper_verses(k,reg,wav)
            if ex and not set(ex)<=set(an['verses']): an=RP.repair(analyze2(k,lp=lp,wav=wav,feats=feats,extra=ex),k,wav=wav)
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
