"""Completion tests (round 21): pass L puts a missing word in the VOICED ISLAND of a gap (not over the pause or the held tail of its neighbour), pass Y (the opening words of a surah) and the open-edge audit of the JSON
(qjson2._audit_continuity: verse_open_start / verse_open_end).  Synthetic posteriors as in tests/test_continuity.py (every letter of a word has a spike of 0.9 at a chosen frame, blank 0.9 elsewhere); no audio.
usage: python3 tests/test_completion.py   (exit 1 on a failure)"""
import sys,os,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import numpy as np,repair as RP,probe as PB,ctcdec as C,qjson2 as QJ,complete as CP
from qtext import VERSE_START,WORDS
FR=0.02; V=len(C.VOCAB)
g=lambda s,a,w: VERSE_START[(s,a)]+w-1
def synth(T,spoken,noise=()):
    p=np.full((T,V),0.1/(V-1),np.float32); p[:,C.BLANK]=0.9; rng=np.random.RandomState(3)
    for gg,s,e in spoken:
        L=[int(t) for t in PB.word_letters(gg)]
        for j,t in enumerate(L):
            f=min(T-1,int((s+(e-s)*(j+0.5)/len(L))/FR)); p[f]=0.1/(V-1); p[f,t]=0.9
    for s,e in noise:
        for f in range(int(s/FR),int(e/FR),6): i=int(rng.randint(2,V)); p[f]=0.1/(V-1); p[f,i]=0.9
    return np.log(p/p.sum(1,keepdims=True))
word=lambda gg,s,e,src='q': dict(g=gg,start=s,end=e,src=src)
dec=lambda ws: [word(gg,s,e) for gg,s,e in ws]
fails=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(' '+info if info else ''))
    if not ok: fails.append(name)
class VF:
    def __init__(self,u): self.u=u
    def units(self,x): return self.u
    pauses=[]
