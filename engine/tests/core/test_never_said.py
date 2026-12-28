"""tests/test_never_said.py - pass Z (words that were never said) and the verbatim-verse search, on synthetic acoustic output (log-probabilities that spell chosen words, 20 ms frames).
  1. a squeezed run of words that are not in the sound (the rest of a verse laid before a restart) is removed; the same words, when the sound holds them (badly timed), stay
  2. a run whose beginning IS in the sound keeps that beginning
  3. a lone stray word of another place right after an unfinished verse gives way to the verse's next word when the sound holds the next word
  4. verbatim_verses: a verse spelled by an uncovered stretch is added with word times inside it; ordinary letters, a covered stretch, a stretch spelling half a verse are not
usage: python tests/test_never_said.py"""
import sys,os
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import numpy as np; from quran_engine.core import probe as PB,ctcdec as C,repair as RP,complete as CP
from quran_engine.core.qtext import VERSE_START,WORDS
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''))
    if not ok: bad.append(name)
V=len(C.VOCAB); FR=0.02
def synth(spec,total):
    """spec: list of (start_s, end_s, word global id): the letters of the word emitted evenly over its time (blank elsewhere)"""
    n=int(total/FR); lp=np.full((n,V),np.log(1e-4),np.float32); lp[:,0]=np.log(0.98)
    for a,b,g in spec:
        L=[int(x) for x in PB.word_letters(g)]
        for i,t in enumerate(L):
            f=int((a+(b-a)*(i+0.5)/len(L))/FR)
            lp[f,:]=np.log(1e-4); lp[f,t]=np.log(0.97)
    return lp
G=lambda s,a,w: VERSE_START[(s,a)]+w-1
def W(g,a,b,src='q'): return dict(g=g,start=a,end=b,src=src)
class VF:          # the voice-flow stand-in: sound units
    def __init__(s,u): s._u=u
    def units(s,gap=0.2): return s._u
