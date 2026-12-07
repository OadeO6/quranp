"""pass_skip tests (tools/repair.py, round 23): a word or two that the reciter left out (or that nothing in the sound holds) are ADDED where the recitation obviously goes on - the owner's rule: a reciter's slip is not followed,
the caption and its translation are the whole verse - and REPORTED (warning `words_skipped`: no sound for them).  Three places: INSIDE a verse (two captioned words that follow each other without a pause), the END of a verse
(the chain stops 1-2 words early and the next caption is the first word of the NEXT verse), the START of a verse (the chain begins 1-2 words late and the caption before it is the last word of the verse before).
The care the owner asked for (no invented word, no verse mixed up): chains of >= 3 words on both sides, a twin phrase (the same words with another neighbour somewhere else in the Quran: 'allahu la ilaha illa' is followed
by 'huwa' in 2:255 and by 'ana' in 20:14) is refused, at most two words, no pause inside a verse, no stray between, no repeat on screen, no unexplained voiced sound in the pause at an edge.
Every refusal fails when its guard is removed.   usage: python3 tests/test_skip.py   (exit 1 on a failure)"""
import sys,os,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import repair as RP,probe as PB,qjson2 as QJ
from qtext import VERSE_START,WORDS,Q
g=lambda s,a,w: VERSE_START[(s,a)]+w-1
nw=lambda s,a: len(Q[str(s)]['verses'][a-1]['words'])
fails=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(' '+str(info) if info else ''))
    if not ok: fails.append(name)
dur=lambda gg: max(0.25,0.08*len(PB.word_letters(gg)))
class VF:
    def __init__(self,u): self.u=u
    def units(self,x): return self.u
    pauses=[]
def verse(s,a,words,t,gap=0.04):
    """the words of verse (s,a) listed in `words`, from time t; -> (list, end time)"""
    out=[]
    for w in words:
        d=dur(g(s,a,w)); out.append(dict(g=g(s,a,w),start=t,end=t+d,src='q')); t+=d+gap
    return out,t
S_=lambda out: sorted(WORDS[w['g']][:3] for w in out if w.get('src')=='skip')
def run(ws,an=None,G=None): an={} if an is None else an; return RP.pass_skip(an,ws,[],G),an
# ---- INSIDE a verse: 2:255 words 1-14, the words in `skip` not spoken (words 9 / 9-10: unambiguous in the Quran)
def inside(skip,gap=0.04,extra=(),words=range(1,15),G=None):
    ws,_=verse(2,255,[w for w in words if w not in skip],1.0,gap); return run(ws+list(extra),G=G)
