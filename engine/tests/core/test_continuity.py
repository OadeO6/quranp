"""Continuity tests (tools/repair.py): pass L puts back the Quran words that lie between two recited words of one verse (a hole) and finishes / begins a chain at its edges when the SOUND holds the words, and leaves a
real skip, a pause and other sound alone; pass J lays a run of words that no sound supports where they stand over the free sound next to it; relabel_chains gives a twin-phrase chain the label that continues into the next
word; give_back returns the time a pass-U word took from its neighbour when that word is gone.  Synthetic posteriors (every letter of a word has a spike of 0.9 at a chosen frame, blank 0.9 elsewhere), no audio, no model.
usage: python3 tests/test_continuity.py   (exit 1 on a failure)"""
import sys,os,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import numpy as np,repair as RP,probe as PB,ctcdec as C
from qtext import VERSE_START,WORDS
FR=0.02; V=len(C.VOCAB)
g=lambda s,a,w: VERSE_START[(s,a)]+w-1
LET=[int(x) for x in PB.LETTER_STREAM]
def synth(T,spoken,noise=()):
    """(T x V) log-probs: blank 0.9; the letters of every (g,start,end) of `spoken` at evenly spaced frames inside [start,end] with 0.9; `noise` = (start,end) stretches that carry random OTHER letters (a different sound)"""
    p=np.full((T,V),0.1/(V-1),np.float32); p[:,C.BLANK]=0.9; rng=np.random.RandomState(3)
    for gg,s,e in spoken:
        L=[int(t) for t in PB.word_letters(gg)]
        for j,t in enumerate(L):
            f=min(T-1,int((s+(e-s)*(j+0.5)/len(L))/FR)); p[f]=0.1/(V-1); p[f,t]=0.9
    for s,e in noise:
        for f in range(int(s/FR),int(e/FR),3): i=int(rng.choice(LET)); p[f]=0.1/(V-1); p[f,i]=0.9          # (letters at the pace of speech, every 0.06 s)
    return np.log(p/p.sum(1,keepdims=True))
word=lambda gg,s,e,src='q': dict(g=gg,start=s,end=e,src=src)
dec=lambda ws: [word(gg,s,e) for gg,s,e in ws]
fails=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(' '+info if info else ''))
    if not ok: fails.append(name)
class VF:          # a stand-in of the voice-flow layer: the voiced units
    def __init__(self,u): self.u=u
    def units(self,x): return self.u
    pauses=[]
# --- pass L: holes ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------
S,AY=2,255; T=int(12/FR); dur=lambda gg: max(0.25,0.08*len(PB.word_letters(gg)))
t=1.0; sched=[]
for w in range(1,9): sched.append((g(S,AY,w),t,t+dur(g(S,AY,w)))); t+=dur(g(S,AY,w))+0.08
# 1. words 4-6 were not decoded but are in the sound: they come back, in order, inside the gap, at their sound
lp=synth(T,sched); out=RP.pass_L({},lp,dec([x for x in sched if WORDS[x[0]][2] not in (4,5,6)]),[],'k',None)
got={WORDS[w['g']][2]:w for w in out if w.get('src')=='L'}
check('hole of three words in the sound is filled',sorted(got)==[4,5,6],str(sorted(got)))
if sorted(got)==[4,5,6]:
    err=max(abs(got[w]['start']-x[1]) for w,x in ((WORDS[x[0]][2],x) for x in sched) if w in got)
    check('the filled words sit on their sound (start within 0.2 s)',err<0.2,f'max error {err:.2f} s')
    srt=sorted(out,key=lambda w:w['start']); check('order and no overlap',all(a['end']<=b['start']+1e-6 for a,b in zip(srt,srt[1:])))
