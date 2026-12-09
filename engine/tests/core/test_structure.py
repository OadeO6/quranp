"""Structural fill tests (tools/repair.py pass_L, round 23): words that the text and the sound's room demand are put back when no acoustic model hears them.
A reciter does not leave words out of a verse: two captioned words of one verse with words missing between them, voiced sound between them that no caption explains, and room for the words at the pace of the
recitation mean that the ears missed them (a cough, a pop, reverb) - not that the reciter skipped them (a skipped word leaves no room).  The same for the rest of a verse that stops and the beginning of a verse that
opens late.  Refused: no voiced sound (a pause), much more or much less sound than the words need, sound the ears read as OTHER letters (speech), more than max_words words, a stray of another verse that the ears support.
Every positive is checked with the structural fill switched off (it must then fail: the fill is what does it), and the words it places are listed in an['inferred'] and reported as the warning `words_inferred`.
Synthetic posteriors, no audio, no model.   usage: python3 tests/test_structure.py   (exit 1 on a failure)"""
import sys,os,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import numpy as np,repair as RP,probe as PB,ctcdec as C,qjson2 as QJ
from qtext import VERSE_START,WORDS
FR=0.02; V=len(C.VOCAB)
g=lambda s,a,w: VERSE_START[(s,a)]+w-1
def synth(T,spoken,speech=()):
    """(T x V) log-probs: blank 0.9; the letters of every (g,start,end) of `spoken` at evenly spaced frames inside [start,end] with 0.9; `speech` = (start,end) stretches that carry OTHER letters at the pace of speech"""
    p=np.full((T,V),0.1/(V-1),np.float32); p[:,C.BLANK]=0.9; rng=np.random.RandomState(11)
    for gg,s,e in spoken:
        L=[int(t) for t in PB.word_letters(gg)]
        for j,t in enumerate(L):
            f=min(T-1,int((s+(e-s)*(j+0.5)/len(L))/FR)); p[f]=0.1/(V-1); p[f,t]=0.9
    letters=[int(x) for x in PB.LETTER_STREAM]
    for s,e in speech:
        for f in range(int(s/FR),int(e/FR),4): i=int(rng.choice(letters)); p[f]=0.1/(V-1); p[f,i]=0.9
    return np.log(p/p.sum(1,keepdims=True))
word=lambda gg,s,e,src='q': dict(g=gg,start=s,end=e,src=src)
dec=lambda ws: [word(gg,s,e) for gg,s,e in ws]
fails=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(' '+str(info) if info else ''))
    if not ok: fails.append(name)
class VF:
    def __init__(self,u): self.u=u
    def units(self,x): return self.u
    pauses=[]
ON=RP.L_STRUCT; OFF=dict(RP.L_GATE)
dur=lambda gg: max(0.25,0.08*len(PB.word_letters(gg)))
def schedule(s,a,n,t0=1.0):
    t=t0; out=[]
    for w in range(1,n+1): d=dur(g(s,a,w)); out.append((g(s,a,w),t,t+d)); t+=d+0.08
    return out
S,AY=2,255; sched=schedule(S,AY,9); T=int(14/FR); end=sched[-1][2]
def run(spoken,seen,voiced,G=ON,speech=()):
    an={'vf':VF(voiced),'dur':14.0,'ear':None,'ear3':None}
    out=RP.pass_L(an,synth(T,spoken,speech),dec(seen),[],'k',None,G); return out,an
L_=lambda out: sorted(WORDS[w['g']][2] for w in out if w.get('src')=='L')
# ---- 1. a hole of two words: the ears are deaf there (nothing is spoken in the posteriors), the sound is there
seen=[x for x in sched if WORDS[x[0]][2] not in (5,6)]; spoken=seen          # (the ears hear everything but the two words)
hole=(sched[3][2]+0.02,sched[6][1]-0.02); vc=[(0.5,hole[0]),(hole[0]+0.01,hole[1]),(hole[1]+0.01,end+0.5)]
out,an=run(spoken,seen,[(0.5,end+0.5)]); got=L_(out)
check('a hole of two words with voiced sound and room is filled although the ears do not hear it',got==[5,6],got)
srt=sorted(out,key=lambda w:w['start']); check('  ... in order, inside the gap, without overlap',all(a['end']<=b['start']+1e-6 for a,b in zip(srt,srt[1:])) and all(hole[0]-0.1<=w['start'] and w['end']<=hole[1]+0.1 for w in out if w.get('src')=='L'))
check('  ... and it is listed as inferred',sorted(WORDS[x[0]][2] for x in an.get('inferred',[]))==[5,6],an.get('inferred'))
out_off,_=run(spoken,seen,[(0.5,end+0.5)],G=OFF); check('  ... switched off nothing is filled (the fill does it)',L_(out_off)==[],L_(out_off))
# ---- 1b. the gap is the HELD VOWEL of the word before it (Round 26: a reciter held 5:59:11 for 2.2 s, the words 12-14 had been cut out; the fill laid them over the held note): a sustained, periodic, flat-pitch sound with no
#      letters in the posteriors is the neighbour's own; the same gap with the dips of syllables in it (the words really there but the ears deaf) is still filled
def feats_for(gap,held,total=14.0):
    n=int(total*100); db=np.full(n,-60.0,np.float32); per=np.zeros(n,np.float32); f0=np.zeros(n,np.float32)
    db[int(0.5*100):int((end+0.5)*100)]=-23.0; per[int(0.5*100):int((end+0.5)*100)]=1.0; f0[int(0.5*100):int((end+0.5)*100)]=150.0
    if not held:          # syllables: a dip of 0.15 s every 0.3 s inside the gap
        t=gap[0]
        while t<gap[1]:
            a_=int(t*100); b_=int(min(t+0.15,gap[1])*100); db[a_:b_]=-45.0; per[a_:b_]=0.3; f0[a_:b_]=0.0; t+=0.30
    return dict(per=per,db=db,f0=f0)
