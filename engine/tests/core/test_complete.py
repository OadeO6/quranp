"""tests/test_complete.py - voiced islands (tools/slots.py), acoustic repeat matching (tools/dtwmatch.py) and repeat-by-example (tools/complete.py) on synthetic input.
usage: python tests/test_complete.py   (every check prints PASS / FAIL; exit code 1 on a failure)"""
import sys,os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import numpy as np
import slots as SL,dtwmatch as DM,complete as CP
from qtext import VERSE_START,WORDS,Q
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''));
    if not ok: bad.append(name)
rng=np.random.RandomState(7)
def unit(M): return (M/(np.linalg.norm(M,axis=1,keepdims=True)+1e-6)).astype(np.float32)
# ---- islands / clusters
units=[(0.0,3.0),(3.4,4.0),(6.0,9.0)]
isl=SL.islands(units,[(0.0,2.5),(6.0,8.0)],0.0,10.0)
check('islands: voiced sound not covered by a word span (pad 0.05)',[(round(a,2),round(b,2)) for a,b in isl]==[(2.55,3.0),(3.4,4.0),(8.05,9.0)],isl)
check('clusters: islands less than 0.8 s apart are one',SL.clusters([(2.55,3.0),(3.4,4.0),(8.05,9.0)],0.8)==[(2.55,4.0),(8.05,9.0)])
# ---- dtwmatch: a repeat with a time warp and noise inside other frames
D=40; pat=unit(rng.randn(120,D))                                     # 2.4 s at 20 ms
def warp(P,r):
    idx=np.clip(np.round(np.arange(int(len(P)*r))/r).astype(int),0,len(P)-1); return P[idx]
F=np.concatenate([unit(rng.randn(100,D)),pat,unit(rng.randn(150,D)),unit(warp(pat,1.15)+0.04*rng.randn(int(120*1.15),D)),unit(rng.randn(900,D))])
m=DM.match(F,2.0,2.0+2.4,5.4,12.0,top=1)
t_true=(100+120+150)*0.02
check('dtwmatch: finds the time-warped noisy repeat of a template',bool(m) and abs(m[0]['start']-t_true)<0.25 and m[0]['cost']<0.3,m)
nl=DM.null_cost(F,2.0,4.4,[(2.0,4.4),(t_true-0.5,t_true+3.5)],[(0.0,F.shape[0]*0.02)],n=4,length=4.0)
check('dtwmatch: the null (the template against other sound) is far above a true repeat',nl is not None and nl[0]-m[0]['cost']>0.2,(nl,m))
# ---- repeat_by_example on words: a verse decoded once, its repeat not decoded
vs=[(1,2),(1,3)]; gs=list(range(VERSE_START[(1,2)],VERSE_START[(1,2)]+4))
Fm=np.concatenate([unit(rng.randn(50,D)),pat,unit(rng.randn(60,D)),unit(warp(pat,1.05)+0.03*rng.randn(int(120*1.05),D)),unit(rng.randn(900,D))])
dur=Fm.shape[0]*0.02; wa=[dict(g=g,start=1.0+0.55*i,end=1.0+0.55*i+0.5) for i,g in enumerate(gs)]          # template 1.0 .. 3.2 s
t0r=(50+120+60)*0.02; units=[(1.0,3.4),(t0r,t0r+120*1.05*0.02),(12.0,Fm.shape[0]*0.02)]
Pg=dict(CP.P_GATE);
new,rows=CP.repeat_by_example(wa,units,Fm,dur,G=Pg)
check('repeat_by_example: the undecoded repeat gets the template words',len([w for w in new if w['start']>t0r-0.3])==4 and rows and rows[0]['z']>=5,rows)
check('repeat_by_example: nothing is added when the repeat is not in the sound',len(CP.repeat_by_example(wa,[(1.0,3.4)],Fm[:150],150*0.02)[0])==4)

# ---- islands: the sweep equals the definition (a brute-force subtraction) on random input
def brute(units,spans,t0,t1,pad,ml):
    iv=[(max(a,t0),min(b,t1)) for a,b in units if b>t0 and a<t1]
    for s_,e_ in sorted(spans):
        s_-=pad; e_+=pad; new=[]
        for a,b in iv:
            if e_<=a or s_>=b: new.append((a,b)); continue
            if a<s_: new.append((a,s_))
            if b>e_: new.append((e_,b))
        iv=new
    return [(a,b) for a,b in iv if b-a>=ml]
import random
rr=random.Random(4); nbad=0
for _ in range(500):
    u=[];cur_=-1
    for a in sorted(rr.uniform(0,40) for _ in range(rr.randint(0,8))): a=max(a,cur_+0.05); b=a+rr.uniform(0.1,4); u.append((a,b)); cur_=b
    sp=[(a,a+rr.uniform(0.05,2)) for a in [rr.uniform(0,40) for _ in range(rr.randint(0,12))]]
    t0=rr.uniform(0,20); t1=t0+rr.uniform(0.5,30); pad=rr.choice([0,0.05,0.3]); ml=rr.choice([0,0.1,0.3])
    if [(round(a,6),round(b,6)) for a,b in SL.islands(u,sp,t0,t1,pad,ml)]!=[(round(a,6),round(b,6)) for a,b in brute(u,sp,t0,t1,pad,ml)]: nbad+=1
check('islands: the sweep equals the brute-force subtraction on 500 random inputs',nbad==0,nbad)
# ---- the second ear is not asked when nothing needs it
class Counter:
    n=0
    def __call__(self): Counter.n+=1; return None