# ---- pass L: the missing word stands in the island, the neighbour holds its tail, a pause lies between (clip 02 of the owner's review: 7:2:1 before 7:2:2)
S,AY=7,2; T=int(20/FR); dur=lambda gg: max(0.25,0.08*len(PB.word_letters(gg)))
w1=(g(S,AY,1),12.2,12.2+dur(g(S,AY,1)))                       # the missing word, spoken at 12.2 s
rest=[]; t=12.2+dur(g(S,AY,1))+0.1
for w in range(2,6): rest.append((g(S,AY,w),t,t+dur(g(S,AY,w)))); t+=dur(g(S,AY,w))+0.08
prev=(g(7,1,1),1.0,3.0)                                        # the previous verse's word, held until 6 s (its tail is voiced sound no word explains)
lp=synth(T,[prev,w1]+rest)
an={'vf':VF([(0.9,6.0),(12.1,t)]),'dur':20.0,'ear':None}      # voiced: the held tail 3-6 s, a pause 6-12.1 s, the island and the recitation from 12.1 s
out=RP.pass_L(an,lp,dec([prev]+rest),[],'k',None)
got=[w for w in out if w.get('src')=='L' and w['g']==w1[0]]
check('hole: the missing word is placed in the voiced island (not over the pause / the held tail)',len(got)==1 and got[0]['start']>=12.0 and got[0]['end']<=rest[0][1]+1e-6,str([(WORDS[w['g']][:3],round(w['start'],2),round(w['end'],2)) for w in out if w.get('src')=='L']))
an['vf']=VF([(0.9,6.0),(t-0.0,t+0.1)]); an['vf']=VF([(0.9,6.0),(rest[0][1]-0.1,t)])        # no island before the first recited word: nothing to place it in
out=RP.pass_L(an,synth(T,[prev]+rest),dec([prev]+rest),[],'k',None)
check('hole: no voiced island (a pause): nothing is placed',not any(w.get('src')=='L' for w in out))
# ---- pass Y: a surah opens with its first word
S2=114; dur2=lambda gg: max(0.5,0.22*len(PB.word_letters(gg)))          # a slow, melodic pace: 4.5 letters / s
sp=[(g(S2,1,1),6.0,6.5)]; t=6.6; chain=[]
for i in range(2,5): chain.append((g(S2,1,i),t,t+dur2(g(S2,1,i)))); t+=dur2(g(S2,1,i))+0.08
lp=synth(int(12/FR),sp+chain)
an={'vf':VF([(0.5,5.0),(5.98,t)]),'dur':12.0,'ear':None}
out=RP.pass_Y(an,lp,dec(chain),[],'k',None)
got=[w for w in out if w.get('src')=='open' and w['g']==g(S2,1,1)]
check('opening: word 1 of verse 1 is put in front of a chain that opens at word 2',len(got)==1 and abs(got[0]['start']-6.0)<0.3,str([(WORDS[w['g']][:3],round(w['start'],2)) for w in out if w.get('src')=='open']))
an_=dict(an); RP.pass_Y(an_,lp,dec(chain),[],'k',None); check('opening: letters the ears confirm well are not reported as inferred',not an_.get('inferred'),str(an_.get('inferred')))
_z=RP.Y_INFERRED_Z; RP.Y_INFERRED_Z=99.0; an_=dict(an); RP.pass_Y(an_,lp,dec(chain),[],'k',None); RP.Y_INFERRED_Z=_z
check('opening: letters the ears barely confirm are listed in an[inferred] (warning words_inferred)',[x[0] for x in an_.get('inferred',[])]==[g(S2,1,1)],str(an_.get('inferred')))
out=RP.pass_Y({'vf':VF([(0.5,5.0),(6.55,t)]),'dur':12.0,'ear':None},synth(int(12/FR),chain),dec(chain),[],'k',None)
check('opening: no sound in front of the chain (the clip starts there): nothing is added',not any(w.get('src')=='open' for w in out))
out=RP.pass_Y({'vf':VF([(0.5,5.0),(5.98,t)]),'dur':12.0,'ear':None},synth(int(12/FR),chain,noise=[(5.98,6.5)]),dec(chain),[],'k',None)
check('opening: other sound (not the word) in front of the chain: nothing is added',not any(w.get('src')=='open' for w in out))
mid=[(g(2,255,i),8.0+0.5*i,8.4+0.5*i) for i in range(3,6)]
out=RP.pass_Y({'vf':VF([(0.5,5.0),(6.9,12.0)]),'dur':14.0,'ear':None},synth(int(14/FR),mid),dec(mid),[],'k',None)
check('opening: a chain that opens inside a verse that is not the first of its surah is left to the other passes',not any(w.get('src')=='open' for w in out))
# ---- the open-edge audit of the JSON
def seg(s,a,w0,w1,t0,dt=0.4):
    n=w1-w0+1; return dict(type='verse',surah=s,ayah=a,word_range=[w0,w1],words=[[t0+i*dt,t0+i*dt+dt-0.05] for i in range(n)],start=t0,end=t0+n*dt)