def run_f(feats,G=ON):
    an={'vf':VF([(0.5,end+0.5)]),'dur':14.0,'ear':None,'ear3':None,'feats':feats}
    out=RP.pass_L(an,synth(T,spoken,()),dec(seen),[],'k',None,G); return out,an
out,_=run_f(feats_for(hole,True)); check('a gap that is the held vowel of the word before it is not filled with words',L_(out)==[],L_(out))
out,_=run_f(feats_for(hole,False)); check('  ... the same gap with the dips of syllables in it is filled',L_(out)==[5,6],L_(out))
# ---- 2. the gap is a pause: no voiced sound
out,_=run(spoken,seen,[(0.5,hole[0]-0.02),(hole[1]+0.02,end+0.5)]); check('no voiced sound in the gap (a pause): nothing is filled',L_(out)==[],L_(out))
# ---- 3. a real skip: the neighbours abut
sk=[x for x in sched if WORDS[x[0]][2] not in (5,6)]; shift=sched[6][1]-(sched[3][2]+0.05); sk=[x if WORDS[x[0]][2]<=4 else (x[0],x[1]-shift,x[2]-shift) for x in sk]
out,_=run(sk,sk,[(0.5,sk[-1][2]+0.5)]); check('a real skip (the neighbours abut): nothing is filled',L_(out)==[],L_(out))
# ---- 4. far too much sound for two words (a long hole: somebody else's words)
seen4=[x for x in sched if WORDS[x[0]][2] not in (5,6)]; gap=8.0; moved=[x if WORDS[x[0]][2]<=4 else (x[0],x[1]+gap,x[2]+gap) for x in seen4]
out,_=run(moved,moved,[(0.5,moved[-1][2]+0.5)]); check('eight seconds of sound for two words: nothing is filled',L_(out)==[],L_(out))
# ---- 5. the ears hear OTHER letters in the gap (speech): not words that were missed
out,_=run(spoken,seen,[(0.5,end+0.5)],speech=[hole]); check('the ears hear other letters in the gap (speech): nothing is filled',L_(out)==[],L_(out))
# ---- 6. too many words missing
seen6=[x for x in sched if WORDS[x[0]][2] in (1,2,9)]; out,_=run(seen6,seen6,[(0.5,end+0.5)]); check('six words missing: nothing is filled (the structure alone does not carry more than max_words)',L_(out)==[],L_(out))
# ---- 7. a stray of another verse that the ears support stays
stray=word(g(S,AY+1,3),sched[4][1]+0.05,sched[5][2]-0.05)
sp7=[x for x in seen]+[(stray['g'],stray['start'],stray['end'])]
out,_=run(sp7,dec(seen)and seen,[(0.5,end+0.5)]) if False else (RP.pass_L({'vf':VF([(0.5,end+0.5)]),'dur':14.0,'ear':None,'ear3':None},synth(T,sp7),dec(seen)+[stray],[],'k',None,ON),None)
check('a word of another verse that the ears support stays in the gap',any(w['g']==stray['g'] for w in out) and L_(out)==[],L_(out))
# ---- 8. the rest of a verse that stops (tail)
S2,A2=2,2; sp2=schedule(S2,A2,7,0.6); head=[x for x in sp2 if WORDS[x[0]][2]<=4]; T3=int(14/FR)
def run_edge(seen,voiced,G=ON,speech=()):
    an={'vf':VF(voiced),'dur':14.0,'ear':None,'ear3':None}; return RP.pass_L(an,synth(T3,seen,speech),dec(seen),[],'k',None,G),an
