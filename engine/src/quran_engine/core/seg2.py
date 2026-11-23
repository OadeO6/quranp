"""v2 segmentation: voice-flow features + silence-based hard breaks.
features2 = v1 features (bfeat) + descriptors from the voice-flow layer (pause length/depth, hold after the last letter, cadence)."""
import sys,os,glob,pickle,numpy as np
sys.path.insert(0,'/home/ubuntu/quran_exp/engine1-fork/tools')
import bfeat as BF,boundary_data as BD,phrases as PH
from qtext import WORDS
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import LeaveOneGroupOut
EXTRA=['pz_dur','pz_depth','pz_total','hold','unit_end','lvl_drop','pitch_cad','long_word','rep_edge']
FEATS2=BF.FEATS+EXTRA
HARD_PAUSE=0.5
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
    import probe as PB,hf_features as HF,dip_features as DF
    if len(PB.word_letters(a['g']))<=G['particle']: return None
    k=an['k']; wav=an.get('wav') or f"{DF.R}/data/audio/{k}.wav"
    if (k,wav) not in _HF: _HF[(k,wav)]=HF.hf_level(k,wav)
    h=HF.feats(_HF[(k,wav)],a,b); d=DF.feats(an['vf'],a,b)
    return gap if (h and d and h['rise']>=G['rise'] and d['dip']>=G['dip']) else None
def hard_breaks(an,seq,hard_pause=HARD_PAUSE,strong=STRONG_PAUSE):
    """Hard caption boundaries: span changes (back-jumps/skips) and strong pauses (>= `strong`) always; pauses in [hard_pause, strong)
    only when they do not leave a one-word caption between two boundaries (then the weaker adjacent soft boundary is dropped)."""
    vf=an.get('vf'); always=set(); soft={}
    for i in range(len(seq)-1):
        a,b=seq[i],seq[i+1]
        if a['span']!=b['span']: always.add(i); continue
        if b['start']-a['end']>=LONG_GAP: always.add(i); continue          # a long gap between words is a boundary whatever the singleton rule says
        if vf is not None:
            ps=vf.pauses_in(a['end']-0.05,b['start']+0.05,hard_pause)
            if ps:
                d=max(q['dur'] for q in ps)
                if d>=strong: always.add(i)
                else: soft[i]=d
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
def segment2(an,seq,p,lam=1.0,bias=1.0,max_dur=12.0,hard_pause=HARD_PAUSE):
    return PH.segment(seq,p,lam=lam,bias=bias,hard=hard_breaks(an,seq,hard_pause),min_gap_break=1e9,max_dur=max_dur)