# 2. a real skip: the reciter goes from word 3 to word 7 (no sound for 4-6, the neighbours abut): nothing is invented
sk=[x for x in sched if WORDS[x[0]][2] not in (4,5,6)]; shift=sched[6][1]-(sched[2][2]+0.05); sk=[x if WORDS[x[0]][2]<=3 else (x[0],x[1]-shift,x[2]-shift) for x in sk]
lp=synth(T,sk); out=RP.pass_L({},lp,dec(sk),[],'k',None)
check('a real skip is not filled',not any(w.get('src')=='L' for w in out),str([WORDS[w['g']][2] for w in out if w.get('src')=='L']))
# 3. the gap holds a DIFFERENT sound (other letters): the missing words are not in it, nothing is invented
sk2=[x for x in sched if WORDS[x[0]][2] not in (4,5,6)]
out=RP.pass_L({},synth(T,sk2,noise=[(sched[2][2]+0.05,sched[6][1]-0.05)]),dec(sk2),[],'k',None)
check('a gap with other sound is not filled',not any(w.get('src')=='L' for w in out),str([WORDS[w['g']][2] for w in out if w.get('src')=='L']))
# 4. a stray word of another verse in the gap is replaced by the missing words when they are the better reading
stray=word(g(S,AY+1,3),sched[3][1]+0.1,sched[3][2]-0.1,'q')
out=RP.pass_L({},synth(T,sched),dec([x for x in sched if WORDS[x[0]][2] not in (4,5)])+[stray],[],'k',None)
check('a stray of another verse in the gap gives way to the missing words',sorted(WORDS[w['g']][2] for w in out if w.get('src')=='L')==[4,5] and not any(w['g']==stray['g'] for w in out))
# --- voicing: words are never put into a pause -------------------------------------------------------------------------------------------------------------------------------------------
an8={'vf':VF([(0.0,sched[2][2]+0.02),(sched[6][1]-0.02,12.0)]),'dur':15.0,'ear':None,'ear3':None}
lp=synth(T,sched); out=RP.pass_L(dict(an8),lp,dec([x for x in sched if WORDS[x[0]][2] not in (4,5,6)]),[],'k',None)
check('words with sound-like evidence inside a PAUSE (no voiced unit) are not filled',not any(w.get('src')=='L' for w in out),str([WORDS[w['g']][2] for w in out if w.get('src')=='L']))
an9={'vf':VF([(0.0,sched[-1][2]+0.5)]),'dur':15.0,'ear':None,'ear3':None}
out=RP.pass_L(dict(an9),lp,dec([x for x in sched if WORDS[x[0]][2] not in (4,5,6)]),[],'k',None)
check('the same words are filled when the gap is voiced',sorted(WORDS[w['g']][2] for w in out if w.get('src')=='L')==[4,5,6])
# --- pass J (placement) ------------------------------------------------------------------------------------------------------------------------------------------------------------------------
an={'vf':VF([(0.0,14.0)]),'dur':15.0,'ear':None,'ear3':None}
t=0.6; true=[]
for w in range(1,10): d=dur(g(S,AY,w)); true.append((g(S,AY,w),t,t+d)); t+=d+0.3
T2=int(15/FR); lp=synth(T2,true)
# the decoder crammed words 5-9 into the first seconds (where nothing is said), the sound of them is later
cram=[x if WORDS[x[0]][2]<=4 else (x[0],true[3][2]+0.1*(WORDS[x[0]][2]-4),true[3][2]+0.1*(WORDS[x[0]][2]-3)) for x in true]
out=RP.pass_J(dict(an),lp,dec(cram),[],'k',None); pos={WORDS[w['g']][2]:w for w in out}
err=max(abs(pos[w]['start']-true[w-1][1]) for w in range(5,10)); check('words crammed where no sound is are laid on their sound',err<0.25,f'max start error {err:.2f} s')
check('the supported words before them stay',all(abs(pos[w]['start']-true[w-1][1])<1e-6 for w in range(1,5)))
out=RP.pass_J(dict(an),lp,dec(true),[],'k',None); pos={WORDS[w['g']][2]:w for w in out}
check('words that stand on their sound are not moved',all(abs(pos[w]['start']-true[w-1][1])<1e-6 for w in range(1,10)))
# --- extension at the edge of a chain (no word further on to lead into) ------------------------------------------------------------------------------------------------------------------------
S2,A2=2,2; t=0.6; sp2=[]
for w in range(1,8): d=dur(g(S2,A2,w)); sp2.append((g(S2,A2,w),t,t+d)); t+=d+0.08
T3=int(14/FR); head=[x for x in sp2 if WORDS[x[0]][2]<=3]
an2={'vf':VF([(0.5,t)]),'dur':14.0,'ear':None,'ear3':None}
out=RP.pass_L(dict(an2),synth(T3,sp2),dec(head),[],'k',None); got=sorted(WORDS[w['g']][2] for w in out if w.get('src')=='L')
check('the rest of a verse is added when its sound follows the chain',got==[4,5,6,7],str(got))
an2b={'vf':VF([(0.5,head[-1][2]+0.05)]),'dur':14.0,'ear':None,'ear3':None}          # the voiced sound ends with the chain: the reciter stopped
out=RP.pass_L(dict(an2b),synth(T3,head),dec(head),[],'k',None); check('no sound after the chain: nothing is added',not any(w.get('src')=='L' for w in out))
out=RP.pass_L(dict(an2),synth(T3,head,noise=[(sp2[3][1],sp2[6][2])]),dec(head),[],'k',None); check('other sound after the chain (speech): nothing is added',not any(w.get('src')=='L' for w in out),str([WORDS[w['g']][:3] for w in out if w.get('src')=='L']))
tail=[x for x in sp2 if WORDS[x[0]][2]>=5]; an3=dict(an2,vf=VF([(sp2[0][1]-0.1,sp2[6][2])]))
out=RP.pass_L(dict(an3),synth(T3,sp2),dec(tail),[],'k',None); got=sorted(WORDS[w['g']][2] for w in out if w.get('src')=='L')
check('the beginning of a verse is added when its sound precedes the chain',got==[1,2,3,4],str(got))
an10=dict(an2,vf=VF([(0.5,sp2[2][2]+0.02),(sp2[2][2]+0.5,t)]))          # a breath of 0.5 s after the chain: the words still come
out=RP.pass_L(dict(an10),synth(T3,sp2),dec(head),[],'k',None); got=sorted(WORDS[w['g']][2] for w in out if w.get('src')=='L')
check('a short breath (0.5 s) between the chain and the words that follow does not stop the extension',got==[4,5,6,7],str(got))
an11=dict(an2,vf=VF([(0.5,sp2[2][2]+0.02),(sp2[2][2]+1.6,t+1.6)]))          # a pause of 1.5 s right after the chain, then the sound
sp2l=[x if WORDS[x[0]][2]<=3 else (x[0],x[1]+1.5,x[2]+1.5) for x in sp2]
out=RP.pass_L(dict(an11),synth(T3,sp2l),dec(head),[],'k',None); check('a long pause (1.5 s) before the sound: the words next to the chain are not placed in the pause',not any(w.get('src')=='L' and w['start']<sp2[2][2]+1.5 for w in out),str([(WORDS[w['g']][2],round(w['start'],2)) for w in out if w.get('src')=='L']))
# review cases of the extension: unspoken final words are trimmed, a long verse is reached, a repeat that follows is not duplicated, a one-word chain grows on both sides
def spk(S_,A_,ws,t0=0.6):          # a recitation at about 8 letters / s
    t=t0; r=[]
    for w in ws: d=max(0.3,0.12*len(PB.word_letters(g(S_,A_,w)))); r.append((g(S_,A_,w),t,t+d)); t+=d+0.1
    return r
