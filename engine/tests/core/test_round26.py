"""tests/test_round26.py - the system-level fixes of Round 26 (tester note 11), on synthetic input, no model loaded.
  1. pass Z's audit of absent words that a held vowel or a removed run gives away (leave-one-out likelihood, worst first); the same word when the sound holds it stays; a word that Whisper added stays
  2. steady notes: a held vowel (flat pitch, periodic) is found; a glide, speech with dips and noise are not
  3. sound twins: verses that differ only in a letter that is not pronounced (27:81 / 30:53) are twins; short verses and exact twins are unchanged
  4. the surah prior: one coherent passage with scattered noise decoded as other surahs keeps its prior; two real passages do not get one
  5. the rescue never moves a decoded word, and needs ROOM for the words it adds between two decoded ones
usage: python tests/test_round26.py"""
import sys,os,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import numpy as np,probe as PB,ctcdec as C,repair as RP,analysis2 as A2,tail as TL,twins as TW
from qtext import VERSE_START,WORDS
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''))
    if not ok: bad.append(name)
V=len(C.VOCAB); FR=0.02; G=lambda s,a,w: VERSE_START[(s,a)]+w-1
def synth(spec,total):          # (a trained model is sharp: a letter it does not hear costs far more than 1e-4)
    n=int(total/FR); lp=np.full((n,V),np.log(1e-8),np.float32); lp[:,0]=np.log(0.98)
    for a,b,g in spec:
        L=[int(x) for x in PB.word_letters(g)]
        for i,t in enumerate(L):
            f=int((a+(b-a)*(i+0.5)/len(L))/FR); lp[f,:]=np.log(1e-8); lp[f,t]=np.log(0.97)
    return lp
W=lambda g,a,b,src='q': dict(g=g,start=a,end=b,src=src)
# ---- 1. absent words that a held vowel or a removed run gives away
said=[G(63,2,w) for w in range(1,13)]; spec=[]; t=0.2
for g in said: spec.append((t,t+0.8,g)); t+=0.9
total=t+1.0
ghost=G(63,2,4)          # the sound holds all words but 4 (5 letters, laid at 2.9 - 3.7 s over blank sound)
spec_b=[x for x in spec if x[2]!=ghost]; lp=synth(spec_b,total); words=[W(g,a,b) for a,b,g in spec]
def feats_note(a,b):          # a held vowel (flat pitch, periodic) from a to b seconds, speech-like modulation elsewhere
    n=int(total*100); f0=np.zeros(n,np.float32); per=np.full(n,0.3,np.float32); f0[int(a*100):int(b*100)]=150.0; per[int(a*100):int(b*100)]=1.0; return dict(f0=f0,per=per)
