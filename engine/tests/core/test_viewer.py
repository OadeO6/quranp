"""tests/test_viewer.py - what a viewer of the captions would meet (docs/ISSUES.md Round 25b), on synthetic input, no model loaded.
  1. pass_Z removes squeezed words the first ear rejects, but not those BOTH clip readers write: they are kept and given the sound
  2. pass_readers adds a run of 4+ Quran words that both readers write over sound without a caption; not a sentence that quotes a few of them
  3. a word too short to be seen is given time; the order of the words is kept
  4. a much louder sound after the last word does not end the caption early
  6. a caption never stays on screen minutes past its last word (a noisy recording whose voice never dips)
usage: python tests/test_viewer.py"""
import sys,os,tempfile
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import numpy as np,soundfile as sf,probe as PB,ctcdec as C,repair as RP,analyze_video as AV,ear2 as E2,qjson2 as QJ,tail as TL
from qtext import VERSE_START,WORDS
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''))
    if not ok: bad.append(name)
V=len(C.VOCAB); FR=0.02; INV={i:c for c,i in C.VOCAB.items()}
G=lambda s,a,w: VERSE_START[(s,a)]+w-1
text=lambda gs:' '.join(''.join(INV[int(t)] for t in PB.word_letters(g)) for g in gs)
class VF:
    def __init__(s,u): s._u=u
    def units(s,gap=0.2): return s._u
def synth(spec,total):
    lp=np.full((int(total/FR),V),np.log(1e-4),np.float32); lp[:,0]=np.log(0.98)
    for a,b,g in spec:
        L=[int(x) for x in PB.word_letters(g)]
        for i,t in enumerate(L):
            f=int((a+(b-a)*(i+0.5)/len(L))/FR); lp[f,:]=np.log(1e-4); lp[f,t]=np.log(0.97)
    return lp
saved=(E2.available,AV.second_read,RP.whisper_text)
with tempfile.TemporaryDirectory() as td:
    wav=td+'/a.wav'; sf.write(wav,(np.random.RandomState(0).randn(16000*30)*0.01).astype(np.float32),16000)
    E2.available=lambda: True
    reading={'second':'','whisper':''}
    AV.second_read=lambda x,sr=16000: reading['second']; RP.whisper_text=lambda k,w,a,b,full=False: reading['whisper']
    # ---- 1: 26:217: the first ear hears word 1 only; words 2 and 3 are squeezed, word 4 laid over their sound
    gs=[G(26,217,w) for w in range(1,5)]
    words=[dict(g=gs[0],start=0.6,end=1.8,src='q'),dict(g=gs[1],start=2.06,end=2.2,src='L'),dict(g=gs[2],start=2.2,end=2.36,src='L'),dict(g=gs[3],start=2.36,end=5.16,src='q')]
    lp=synth([(0.6,1.8,gs[0]),(2.4,5.0,gs[3])],6.0)
    reading['second']=reading['whisper']='موسى'
    out=RP.pass_Z(dict(),lp,[dict(w) for w in words],[],src=('k',wav))
    check('readers that do not write them: the squeezed words are removed',[w['g'] for w in out]==[gs[0],gs[3]],[WORDS[w['g']][2] for w in out])
    reading['second']=reading['whisper']=text(gs); d=[]
    out=RP.pass_Z(dict(),lp,[dict(w) for w in words],d,src=('k',wav))
    check('both readers write them: all four words, each with time to be seen',[w['g'] for w in out]==gs and all(w['end']-w['start']>=0.25 for w in out) and d[0]['p']=='Z-said',[(WORDS[w['g']][2],w['start'],w['end']) for w in out])
    reading['whisper']='موسى'; out=RP.pass_Z(dict(),lp,[dict(w) for w in words],[],src=('k',wav))
    check('one reader alone is not enough',len(out)==2,len(out))
    # a squeezed second copy of a phrase that was sung ONCE: the readings hold its letters (in the one pass) but nothing beyond
    ph=[G(73,16,w) for w in range(1,7)]
    once=[(0.5,1.5,ph[0]),(1.6,2.6,ph[1]),(2.7,3.7,ph[2]),(4.2,5.2,ph[3]),(5.4,6.4,ph[4]),(6.6,7.6,ph[5])]
    w6=[dict(g=g,start=a,end=b,src='q') for a,b,g in once[:3]]+[dict(g=g,start=3.80+0.12*i,end=3.91+0.12*i,src='L') for i,g in enumerate(ph[:3])]+[dict(g=g,start=a,end=b,src='q') for a,b,g in once[3:]]
    reading['second']=reading['whisper']=text(ph)
    out=RP.pass_Z(dict(),synth(once,8.0),w6,[],src=('k',wav))
    check('a squeezed second copy of a phrase sung once is still removed',[w['g'] for w in out]==ph,[WORDS[w['g']][2] for w in out])
    # ---- 2: sound without a caption
    gs=[G(37,9,w) for w in range(1,5)]; an=dict(vf=VF([(8.0,12.0)]),dur=30.0)
    reading['second']=reading['whisper']=text(gs); d=[]
    out=RP.pass_readers(an,[],d,'k',wav)
    check('a verse both readers write is captioned, inside its sound',[w['g'] for w in out]==gs and out[0]['start']>=8.0 and out[-1]['end']<=12.0,[(WORDS[w['g']][:3],w['start']) for w in out])
    reading['whisper']='موسى'
    check('not when Whisper does not write it',not RP.pass_readers(an,[],[],'k',wav))
    other='اللهم اغفر لنا وارحمنا وعافنا واعف عنا واهدنا وارزقنا يا ارحم الراحمين'
    reading['second']=reading['whisper']=other+' '+text(gs)+' '+other
    check('not a supplication that quotes the words among its own',not RP.pass_readers(an,[],[],'k',wav))
