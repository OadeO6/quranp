"""v2 segmentation: voice-flow features + silence-based hard breaks.
features2 = v1 features (bfeat) + descriptors from the voice-flow layer (pause length/depth, hold after the last letter, cadence)."""
import sys,os,glob,pickle,numpy as np
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import bfeat as BF,boundary_data as BD,phrases as PH
from qtext import WORDS
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import LeaveOneGroupOut
EXTRA=['pz_dur','pz_depth','pz_total','hold','unit_end','lvl_drop','pitch_cad','long_word','rep_edge']
FEATS2=BF.FEATS+EXTRA
HARD_PAUSE=0.5
VERSE_BREAK=os.environ.get('QURAN_VERSE_BREAK','1')=='1'
def features2(an,seq):
    rows=BF.add_context(BF.features(an,seq)); vf=an.get('vf')
    for i,r in enumerate(rows):
        a,b=seq[i],seq[i+1]
        if vf is None: r.update({e:0.0 for e in EXTRA}); continue
        t0=a['end']-0.15; t1=max(b['start']+0.05,t0+0.1)
        ps=vf.pauses_in(t0,t1,0.1); lng=max(ps,key=lambda p:p['dur']) if ps else None
        r['pz_dur']=lng['dur'] if lng else 0.0; r['pz_depth']=lng['depth'] if lng else 0.0; r['pz_total']=sum(p['dur'] for p in ps)
        p0=vf.pause_from(a['end']-0.05,0.1); se=(p0['t0'] if (p0 and p0['t0']<=b['start']+0.05) else b['start'])
        r['hold']=float(min(4.0,max(0.0,se-a['end']))); r['unit_end']=float(r['pz_dur']>=0.25)
        r['lvl_drop']=vf.level_med(a['end']-0.45,a['end']-0.15)-vf.level_med(max(a['end']-0.1,0),a['end']+0.1)
        fm=vf.pitch_med(a['end']-0.9,a['end']-0.5); fe=vf.pitch_med(a['end']-0.4,a['end'])
        r['pitch_cad']=float(12*np.log2(fe/fm)) if (fm==fm and fe==fe and fm>0 and fe>0) else 0.0
        r['long_word']=float(a['end']-a['start']>=2.0); r['rep_edge']=float(b['g']<=a['g'])
    return rows
def dataset2(keys,provider):
    X=[];y=[];grp=[];meta=[]
    for k in keys:
        an=provider(k); seq=BD.seq_of(an); lab,ranges,segs=BD.ref_boundaries(k,seq); rows=features2(an,seq)
        for i,r in enumerate(rows):
            X.append([r[f] for f in FEATS2]); y.append(int(lab[i])); grp.append(k); meta.append((k,i))
    return np.nan_to_num(np.array(X,float)),np.array(y),np.array(grp),meta
def rf(): return RandomForestClassifier(n_estimators=300,min_samples_leaf=2,class_weight='balanced',random_state=0,n_jobs=2)
def lovo2(keys,provider):
    X,y,grp,meta=dataset2(keys,provider); P=np.zeros(len(y))
    for tr,te in LeaveOneGroupOut().split(X,y,grp): P[te]=rf().fit(X[tr],y[tr]).predict_proba(X[te])[:,1]
    out={}
    for (k,i),p in zip(meta,P): out.setdefault(k,[]).append(p)
    return {k:np.array(v) for k,v in out.items()}
def train2(keys,provider,path):
    X,y,grp,meta=dataset2(keys,provider); m=rf().fit(X,y); pickle.dump(m,open(path,'wb')); return m
def predict2(an,seq,path):
    m=pickle.load(open(path,'rb')); rows=features2(an,seq)
    X=np.nan_to_num(np.array([[r[f] for f in FEATS2] for r in rows],float)); return m.predict_proba(X)[:,1] if len(X) else np.zeros(0)