an_note=dict(feats=feats_note(2.4,3.9))          # (the note was running before the ghost began at 2.9 s)
out=RP.pass_Z(dict(an_note),lp,[dict(w) for w in words],[])
check('a word of normal length that the sound does not hold and that lies inside one held vowel goes',ghost not in [w['g'] for w in out] and len(out)==len(words)-1,[WORDS[w['g']][2] for w in out])
out=RP.pass_Z(dict(),lp,[dict(w) for w in words],[])
check('  ... without a reason (no held vowel, no removed neighbour) the likelihood alone removes nothing (it would take 84 true words for 12 absent ones)',len(out)==len(words),[WORDS[w['g']][2] for w in out])
out=RP.pass_Z(dict(an_note),synth(spec,total),[dict(w) for w in words],[])
check('  ... the same word, when the sound holds it, stays even inside a held vowel',len(out)==len(words),len(out))
wh=[dict(w,src='W') if w['g']==ghost else dict(w) for w in words]; out=RP.pass_Z(dict(an_note),lp,wh,[])
check('  ... a word that Whisper added because it heard it stays (independent evidence)',ghost in [w['g'] for w in out])
out=RP.pass_Z(dict(feats=feats_note(2.95,3.9)),lp,[dict(w) for w in words],[])
check('  ... a word whose own long vowel IS the note (the note begins with it) is not taken for the held vowel of the word before',ghost in [w['g'] for w in out],[WORDS[w['g']][2] for w in out])
NS=dict(RP.NEVER_SAID,fringe_pl=0)
out=RP.pass_Z(dict(an_note),lp,[dict(w) for w in words],[],G=NS)
check('  ... with the audit switched off the word stays (the audit is what removes it)',ghost in [w['g'] for w in out])
# the fringe of a removed run: 63:2 words 1-8 said, then 9-11 squeezed into 0.3 s (never said), and word 12 laid a little less squeezed (0.09 s per letter) behind them
said2=[G(63,2,w) for w in range(1,9)]; sp2=[]; t=0.2
for g in said2: sp2.append((t,t+0.8,g)); t+=0.9
nl=lambda w: len(PB.word_letters(G(63,2,w))); tg=sp2[-1][1]+0.02
ghosts=[W(G(63,2,9),tg,tg+0.1),W(G(63,2,10),tg+0.1,tg+0.2),W(G(63,2,11),tg+0.2,tg+0.3),W(G(63,2,12),tg+0.3,tg+0.3+0.09*nl(12))]
after=[(tg+1.5,tg+2.3,G(63,3,1)),(tg+2.5,tg+3.3,G(63,3,2)),(tg+3.5,tg+4.3,G(63,3,3))]
lp2=synth(sp2+after,tg+6.0); w2=[W(g,a,b) for a,b,g in sp2]+ghosts+[W(g,a,b) for a,b,g in after]
out=RP.pass_Z(dict(),lp2,[dict(w) for w in w2],[]); l2=[(WORDS[w['g']][1],WORDS[w['g']][2]) for w in out]
check('squeezed words that were never said go, and so does the one at the edge of the run that is squeezed a little less',all(x not in l2 for x in ((2,9),(2,10),(2,11),(2,12))) and len(out)==len(w2)-4,l2)
out=RP.pass_Z(dict(),lp2,[dict(w) for w in w2 if not (WORDS[w['g']][:2]==(63,2) and WORDS[w['g']][2] in (9,10,11))],[])
check('  ... that edge word alone (no run was removed beside it) is left to the other passes',(2,12) in [(WORDS[w['g']][1],WORDS[w['g']][2]) for w in out])
# ---- 2. steady notes
n=500; f0=np.full(n,150.0,np.float32); per=np.ones(n,np.float32)
notes=TL.steady_notes(f0,per); check('a flat, periodic stretch of 5 s is a steady note',len(notes)==1 and abs(notes[0][0])<0.02 and notes[0][1]>4.9,notes)
glide=np.linspace(160,130,n).astype(np.float32); check('a glide of 4 semitones in 5 s is not steady',all(b-a<1.6 for a,b in TL.steady_notes(glide,per)),TL.steady_notes(glide,per))
dips=per.copy(); dips[::40]=0.2; check('periodicity dips every 0.4 s (syllables) are no note',TL.steady_notes(f0,dips)==[],TL.steady_notes(f0,dips))
check('0.8 s of flat pitch is too short',TL.steady_notes(f0[:80],per[:80])==[])
an=dict(feats=dict(f0=np.concatenate([np.full(100,170.0),np.full(150,152.0),np.full(100,165.0)]).astype(np.float32),per=np.ones(350,np.float32)))
check('the note that follows a word is its end: steady_end gives the note\'s end, a_end when none follows',abs(TL.steady_end(an,1.2,3.4)-2.5)<0.05 and TL.steady_end(an,0.2,0.9)==0.2,(TL.steady_end(an,1.2,3.4),TL.steady_end(an,0.2,0.9)))
# ---- 3. sound twins
check('27:81 and 30:53 (they differ in an unpronounced ya) are twins',(30,53) in TW.TWINS.get((27,81),[]) and (27,81) in TW.TWINS.get((30,53),[]))
check('an exact twin pair is still one (3:89 / 24:5)',(24,5) in TW.TWINS.get((3,89),[]),TW.TWINS.get((3,89)))
check('a short verse that differs in a weak letter is not made a twin',(112,1) not in TW.TWINS and (103,1) not in TW.TWINS)
# ---- 4. the surah prior
def spans(runs):
    out=[]
    for sur,ay,w0,n,t0 in runs: out.append(dict(words=[dict(g=G(sur,ay,w0)+i,start=t0+0.5*i,end=t0+0.5*i+0.4) for i in range(n)]))
    return dict(spans=out)