# ---- 1. 63:2: words 1..8 said, then the reciter restarts at word 1; words 9..12 invented in 0.36 s
said=[G(63,2,w) for w in range(1,9)]; spec=[]; t=0.2
for g in said: spec.append((t,t+0.8,g)); t+=0.9
restart=t+0.8
for i,w in enumerate((1,2,3,4)): spec.append((restart+0.9*i,restart+0.9*i+0.8,G(63,2,w)))
lp=synth(spec,restart+4.5)
words=[W(g,a,b) for a,b,g in spec[:8]]
ghost=[W(G(63,2,w),spec[7][1]+0.02+0.09*(w-9),spec[7][1]+0.02+0.09*(w-8),'q') for w in range(9,13)]
words+=ghost+[W(g,a,b) for a,b,g in spec[8:]]
diag=[]; out=RP.pass_Z(dict(),lp,words,diag)
check('four words squeezed before a restart that are not in the sound are removed',[WORDS[w['g']][2] for w in out]==[1,2,3,4,5,6,7,8,1,2,3,4],[WORDS[w['g']][2] for w in out])
# the same words, but the sound holds them (they were recited, only timed badly): stay
spec2=spec[:8]+[(restart-0.75+0.18*i,restart-0.75+0.18*i+0.17,G(63,2,9+i)) for i in range(4)]+spec[8:]
lp2=synth(spec2,restart+4.5); words2=[W(g,a,b) for a,b,g in spec[:8]]+[W(G(63,2,w),restart-0.75+0.09*(w-9),restart-0.75+0.09*(w-8)) for w in range(9,13)]+[W(g,a,b) for a,b,g in spec[8:]]
out2=RP.pass_Z(dict(),lp2,words2,[])
check('the same squeezed words stay when the sound holds them',len(out2)==len(words2),(len(out2),len(words2)))
# ---- 2. the beginning of the run is in the sound (word 9 said, then the break): word 9 stays
spec3=spec[:8]+[(spec[7][1]+0.05,spec[7][1]+0.45,G(63,2,9))]+spec[8:]
lp3=synth(spec3,restart+4.5); words3=[W(g,a,b) for a,b,g in spec[:8]]+[W(G(63,2,w),spec[7][1]+0.05+0.09*(w-9),spec[7][1]+0.05+0.09*(w-8)) for w in range(9,13)]+[W(g,a,b) for a,b,g in spec[8:]]
out3=RP.pass_Z(dict(),lp3,words3,[])
check('a run whose first word is in the sound keeps that word and drops the rest',[WORDS[w['g']][2] for w in out3][:10]==[1,2,3,4,5,6,7,8,9,1],[WORDS[w['g']][2] for w in out3])
# ---- 3. a lone stray: 71:9 w1..6 said, then w7 said; the word list holds 71:7:12 there
seq=[(0.2+0.9*i,1.0+0.9*i,G(71,9,i+1)) for i in range(7)]; nx=[(8.0+0.9*i,8.8+0.9*i,G(71,9,i+1)) for i in range(4)]
lp4=synth(seq+nx,12.5); words4=[W(g,a,b) for a,b,g in seq[:6]]+[W(G(71,7,12),seq[6][0],seq[6][1],'B')]+[W(g,a,b) for a,b,g in nx]
out4=RP.pass_Z(dict(),lp4,words4,[])
check('a lone stray of another verse gives way to the next word of the verse that the sound holds',WORDS[out4[6]['g']][:3]==(71,9,7),[WORDS[w['g']][:3] for w in out4])
lp5=synth(seq[:6]+[(seq[6][0],seq[6][1],G(71,7,12))]+nx,12.5); out5=RP.pass_Z(dict(),lp5,[dict(w) for w in words4],[])
check('a lone word that the sound really holds stays',WORDS[out5[6]['g']][:3]==(71,7,12),[WORDS[w['g']][:3] for w in out5])
# ---- 4. verbatim verses: 80:23 spelled in an uncovered stretch
gs=[G(80,23,w) for w in range(1,6)]; spec6=[(10.0+0.8*i,10.6+0.8*i,g) for i,g in enumerate(gs)]
lp6=synth([(1.0+0.8*i,1.6+0.8*i,G(1,2,i+1)) for i in range(4)]+spec6,16.0)
cap=[W(G(1,2,w+1),1.0+0.8*w,1.6+0.8*w) for w in range(4)]; units=[(0.9,4.3),(9.9,14.0)]
add,drop,rows=CP.verbatim_verses(cap,units,lp6)
check('a verse spelled by an uncaptioned stretch is added, words in order inside the stretch',[WORDS[w['g']][:3] for w in add]==[(80,23,w) for w in range(1,6)] and all(9.8<=w['start']<w['end']<=14.1 for w in add) and all(a['end']<=b['start']+1e-6 for a,b in zip(add,add[1:])),(rows,[(WORDS[w['g']][:3],w['start']) for w in add]))
add2,_,_=CP.verbatim_verses(cap+[W(g,10.0+0.8*i,10.6+0.8*i) for i,g in enumerate(gs)],units,lp6)
check('nothing is added when the stretch is captioned already',add2==[],add2)
half=synth(spec6[:2],16.0); add3,_,_=CP.verbatim_verses(cap,units,half)
check('nothing is added for a stretch that spells only part of a verse',add3==[],[(WORDS[w['g']][:3]) for w in add3])
rng=np.random.RandomState(3); letters=[i for i in range(1,V) if i<len(C.VOCAB)]
noise=np.full((int(16/FR),V),np.log(1e-4),np.float32); noise[:,0]=np.log(0.98)
for f in range(int(10.0/FR),int(13.8/FR),9):
    t=int(rng.choice(PB.LETTER_STREAM)); noise[f,:]=np.log(1e-4); noise[f,t]=np.log(0.97)
