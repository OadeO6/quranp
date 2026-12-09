"""tests/test_realign.py - tools/realign.py: the verse realignment with skips (Round 26), on synthetic acoustic output (every letter of a word has a spike of 0.97 at a chosen frame, blank 0.98 elsewhere, no model).
  1. a word of a verse that sounds like another word of the same verse takes the other's label, a short word is read for the start of a longer one, a word at the join is left out: the realignment gives the reading the sound holds
  2. a recitation without a jump has no cluster and is not touched; neither is a repeat the reciter really made (the monotone reading cannot beat it), nor a cluster that holds a word with independent evidence
  3. a word the sound does not hold goes; a word that every clip reader writes stays; a word that Whisper added stays
usage: python tests/test_realign.py"""
import sys,os,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import numpy as np,probe as PB,ctcdec as C,realign as RA
from qtext import VERSE_START,WORDS
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''))
    if not ok: bad.append(name)
V=len(C.VOCAB); FR=0.02; g=lambda w: VERSE_START[(39,45)]+w-1
def synth(spec,total):
    n=int(total/FR); lp=np.full((n,V),np.log(1e-8),np.float32); lp[:,0]=np.log(0.98)
    for a,b,gg in spec:
        L=[int(x) for x in PB.word_letters(gg)]
        for i,t in enumerate(L):
            f=int((a+(b-a)*(i+0.5)/len(L))/FR); lp[f,:]=np.log(1e-8); lp[f,t]=np.log(0.97)
    return lp
W=lambda gg,a,b,src='q': dict(g=gg,start=a,end=b,src=src)
labels=lambda out: [WORDS[w['g']][2] for w in sorted(out,key=lambda w:w['start'])]
# the sound: words 5, 6, 7, then the reciter jumps to 11, 12, 13, 14, 15, 16 (39:45: 11-13 sound like 1, 2, 7)
true=[5,6,7,11,12,13,14,15,16]; spec=[]; t=1.0
for w in true: spec.append((t,t+0.8,g(w))); t+=1.0
lp=synth(spec,t+1.0)
# ---- 1. the decode's reading: word 12 labelled 2, word 13 labelled 8 ('la' for the start of 'alladhina'), word 11 left out
dec=[W(g(5),1.0,1.8),W(g(6),2.0,2.8),W(g(7),3.0,3.8),W(g(2),5.0,5.8),W(g(8),6.0,6.8),W(g(14),7.0,7.8),W(g(15),8.0,8.8),W(g(16),9.0,9.8)]
diag=[]; out=RA.pass_realign({},lp,[dict(w) for w in dec],diag)
check('a twin word and a short word read for a longer one are given the labels the sound holds',labels(out)==[5,6,7,11,12,13,14,15,16],labels(out))
check('  ... the anchors (the decoded words at the ends) keep their place',all(abs(w['start']-s)<0.3 for w,s in zip(sorted(out,key=lambda w:w['start']),[1.0,2.0,3.0]+[4.0,5.0,6.0,7.0,8.0,9.0])),[round(w['start'],2) for w in sorted(out,key=lambda w:w['start'])])
check('  ... and the pass says what it did (diag p=RA)',len(diag)==1 and diag[0]['p']=='RA' and diag[0]['gain']>=RA.ADOPT,diag)
# ---- 2. nothing to do
clean=[W(g(w),1.0+(i),1.8+i) for i,w in enumerate((5,6,7,8,9,10,11))]; lpc=synth([(w['start'],w['end'],w['g']) for w in clean],9.0)
check('a recitation without a jump has no cluster: untouched',RA.pass_realign({},lpc,[dict(w) for w in clean],[])==[dict(w) for w in clean] or labels(RA.pass_realign({},lpc,[dict(w) for w in clean],[]))==[5,6,7,8,9,10,11])
rep=[(5,1.0),(6,2.0),(7,3.0),(6,4.2),(7,5.2),(8,6.2),(9,7.2)]; sp=[(t,t+0.8,g(w)) for w,t in rep]; lpr=synth(sp,9.0); dr=[W(g(w),t,t+0.8) for w,t in rep]
check('a repeat that the main model spells is the reciter\'s: untouched (a monotone reading cannot beat it)',labels(RA.pass_realign({},lpr,[dict(w) for w in dr],[]))==[5,6,7,6,7,8,9],labels(RA.pass_realign({},lpr,[dict(w) for w in dr],[])))
lpr3=synth([(1.0,1.8,g(5)),(2.0,2.8,g(6)),(3.0,3.8,g(7)),(4.2,5.0,g(8)),(5.2,6.0,g(9))],8.0)          # the degraded recording does not spell the second copy of 6-7-8-9 (it is the reciter's repeat)
dr3=[W(g(5),1.0,1.8),W(g(6),2.0,2.8),W(g(7),3.0,3.8),W(g(6),4.2,5.0),W(g(7),5.2,6.0),W(g(8),6.2,7.0),W(g(9),7.2,8.0)]
check('a repeated run (a step back that goes on) is no cluster, even when the log-probabilities do not hear the second copy',labels(RA.pass_realign({},lpr3,[dict(w) for w in dr3],[]))==[5,6,7,6,7,8,9],labels(RA.pass_realign({},lpr3,[dict(w) for w in dr3],[])))
dr2=[dict(w,src='rep') if i in (3,4) else dict(w) for i,w in enumerate(dr)]; lpr2=synth([x for i,x in enumerate(sp) if i not in (3,4)],9.0)
check('a cluster that holds a repeat added by example (the repeat pass) is not this pass\'s to judge',labels(RA.pass_realign({},lpr2,dr2,[]))==[5,6,7,6,7,8,9])
dw=[dict(w,src='W') if WORDS[w['g']][2]==2 else dict(w) for w in dec]
check('a word that Whisper added because it heard it stays (the cluster is left alone)',2 in labels(RA.pass_realign({},lp,dw,[])))
# ---- 3. a word the sound does not hold
ghost=[W(g(5),1.0,1.8),W(g(6),2.0,2.8),W(g(7),3.0,3.8),W(g(9),4.0,4.8),W(g(11),5.0,5.8),W(g(12),6.0,6.8),W(g(13),7.0,7.8),W(g(14),8.0,8.8)]
lpg=synth([(1.0,1.8,g(5)),(2.0,2.8,g(6)),(3.0,3.8,g(7)),(5.0,5.8,g(11)),(6.0,6.8,g(12)),(7.0,7.8,g(13)),(8.0,8.8,g(14))],10.0)
out=RA.pass_realign({},lpg,[dict(w) for w in ghost],[]); check('a word the sound does not hold, between words that it does, goes',labels(out)==[5,6,7,11,12,13,14],labels(out))
out=RA.pass_realign({},lpg,[dict(w) for w in ghost],[],src=('k','wav'),readers=lambda a,b,gs,gone: True); check('  ... unless every clip reader writes it',9 in labels(out))
out=RA.pass_realign({},lpg,[dict(w) for w in ghost],[],src=('k','wav'),readers=lambda a,b,gs,gone: False); check('  ... and goes when they do not',9 not in labels(out))
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