noisy=spans([(35,2,1,8,10),(35,11,1,8,60),(35,12,1,8,100),(35,25,1,8,200),(35,31,1,8,300),(35,37,1,8,400),(35,38,1,8,450),(35,39,1,8,500),(35,44,1,8,900)]+[(s,5,1,6,50+40*i) for i,s in enumerate((24,2,13,5,18,30,12,16))])
d=A2.prior_dominance(noisy); check('(setup) the noisy recording has a dominant surah under the share bar',d[0]==35 and d[1]<A2.PRIOR_SHARE,d[:2])
check('the coherence of its decode is one passage: 35 far ahead of every other surah',A2.coherent_words(noisy)[35]>=60 and max(v for k,v in A2.coherent_words(noisy).items() if k!=35)<=8,A2.coherent_words(noisy))
pv=A2.surah_prior_verses(noisy,1100.0); check('a dominant surah under the share bar that forms one passage keeps its prior (verses of 35)',pv is not None and all(s==35 for s,a in pv) and (35,16) in pv,pv and pv[:3])
from qtext import Q
def pas(sur,n=2,w=8,t0=0.0,gap=20.0):
    """a coherent passage: n consecutive verses of surah `sur`, each with >= w words, the first w words of each"""
    for a in range(1,len(Q[str(sur)]['verses'])-n):
        if all(len(Q[str(sur)]['verses'][a-1+i]['words'])>=w for i in range(n)): return [(sur,a+i,1,w,t0+gap*i) for i in range(n)]
two=spans(pas(65,3,8,10)+pas(2,3,8,100))
check('two surahs that are both recited get no prior',A2.surah_prior_verses(two,200.0) is None,A2.coherent_words(two))
one=spans([(35,a,1,10,10+20*a) for a in range(1,8)]); check('a recording that is one surah (share over the bar) keeps its prior',A2.surah_prior_verses(one,200.0) is not None)
host=pas(25,4,10,10)+pas(26,2,8,200)+pas(30,2,8,300)+pas(24,2,8,400)
check('a host surah and other surahs that are passages of their own (0.4 of it each) get no prior',A2.surah_prior_verses(spans(host),500.0) is None,A2.coherent_words(spans(host)))
scrap=pas(25,4,10,10)+[(27,5,1,12,200),(51,3,1,9,250),(26,10,1,6,300),(30,9,1,6,350)]
check('the same host with single verses of other surahs scattered through it (quotes, noise) keeps its prior',A2.surah_prior_verses(spans(scrap),500.0) is not None,A2.coherent_words(spans(scrap)))
# ---- 5. the rescue
ws=[dict(g=g,start=s,end=e) for g,s,e in ((10,1.0,1.5),(11,1.5,2.0),(12,2.0,2.5))]
check('a rescue that leaves the decoded words where they are is kept',A2.rescue_keeps(ws,[dict(g=11,start=1.6,end=2.1)]))
check('a rescue that gives a decoded word another place is refused (the words 15-20 relabelled 12-17)',not A2.rescue_keeps(ws,[dict(g=11,start=4.0,end=4.5)]))
check('a decoded word the alignment does not have is no reason to refuse it',A2.rescue_keeps(ws,[dict(g=99,start=5.0,end=5.5)]))
class VF:
    def __init__(self,u): self.u=u
    def units(self,x): return self.u