add4,_,_=CP.verbatim_verses(cap,units,noise)
check('nothing is added for random letters',add4==[],[(WORDS[w['g']][:3]) for w in add4])
# ---- 5. look-alikes between two runs of one surah
def run_(ids,t0): return [(t0+0.7*i,t0+0.7*i+0.6,g) for i,g in enumerate(ids)]
A_=[G(62,6,w) for w in range(1,7)]; M=[G(62,6,w) for w in range(7,13)]; B_=[G(62,6,w) for w in range(13,18)]
spec7=run_(A_,0.2)+run_(M,0.2+0.7*6)+run_(B_,0.2+0.7*12); lp7=synth(spec7,0.2+0.7*17+1.0)
foreign=[G(2,94,w) for w in range(7,14)]
w7=[W(g,a,b) for a,b,g in run_(A_,0.2)]+[W(g,a,b) for a,b,g in run_(foreign,0.2+0.7*6)][:6]+[W(g,a,b) for a,b,g in run_(B_,0.2+0.7*12)]
new7,rows7=CP.lookalikes(w7,lp7)
check('a foreign phrase between two runs of one surah gives way to the words the text expects (and the sound holds)',[WORDS[w['g']][:3] for w in new7]==[(62,6,w) for w in range(1,18)],[WORDS[w['g']][:3] for w in new7])
# an earlier pass has already taken some of the mis-read words out: they are still part of what was shown there, not 'other speech' (Round 25)
w7t=[w for w in w7 if not (WORDS[w['g']][0]==2 and w['start']>0.2+0.7*8)]; taken=[w for w in w7 if w not in w7t]
without,_=CP.lookalikes([dict(w) for w in w7t],lp7)
new7t,rows7t=CP.lookalikes([dict(w) for w in w7t],lp7,dropped=[(taken[0]['start'],taken[-1]['end'],[w['g'] for w in taken])])
check('... also when an earlier pass removed part of the foreign phrase',[WORDS[w['g']][:3] for w in new7t]==[(62,6,w) for w in range(1,18)] and len(taken)>=3 and [w['g'] for w in without]==[w['g'] for w in w7t],([WORDS[w['g']][:3] for w in new7t],len(taken),len(without)))
# the sound really holds the foreign phrase (a quotation of another verse): it stays
spec8=run_(A_,0.2)+run_(foreign[:6],0.2+0.7*6)+run_(B_,0.2+0.7*12); lp8=synth(spec8,0.2+0.7*17+1.0)
new8,rows8=CP.lookalikes([dict(w) for w in w7],lp8)
check('a phrase of another verse that the sound really holds stays',rows8==[] and len(new8)==len(w7),rows8)
# a real repeat (the reciter steps back and says words 3..6 again) is not touched
rep=A_[2:6]; spec9=run_(A_,0.2)+run_(rep,0.2+0.7*6)+run_(M,0.2+0.7*10); lp9=synth(spec9,0.2+0.7*16+1.0)
w9=[W(g,a,b) for a,b,g in spec9]
new9,rows9=CP.lookalikes(w9,lp9)
check('a step back (words just recited, said again) is never touched',rows9==[] and [w['g'] for w in new9]==[w['g'] for w in w9],rows9)
# ---- 6. adversarial cases found by an independent review (round 22): each of these once put never-said words into the captions
def speech(lp,a,b,seed=1,every=5):
    r=np.random.RandomState(seed)
    for f in range(int(a/FR),int(b/FR),every):
        t=int(r.choice(PB.LETTER_STREAM)); lp[f,:]=np.log(1e-4); lp[f,t]=np.log(0.97)
    return lp
# a short verse quoted inside a talk between two runs of one surah, with speech around it, then the recitation resumes further on
A2=[G(2,255,w) for w in range(1,7)]; q112=[G(112,1,w) for w in range(1,5)]; B2=[G(2,255,w) for w in range(17,23)]
sp1=run_(A2,0.2); t=0.2+0.7*6+0.3; s0=t; t+=6.0; sq=run_(q112,t); t+=0.7*4; s1=t; t+=6.0; sb=run_(B2,t); t+=0.7*6+1
lpq_=speech(speech(synth(sp1+sq+sb,t),s0,s0+6.0,1),s1,s1+5.8,2); wq=[W(g,a,b) for a,b,g in sp1+sq+sb]
newq,rowsq=CP.lookalikes([dict(w) for w in wq],lpq_)
check('a quotation inside a talk is never rewritten into the text the order expects',rowsq==[] and [w['g'] for w in newq]==[w['g'] for w in wq],rowsq)
# a verse recited with one word left out (first, middle, last) is never captioned whole
v=[G(59,22,i) for i in range(1,len(__import__('quran_engine.core.qtext',fromlist=['_']).Q['59']['verses'][21]['words'])+1)]
for name_,said in (('first',v[1:]),('a middle',v[:3]+v[4:]),('the last',v[:-1])):
    s_=[(2.0+0.8*i,2.7+0.8*i,g) for i,g in enumerate(said)]; lp_=synth(s_,s_[-1][1]+3)
    ad,_,_=CP.verbatim_verses([],[(1.9,s_[-1][1]+0.1)],lp_)
    check('a verse with %s word left out is not captioned whole'%name_,not any(w['g'] not in set(said) for w in ad),[WORDS[w['g']][:3] for w in ad if w['g'] not in set(said)])
