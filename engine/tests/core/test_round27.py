"""tests/test_round27.py - the system-level fixes of Round 27 (the verse a viewer sees), on synthetic input, no model loaded.
  1. a word that lies INSIDE a silent pause (the reciter jumped over words and the decoder squeezed them into the pause) goes when the sound does not hold it; the same word where the sound holds it, or without a pause, stays
  2. the narrative placement chains through weak-letter places: 'al-kitabi l-mubin' before 'inna anzalnahu' (44:3) is 44:2 ('wa-l-kitabi l-mubin' - the waw is a weak letter) when the sound fits it
  3. rival candidates of pass H (the tail of the chain before a hole and the head of the chain after it) are ranked by what the same sound says, not by dll
  4. a decoder spike of one or two frames is no neighbour (ghosts)
  5. an excursion of two words into another surah inside a verse that goes on is realigned (97:5:2-3 between 98:1:9 and 98:1:11)
  10. the first word of the Fatiha's second verse right after a basmala that nothing continues ('Ha-Mim' read as 1:2:1 'al-hamdu') goes unless every clip reader writes it
  11. a decoded word of a tenth of a second of another verse inside a longer word is dropped (41:2:4 echo in front of 44:1)
  8. the verse audit (tools/verse_audit.py) flags a caption under another verse and a caption where nothing was recited, and nothing else
  7. a held note holds one word: when three or more whole words lie in one steady note the first is the note's own and the others go (not with Whisper's evidence, not with two words)
  6. a caption of another surah inside a one-surah recitation goes (5:7:14-17 between 35:22 and 35:23); not with evidence of its own, not when the clip readers write it, not without a dominant surah
usage: python tests/test_round27.py"""
import sys,os,warnings,types; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import verse_audit as VAU
import numpy as np,probe as PB,ctcdec as C,repair as RP,realign as RA,narrative as NA,edgecomp as EC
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
# ---- 1. a word inside a silent pause
said=[G(63,2,w) for w in range(1,13)]; spec=[]; t=0.2
for g in said: spec.append((t,t+0.8,g)); t+=0.9
total=t+1.0; ghost=G(63,2,4)          # the sound holds all words but 4 (laid at 2.9 - 3.7 s over silence)
lp=synth([x for x in spec if x[2]!=ghost],total); words=[W(g,a,b) for a,b,g in spec]
vf=types.SimpleNamespace(pauses=[dict(t0=2.85,t1=3.8,dur=0.95)])
out=RP.pass_Z(dict(vf=vf),lp,[dict(w) for w in words],[])
check('a word inside a silent pause that the sound does not hold goes',ghost not in [w['g'] for w in out] and len(out)==len(words)-1,[WORDS[w['g']][2] for w in out])
out=RP.pass_Z(dict(vf=vf),synth(spec,total),[dict(w) for w in words],[])
check('  ... the same word, when the sound holds it, stays (a pause detector that is wrong costs nothing)',len(out)==len(words),len(out))
out=RP.pass_Z(dict(),lp,[dict(w) for w in words],[])
check('  ... without a pause the likelihood alone removes nothing',len(out)==len(words),len(out))
vf2=types.SimpleNamespace(pauses=[dict(t0=2.85,t1=3.1,dur=0.25)])
out=RP.pass_Z(dict(vf=vf2),lp,[dict(w) for w in words],[])
check('  ... a short pause (under half a second) is a breath, not a gap the reciter jumped',len(out)==len(words),len(out))
wh=[dict(w,src='W') if w['g']==ghost else dict(w) for w in words]; out=RP.pass_Z(dict(vf=vf),lp,wh,[])
check('  ... a word that Whisper added because it heard it stays',ghost in [w['g'] for w in out])
# ---- 2. weak letters and chaining: 44:2:1-2 'wa-l-kitabi l-mubin' labelled 12:1:4-5, 44:3:1-2 labelled 12:2:1-2, 44:3:4-8 added by Whisper
t=10.0; true=[(G(44,2,1),t,t+1.0),(G(44,2,2),t+1.1,t+2.0),(G(44,3,1),t+3.0,t+3.8),(G(44,3,2),t+3.9,t+4.8)]
w44=[W(G(44,3,w),t+5.0+0.9*(w-4),t+5.8+0.9*(w-4),src='W') for w in range(4,9)]
lpn=synth([(a,b,g) for g,a,b in true]+[(x['start'],x['end'],x['g']) for x in w44],t+12.0)
ws=[W(G(12,1,4),true[0][1],true[0][2]),W(G(12,1,5),true[1][1],true[1][2]),W(G(12,2,1),true[2][1],true[2][2]),W(G(12,2,2),true[3][1],true[3][2])]+w44
out,moved=NA.place(ws,lp=lpn); L=[WORDS[w['g']][:3] for w in sorted(out,key=lambda w:w['start'])]
check('the phrase before a verse that Whisper placed is the verse before it, through a weak letter (12:1:4-5 12:2:1-2 -> 44:2:1-2 44:3:1-2)',L[:4]==[(44,2,1),(44,2,2),(44,3,1),(44,3,2)],L[:6])
out,moved=NA.place(ws); L=[WORDS[w['g']][:3] for w in sorted(out,key=lambda w:w['start'])]
check('  ... without the sound only letter-for-letter places count: 44:3:1-2 is found, the weak-letter place is not',L[2:4]==[(44,3,1),(44,3,2)] and L[0]==(12,1,4),L[:4])
lp_bad=synth([(x['start'],x['end'],x['g']) for x in w44]+[(true[2][1],true[2][2],true[2][0]),(true[3][1],true[3][2],true[3][0]),(true[0][1],true[0][2],G(12,1,4)),(true[1][1],true[1][2],G(12,1,5))],t+12.0)
out,moved=NA.place(ws,lp=lp_bad); L=[WORDS[w['g']][:3] for w in sorted(out,key=lambda w:w['start'])]
check('  ... when the sound fits the decoded place and not the weak-letter one, the decoded place stays',L[0]==(12,1,4),L[:4])
# ---- 3. rival candidates of pass H
sp=[(10.0,10.8,G(100,1,1)),(10.9,11.8,G(100,1,2)),(12.5,13.3,G(100,2,1)),(13.4,14.2,G(100,2,2))]; lph=synth(sp,16.0)
tail=dict(ok=True,add=[G(1,2,1),G(1,2,2),G(1,2,3)],spot=[(G(1,2,1),10.0,10.4),(G(1,2,2),10.5,11.0),(G(1,2,3),11.1,11.8)],dll=2.1)
head=dict(ok=True,add=[G(100,1,1),G(100,1,2)],spot=[(G(100,1,1),10.0,10.8),(G(100,1,2),10.9,11.8)],dll=-0.01)
order=RP._rank_rivals([tail,head],lph)
check('two candidates that want the same sound: the one the sound fits goes first, whatever their dll',order[0] is head,[c['dll'] for c in order])
far=dict(ok=True,add=[G(5,1,1)],spot=[(G(5,1,1),14.5,14.9)],dll=7.0)
order=RP._rank_rivals([tail,head,far],lph)
check('  ... a candidate with no rival keeps its place by dll',order[0] is far,[c['dll'] for c in order])
# ---- 4. ghosts
A=[W(G(1,1,1)+10,5.0,5.5),W(G(1,1,1)+11,5.5,6.0),W(G(1,1,1)+30,8.0,8.02),W(G(1,1,1)+40,9.0,9.5)]
gh=EC.ghosts(A); check('a decoder spike of two frames with no neighbour of the text is a ghost',id(A[2]) in gh and len(gh)==1,len(gh))
B=[W(G(1,1,1)+10,5.0,5.5),W(G(1,1,1)+11,5.5,5.53)]
check('  ... a short word that the text continues from is not',EC.ghosts(B)==set())
# ---- 5. an excursion into another surah inside a verse that goes on
sp=[(1.0+0.9*(w-5),1.8+0.9*(w-5),G(98,1,w)) for w in range(5,13)]; lpr=synth(sp,10.0)
wsr=[W(G(98,1,w),1.0+0.9*(w-5),1.8+0.9*(w-5)) for w in (5,6,7,8,9)]+[W(G(97,5,2),5.0,5.8),W(G(97,5,3),5.9,6.7)]+[W(G(98,1,w),1.0+0.9*(w-5),1.8+0.9*(w-5)) for w in (11,12)]
wsr=sorted(wsr,key=lambda w:w['start'])
d=[]; out=RA.pass_realign({},lpr,[dict(w) for w in wsr],d); L=[WORDS[w['g']][:3] for w in sorted(out,key=lambda w:w['start'])]
check('two words of another surah between the words of a verse that goes on are replaced by the verse (97:5:2-3 -> 98:1:10)',all(x[0]==98 for x in L) and (98,1,10) in L,L)
out=RA.pass_realign({},lpr,[dict(w) for w in wsr],[],src=('k','wav'),readers=lambda a,b,gs,gone: True)
check('  ... unless every clip reader writes them',any(WORDS[w['g']][0]==97 for w in out))
# ---- 6. a word of another surah in a one-surah recitation
_RC0=RP._readers_contain
base=[W(G(35,22,w),1.0+0.8*(w-1),1.7+0.8*(w-1)) for w in (1,2,3)]; fo=[W(G(5,7,w),5.0+0.8*(w-14),5.7+0.8*(w-14)) for w in (14,15,16,17)]; aft=[W(G(35,23,w),10.0+0.8*(w-1),10.7+0.8*(w-1)) for w in (1,2,3)]
allw=base+fo+aft
out=RP.pass_foreign(dict(prior_surah=35),None,[dict(w) for w in allw],[])
check('a run of another surah between the words of the recitation goes',all(WORDS[w['g']][0]==35 for w in out) and len(out)==6,[WORDS[w['g']][:3] for w in out])
out=RP.pass_foreign(dict(),None,[dict(w) for w in allw],[])
check('  ... a recording without a dominant surah is not touched',len(out)==len(allw))
out=RP.pass_foreign(dict(prior_surah=35),None,[dict(w,src='quote') if WORDS[w['g']][0]==5 else dict(w) for w in allw],[])
check('  ... a quotation found by its letters stays',len(out)==len(allw))
out=RP.pass_foreign(dict(prior_surah=35),None,[dict(w,src='W') if WORDS[w['g']][0]==5 else dict(w) for w in allw],[])
check('  ... words that Whisper added go too when the readers do not both write them (its reading of noise nominates look-alikes)',len(out)==6)
RP._readers_contain=lambda *a,**k: True
out=RP.pass_foreign(dict(prior_surah=35),None,[dict(w,src='W') if WORDS[w['g']][0]==5 else dict(w) for w in allw],[],src=('k','wav'))
check('  ... and stay when both readers write them',len(out)==len(allw))
RP._readings_hold=getattr(RP,'_readings_hold_orig',RP._readings_hold)
out=RP.pass_foreign(dict(prior_surah=35),None,[dict(w) for w in allw],[],src=('k','wav'))
RP._readings_hold_orig=getattr(RP,'_readings_hold_orig',RP._readings_hold)
RP._readers_contain=lambda *a,**k: True
out=RP.pass_foreign(dict(prior_surah=35),None,[dict(w) for w in allw],[],src=('k','wav')); check('  ... every clip reader writes them: said, stays',len(out)==len(allw))
RP._readers_contain=lambda *a,**k: False
out=RP.pass_foreign(dict(prior_surah=35),None,[dict(w) for w in allw],[],src=('k','wav')); check('  ... no reader writes them: goes',len(out)==6)
RP._readings_hold=RP._readings_hold_orig; RP._readers_contain=_RC0
far=[W(G(5,7,w),30.0+0.8*(w-14),30.7+0.8*(w-14)) for w in (14,15)]
out=RP.pass_foreign(dict(prior_surah=35),None,[dict(w) for w in base+far],[]); check('  ... a run far from the recitation of the surah (a different passage) stays',len(out)==5)
# ---- 7. a held note holds one word
def fnote(a,b):
    n=int(total*100); f0=np.zeros(n,np.float32); per=np.full(n,0.3,np.float32); f0[int(a*100):int(b*100)]=150.0; per[int(a*100):int(b*100)]=1.0; return dict(f0=f0,per=per)
