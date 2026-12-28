"""Feature extraction for phrase-break classification between consecutive recited words."""
import sys,os,glob,numpy as np,re
from quran_engine.core.qtext import WORDS,Q,skel
from quran_engine.core import boundary_data as BD
from quran_engine.core import sahih_split2 as SS
CONN=set(['و','ف','ثم','ان','اذا','لو','ولو','ولقد','لقد','ام','ا','يا','قل','ما','من','الذين','ومن','وان','اذ','كذلك','بل','الا','لا','ولا','فان','فاذا','حتي','لكن','ولكن','او','اولءك','هم','انه','وهو','هو','ذلك','فلا'])
def st(x,ref=100.0): 
    return 12*np.log2(np.maximum(x,1)/ref)
def eng_punct(g):
    s,a,i=WORDS[g]
    if s<=0: return 0
    try:
        E,ends=SS.align_verse(s,a)
    except Exception: return 0
    b=ends[i-1]
    if b<=0: return 0
    t=E[b-1]
    if re.search(r'[.?!]["”]?$',t): return 3
    if re.search(r'[;:\-—]$',t): return 2
    if re.search(r',$',t): return 1
    return 0
def features(an,seq):
    db=an['feats']['db']; f0=an['feats']['f0']; vthr=np.percentile(db,20)
    rows=[]
    gaps=[seq[i+1]['start']-seq[i]['end'] for i in range(len(seq)-1)]
    pos=[g for g in gaps if g>0]; med_gap=np.median(pos) if pos else 0.1
    wd=[w['end']-w['start'] for w in seq]; med_wd=np.median(wd)
    for i in range(len(seq)-1):
        a,b=seq[i],seq[i+1]
        ga,gb=WORDS[a['g']],WORDS[b['g']]
        if ga[0]<=0 or gb[0]<=0:
            rows.append({f:0.0 for f in FEATS}|dict(verse_end=1,span_change=1,gap=gaps[i],gap_norm=gaps[i]/max(med_gap,0.05))); continue
        e0=min(int(a['end']*100),len(db)-1); e1=max(int(b['start']*100),e0+1)        # clamp: a word may end at/after the last feature frame (an empty gap slice used to crash seg.min())
        seg=db[e0:e1]
        run=0;best=0
        for v in (seg<vthr): 
            run=run+1 if v else 0; best=max(best,run)
        # pitch
        def med_f0(t0,t1):
            x=f0[int(t0*100):int(t1*100)]; x=x[(x>75)&(x<480)]
            return float(np.median(x)) if len(x)>=3 else np.nan
        fa=med_f0(max(a['start'],a['end']-0.25),a['end']); fb=med_f0(b['start'],b['start']+0.25)
        fprev=med_f0(max(a['start'],a['end']-0.6),max(a['start'],a['end']-0.3))
        reset=st(fb)-st(fa) if not(np.isnan(fa) or np.isnan(fb)) else 0.0
        slope=(st(fa)-st(fprev)) if not(np.isnan(fa) or np.isnan(fprev)) else 0.0
        # tail: how long sound continues after last emission until energy falls 12 dB below word peak
        w0=min(int(a['start']*100),len(db)-1); w1=max(int(a['end']*100),w0+1)
        peak=float(np.percentile(db[w0:w1+1],90)) if w1>w0 else float(db[w0])
        tail=0.0; t=int(a['end']*100); lim=int(b['start']*100) if b['start']>a['end'] else t
        while t<lim and t<len(db) and db[t]>peak-12: t+=1
        tail=(t-int(a['end']*100))*0.01
        gap_sound=1.0-float((seg<vthr).mean()) if len(seg) else 1.0
        ftail=med_f0(a['end'],min(a['end']+0.3,max(a['end']+0.05,b['start']))) 
        fall=(st(ftail)-st(fa)) if not(np.isnan(fa) or np.isnan(ftail)) else 0.0
        nxt_on=int(b['start']*100); pre=db[max(0,nxt_on-30):nxt_on]; onset_rise=float(pre[-5:].mean()-pre[:5].mean()) if len(pre)>=10 else 0.0
        wk=WORDS[a['g']]; nk=len(Q[str(ga[0])]['verses'][ga[1]-1]['words'])
        sk_next=skel(Q[str(gb[0])]['verses'][gb[1]-1]['words'][gb[2]-1]['u'])
        wf=BD.word_waqf(a['g'])
        rows.append(dict(gap=gaps[i],gap_norm=gaps[i]/max(med_gap,0.05),sil_run=best*0.01,sil_frac=float((seg<vthr).mean()),min_db=float(seg.min()),
            wdur=wd[i],wdur_norm=wd[i]/max(med_wd,0.05),wdur_char=wd[i]/max(1,len(skel(Q[str(ga[0])]['verses'][ga[1]-1]['words'][ga[2]-1]['u']))),
            reset=reset,slope=slope,verse_end=int(ga[:2]!=gb[:2]),span_change=int(a['span']!=b['span']),
            waqf_sm=int(wf=='ۖ'),waqf_qala=int(wf=='ۗ'),waqf_jaiz=int(wf=='ۚ'),waqf_muan=int(wf=='ۛ'),waqf_lazim=int(wf=='ۘ'),waqf_other=int(wf in ('ۙ','ۜ')),
            wordpos=ga[2],words_left=nk-ga[2],next_conn=int(sk_next in CONN),prev_func=int(skel(Q[str(ga[0])]['verses'][ga[1]-1]['words'][ga[2]-1]['u']) in FUNCW),next_func=int(sk_next in FUNCW),next_wa=int(sk_next.startswith('و') or sk_next.startswith('ف')),
            tail=tail,gap_sound=gap_sound,fall=fall,onset_rise=onset_rise,eng=eng_punct(a['g']),is_last_in_verse=int(ga[2]==nk)))
    return rows