# the ending of a verse said again is not another verse that reads the same (3:50 ends like 26:108)
v350=[G(3,50,i) for i in range(1,len(__import__('quran_engine.core.qtext',fromlist=['_']).Q['3']['verses'][49]['words'])+1)]
fs=[(1.0+0.8*i,1.7+0.8*i,g) for i,g in enumerate(v350)]; e1=fs[-1][1]; rp=[(e1+1.5+0.8*i,e1+2.2+0.8*i,g) for i,g in enumerate(v350[-3:])]
lp_=synth(fs+rp,rp[-1][1]+2); ad,_,_=CP.verbatim_verses([W(g,a,b) for a,b,g in fs],[(0.9,e1+0.1),(e1+1.4,rp[-1][1]+0.1)],lp_)
check('a repeated verse ending is not captioned as another verse with the same words',ad==[],[WORDS[w['g']][:3] for w in ad])
# speech between a basmala and the second verse is not the surah's spelled letters
FB=[len(__import__('quran_engine.core.qtext',fromlist=['_']).WORDS)-4+i for i in range(4)]
class VFo:
    pass
okl=True
for s_ in (2,29,36):
    bm=[(0.5+0.7*i,0.5+0.7*i+0.6,g) for i,g in enumerate(FB)]; t0_=bm[-1][1]+0.8; t1_=t0_+4.0
    chain=[G(s_,2,i) for i in range(1,len(__import__('quran_engine.core.qtext',fromlist=['_']).Q[str(s_)]['verses'][1]['words'])+1)][:5]
    cs=[(t1_+0.3+0.8*i,t1_+1.0+0.8*i,g) for i,g in enumerate(chain)]; total=cs[-1][1]+1
    lp_=speech(synth(cs,total),t0_,t1_,s_); b1=synth([(a,b,G(1,1,i+1)) for i,(a,b,_) in enumerate(bm)],total); lp_[:int(bm[-1][1]/FR)+2]=b1[:int(bm[-1][1]/FR)+2]
    words_=[W(g,a,b) for a,b,g in bm+cs]; un=[(0.45,bm[-1][1]+0.05),(t0_,t1_),(cs[0][0]-0.02,total-0.9)]
    _,rows_=CP.opening_words(words_,un,[(a,b) for a,b,g in bm],ears=(lp_,None)); okl=okl and not rows_
check('speech between a basmala and the second verse is never captioned as the opening letters',okl)
# ---- 7. follow-up review: a captioned word next to a spelled verse is never thrown out; a verse ending recited for the first time is not another verse; a second of talk is not the opening letters
from quran_engine.core.qtext import Q as Q_
verse_=lambda s,a:[G(s,a,i) for i in range(1,len(Q_[str(s)]['verses'][a-1]['words'])+1)]
def at(ids,t0,d=0.8): return [(t0+d*i,t0+d*i+d-0.1,g) for i,g in enumerate(ids)]
lost_=[]
for first,second in ((verse_(36,1),verse_(36,2)),(verse_(40,1),verse_(40,2)),(verse_(1,7)[-1:],verse_(2,2))):
    s1=at(first,1.0); e1=s1[-1][1]; s2=at(second,e1+0.15); lp_=synth(s1+s2,s2[-1][1]+2)
    ad,dr,_=CP.verbatim_verses([W(g,a,b) for a,b,g in s1],[(0.9,s2[-1][1]+0.1)],lp_); lost_+=[WORDS[w['g']][:3] for w in dr if w['g'] not in {x['g'] for x in ad}]