out,an=run_edge(head,[(0.5,sp2[-1][2]+0.1)]); got=L_(out)
check('the rest of a verse (3 words) is added when sound that fits follows the chain, the ears hearing nothing',got==[5,6,7],got)
out_off,_=run_edge(head,[(0.5,sp2[-1][2]+0.1)],G=OFF); check('  ... switched off nothing is added',L_(out_off)==[],L_(out_off))
out,_=run_edge(head,[(0.5,head[-1][2]+0.05)]); check('no sound after the chain: nothing is added',L_(out)==[],L_(out))
out,_=run_edge(head,[(0.5,head[-1][2]+9.0)]); check('nine seconds of sound after the chain (a different recitation): nothing is added',L_(out)==[],L_(out))
out,_=run_edge(head,[(0.5,sp2[-1][2]+0.1)],speech=[(sp2[4][1],sp2[-1][2])]); check('speech after the chain: nothing is added',L_(out)==[],L_(out))
# ---- 8b. the clip ends inside the verse with sound to its last frames: NOT filled (found by the generated sets: 18:2 of an own video ends in the middle of word 11, the sound to the last frame is that word's own tail; four invented words)
def clip(tail_sound,G=None):
    head_end=head[-1][2]; an={'vf':VF([(0.5,head_end+tail_sound)]),'dur':head_end+tail_sound,'ear':None,'ear3':None}
    return RP.pass_L(an,synth(T3,head),dec(head),[],'k',None,G or ON),an
out,an=clip(0.45); check('the recording ends inside the verse with a little sound after the chain (0.45 s for three words): nothing is invented',L_(out)==[],L_(out))
# ---- 9. the beginning of a verse that opens late (head)
tail=[x for x in sp2 if WORDS[x[0]][2]>=4]; out,an=run_edge(tail,[(0.3,sp2[-1][2]+0.5)]); got=L_(out)
check('the beginning of a verse (3 words) is added when the sound in front of the chain fits',got==[1,2,3],got)
out_off,_=run_edge(tail,[(0.3,sp2[-1][2]+0.5)],G=OFF); check('  ... switched off nothing is added',L_(out_off)==[],L_(out_off))
tail2=[(gg,s+4.0,e+4.0) for gg,s,e in tail]; out,_=run_edge(tail2,[(0.3,sp2[3][1]),(4.0+sp2[3][1],tail2[-1][2]+0.5)]); check('a pause in front of the chain: nothing is added',L_(out)==[],L_(out))
# ---- 9b. anchors: a lone word is no chain (a stray of another verse, a word that two readings share) - nothing is built on it
lone=[x for x in sp2 if WORDS[x[0]][2]==4]; out,_=run_edge(lone,[(0.3,sp2[-1][2]+0.5)]); check('a lone word in front of sound: neither its head nor its tail is built (no chain to lean on)',L_(out)==[],L_(out))
two=[x for x in sp2 if WORDS[x[0]][2] in (3,4)]; out,_=run_edge(two,[(0.3,sp2[-1][2]+0.1)]); check('a chain of two words is still not enough for a tail',L_(out)==[],L_(out))
seenH=[x for x in sched if WORDS[x[0]][2] not in (4,5,6)]; seenH=[x for x in seenH if WORDS[x[0]][2]!=2]          # word 3 stands alone before the hole (word 2 is missing too)
out,_=run(seenH,seenH,[(0.5,end+0.5)]); check('a hole whose left neighbour has no chain behind it is not filled',[w for w in L_(out) if w in (4,5,6)]==[],L_(out))
# the structure pass runs after the evidence passes: with the default gate nothing is placed without evidence
out,_=run(spoken,seen,[(0.5,end+0.5)],G=None); check('the default pass_L (evidence only) places nothing the ears do not hear',L_(out)==[],L_(out))
# ---- 10. the warning
words=[{'g':w['g'],'start':w['start'],'end':w['end']} for w in sorted(RP.pass_L(an,synth(T3,tail),dec(tail),[],'k',None,ON),key=lambda w:w['start'])]
seg=dict(type='verse',surah=S2,ayah=A2,word_range=[1,7],words=[[w['start'],w['end']] for w in words],start=words[0]['start'],end=words[-1]['end'])
wn=QJ._audit_inferred(an,[seg]); check('the warning words_inferred names the inferred words and where they are',len(wn)==1 and wn[0]['code']=='words_inferred' and [x[2] for x in wn[0]['words']]==[1,2,3] and wn[0]['surah']==S2 and wn[0]['ayah']==A2,wn)
check('no inferred words: no warning',QJ._audit_inferred({},[seg])==[])
print('\n%d checks failed: %s'%(len(fails),fails) if fails else '\nall checks passed'); sys.exit(1 if fails else 0)