FUNCW=set('من في علي الي ب ل و ف ان ما لا ثم او عن مع بل قد لقد'.split())
FEATS=['gn_prev','gn_next','gn_rank','sf_prev','sf_next','sf_rank','sr_prev','sr_next','sr_rank','prev_func','next_func','gap','gap_norm','sil_run','sil_frac','min_db','wdur','wdur_norm','wdur_char','reset','slope','verse_end','span_change','waqf_sm','waqf_qala','waqf_jaiz','waqf_muan','waqf_lazim','waqf_other','wordpos','words_left','next_conn','next_wa','eng','is_last_in_verse','tail','gap_sound','fall','onset_rise']
def add_context(rows):
    n=len(rows)
    g=[r['gap_norm'] for r in rows]; sf=[r['sil_frac'] for r in rows]; sr=[r['sil_run'] for r in rows]
    for i,r in enumerate(rows):
        for nm,arr in (('gn',g),('sf',sf),('sr',sr)):
            r[nm+'_prev']=arr[i-1] if i>0 else 0.0; r[nm+'_next']=arr[i+1] if i+1<n else 0.0
            nb=[arr[j] for j in range(max(0,i-3),min(n,i+4)) if j!=i]
            r[nm+'_rank']=float(np.mean([arr[i]>x for x in nb])) if nb else 0.5
    return rows
def dataset(keys):
    X=[];y=[];grp=[];meta=[]
    for k in keys:
        an=BD.AV.analyze(k); seq=BD.seq_of(an); lab,ranges,segs=BD.ref_boundaries(k,seq)
        rows=add_context(features(an,seq))
        for i,r in enumerate(rows):
            X.append([r[f] for f in FEATS]); y.append(int(lab[i])); grp.append(k); meta.append((k,i,seq[i]['end'],seq[i+1]['start']))
    return np.array(X,float),np.array(y),np.array(grp),meta