check('a captioned word or verse right before a spelled verse is never thrown out',lost_==[],lost_)
mis=[]
for s_,a_,n_ in ((3,50,3),(39,75,4),(10,10,4),(2,163,2),(3,21,3)):
    v_=verse_(s_,a_); hs=at(v_[:-n_],1.0); ts=at(v_[-n_:],hs[-1][1]+0.8); lp_=synth(hs+ts,ts[-1][1]+2)
    ad,_,rows_=CP.verbatim_verses([W(g,a,b) for a,b,g in hs],[(0.9,hs[-1][1]+0.1),(hs[-1][1]+0.7,ts[-1][1]+0.1)],lp_)
    mis+=[(s_,a_,r['verse']) for r in rows_ if tuple(r['verse'])!=(s_,a_)]
check('the ending of a verse recited for the first time is never captioned as another verse that reads the same',mis==[],mis)
hit_=0
for s_ in (2,29,36):
    for dur_ in (0.5,1.0):
        bm=[(0.5+0.7*i,0.5+0.7*i+0.6,g) for i,g in enumerate(FB)]; t0_=bm[-1][1]+0.5; t1_=t0_+dur_
        chain=verse_(s_,2)[:5]; cs=at(chain,t1_+0.3); total=cs[-1][1]+1
        lp_=speech(synth(cs,total),t0_,t1_,s_); b1=synth([(a,b,G(1,1,i+1)) for i,(a,b,_) in enumerate(bm)],total); lp_[:int(bm[-1][1]/FR)+2]=b1[:int(bm[-1][1]/FR)+2]
        words_=[W(g,a,b) for a,b,g in bm+cs]; _,rows_=CP.opening_words(words_,[(0.45,bm[-1][1]+0.05),(t0_,t1_),(cs[0][0]-0.02,total-0.9)],[(a,b) for a,b,g in bm],ears=(lp_,None)); hit_+=bool(rows_)
check('a second of talk between a basmala and the second verse is not the opening letters',hit_==0,hit_)
# ---- 8. third review: sound with no letters (a breath, a cough) between a basmala and the second verse is not the opening letters; the real ones (long, with the opener's own letters) are
def letters_case(s_,sound_s,letters):
    bm=[(0.5+0.7*i,0.5+0.7*i+0.6,g) for i,g in enumerate(FB)]; t0_=bm[-1][1]+0.8; t1_=t0_+sound_s
    chain=(verse_(s_,2)+verse_(s_,3))[:6]; cs=at(chain,t1_+0.3); total=cs[-1][1]+1; lp_=synth(cs,total)          # (the pace of the recitation is read from several words)
    for k,(dt,ch) in enumerate(letters): f=int((t0_+dt)/FR); lp_[f,:]=np.log(1e-4); lp_[f,ch]=np.log(0.97)
    b1=synth([(a,b,G(1,1,i+1)) for i,(a,b,_) in enumerate(bm)],total); lp_[:int(bm[-1][1]/FR)+2]=b1[:int(bm[-1][1]/FR)+2]
    words_=[W(g,a,b) for a,b,g in bm+cs]; _,rows_=CP.opening_words(words_,[(0.45,bm[-1][1]+0.05),(t0_,t1_),(cs[0][0]-0.02,total-0.9)],[(a,b) for a,b,g in bm],ears=(lp_,None)); return rows_
from quran_engine.core import probe as PB_
own36=[int(x) for x in PB_.word_letters(G(36,1,1))]
check('a breath or a hum (voiced, no letters) between a basmala and verse 2 is not captioned as the opening letters',all(not letters_case(36,L,[]) for L in (1.7,2.5,4.0)))
check('the same stretch with the opener\'s own letters at the pace of held letter names IS the opening letters',bool(letters_case(36,4.0,[(0.3,own36[0]),(1.8,own36[1])])),letters_case(36,4.0,[(0.3,own36[0]),(1.8,own36[1])]))
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