out_=[seg(2,255,1,3,1.0),seg(2,255,6,8,10.0)]
res=QJ._audit_continuity({'vf':VF([(1.0,2.5),(4.0,6.5),(10.0,11.5)])},out_)
check('audit: a hole between two captions of a verse is reported (words_missing)',any(r['code']=='words_missing' for r in res),str([r['code'] for r in res]))
out_=[seg(2,255,3,6,5.0)]
res=QJ._audit_continuity({'vf':VF([(3.0,3.8),(5.0,7.0)])},out_)
check('audit: a verse that opens at word 3 with voiced sound in front of it is reported (verse_open_start)',any(r['code']=='verse_open_start' and r['missing'][0][2]==1 for r in res),str([(r['code'],r.get('missing')) for r in res]))
res=QJ._audit_continuity({'vf':VF([(5.0,7.0)])},out_)
check('audit: without sound in front of it the open start is not reported',not any(r['code']=='verse_open_start' for r in res))
out_=[seg(2,255,1,3,1.0),seg(2,255,4,6,2.5)]
res=QJ._audit_continuity({'vf':VF([(1.0,4.0)])},out_)
check('audit: a verse that goes on in the next caption is not an open edge',not any(r['code'] in ('verse_open_start','verse_open_end') for r in res),str([r['code'] for r in res]))
out_=[seg(2,255,1,10,1.0)]; res=QJ._audit_continuity({'vf':VF([(1.0,6.0)])},out_)
check('audit: a verse that stops at word 10 of 50 with voiced sound after it is reported (verse_open_end)',any(r['code']=='verse_open_end' for r in res),str([(r['code'],r.get('voiced_s')) for r in res]))
# a reciter steps back inside a LONG verse (48:29, 54 words): the captions that follow each other through the verse show every word, so neither edge is open, however far apart (> 30 s) the words are
out_=[seg(48,29,1,10,1.0),seg(48,29,11,25,10.0),seg(48,29,26,39,17.0),seg(48,29,37,40,40.0),seg(48,29,41,54,60.0)]
res=QJ._audit_continuity({'vf':VF([(1.0,5.0),(10.0,16.0),(17.0,22.6),(23.0,24.1),(38.6,40.0),(60.0,66.0)]),'dur':70.0},out_)
check('audit: a step back inside a verse longer than 30 s of recitation leaves no open edge',not any(r['code'] in ('verse_open_start','verse_open_end') for r in res),str([(r['code'],len(r.get('missing',[]))) for r in res]))
out_=[seg(48,29,26,39,17.0),seg(48,29,37,40,40.0),seg(3,2,1,4,50.0)]          # the same step back, but the words after it never come: the end IS open
res=QJ._audit_continuity({'vf':VF([(17.0,22.6),(23.0,24.1),(38.6,40.0),(40.0,42.0)]),'dur':70.0},out_)
check('audit: ... and a verse that really stops short is still reported',any(r['code']=='verse_open_end' for r in res),str([(r['code'],len(r.get('missing',[]))) for r in res]))
# ---- long stretches of sound that no caption explains (sound_not_captioned)
out_=[seg(2,255,1,3,1.0),seg(2,255,4,6,22.0)]
res=QJ._audit_continuity({'vf':VF([(1.0,2.2),(5.0,19.0),(22.0,23.2)]),'dur':25.0},out_)
check('audit: 14 s of voiced sound between two captions is reported (sound_not_captioned) with its time range',any(r['code']=='sound_not_captioned' and 2.0<r['from_s']<3.0 and 21.5<r['to_s']<22.5 and r['voiced_s']>=13 for r in res),str([(r['code'],r.get('from_s'),r.get('to_s'),r.get('voiced_s')) for r in res]))
res=QJ._audit_continuity({'vf':VF([(1.0,2.2),(5.0,9.0),(22.0,23.2)]),'dur':25.0},out_)
check('audit: 4 s of voiced sound inside a long gap is not reported',not any(r['code']=='sound_not_captioned' for r in res),str([r['code'] for r in res]))
res=QJ._audit_continuity({'vf':VF([(1.0,2.2),(22.0,23.2),(24.0,34.0)]),'dur':35.0},out_)
check('audit: 10 s of voiced sound after the last caption is reported',any(r['code']=='sound_not_captioned' and r['from_s']>23.0 for r in res),str([(r['code'],r.get('from_s')) for r in res]))
res=QJ._audit_continuity({'vf':VF([(1.0,2.2),(22.0,23.2)]),'dur':25.0},out_)
check('audit: a silent gap is not reported',not any(r['code']=='sound_not_captioned' for r in res),str([r['code'] for r in res]))
# ---- a silent recording is not an empty result without a word (no_sound)
class VFS:
    def __init__(self,sound): self.sound=sound
    def sound_audit(self,iv,floor_db=-50.0): return self.sound,0.0
r_=QJ._audit_sound({'vf':VFS(0.0),'dur':30.0},[]); check('audit: 30 s with no sound and no caption carries no_sound',[w['code'] for w in r_['warnings']]==['no_sound'],str(r_))
r_=QJ._audit_sound({'vf':VFS(11.0),'dur':30.0},[]); check('audit: 11 s of sound and no caption is no_recitation_found, not no_sound',[w['code'] for w in r_['warnings']]==['no_recitation_found'],str(r_))
r_=QJ._audit_sound({'vf':VFS(0.0),'dur':1.0},[]); check('audit: a recording under 2 s is not called silent (audio_very_short covers it)',r_['warnings']==[],str(r_))
print('\n%d checks failed'%len(fails) if fails else '\nall checks passed'); sys.exit(1 if fails else 0)