out,an=inside((9,)); check('one word left out between two words that abut is added',S_(out)==[(2,255,9)],S_(out))
srt=sorted(out,key=lambda w:w['start']); check('  ... in order, without overlap, every word keeps >= 0.08 s',all(a['end']<=b['start']+1e-6 for a,b in zip(srt,srt[1:])) and all(w['end']-w['start']>=0.079 for w in out))
check('  ... and it is listed as skipped',[WORDS[x[0]][2] for x in an.get('skipped',[])]==[9],an.get('skipped'))
out,an=inside((9,10)); check('two words left out are added',S_(out)==[(2,255,9),(2,255,10)],S_(out))
out,an=inside((9,10,11)); check('three words left out are NOT added (a word or two)',S_(out)==[],S_(out))
out,an=inside((9,),gap=0.9); check('a pause between the neighbours (the reciter stopped): not added',S_(out)==[],S_(out))
out,an=inside((9,),gap=0.3); check('a short breath (0.3 s) is no pause: added',S_(out)==[(2,255,9)],S_(out))
out,an=inside((9,10),words=[1,2,3,4,5,6,7,8,11,13,14]); check('a neighbour that is no chain (word 11 is followed by word 13): not added',S_(out)==[],S_(out))
out,an=inside((9,10),words=[1,2,3,4,5,6,7,8,11,12]); check('a chain of two words behind the hole is too little: not added',S_(out)==[],S_(out))
out,an=inside((9,),extra=[dict(g=g(3,18,2),start=3.0,end=3.05,src='q')]); check('a stray word between the neighbours: not added',S_(out)==[],S_(out))
out,an=inside((9,),extra=[dict(g=g(2,255,9),start=20.0,end=20.4,src='q')]); check('the word is on screen elsewhere within 30 s (a repeat): not added',S_(out)==[],S_(out))
seen=verse(2,255,[1,2,3,4],1.0)[0]+verse(3,18,[7,8,9,10],2.2)[0]; out,_=run(seen); check('neighbours of two surahs: not added',S_(out)==[],S_(out))
# the twin-pair guard: the words on ONE side standing elsewhere are no danger (the other side fixes the place), the words on BOTH sides standing elsewhere with other words between them are
out,an=inside((5,)); check('words before the hole that stand elsewhere too (allahu la ilaha illa ... huwa / ana in 20:14) are no danger when the other side is unique: filled',S_(out)==[(2,255,5)],S_(out))
ws,_=verse(22,18,[2,3,4,6,7,8],1.0); out,_=run(ws); check('a twin PAIR (22:18 words 2-4 and 6-8 stand in another verse with another word between them): NOT filled',S_(out)==[],S_(out))
check('  ... skel_hole_ambiguous knows it, and knows that 2:255 is no twin pair',RP.skel_hole_ambiguous(g(22,18,4),3,g(22,18,6),3) and not RP.skel_hole_ambiguous(g(2,255,4),4,g(2,255,6),6))
# the third word of a verse: the chain behind it is the two words the verse has there (it reaches the verse's own start)
ws,_=verse(2,28,[1,2,4,5,6,7,8,9,10,11,12,13],1.0); out,_=run(ws); check('the third word of a verse (a chain of 2 that reaches the verse start) is added',S_(out)==[(2,28,3)],S_(out))
# ---- THE END of a verse: 3:18 (18 words), the chain stops after word 16 / 15, the next caption is 3:19:1 (+ chain)
def tail(upto,gap=1.2,nextv=True,extra=(),vf=None,G=None,nxt_words=(1,2,3,4,5)):
    ws,t=verse(3,18,range(1,upto+1),1.0); nx=verse(3,19,nxt_words,t+gap)[0] if nextv else []
    an={'vf':VF(vf)} if vf is not None else {}
    return run(ws+nx+list(extra),an,G)
out,an=tail(17); check('the last word of a verse is added when the NEXT verse follows right (pause 1.2 s)',S_(out)==[(3,18,18)],S_(out))
out,an=tail(16); check('two last words are added',S_(out)==[(3,18,17),(3,18,18)],S_(out))
out,an=tail(15); check('three last words are NOT added',S_(out)==[],S_(out))
out,an=tail(17,nextv=False); check('the recording ends there (no next verse): not added',S_(out)==[],S_(out))
out,an=tail(17,nxt_words=(3,4,5,6)); check('the next caption is not the first word of the next verse: not added',S_(out)==[],S_(out))
out,an=tail(17,gap=5.0); check('five seconds before the next verse: not added',S_(out)==[],S_(out))
out,an=tail(17,gap=1.2,vf=[(0.0,60.0)]); check('voiced sound in the pause that nothing explains (somebody else, or the structure fill): not added',S_(out)==[],S_(out))
ws,t=verse(3,18,range(1,18),1.0); end_=t-0.04
out,an=tail(17,gap=1.2,vf=[(0.5,end_+0.05),(end_+1.1,30.0)]); check('a pause without sound: added',S_(out)==[(3,18,18)],S_(out))
rep=[dict(g=g(3,18,18),start=30.0,end=30.4,src='q')]; out,an=tail(17,extra=rep); check('a whole instance of the verse (words 1-17) is completed although the last word stands in another instance of it',S_(out)==[(3,18,18)],S_(out))
ws,t_=verse(3,18,range(1,18),1.0); nx_=verse(3,19,(1,2,3,4,5),t_+1.2)[0]; out,_=run(ws+nx_+[dict(g=g(3,18,18),start=t_+0.3,end=t_+0.7,src='q')]); check('a whole instance but the missing word stands right next to it (a repeat / a misplaced word, < 8 s): not added',S_(out)==[],S_(out))
ws,t_=verse(3,18,range(4,18),1.0); nx_=verse(3,19,(1,2,3,4,5),t_+1.2)[0]; out,_=run(ws+nx_+rep); check('a PARTIAL chain (words 4-17: a repeat of the end of the verse) with the last word on screen elsewhere: not added',S_(out)==[],S_(out))
ws,t=verse(3,18,[1,2],1.0); out,_=run(ws+verse(3,19,(1,2,3,4,5),t+1.2)[0]); check('a chain of two words (the verse is hardly there): not added',S_(out)==[],S_(out))
# ---- THE START of a verse: 3:19 chain begins at word 3 / 2, the caption before it is 3:18:18
def head(first,gap=1.2,prev_ok=True,extra=(),vf=None):
    ws,t=verse(3,18,range(1,19),1.0) if prev_ok else verse(3,18,range(1,17),1.0)
    nx=verse(3,19,range(first,10),t+gap)[0]; an={'vf':VF(vf)} if vf is not None else {}
    return run(ws+nx+list(extra),an)