STRONG_PAUSE=0.9
LONG_GAP=1.5
import os as _os
REATTACK=dict(gap=0.55,rise=14.0,dip=5.0,particle=3)
_HF={}
def reattack_soft(an,a,b,G=REATTACK):
    """A pause that the level detector cannot see (compressed/clipped recordings, held vowel that decays and is re-attacked): the word gap is >=0.55 s,
    the level dips >=5 dB below both neighbouring peaks AND the next word starts with a sharp high-band (2-5 kHz) attack (>=14 dB within 60 ms).
    Soft boundary (dropped when it would leave a one-word caption); never after a short particle (wa-, fa-, la, fi, min ...): those cannot end a caption."""
    gap=b['start']-a['end']
    if gap<G['gap']: return None
    if WORDS[a['g']][0]<=0 or WORDS[b['g']][0]<=0: return None          # formula words (isti'adha / basmala) are not Quran words: no letters to probe
    import probe as PB,hf_features as HF,dip_features as DF
    if len(PB.word_letters(a['g']))<=G['particle']: return None
    k=an['k']; wav=an.get('wav') or f"{DF.R}/data/audio/{k}.wav"
    if (k,wav) not in _HF: _HF[(k,wav)]=HF.hf_level(k,wav)
    h=HF.feats(_HF[(k,wav)],a,b); d=DF.feats(an['vf'],a,b)
    return gap if (h and d and h['rise']>=G['rise'] and d['dip']>=G['dip']) else None
PAUSE_TAU=dict(hard=None,strong=None,long=None)       # None = read env QURAN_PAUSE_TAU='hard,strong,long' (default 0,0,0.5; 0,0,0 = the old rule: every gap of 1.5 s is a boundary)
LONG_CEIL=5.0                                         # a gap of this many seconds between two words is ALWAYS a boundary (a speaker between two recited words must never be merged into one caption)
def pause_tau():
    if PAUSE_TAU['hard'] is not None: return PAUSE_TAU
    try: h,s_,l=[float(x) for x in os.environ.get('QURAN_PAUSE_TAU','0,0,0.5').split(',')]
    except Exception: h=s_=l=0.0
    return dict(hard=h,strong=s_,long=l)
def hard_breaks(an,seq,hard_pause=HARD_PAUSE,strong=STRONG_PAUSE,p=None):
    """Hard caption boundaries: span changes (back-jumps/skips) and strong pauses (>= `strong`) always; pauses in [hard_pause, strong)
    only when they do not leave a one-word caption between two boundaries (then the weaker adjacent soft boundary is dropped).
    GAP vs PHRASE (Round 10, the over-splitting): a gap of >= LONG_GAP seconds between two decoded words was ALWAYS a boundary.  It is usually not a pause but a HELD or sung syllable (the word time marks where a word
    starts, so a stretched vowel looks like silence): the audio inside all 45 such gaps of the corpus is voiced at the recitation's level (43 of 45 voiced the whole way, pitch wobble ~1.6 semitones).  The editors keep
    ONE caption across them, the break model says the phrase is not finished (p median 0.11 vs 0.99 where the editors do break), and forcing them made 47 of the 56 'extra' breaks ('Allah, there is no | god except Him').
    Now such a gap is a boundary only when p >= tau['long'] (0.5; any value in 0.3-0.7 gives the same result on the editors' 34 videos: exact captions 260 -> 280 of 323, boundary precision 0.758 -> 0.834 AND recall 0.917 ->
    0.945, 10 videos better, 0 worse) or when it is >= LONG_CEIL (5 s).  REAL silences (the voice-flow pauses >= 0.5 s) are untouched (tau hard / strong = 0).  A back-jump / skip / verse end / formula is still always a boundary."""
    T=pause_tau() if p is not None else dict(hard=0.0,strong=0.0,long=0.0)
    vf=an.get('vf'); always=set(); soft={}
    for i in range(len(seq)-1):
        a,b=seq[i],seq[i+1]
        if a['span']!=b['span']: always.add(i); continue
        if (WORDS[a['g']][0]<=0 or WORDS[b['g']][0]<=0) and WORDS[a['g']][0]!=WORDS[b['g']][0]: always.add(i); continue      # a formula (isti'adha, basmala) and the next part are always separate captions
        if VERSE_BREAK and WORDS[a['g']][0]>0 and WORDS[a['g']][:2]!=WORDS[b['g']][:2]: always.add(i); continue      # a verse end is always a caption boundary: the editors' extracts never put two verses in one caption (0 of 323), and a 1-word verse stands alone ('wa-d-duha')
        if b['start']-a['end']>=LONG_GAP and (p is None or p[i]>=T['long'] or b['start']-a['end']>=LONG_CEIL): always.add(i); continue          # a long gap between words is a boundary whatever the singleton rule says - unless the model says the phrase is not finished: then the gap is a HELD syllable, not a pause (all 45 such gaps in the corpus are voiced sound at the recitation's level); never for >= LONG_CEIL
        if vf is not None:
            ps=vf.pauses_in(a['end']-0.05,b['start']+0.05,hard_pause)
            if ps:
                d=max(q['dur'] for q in ps)
                if d>=strong:
                    if p is None or p[i]>=T['strong']: always.add(i)
                elif p is None or p[i]>=T['hard']: soft[i]=d
        if i not in always and i not in soft and vf is not None:
            d_=reattack_soft(an,a,b)
            if d_: soft[i]=d_
    B=set(always)|set(soft)
    changed=True
    while changed:
        changed=False; bs=[-1]+sorted(B)+[len(seq)-1]
        for x,y in zip(bs,bs[1:]):
            if y-x==1:                                   # a single word between boundaries x and y
                cand=[t for t in (x,y) if t in soft and t in B]
                if cand:
                    B.discard(min(cand,key=lambda t:soft[t])); changed=True; break
    return sorted(B)