spec_all=synth(spec,total)          # the sound holds every word (the audit by likelihood has nothing to say)
out=RP.pass_Z(dict(feats=fnote(2.8,5.6)),spec_all,[dict(w) for w in words],[])
kept=[WORDS[w['g']][2] for w in out]; check('three whole words in one held note: the first stays, the others go',4 in kept and 5 not in kept and 6 not in kept and len(out)==len(words)-2,kept)
out=RP.pass_Z(dict(feats=fnote(2.8,4.7)),spec_all,[dict(w) for w in words],[])
check('  ... two whole words in a note are left alone (60 notes of 226 recordings hold one, one holds two, none three)',len(out)==len(words),[WORDS[w['g']][2] for w in out])
wh2=[dict(w,src='W') if WORDS[w['g']][2] in (5,6) else dict(w) for w in words]; out=RP.pass_Z(dict(feats=fnote(2.8,5.6)),spec_all,wh2,[])
check('  ... words that Whisper added because it heard them stay',len(out)==len(words),[WORDS[w['g']][2] for w in out])
# ---- 8. the verse audit
def seg(i,su,ay,w0,w1,t0,dt=0.6): return dict(id=i,type='verse',surah=su,ayah=ay,word_range=[w0,w1],start=t0,end=t0+dt*(w1-w0+1),words=[[t0+dt*k,t0+dt*k+0.5] for k in range(w1-w0+1)])
J=dict(summary=dict(duration=60.0),segments=[seg(1,75,34,1,3,5.0),seg(2,75,35,1,4,12.0),seg(3,2,255,1,3,30.0),seg(4,75,34,1,2,40.0)])
units=[(75,34,5.0,7.0),(75,35,12.0,15.0),(75,36,29.0,34.0),(75,34,38.0,40.0)]
wv,ph=VAU.audit(J,units)
check('a caption under another verse than the truth unit it lies in is flagged (2:255 inside 75:36)',[g[:2] for g in wv]==[(2,255),(2,255),(2,255)],wv)
J2=dict(summary=dict(duration=60.0),segments=[seg(1,75,34,1,3,5.0),seg(2,75,35,1,4,12.0)]); wv,ph=VAU.audit(J2,[(75,34,5.0,7.0),(75,35,12.0,15.0)])
check('  ... a correct result is clean',wv==[] and ph==[],(wv,ph))
J3=dict(summary=dict(duration=60.0),segments=[seg(1,75,34,1,3,5.0),seg(2,75,35,1,4,45.0)]); wv,ph=VAU.audit(J3,[(75,34,5.0,7.0)])
check('  ... words where nothing was recited are a phantom',len(ph)==4 and wv==[],(wv,ph))
J4=dict(summary=dict(duration=60.0),segments=[seg(1,1,1,1,4,3.0),seg(2,75,34,1,3,5.0)]); wv,ph=VAU.audit(J4,[(75,34,5.0,7.0)])
check('  ... a basmala in a file whose truth does not list it is not counted',wv==[] and ph==[],(wv,ph))
a,b=(27,81),(30,53); check('  ... verses that sound the same are the same verse for a viewer (27:81 / 30:53)',VAU.twin(a,b))
# ---- 10. the lone first word of 1:2 after a basmala
bsm=[W(G(1,1,w),1.0+0.6*(w-1),1.5+0.6*(w-1)) for w in (1,2,3,4)]; hm=W(G(1,2,1),4.5,8.5)
orig=RP._readings_hold
RP._readings_hold=lambda *a,**k: False
out=RP.pass_lone_fatiha({},None,[dict(w) for w in bsm+[hm]],[],'k','wav'); check('a lone 1:2:1 right after the basmala that no reader writes goes (the letter opener Ha-Mim)',len(out)==4,[WORDS[w['g']][:3] for w in out])
RP._readings_hold=lambda *a,**k: True
out=RP.pass_lone_fatiha({},None,[dict(w) for w in bsm+[hm]],[],'k','wav'); check('  ... when every reader writes it, it stays (a Fatiha)',len(out)==5)
RP._readings_hold=lambda *a,**k: False
cont=W(G(1,2,2),8.6,9.0); out=RP.pass_lone_fatiha({},None,[dict(w) for w in bsm+[hm,cont]],[],'k','wav'); check('  ... when 1:2:2 follows it is the Fatiha',len(out)==6)
out=RP.pass_lone_fatiha({},None,[dict(w) for w in [W(G(1,2,1),4.5,8.5)]],[],'k','wav'); check('  ... without a basmala before it the word is not this pass\'s',len(out)==1)
RP._readings_hold=orig
# ---- 11. a letter opener owns its sound
op=W(G(44,1,1),59.96,62.98); stub=W(G(41,2,4),59.96,60.06); nxt=W(G(44,2,1),63.5,64.5)
out=RP.drop_under_openers([stub,op,nxt],[]); check('a 0.1 s word of another verse inside the span of a longer word goes',[WORDS[w['g']][:2] for w in out]==[(44,1),(44,2)],[WORDS[w['g']][:3] for w in out])
long_=W(G(41,2,4),60.0,60.9); out=RP.drop_under_openers([long_,op,nxt],[]); check('  ... a real word (0.9 s) of another verse is left to the other passes',len(out)==3)
op2=W(G(44,1,1),59.96,62.40,src='C1'); rep=W(G(41,2,4),59.96,62.36,src='B')
out=RP.drop_under_openers([rep,op2,nxt],[]); check('a word of another verse that pass B laid over the sound of a confirmed letter opener goes',[WORDS[w['g']][:2] for w in out]==[(44,1),(44,2)],[WORDS[w['g']][:3] for w in out])
out=RP.drop_under_openers([dict(rep,src='W'),op2,nxt],[]); check('  ... a word that Whisper heard stays',len(out)==3)
onesided=base+fo          # the words after the run are 14 s away (sound the decoder could not read): the run still stands beside the recitation on one side
out=RP.pass_foreign(dict(prior_surah=35),None,[dict(w) for w in onesided],[]); check('  ... a run beside the recitation on ONE side only (the other side is unread sound) goes too',len(out)==3,len(out))
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