g1=VERSE_START[(1,2)]; wd=[dict(g=g1+i,start=1.0+0.5*i,end=1.4+0.5*i) for i in range(4)]
Fq=unit(rng.randn(800,D)); lpq=np.log(np.full((800,len(__import__('ctcdec').VOCAB)),1.0/len(__import__('ctcdec').VOCAB),np.float32))
Counter.n=0; CP.repeat_by_example(wd,[(1.0,3.4)],Fq,16.0,ears=(lpq,Counter()))
check('repeat_by_example: no suspect stretch -> the second ear is never loaded',Counter.n==0,Counter.n)
# ---- several repeats of one phrase in one recording are all found (no repair-count limit)
rng5=np.random.RandomState(7)          # (its own generator: the test does not depend on how many numbers the checks before it drew)
gs5=list(range(VERSE_START[(1,2)],VERSE_START[(1,2)]+4)); pat5=unit(rng5.randn(120,D)); blocks=[unit(rng5.randn(30,D))]
for k in range(6): blocks+= [unit(warp(pat5,1.0+0.03*k)+0.03*rng5.randn(int(120*(1.0+0.03*k)),D)),unit(rng5.randn(40,D))]
blocks+=[unit(rng5.randn(1500,D))]          # (the rest of the recording: other sound, where the null windows are taken)
F6=np.concatenate(blocks); dur6=F6.shape[0]*0.02
# decode only the first instance; the other five are undecoded voiced stretches
t_first=30*0.02; wa6=[dict(g=g,start=t_first+0.55*i,end=t_first+0.55*i+0.5) for i,g in enumerate(gs5)]
starts=[]; t_=30*0.02
for k in range(6): starts.append(t_); t_+=int(120*(1.0+0.03*k))*0.02+40*0.02
units6=[(a,a+int(120*(1.0+0.03*k))*0.02) for k,a in enumerate(starts)]+[(t_+0.2,dur6-0.2)]
new6,rows6=CP.repeat_by_example(wa6,units6,F6,dur6,cover=[(t_+0.2,dur6-0.2)])          # (the rest of the recording is explained: words stand there)
check('repeat_by_example: five undecoded repeats of one phrase are all found',len(rows6)==5 and len(new6)==4*6,(len(rows6),len(new6)))
check('repeat_by_example: no word overlaps another one',all(a['end']<=b['start']+1e-6 for a,b in zip(new6,new6[1:])),[ (round(a['end'],2),round(b['start'],2)) for a,b in zip(new6,new6[1:]) if a['end']>b['start']+1e-6][:3])
# ---- a verse repeated right after itself, the next verse following the second instance WITHOUT a pause (114:5 into 114:6 of the 58 minute juz): the verse alone must be a template, and a template that only reaches into the edge of the stretch is still an example
rng8=np.random.RandomState(11); gA=list(range(VERSE_START[(1,2)],VERSE_START[(1,2)]+4)); gB=list(range(VERSE_START[(1,3)],VERSE_START[(1,3)]+2))
patA=unit(rng8.randn(120,D)); patB=unit(rng8.randn(60,D))
F8=np.concatenate([unit(rng8.randn(50,D)),unit(patA+0.02*rng8.randn(120,D)),unit(rng8.randn(20,D)),patA,patB,unit(rng8.randn(900,D))]); dur8=F8.shape[0]*0.02
tA2=(50+120+20)*0.02          # the second instance of the verse (decoded), the next verse straight after it (no pause)
wd8=[dict(g=g,start=tA2+0.6*i,end=tA2+0.6*i+0.55) for i,g in enumerate(gA)]+[dict(g=g,start=tA2+2.4+0.6*i,end=tA2+2.4+0.6*i+0.55) for i,g in enumerate(gB)]
tm8=CP.templates(wd8,dict(CP.P_GATE))
check('templates: the verse alone is a template although the next verse follows without a pause',any([w['g'] for w in t]==gA for t in tm8),[[WORDS[w['g']][2] for w in t] for t in tm8])
t_first=50*0.02; units8=[(t_first,t_first+120*0.02),(tA2,tA2+3.6),(14.0,dur8)]
new8,rows8=CP.repeat_by_example(wd8,units8,F8,dur8,cover=[(14.0,dur8-0.2)])
check('repeat_by_example: the first instance of a verse that is repeated at once is found with the whole verse',len([w for w in new8 if w['start']<tA2-0.3])==4 and rows8 and [WORDS[w['g']][2] for w in sorted(new8,key=lambda w:w['start'])][:4]==[1,2,3,4],[(r['words'],r['match']) for r in rows8])
tpl=[dict(g=gA[0],start=10.0,end=10.5),dict(g=gA[1],start=10.6,end=11.1)]; far=[dict(g=gA[0],start=30.0,end=30.5),dict(g=gA[1],start=30.6,end=31.1)]
picked=CP._pick_templates([tpl,far],8.0,11.0,dict(CP.P_GATE)); check('_pick_templates: a template whose middle lies in the stretch is not an example of it',all(t is not tpl for t in picked),len(picked))
edge=[dict(g=gA[0],start=10.5,end=11.0),dict(g=gA[1],start=11.1,end=12.6)]; picked=CP._pick_templates([edge,far],8.0,11.4,dict(CP.P_GATE)); check('_pick_templates: a template that only reaches into the edge of the stretch is one',any(t is edge for t in picked),len(picked))
print('\n%d checks failed'%len(bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