out,an=head(2); check('the first word of a verse is added when the verse before it was complete',S_(out)==[(3,19,1)],S_(out))
out,an=head(3); check('two first words are added',S_(out)==[(3,19,1),(3,19,2)],S_(out))
out,an=head(4); check('three first words are NOT added',S_(out)==[],S_(out))
out,an=head(2,prev_ok=False); check('the caption before is not the last word of the previous verse: not added',S_(out)==[],S_(out))
out,an=head(2,vf=[(0.0,60.0)]); check('voiced sound in the pause that nothing explains: not added',S_(out)==[],S_(out))
# the first verse of a surah is the opening pass's (basmala, spelled letters)
ws=verse(112,1,[2,3,4],5.0)[0]; out,_=run(ws); check('a surah\'s first verse starting late is left to the opening pass',S_(out)==[],S_(out))
# ---- a failure of the completion passes must not lose the recording
d_=[]; w_=[dict(g=g(2,255,1),start=1.0,end=1.3,src='q')]; r_=RP._safe_pass('skip',lambda: 1/0,w_,d_)
check('a pass that fails on an unforeseen input leaves the words as they were (and says so in diag)',r_ is w_ and d_ and d_[0]['p']=='skip-error',d_)
# ---- a neighbour the decoder STRETCHED over the missing words (QAB baqarah-mid4: 2:69:12 held 2.1 s over the sounds of words 10-11): the words are laid inside its time, at the pace of the recitation
ws,t=verse(2,255,[1,2,3,4,5,6,7,8],1.0); a_=ws[-1]
b_=dict(g=g(2,255,11),start=a_['end']+0.4,end=a_['end']+0.4+2.1,src='q')          # word 11 held 2.1 s, words 9-10 missing
ws2,_=verse(2,255,[12,13,14,15],b_['end']+0.04); out,an=run(ws+[b_]+ws2)
got={WORDS[w['g']][2]:w for w in out if w.get('src')=='skip'}; bb=[w for w in out if w['g']==b_['g']][0]
check('the two missing words are added',sorted(got)==[9,10],sorted(got))
if sorted(got)==[9,10]:
    check('  ... laid at the pace of the recitation inside the stretched word\'s time (each >= 0.2 s, not squeezed to 0.1 s)',all(w['end']-w['start']>=0.2 for w in got.values()),{k:round(v['end']-v['start'],2) for k,v in got.items()})
    check('  ... and the stretched word gave up that time (it still lasts longer than its letters need)',bb['start']>=got[10]['end']-1e-6 and bb['end']-bb['start']>=0.25,(round(bb['start'],2),round(bb['end'],2)))
    srt=sorted(out,key=lambda w:w['start']); check('  ... in order, without overlap',all(a['end']<=b['start']+1e-6 for a,b in zip(srt,srt[1:])))
    check('  ... and reported as INFERRED, not skipped: the sound of the words lies in the stretched neighbour, the reciter said them',[WORDS[x[0]][2] for x in an.get('inferred',[])]==[9,10] and not an.get('skipped'),(an.get('inferred'),an.get('skipped')))
# ---- the warning
out,an=inside((9,10)); srt=sorted(out,key=lambda w:w['start'])
seg=dict(type='verse',surah=2,ayah=255,word_range=[1,14],words=[[w['start'],w['end']] for w in srt],start=srt[0]['start'],end=srt[-1]['end'])
wn=QJ._audit_skipped(an,[seg]); check('the warning words_skipped names the words and where',len(wn)==1 and wn[0]['code']=='words_skipped' and [x[2] for x in wn[0]['words']]==[9,10] and wn[0]['ayah']==255,wn)
check('no skipped words: no warning',QJ._audit_skipped({},[seg])==[])
print('\n%d checks failed: %s'%(len(fails),fails) if fails else '\nall checks passed'); sys.exit(1 if fails else 0)
