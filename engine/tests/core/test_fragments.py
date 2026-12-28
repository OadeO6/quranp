"""tests/test_fragments.py - repair.pass_fragments: an isolated fragment of a verse must prove every word (docs/ISSUES.md Round 22).
Found by QAB witr-muawwidhat (a prayer phrase 'bi-rahmatika ya arhama r-rahimin' laid over 7:151 w8-11 by passes W / G: F1 1.000 -> 0.964), on synthetic acoustic output (log-probabilities that spell chosen words):
  1. a 4 word fragment of 7:151 alone in the recording with a word that is not in the sound is removed; the same fragment with every word in the sound stays
  2. the WHOLE verse stays even when a word of it is weak
  3. a fragment that has a neighbour of its surah within 20 s (the recitation goes on around it) is never judged
  4. a fragment at the beginning or the end of the recording (a clip cut inside a verse) is never judged
  5. a fragment with no sound under it is removed
usage: python tests/test_fragments.py"""
import sys,os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import numpy as np,probe as PB,ctcdec as C,repair as RP
from qtext import VERSE_START,WORDS,Q
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''))
    if not ok: bad.append(name)
V=len(C.VOCAB); FR=0.02
def synth(spec,total):
    n=int(total/FR); lp=np.full((n,V),np.log(1e-4),np.float32); lp[:,0]=np.log(0.98)
    for a,b,g in spec:
        L=[int(x) for x in PB.word_letters(g)]
        for i,t in enumerate(L):
            f=int((a+(b-a)*(i+0.5)/len(L))/FR); lp[f,:]=np.log(1e-4); lp[f,t]=np.log(0.97)
    return lp
G=lambda s,a,w: VERSE_START[(s,a)]+w-1
def W(g,a,b,src='W'): return dict(g=g,start=a,end=b,src=src)
def run(words,lp,dur):
    return RP.pass_fragments(dict(dur=dur),lp,[dict(w) for w in words],[])
assert len(Q['7']['verses'][150]['words'])==11
t0=20.0; spec=[(t0+1.0*i,t0+0.9+1.0*i,G(7,151,8+i)) for i in range(4)]; words=[W(g,a,b) for a,b,g in spec]; DUR=60.0
# 1. nothing where w9 stands (the prayer says 'ya', a short sound that is not the verse's 'wa anta')
lp1=synth([spec[0],spec[2],spec[3]],DUR); out=run(words,lp1,DUR); check('a fragment with a word that is not in the sound is removed (7:151 w8-11, nothing where w9 stands)',len(out)==0,[WORDS[w['g']][:3] for w in out])
lp2=synth(spec,DUR); out=run(words,lp2,DUR); check('the same fragment with every word in the sound stays',len(out)==4,len(out))
# 2. the whole verse
spec3=[(5.0+0.9*i,5.0+0.9*i+0.8,G(7,151,1+i)) for i in range(11)]; lp3=synth([x for i,x in enumerate(spec3) if i!=8],DUR); w3=[W(g,a,b) for a,b,g in spec3]
out=run(w3,lp3,DUR); check('a whole verse stays whatever its words',len(out)==11,len(out))
# 3. a neighbour of the surah within 20 s: the verse before (7:150, a whole short verse stands in as one word caption) 10 s earlier
nb=[W(G(7,150,3),t0-10.0,t0-9.2,'q')]; out=run(nb+words,lp1,DUR); check('a fragment next to a caption of its surah (within 20 s) is not judged',len(out)==5,len(out))
nb2=[W(G(7,150,3),t0-40.0,t0-39.2,'q')]; out=run(nb2+words,lp1,DUR); check('a neighbour 40 s away does not protect it',len(out)==1,len(out))
# 4. clip edges
spec4=[(0.2+1.0*i,1.1+1.0*i,G(7,151,8+i)) for i in range(4)]; w4=[W(g,a,b) for a,b,g in spec4]; lp4=synth([spec4[0],spec4[2],spec4[3]],DUR); out=run(w4,lp4,DUR); check('a fragment at the beginning of the recording is not judged',len(out)==4,len(out))
spec5=[(DUR-4.6+1.0*i,DUR-3.7+1.0*i,G(7,151,8+i)) for i in range(4)]; w5=[W(g,a,b) for a,b,g in spec5]; lp5=synth([spec5[0],spec5[2],spec5[3]],DUR); out=run(w5,lp5,DUR); check('a fragment at the end of the recording is not judged',len(out)==4,len(out))
# 5. silence
out=run(words,synth([],DUR),DUR); check('a fragment with no sound under it is removed',len(out)==0,len(out))
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
