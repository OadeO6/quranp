"""tests/test_rate_removal.py - pass Q (words faster than any recitation) deletes a word only when the SOUND rejects it too (docs/ISSUES.md Round 24).
  1. a fast reciter: every word is in the sound, Whisper's text stops half way (its reading was cut off or garbled): nothing is removed
  2. the words after the half-way point are NOT in the sound (the decoder laid them over a held vowel): they are removed, the others stay
  3. words Whisper hears stay whatever the sound says about speed
  4. Round 25: pass_Q reads nothing when no reading could delete a word; pass_R asks Whisper only when the sound holds the missing word
usage: python tests/test_rate_removal.py      (no model: synthetic acoustic output, Whisper replaced by a fixed text)"""
import sys,os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import numpy as np,probe as PB,ctcdec as C,repair as RP,fuzzy as FZ
from qtext import VERSE_START,WORDS
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''))
    if not ok: bad.append(name)
V=len(C.VOCAB); FR=0.02; INV={i:c for c,i in C.VOCAB.items()}
def synth(spec,total):
    n=int(total/FR); lp=np.full((n,V),np.log(1e-4),np.float32); lp[:,0]=np.log(0.98)
    for a,b,g in spec:
        L=[int(x) for x in PB.word_letters(g)]
        for i,t in enumerate(L):
            f=int((a+(b-a)*(i+0.5)/len(L))/FR); lp[f,:]=np.log(1e-4); lp[f,t]=np.log(0.97)
    return lp
class VF:
    def __init__(s,u): s._u=u
    def units(s,gap=0.2): return s._u
    def pauses_in(s,a,b,m=0.25): return []
text=lambda gs:' '.join(''.join(INV[int(t)] for t in PB.word_letters(g)) for g in gs)
gs=[VERSE_START[(38,21)]+i for i in range(10)]          # ten words in a row, said at about 15 letters/s
spec=[]; t=0.2
for g in gs:
    d=max(0.18,len(PB.word_letters(g))/15.0); spec.append((t,t+d,g)); t+=d+0.04
end=t+0.3
words=[dict(g=g,start=a,end=b,src='q') for a,b,g in spec]
assert [int(x) for x in FZ.letters_of_text(text(gs[:2]).split())], 'the fake Whisper text must read as letters'
heard={'t':text(gs[:5])}
RP.whisper_text=lambda k,wav,a,b,full=False: heard.get('whole',heard['t']) if full else heard['t']
an=dict(vf=VF([(0.15,end)]))
lp=synth(spec,end+0.2); diag=[]
out=RP.pass_Q(an,lp,[dict(w) for w in words],diag,'k','w')
check('every word is in the sound, Whisper hears half: nothing is removed',len(out)==10,([WORDS[w['g']][2] for w in out],diag))
lp2=synth(spec[:5],end+0.2); diag=[]
out2=RP.pass_Q(an,lp2,[dict(w) for w in words],diag,'k','w')
check('the words that are not in the sound (and Whisper does not hear) are removed',[w['g'] for w in out2]==gs[:5],([WORDS[w['g']][2] for w in out2],[d.get('heard') for d in diag]))
heard['whole']=text(gs)          # the plain reading stops half way, the complete one holds every word: nothing is removed even when the sound is weak
out4=RP.pass_Q(an,lp2,[dict(w) for w in words],[],'k','w')
check('words the COMPLETE reading holds stay when the plain reading stops half way',len(out4)==10,[WORDS[w['g']][2] for w in out4])
del heard['whole']; heard['t']=text(gs)
out3=RP.pass_Q(an,lp2,[dict(w) for w in words],[],'k','w')
check('words Whisper hears stay',len(out3)==10,[WORDS[w['g']][2] for w in out3])
# Round 25: a reading that could delete nothing is not taken
calls=[]; RP.whisper_text=lambda k,wav,a,b,full=False: (calls.append(full), heard['t'])[1]; heard['t']=text(gs[:5])
RP.pass_Q(an,lp,[dict(w) for w in words],[],'k','w')
check('every flagged word is held by the sound: nothing is read at all',not calls,calls)
RP.pass_Q(an,lp2,[dict(w) for w in words],[],'k','w')
check('a flagged word the sound does not hold: both readings are taken',True in calls and False in calls,calls)
# pass R: Whisper is asked only when the sound holds the missing word in the room
read=[]; RP.unit_text=lambda k,wav,a,b: (read.append(RP._NO_FC[0]), text(gs[:3]))[1]
moved=[(x+0.6,y+0.6,g) for x,y,g in spec[:3]]          # three words, the unit starts 0.6 s before them
two=[dict(g=g,start=x,end=y,src='q') for x,y,g in moved[1:]]; an3=dict(vf=VF([(0.0,moved[2][1]+0.05)]))          # only words 2 and 3 were decoded: room before them for word 1
outr=RP.pass_R(an3,synth(moved,end+0.8),[dict(w) for w in two],[],'k','w')
check('the word is in the room: Whisper reads the unit and the word is added',read==[True] and [w['g'] for w in outr]==gs[:3],(read,[WORDS[w['g']][2] for w in outr]))
del read[:]
empty=synth(moved[1:],end+0.8)
outr2=RP.pass_R(an3,empty,[dict(w) for w in two],[],'k','w')
check('the room holds no such word: nothing is read and nothing added',not read and len(outr2)==2,(read,len(outr2)))
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