E2.available,AV.second_read,RP.whisper_text=saved
# ---- 3
ww=[[3.48,4.54],[4.68,5.62],[5.86,5.88],[6.8,7.78]]; QJ.visible_words(ww,8.0)
check('a 20 ms word is held long enough to be seen, not across the whole pause',ww[2][0]==5.86 and abs(ww[2][1]-6.16)<1e-9,ww)
ww=[[1.0,2.0],[2.0,2.02]]; QJ.visible_words(ww,2.02)
check('without room after it, the word before gives the time; the order holds',ww[1][1]-ww[1][0]>=QJ.MIN_WORD_S-1e-9 and ww[0][1]<=ww[1][0]+1e-9,ww)
# ---- 4: speech to 3.0 s, the last note held to 3.6 s, then a jingle 18 dB louder
db=np.full(600,-55.0,np.float32); db[50:360]=-23.0; db[360:450]=-5.0; f0=np.where(db>-50,150.0,0.0).astype(np.float32)
e=TL.end_before_louder(dict(feats=dict(db=db,f0=f0)),0.5,3.0,6.0)
check('the held note before a much louder sound belongs to the caption',e is not None and 3.45<=e<=3.6,e)
db3=db.copy(); db3[300:360]=-50.0          # silence after the last word, then the jingle
e3=TL.end_before_louder(dict(feats=dict(db=db3,f0=np.where(db3>-49,150.0,0.0).astype(np.float32))),0.5,3.0,6.0)
check('silence before the louder sound does not keep the caption up',e3 is None or e3<=3.05,e3)
db2=db.copy(); db2[360:450]=-20.0
check('an ordinary sound that follows changes nothing',TL.end_before_louder(dict(feats=dict(db=db2,f0=f0)),0.5,3.0,6.0) is None)
# ---- 5: a word is not over while its own letters are heard
g=G(19,58,11); L=[int(x) for x in PB.word_letters(g)]          # wa-mimman
times=[1.50,1.78]+[2.74+0.3*i for i in range(len(L)-2)]
lp=np.full((250,V),np.log(1e-4),np.float32); lp[:,0]=np.log(0.98)
for t,x in zip(times,L): lp[int(t/FR),:]=np.log(1e-4); lp[int(t/FR),x]=np.log(0.97)
seq=[dict(g=g,start=1.5,end=1.84),dict(g=g+1,start=3.6,end=4.2)]
TL.word_edges(seq,TL.heard_letters(lp),5.0)
check('the end moves to the last letter of the word the model still writes',seq[0]['end']>times[-1] and seq[0]['end']<3.6,seq[0])
seq=[dict(g=g+1,start=0.2,end=1.0),dict(g=g,start=times[2],end=3.3)]
TL.word_edges(seq,TL.heard_letters(lp),5.0)
check('and the start to its first letters',abs(seq[1]['start']-1.48)<0.05,seq[1])
quiet=np.full(500,-20.0,np.float32); quiet[190:260]=-70.0          # silence between the early letters and the word
seq=[dict(g=g+1,start=0.2,end=1.0),dict(g=g,start=times[2],end=3.3)]
TL.word_edges(seq,TL.heard_letters(lp),5.0,quiet)
check('letters on the far side of a silence do not move the word',seq[1]['start']==times[2],seq[1])
# ---- 6: the voice never dips between two captions 74 s apart: the first one does not stay over the stretch nobody explained
check('a caption stays at most TAIL_MAX after its last word',abs(TL.cap_tail(dict(),101.78,167.79)-(101.78+TL.TAIL_MAX))<1e-9,TL.cap_tail(dict(),101.78,167.79))
check('an ordinary tail is not touched',TL.cap_tail(dict(),10.0,10.6)==10.6 and TL.cap_tail(dict(),10.0,16.9)==16.9)
pnb=np.zeros(3000,np.float32)
for t in (5.4,5.8,6.1,6.5,6.9,7.2,7.6): pnb[int(t/FR)]=0.9          # letters at the pace of speech after the last word (4.0 s)
e=TL.cap_tail(dict(pnb=pnb),4.0,20.0)
check('a long tail with letters written at the pace of speech ends where the speech begins',abs(e-5.4)<0.05,e)
pnb2=np.zeros(3000,np.float32)
for t in (5.0,9.0): pnb2[int(t/FR)]=0.9          # two stray letters over a long held note: it is a note
check('a held note with a stray letter or two is kept to its cap',abs(TL.cap_tail(dict(pnb=pnb2),4.0,20.0)-(4.0+TL.TAIL_MAX))<1e-9)
check('a short tail with letters is left to the other rules',TL.cap_tail(dict(pnb=pnb),4.0,6.5)==6.5)
per=np.full(2000,0.9,np.float32); per[1000:1750]=0.15          # voice to 10.0 s, then 7.5 s of decay (periodicity 0.15)
e=TL.cap_tail(dict(feats=dict(per=per)),10.0,17.0); check('a long tail with no voice in it (reverb, noise) ends where the voice ends',10.5<e<=10.7,e)
per2=np.full(2000,0.9,np.float32); per2[1000:1200]=0.15; per2[1300:1400]=0.15          # a held note with two dips: periodic again at 12 - 13 s and 14 - 17 s
check('a long periodic held note with dips is kept to its cap',abs(TL.cap_tail(dict(feats=dict(per=per2)),10.0,17.0)-17.0)<0.7,TL.cap_tail(dict(feats=dict(per=per2)),10.0,17.0))
check('a short tail is not looked at',TL.cap_tail(dict(feats=dict(per=per)),10.0,12.0)==12.0)
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
