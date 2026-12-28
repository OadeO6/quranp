from quran_engine.places import DATA
import sys,os,json,glob,pickle,numpy as np,re
from quran_engine.core import analyze_video as AV
from quran_engine.core.qtext import WORDS,VERSE_START,Q
WAQF=set('ۖۗۚۛۘۙۜ')
def word_waqf(g):
    s,a,i=WORDS[g]
    if s<=0: return ''
    u=Q[str(s)]['verses'][a-1]['words'][i-1]['u']
    m=[c for c in u if c in WAQF]
    return m[-1] if m else ''
def seq_of(an):
    """concatenate spans into a time-ordered list of word dicts with span id"""
    seq=[]
    for si,sp in enumerate(an['spans']):
        for w in sp['words']: seq.append(dict(w,span=si))
    seq.sort(key=lambda w:w['start'])
    from quran_engine.core import twins; twins.relabel(seq)          # a verse that occurs twice in the Qur'an is labelled by its neighbours (tools/twins.py)
    return seq
def ref_boundaries(k,seq):
    """label[p]=1 if a reference phrase break lies after seq position p"""
    d=json.load(open(f'{DATA}/stage1/{k}.json')); segs=[s for s in d['segments'] if s.get('surah') is not None]
    pos_by_g={}
    for p,w in enumerate(seq): pos_by_g.setdefault(w['g'],[]).append(p)
    lab=np.zeros(len(seq),int); ptr=-1; ranges=[]
    for s in segs:
        if s.get('surah') is None: continue
        g0=VERSE_START[(s['surah'],s['ayah'])]+s['word_range'][0]-1; g1=VERSE_START[(s['surah'],s['ayah'])]+s['word_range'][1]-1
        # choose occurrence nearest in time to ref start
        def pick(g,t,fallback=None):
            c=pos_by_g.get(g,[])
            if not c: return None
            return min(c,key=lambda p:abs(seq[p]['start']-t))
        p0=pick(g0,s['start']); p1=pick(g1,s['end'])
        if p0 is None or p1 is None or p1<p0: ranges.append(None); continue
        ranges.append((p0,p1,s))
    prev=None
    for r in ranges:
        if r is None: prev=None; continue
        p0,p1,s=r
        if prev is not None:
            q0,q1,_=prev
            b=min(q1,p0-1)
            if 0<=b<len(seq) and b>=q0: lab[b]=1
        prev=r
    return lab,ranges,segs
def build(keys):
    rows=[]
    for k in keys:
        an=AV.analyze(k); seq=seq_of(an); lab,ranges,segs=ref_boundaries(k,seq)
        db=an['feats']['db']; f0=an['feats']['f0']
        gaps=[seq[i+1]['start']-seq[i]['end'] for i in range(len(seq)-1)]
        med_gap=np.median([g for g in gaps if g>0]) if any(g>0 for g in gaps) else 0.1
        for i in range(len(seq)-1):
            a,b=seq[i],seq[i+1]
            e0=int(a['end']*100); e1=int(b['start']*100)
            seg=db[e0:e1] if e1>e0 else db[e0:e0+1]
            thr=np.percentile(db,20)
            rows.append(dict(k=k,i=i,label=int(lab[i]),gap=gaps[i],gap_norm=gaps[i]/max(med_gap,0.05),
                sil_frac=float((seg<thr).mean()) if len(seg) else 0.0,min_db=float(seg.min()) if len(seg) else 0.0,
                waqf=word_waqf(a['g']),verse_end=int(WORDS[a['g']][1]!=WORDS[b['g']][1] or WORDS[a['g']][0]!=WORDS[b['g']][0]),
                wordpos=WORDS[a['g']][2],wdur=a['end']-a['start'],span_change=int(a['span']!=b['span'])))
    return rows