mk=lambda g0,s,e: dict(g=g0,start=s,end=e)
rs=[mk(G(66,3,18),1.0,1.5),mk(G(66,3,19),1.6,1.9),mk(G(66,3,20),1.9,2.2),mk(G(66,3,21),2.2,2.5),mk(G(66,3,22),2.6,3.0)]
dec=[rs[0],rs[4]]; run=[1,2,3]
check('three words squeezed into 0.5 s of sound between two decoded words have no room',not A2.rescue_room(dict(vf=VF([(0.5,5.0)])),[dict(r) for r in rs],run,[dict(rs[0]),dict(rs[4],start=1.9,end=2.3)]))
check('the same words with 2.5 s of voiced sound between the neighbours have room',A2.rescue_room(dict(vf=VF([(0.5,6.0)])),[dict(r) for r in rs],run,[dict(rs[0]),dict(rs[4],start=4.0,end=4.4)]))
check('a pause between the neighbours (no voiced sound) is no room',not A2.rescue_room(dict(vf=VF([(0.5,1.6),(3.9,6.0)])),[dict(r) for r in rs],run,[dict(rs[0]),dict(rs[4],start=4.0,end=4.4)]))
# ---- 6. the formula and the letter opener are asked of BOTH readers
import fuzzy as FZ
BASM='بِسْمِ ٱللَّهِ ٱلرَّحْمَـٰنِ ٱلرَّحِيمِ'; lp0=np.full((300,V),np.log(1e-8),np.float32); lp0[:,0]=np.log(0.98)
saved=(RP.unit_text,RP.second_unit_text)
RP.unit_text=lambda k,wav,a,b: 'إِذْ إِلَهٌ رَحْمَانِ الرَّحِيمِ'          # Whisper in a noisy hall
RP.second_unit_text=lambda k,wav,a,b: BASM
fw,uu=RP._formula_by_whisper('k','w',lp0,[(0.3,5.3)],'basmala',[])
check('a basmala that only the second model writes is a basmala',fw is not None and len(fw)==4,fw)
RP.second_unit_text=lambda k,wav,a,b: None
fw,uu=RP._formula_by_whisper('k','w',lp0,[(0.3,5.3)],'basmala',[])
check('  ... and what neither writes is not',fw is None)
RP.unit_text=lambda k,wav,a,b: BASM; RP.second_unit_text=lambda k,wav,a,b: 'garbage garbage'
fw,uu=RP._formula_by_whisper('k','w',lp0,[(0.3,5.3)],'basmala',[]); check('  ... Whisper alone still does it',fw is not None)
tgt=VERSE_START[(30,1)]
RP.unit_text=lambda k,wav,a,b: 'يس'; RP.second_unit_text=lambda k,wav,a,b: 'الم'
check('the letter names of 30:1 written by the second model are the opener',RP._letters_by_readers('k','w',6.0,14.0,tgt))
RP.second_unit_text=lambda k,wav,a,b: 'سِلارٓمٓ'
check('  ... other letters are not',not RP._letters_by_readers('k','w',6.0,14.0,tgt))
RP.unit_text,RP.second_unit_text=saved
# ---- 7. several words laid by structure alone (an interpolated bridge) need a reader
class VFU:
    def __init__(self,u): self.u=u
    def units(self,x): return self.u
    def first_pause_after(self,t,d): return None
    def last_pause_before(self,t,d): return None
    def pause_at(self,t): return None
    def pauses_in(self,a,b,d=0.25): return []
    pauses=[]
def bridge(missing,surplus):
    ids=list(range(1,13)); keep=[w for w in ids if w not in missing]; spec=[]; t=1.0
    ta=[(1.0+0.9*i,1.0+0.9*i+0.8,G(63,2,w)) for i,w in enumerate([w for w in keep if w<min(missing)])]; tb=[(7.0+0.9*i,7.0+0.9*i+0.8,G(63,2,w)) for i,w in enumerate([w for w in keep if w>max(missing)])]
    lpb=synth(ta+tb,15.0); wds=[W(g,a,b) for a,b,g in ta+tb]; saved=RP.reader_surplus; RP.reader_surplus=lambda *a_,**k_: surplus
    try: out=RP.pass_E({'vf':VFU([(0.5,14.0)]),'dur':15.0},lpb,wds,[],k='k',wav='w')
    finally: RP.reader_surplus=saved
    return sorted(WORDS[w['g']][2] for w in out if w.get('src')=='E')
check('four words between two chains, nothing in the log-probabilities and no reader that writes any of them: not bridged',bridge([5,6,7,8],0.0)==[],bridge([5,6,7,8],0.0))
check('  ... a reader that writes a part of them: bridged (the structure was right)',bridge([5,6,7,8],0.6)==[5,6,7,8],bridge([5,6,7,8],0.6))
check('  ... two words are not asked of the readers (a short word between two chains is the usual case)',bridge([5,6],0.0)==[5,6],bridge([5,6],0.0))
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