def english_bad_phrase(seq):
    """returns bad(i,j): True when the phrase seq[i:j] has, in one of its verse parts, ONLY words without English of their own (qjson2 then falls back to a neighbour's English: found 'Extensive wisdom -' shown twice,
    '...whatever your souls desire' followed by 'your souls desire').  A phrase that contains at least one word WITH English per verse part is fine whatever lies next to it (the editors split there too)."""
    import sahih_split2 as SS
    emp=[]
    for w in seq:
        a=WORDS[w['g']]; emp.append(a[0]>0 and a[2] in SS.empty_pieces(a[0],a[1]))
    vid=[WORDS[w['g']][:2] for w in seq]
    def bad(i,j):
        if j-i>8: return False
        k=i
        while k<j:
            m=k
            while m<j and vid[m]==vid[k]: m+=1
            if all(emp[t] for t in range(k,m)) and WORDS[seq[k]['g']][0]>0: return True
            k=m
        return False
    return bad
WAQF_STOP=set('ۘۗۚۛ')      # signs that allow / ask for a stop: lazim, qila, jaiz, mu'anaqa
WAQF_CONT=set('ۖۙ')        # signs that ask to continue: silah (continue is better), la (do not stop)
WAQF_PRIOR=dict(mode=None,marked_pause=0.0,marked_nopause=0.0,unmarked_pause=0.0,la=0.0,pause=0.15,clear=0.35,respect=HARD_PAUSE,strict_logit=7.0,strict_rank=0.3,strict_max_dur=10.0)
def waqf_mode():
    """off | soft | strict.  env QURAN_WAQF: strict | soft (or 1) | anything else = off; seg2.WAQF_PRIOR['mode'] overrides (tests)"""
    m=WAQF_PRIOR['mode'] or os.environ.get('QURAN_WAQF','off')
    return 'strict' if m=='strict' else ('soft' if m in ('soft','1') else 'off')