sp3=spk(3,18,range(1,17)); tend=sp3[-1][2]; T4=int((tend+4)/FR); an4={'vf':VF([(0.5,tend+3.0)]),'dur':tend+4,'ear':None,'ear3':None}   # the voiced sound goes on 3 s after the last spoken word
out=RP.pass_L(dict(an4),synth(T4,sp3),dec(sp3[:3]),[],'k',None); got=sorted(WORDS[w['g']][2] for w in out if w.get('src')=='L')
check('words nobody recited at the end of a verse are not added (spoken 1-16 of 3:18, voiced sound after)',got and max(got)<=16 and got[:1]==[4],str(got))
sp5=spk(2,255,range(1,13)); T5=int((sp5[-1][2]+3)/FR); an5={'vf':VF([(0.5,sp5[-1][2]+1.0)]),'dur':sp5[-1][2]+3,'ear':None,'ear3':None}
out=RP.pass_L(dict(an5),synth(T5,sp5),dec(sp5[:3]),[],'k',None); got=sorted(WORDS[w['g']][2] for w in out if w.get('src')=='L')
check('a verse of 50 words is continued (2:255 spoken 1-12)',got==list(range(4,13)),str(got))
sp6=spk(3,18,range(1,6)); rep6=[(g(3,18,4),sp6[-1][2]+1.6,sp6[-1][2]+2.4),(g(3,18,5),sp6[-1][2]+2.5,sp6[-1][2]+3.2)]; T6=int((sp6[-1][2]+5)/FR)
an6={'vf':VF([(0.5,sp6[-1][2]+4.0)]),'dur':sp6[-1][2]+5,'ear':None,'ear3':None}
out=RP.pass_L(dict(an6),synth(T6,sp6[:3]+rep6),dec(sp6[:3]+rep6),[],'k',None); gs=[w['g'] for w in out]
check('a repeat of the next words that follows is not added again',not any(w.get('src')=='L' for w in out),str(sorted(WORDS[x][2] for x in gs)))
sp7=spk(59,22,range(1,14)); T7=int((sp7[-1][2]+2)/FR); an7={'vf':VF([(0.5,sp7[-1][2]+1.0)]),'dur':sp7[-1][2]+2,'ear':None,'ear3':None}
out=RP.pass_L(dict(an7),synth(T7,sp7),dec([x for x in sp7 if WORDS[x[0]][2]==5]),[],'k',None); got=sorted(WORDS[w['g']][2] for w in out if WORDS[w['g']][1]==22)
check('a one-word chain grows on both sides (59:22 spoken 1-13, decoded 5)',got==list(range(1,14)),str(got))
# --- relabel_chains -------------------------------------------------------------------------------------------------------------------------------------------------------------------------
ws=[dict(g=g(2,267,w),start=0.2+0.9*w,end=0.9+0.9*w) for w in range(1,5)]+[dict(g=g(2,254,5),start=5.0,end=5.8)]
n=RP.relabel_chains(ws); check('twin-phrase chain takes the label that continues into the next word',n==1 and [WORDS[w['g']][:3] for w in ws]==[(2,254,1),(2,254,2),(2,254,3),(2,254,4),(2,254,5)],str([WORDS[w['g']][:3] for w in ws]))
ws=[dict(g=g(2,267,w),start=0.2+0.9*w,end=0.9+0.9*w) for w in range(1,5)]+[dict(g=g(2,267,5),start=5.0,end=5.8)]
check('a chain that really continues is not touched',RP.relabel_chains(ws)==0)
ws=[dict(g=g(2,267,w),start=0.2+0.9*w,end=0.9+0.9*w) for w in range(1,6)]+[dict(g=g(2,254,6),start=7.3,end=8.0)]
n=RP.relabel_chains(ws); check('a misread last word of the chain stays a stray (the first four words are relabelled)',n==1 and [WORDS[w['g']][:3] for w in ws[:5]]==[(2,254,1),(2,254,2),(2,254,3),(2,254,4),(2,267,5)],str([WORDS[w['g']][:3] for w in ws]))
ws=[dict(g=g(2,74,32),start=1.0,end=1.5),dict(g=g(2,74,35),start=3.0,end=3.6)]
check('a lone word before a hole of its own verse is never relabelled inside the verse',RP.relabel_chains(ws)==0 and WORDS[ws[0]['g']][:3]==(2,74,32))
# --- give_back ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
donor=dict(g=g(S,AY,5),start=1.0,end=1.8); out=[donor]; RP._u_take(out,donor,'head',[(g(S,AY,4),1.0,1.4)],(1.4,1.8))
check('pass U took time from its neighbour',donor['start']==1.4)
out=[w for w in out if w is donor]; RP.give_back(out); check('the time returns when the added word is gone',abs(donor['start']-1.0)<1e-6,f"start {donor['start']}")
donor=dict(g=g(S,AY,5),start=1.0,end=1.8); out=[donor]; RP._u_take(out,donor,'head',[(g(S,AY,4),1.0,1.4)],(1.4,1.8)); RP.give_back(out)
check('the time stays taken while the added word is there',abs(donor['start']-1.4)<1e-6)
print('FAILED: '+', '.join(fails) if fails else 'all continuity tests passed'); sys.exit(1 if fails else 0)
