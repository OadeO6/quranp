"""tests/test_swallowed.py - words a neighbouring word was laid over (a fast recitation) are put back when the SOUND holds them, never otherwise (docs/ISSUES.md Round 24).
  1. the sound holds the five words, the word before them is stretched over them: they come back, in order, inside that time
  2. the reciter really jumped (the sound goes straight on): nothing is added
  3. the sound holds OTHER words there: nothing is added
  4. the same words are already on screen around that time (a repeat): nothing is added
  5. two missing words are left to pass_skip's own rules
usage: python tests/test_swallowed.py      (synthetic acoustic output)"""
import sys,os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import numpy as np,probe as PB,ctcdec as C,repair as RP
from qtext import VERSE_START,WORDS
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
def said(gs,t=0.2,rate=12.0):
    out=[]
    for g in gs:
        d=max(0.16,len(PB.word_letters(g))/rate); out.append((t,t+d,g)); t+=d+0.04
    return out
W=lambda a,b,g: dict(g=g,start=a,end=b,src='q')
G=lambda w: VERSE_START[(38,23)]+w-1          # 38:23, fifteen words
full=said([G(w) for w in range(1,16)]); end=full[-1][1]+0.3
# the decoder's list: words 1..5, word 6 laid over words 6..11, then 12..15
words=[W(a,b,g) for a,b,g in full[:5]]+[W(full[5][0],full[10][1],G(6))]+[W(a,b,g) for a,b,g in full[11:]]
def run(lp,ws,diag=None): return RP.pass_swallowed({},lp,[dict(w) for w in ws],[] if diag is None else diag)
diag=[]; out=run(synth(full,end),words,diag); got=[WORDS[w['g']][2] for w in out]
check('the words the sound holds come back',got==list(range(1,16)),(got,diag))
check('their times are in order and inside the stretch that was covered',all(a['end']<=b['start']+0.021 for a,b in zip(out,out[1:])) and full[5][0]-0.1<=out[6]['start'] and out[10]['end']<=full[10][1]+0.2,[(round(w['start'],2),round(w['end'],2)) for w in out[4:12]])
check('they are close to where they were said',len(out)==15 and all(abs(out[i]['start']-full[i][0])<0.25 for i in range(6,11)),[(round(out[i]['start'],2),round(full[i][0],2)) for i in range(6,min(11,len(out)))])
# 2. the reciter jumped from word 6 to word 12
jumped=said([G(w) for w in (1,2,3,4,5,6,12,13,14,15)]); lp2=synth(jumped,end)
ws2=[W(a,b,g) for a,b,g in jumped]
check('the reciter jumped: nothing is added',len(run(lp2,ws2))==len(ws2),[WORDS[w['g']][2] for w in run(lp2,ws2)])
# 3. other words are said there
other=said([G(w) for w in range(1,7)]+[VERSE_START[(2,255)]+i for i in range(5)]+[G(w) for w in range(12,16)]); lp3=synth(other,other[-1][1]+0.3)
ws3=[W(a,b,g) for a,b,g in other if WORDS[g][0]==38]
check('other words are said there: nothing is added',len(run(lp3,ws3))==len(ws3),[WORDS[w['g']][:3] for w in run(lp3,ws3)])
# 4. the same words already on screen nearby
rep_=[W(a+end,b+end,g) for a,b,g in full[6:11]]
lp4=np.concatenate([synth(full,end),synth(full,end)])
check('the same words are on screen around that time: nothing is added',len(run(lp4,words+rep_))==len(words)+len(rep_))
# 5. two missing words only
ws5=[W(a,b,g) for a,b,g in full[:5]]+[W(full[5][0],full[7][1],G(6))]+[W(a,b,g) for a,b,g in full[8:]]
check('two missing words are not this pass\'s business',len(run(synth(full,end),ws5))==len(ws5))
# 6. a Whisper pass appended the next word BEHIND the stretched one: it is placed again with the missing ones
ws6=[W(a,b,g) for a,b,g in full[:5]]+[W(full[5][0],full[10][1],G(6)),dict(g=G(7),start=full[10][1]+0.01,end=full[10][1]+0.06,src='U')]+[W(a,b,g) for a,b,g in full[11:]]
out6=run(synth(full,end),ws6); got6=[WORDS[w['g']][2] for w in out6]
check('a Whisper-appended word behind the stretched one is placed again with the missing words',got6==list(range(1,16)) and len(out6)==15 and abs(out6[6]['start']-full[6][0])<0.25,(got6,[round(w['start'],2) for w in out6[5:12]]))
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