def waqf_prior(an,seq,p,W=None):
    """Context from the mushaf's stop signs, never a rule of the engine (the engine follows the reciter's sound, whatever the riwaya).  Two modes:
    SOFT   small log-odds nudges on the break model's probability (marked_pause / unmarked_pause / la / marked_nopause), faded to zero as a pause gets clearer.  Measured on the editors' 34 videos it does not help (docs/ISSUES.md Round 10).
    STRICT (opt-in, for a user who wants the captions to follow the waqf): a caption boundary at EVERY word that carries a stop sign (WAQF_STOP), none at a word with a continue sign (WAQF_CONT) or no sign,
           EXCEPT where the reciter makes a clear pause (>= `respect` s = HARD_PAUSE: those are hard breaks before this and stay) and where the caption would get too long (the DP's length limits still split it, at the
           place the break model likes best).  The sound still decides timing; only the choice of boundaries follows the signs."""
    W=W or WAQF_PRIOR; mode=waqf_mode(); import boundary_data as BD
    p=np.clip(np.asarray(p,float),1e-3,1-1e-3).copy(); vf=an.get('vf'); lg=np.log(p/(1-p))
    for i in range(len(seq)-1):
        a,b=seq[i],seq[i+1]
        if a['span']!=b['span'] or WORDS[a['g']][:2]!=WORDS[b['g']][:2] or WORDS[a['g']][0]<=0: continue          # span changes and verse ends are hard breaks anyway
        mk=BD.word_waqf(a['g']); dur=max(0.0,b['start']-a['end'])
        if vf is not None:
            ps=vf.pauses_in(a['end']-0.05,b['start']+0.05,W['pause'])
            if ps: dur=max(dur,max(q['dur'] for q in ps))
        if mode=='strict':
            if mk and mk in WAQF_STOP: lg[i]=W['strict_logit']
            elif dur<W['respect']: lg[i]=-W['strict_logit']+W['strict_rank']*lg[i]   # no sign, or a continue sign, and no clear pause: do not break here.  The model's ranking survives only as a tie-break (x0.3 of its log-odds on top of -7), so the DP breaks here ONLY when its length / duration limit forces a split, and then at the place the model likes best
            continue
        pause=dur>=W['pause']; fade=max(0.0,1.0-(dur-W['pause'])/max(1e-6,W['clear']-W['pause'])) if pause else 0.0
        if mk=='ۙ': lg[i]+=W['la']*(1.0 if not pause else fade)
        elif mk: lg[i]+=W['marked_pause'] if pause else W['marked_nopause']
        elif pause: lg[i]+=W['unmarked_pause']*fade
    return 1/(1+np.exp(-lg))
TIGHT=dict(on=None,p_min=0.5,pause=0.30,types='B',shift=-3.0)       # types: B = a verb and its subject (the only binding adopted: see docs/ISSUES.md Round 11; A C D E are measured and left off)       # None = read env QURAN_TIGHT (default '1')
def tight_on(): return (os.environ.get('QURAN_TIGHT','1')=='1') if TIGHT['on'] is None else bool(TIGHT['on'])
def tight_prior(an,seq,p,G=None):
    """SYNTAX PRIOR: between two words that are tightly bound (a verb and its subject, a preposition and its object, a construct noun and its genitive, a noun and its adjective: morph.tight_pairs, from the morphology of the
    Quran, no list) a caption boundary needs the break model to be CONFIDENT (p >= p_min) or a real silence (>= pause s).  Otherwise the model's p is not used there: the boundary the DP was going to place at a LOW p to
    shorten a long phrase goes to the nearest gap that is not tightly bound.  2:254 'ya'tiya | yawmun' (p = 0.17, no pause).  Measured on the editors' extracts: they break at 12 of 524 tight gaps, 9 of them at p >= 0.72;
    we broke at 5 tight gaps they did not, 4 of them at p <= 0.20."""
    G=G or TIGHT; import morph; tp=morph.tight_pairs(); p=np.array(p,float).copy(); vf=an.get('vf')
    for j in range(len(seq)-1):
        a,b=WORDS[seq[j]['g']],WORDS[seq[j+1]['g']]
        if a[0]<=0 or a[:2]!=b[:2] or b[2]!=a[2]+1: continue
        t=tp.get(f'{a[0]}:{a[1]}','')
        if a[2]-1>=len(t) or t[a[2]-1] not in G['types'] or p[j]>=G['p_min']: continue
        if vf is not None and any(q['dur']>=G['pause'] for q in vf.pauses_in(seq[j]['end']-0.05,seq[j+1]['start']+0.05,0.15)): continue
        p[j]=1/(1+np.exp(-(np.log(max(p[j],1e-3)/(1-min(p[j],1-1e-3)))+G['shift'])))       # log-odds shift (a calibrated nudge, not a veto: when every other gap is worse the boundary may still stand)
    return p
def segment2(an,seq,p,lam=1.0,bias=1.0,max_dur=12.0,hard_pause=HARD_PAUSE):
    if tight_on(): p=tight_prior(an,seq,p)
    bp=english_bad_phrase(seq) if os.environ.get('QURAN_EN_NOBREAK','1')=='1' else None
    if waqf_mode()!='off':
        p=waqf_prior(an,seq,p)
        if waqf_mode()=='strict': max_dur=min(max_dur,WAQF_PRIOR['strict_max_dur'])
    return PH.segment(seq,p,lam=lam,bias=bias,hard=hard_breaks(an,seq,hard_pause,p=p),min_gap_break=1e9,max_dur=max_dur,bad_phrase=bp)
