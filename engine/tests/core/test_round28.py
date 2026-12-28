"""tests/test_round28.py - the system-level fixes of Round 28 (the tester's note 12), on synthetic input, no model loaded.
  1. narrative: a breath of 0.72 s inside a phrase does not cut it in two (13:7:1-3 | 13:7:4 and 13:27:8 after a 3-word skip: the four words are 13:27:1-4); a 3-word skip inside one verse costs less than a jump into another verse
  2. a formula that is the next words of the verse (27:30:5-8 = the basmala, 16:98:5-8 = the end of the isti'adha) is dropped, the verse's words stand; a real formula after another verse stays
  3. repeat by example: next-verse words are not copied onto an instance that is followed by a restart; the template's own UNFINISHED next-verse words are its verse's last word held (96:6 x3 then 96:8)
  5. confidence (calibrated rule) and the review summary: a weak / short look-alike / too fast caption is `low` with its codes, a letter opener is never weak_sound, the review lists the warnings that ask for a check
  6. a quotation block that opens a surah (the Fatiha of every rak'ah between two takbirs) is a recitation; inside a quotation block every word must be heard (17:1:6-9 laid over 'fi l-masjidi l-aqsa' go, and the 2 words left, 'al-masjid al-aqsa', are no quotation)
  4. quotations inside speech (the owner's decision on the taraweeh supplications): a short stretch of verse captions with voiced sound that no caption explains on BOTH sides is flagged `quoted`, nothing else changes
usage: python tests/test_round28.py"""
import sys,os,warnings; warnings.filterwarnings('ignore')
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
from quran_engine.core import narrative as NA,repair as RP,complete as CP
from quran_engine.core.qtext import VERSE_START,WORDS
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''))
    if not ok: bad.append(name)
G=lambda s,a,w: VERSE_START[(s,a)]+w-1
def W(s,a,w,t0,t1,src='q'): return dict(g=G(s,a,w),start=t0,end=t1,src=src)
lab=lambda w: tuple(WORDS[w['g']][:3])
# ---- 1. narrative
tail=[W(13,27,k,288.0+0.8*(k-10),288.7+0.8*(k-10)) for k in range(10,16)]
words=[W(13,7,1,269.48,270.84),W(13,7,2,271.0,272.88),W(13,7,3,273.2,274.08),W(13,7,4,274.8,275.88),W(13,27,8,280.08,280.78),W(13,27,9,280.9,282.06)]+tail
out,moved=NA.place(words)
check('narrative: the breath inside the phrase does not cut it: 13:7:1-4 is ONE run and is placed as 13:27:1-4 (3 words skipped, the verse goes on)',[lab(w) for w in out[:4]]==[(13,27,1),(13,27,2),(13,27,3),(13,27,4)] and len(NA.runs_of(words)[0])==4,[lab(w) for w in out[:5]])
check('narrative: the words after the skip stay',[lab(w) for w in out[4:6]]==[(13,27,8),(13,27,9)])
check('narrative: a skip of 3 words inside a verse costs less than a jump into another verse, 6 words still do, 7 do not',NA.seam(G(13,27,4),G(13,27,8))==4.0 and NA.seam(G(13,27,4),G(13,27,11))<NA.seam(G(13,7,4),G(13,27,8)) and NA.seam(G(13,27,4),G(13,27,12))==NA.seam(G(13,7,4),G(13,27,8)),(NA.seam(G(13,27,4),G(13,27,8)),NA.seam(G(13,27,4),G(13,27,11)),NA.seam(G(13,27,4),G(13,27,12)),NA.seam(G(13,7,4),G(13,27,8))))
o2,m2=NA.place(words[:6])
check('narrative: with nothing after the skip the cheaper story is still the one that goes on inside one verse (a 2-word run can only move a word or two, so the 4-word run moves)',[lab(w) for w in o2[:6]]==[(13,27,1),(13,27,2),(13,27,3),(13,27,4),(13,27,8),(13,27,9)],[lab(w) for w in o2])
fr=[W(13,7,1,10.0,10.8),W(13,7,2,10.9,11.6),W(13,7,3,11.7,12.5),W(13,7,4,19.0,19.6)]
check('narrative: a pause longer than RUN_GAP_S still ends a run',[len(r) for r in NA.runs_of(fr)]==[3,1])
# ---- 2. formula inside a verse
def fw(name,i,t0,t1): return dict(g={'basmala':77434,'istiadha':77429}[name]+i,start=t0,end=t1,src='basmala')
head=[W(27,30,1,25.06,26.06),W(27,30,2,26.36,26.96),W(27,30,3,27.06,28.20),W(27,30,4,28.32,29.48)]
ws=head+[fw('basmala',i,29.8+1.1*i,30.7+1.1*i) for i in range(4)]+[W(27,31,1,35.64,36.18)]
d=[]; r=RP.pass_formula_in_verse([dict(w) for w in ws],d)
check('formula in verse: the basmala after 27:30:4 becomes 27:30:5-8 on its own time',[lab(w) for w in r]==[(27,30,k) for k in range(1,9)]+[(27,31,1)] and abs(r[4]['start']-29.8)<1e-6 and d and d[0]['p']=='FV',[lab(w) for w in r])
ws2=head+[W(27,30,5,29.8,30.2,'L'),W(27,30,6,30.2,31.4,'L'),W(27,30,7,31.4,32.8,'L'),W(27,30,8,32.8,34.38,'L')]+[fw('basmala',i,29.8+1.1*i,30.7+1.1*i) for i in range(4)]+[W(27,31,1,35.64,36.18)]
r2=RP.pass_formula_in_verse([dict(w) for w in ws2],[])
check('formula in verse: when the verse words are already laid, only the formula goes (no duplicates)',[lab(w) for w in r2]==[(27,30,k) for k in range(1,9)]+[(27,31,1)],[lab(w) for w in r2])
ws2b=head+[W(27,30,5,30.3,31.4)]+[fw('basmala',0,31.0,31.6),fw('basmala',1,31.7,32.4)]+[W(27,30,7,32.9,33.5),fw('basmala',3,34.0,35.0)]+[W(27,31,1,40.0,40.6)]
r2b=RP.pass_formula_in_verse([dict(w) for w in ws2b],[])
check('formula in verse (reverb: the verse word 5 AND the formula words 1-2 stand, word 6 and 8 are missing): the formula goes, 27:30:1-8 each once',sorted(lab(w) for w in r2b if WORDS[w['g']][0]==27)[:8]==[(27,30,k) for k in range(1,9)] and not any(WORDS[w['g']][0]<=0 for w in r2b) and sum(1 for w in r2b if lab(w)==(27,30,5))==1,[lab(w) for w in r2b])
ws3=[W(36,1,1,5.0,6.0),W(36,1,2,6.1,7.0)]+[fw('basmala',i,8.0+1.0*i,8.9+1.0*i) for i in range(4)]+[W(36,2,1,13.0,13.6)]
r3=RP.pass_formula_in_verse([dict(w) for w in ws3],[])
check('formula in verse: a basmala after another verse (no head of 27:30 before it) stays',len(r3)==len(ws3) and sum(1 for w in r3 if WORDS[w['g']][0]==0)==4)
ws4=head+[fw('basmala',i,45.0+1.1*i,45.9+1.1*i) for i in range(4)]
check('formula in verse: a basmala far (> 8 s) after 27:30:4 is a real basmala and stays',sum(1 for w in RP.pass_formula_in_verse([dict(w) for w in ws4],[]) if WORDS[w['g']][0]==0)==4)
check('formula in verse: ONE word of the head is no head (a clipped start), the basmala stays',sum(1 for w in RP.pass_formula_in_verse([dict(w) for w in [head[3]]+ws[4:8]],[]) if WORDS[w['g']][0]==0)==4)
ist=[W(16,98,1,1.0,1.6),W(16,98,2,1.7,2.4),W(16,98,3,2.5,3.2),W(16,98,4,3.3,4.3)]+[fw('istiadha',i,4.5+0.9*(i-1),5.3+0.9*(i-1)) for i in range(1,5)]
r5=RP.pass_formula_in_verse([dict(w) for w in ist],[])
check('formula in verse: the end of the isti\'adha after 16:98:4 is 16:98:5-8',[lab(w) for w in r5]==[(16,98,k) for k in range(1,9)],[lab(w) for w in r5])
ist2=[W(16,98,1,1.0,1.6),W(16,98,2,1.7,2.4),W(16,98,3,2.5,3.2),W(16,98,4,3.3,4.3)]+[fw('istiadha',i,4.5+0.7*i,5.1+0.7*i) for i in range(0,5)]
r6=RP.pass_formula_in_verse([dict(w) for w in ist2],[])
check('formula in verse: a full isti\'adha (a\'udhu ...) after 16:98:4: its words 2-5 are the verse, its first word stays',sum(1 for w in r6 if WORDS[w['g']][0]==-1)==1 and [lab(w) for w in r6 if WORDS[w['g']][0]==16]==[(16,98,k) for k in range(1,9)],[lab(w) for w in r6])
ist3=[W(16,98,1,49.76,50.32),W(16,98,2,50.52,51.16),W(16,98,3,51.28,52.32),W(16,98,4,52.48,55.28)]+[fw('istiadha',0,52.48,53.38),fw('istiadha',1,53.44,54.24),fw('istiadha',2,54.36,54.64),fw('istiadha',3,54.68,55.82),W(16,98,8,55.88,58.78)]
r7=RP.pass_formula_in_verse([dict(w) for w in ist3],[])
check('formula in verse: verse word 4 stretched over the whole formula: 16:98:1-8, word 4 ends where word 5 begins, the lone a\'udhu on it goes',[lab(w) for w in sorted(r7,key=lambda w:w['start'])]==[(16,98,k) for k in range(1,9)] and not any(WORDS[w['g']][0]<=0 for w in r7) and abs([w for w in r7 if lab(w)==(16,98,4)][0]['end']-53.44)<1e-6,[(lab(w),w['start'],w['end']) for w in r7])
# ---- 3. repeat by example: held ends (the consequence of a refused copy)
from quran_engine.core import complete as CP
inst=[W(96,6,1,32.05,32.56),W(96,6,2,34.3,35.34),W(96,6,3,35.42,37.22),W(96,6,4,37.22,37.42)]
tail=[W(96,7,1,38.16,38.30,'L'),W(96,7,2,38.30,38.64,'L')]
cur=[dict(w) for w in inst+tail+[W(96,8,1,39.72,41.2)]]; tw=[cur[0],cur[1],cur[2],cur[3],cur[4],cur[5]]; rows=[]
r=CP.held_ends(cur,[tw],rows)
check('repeat: an unfinished next verse (96:7:1-2 of 3) after a refused template is the held end of 96:6:4: it goes, 96:6:4 keeps its time',[lab(w) for w in r]==[(96,6,1),(96,6,2),(96,6,3),(96,6,4),(96,8,1)] and abs(r[3]['end']-38.64)<1e-6 and rows and rows[0]['kind']=='held-end',[(lab(w),w['end']) for w in r])
cur2=[dict(w) for w in inst+tail+[W(96,7,3,38.7,39.5)]+[W(96,8,1,39.72,41.2)]]; tw2=cur2[:6]
r2=CP.held_ends(cur2,[tw2],[])
check('repeat: a next verse that is FINISHED (96:7:1-3) is kept: the reciter went on',[lab(w) for w in r2]==[lab(w) for w in cur2])
cur3=[dict(w) for w in inst+[W(96,7,2,38.30,38.64,'L')]]; r3=CP.held_ends(cur3,[cur3[:5]],[])
check('repeat: next-verse words that do not start at its first word are not touched',len(r3)==len(cur3))
check('repeat: the restart window is part of the gate (2 s)',CP.P_GATE.get('restart_s')==2.0)
# ---- 5. confidence and review
from quran_engine.core import qjson2 as QJ
segs=[dict(ws=[W(96,12,1,73.6,74.0)]),dict(ws=[W(36,1,1,0.0,2.7)]),dict(ws=[W(2,255,1,10.0,14.0),W(2,255,2,14.1,15.0)]),dict(ws=[W(2,2,1,5.0,5.4)])]
out=[dict(id=i+1,type='verse') for i in range(4)]
fake=[dict(i=0,z=0.5,dur=0.4,alike=3,rate=6.0),dict(i=1,z=1.4,dur=2.7,alike=0,rate=12.0),dict(i=2,z=9.0,dur=5.0,alike=0,rate=4.0),dict(i=3,z=8.0,dur=0.4,alike=0,rate=11.0)]
_ce=QJ._caption_evidence; QJ._caption_evidence=lambda an,o,s: fake
try: QJ._confidence({},out,segs)
finally: QJ._caption_evidence=_ce
check('confidence: a weak, short look-alike caption is low with both codes',out[0].get('confidence')=='low' and out[0]['doubt']==['weak_sound','short_lookalike'],out[0])
check('confidence: a letter opener (Ya Sin, spelled by letter names) is never weak_sound / too_fast',out[1].get('confidence') is None,out[1])
check('confidence: a well supported caption carries nothing',out[2].get('confidence') is None and 'doubt' not in out[2])
check('confidence: faster than any recitation is too_fast',out[3].get('doubt')==['too_fast'],out[3])
check('confidence: the rule constants are the calibrated ones',QJ.CONF_RULE==dict(z=2.0,short=0.8,alike=1,rate=10.0))
check('review: informational codes do not ask for a review, the others do',{'quoted_in_speech','stereo_out_of_phase','no_sound','words_skipped'}.isdisjoint(QJ.REVIEW_CODES) and {'words_missing','mostly_unexplained','verse_open_start'}<=QJ.REVIEW_CODES)
# ---- 4. quotations inside speech
from quran_engine.core import qjson2 as QJ
class VF:
    def __init__(s,units): s.u=units
    def units(s,m): return s.u
def seg(t0,t1,su=2,ay=201,w=(4,14),typ='verse'): return dict(type=typ,surah=su,ayah=ay,word_range=list(w),words=[[t0,t0+0.5],[t1-0.5,t1]])
def run(units,segs,dur=400.0):
    out=[dict(d) for d in segs]; w=QJ._audit_quotations(dict(vf=VF(units),dur=dur),out); return out,w
o,w=run([(0,9.5),(10,16),(16.5,30)],[seg(10,16)])
check('quotation: ONE short chain with speech on both sides is flagged, with one warning that lists it',o[0].get('quoted') is True and len(w)==1 and w[0]['code']=='quoted_in_speech' and w[0]['ranges']==[[10.0,16.0]],(o,w))
o,w=run([(0,3.5),(10,16),(16.5,30)],[seg(10,16)])
check('quotation: a hole of 3.5 s of voiced sound beside a chain is NOT speech (a recitation next to a hole the engine could not fill is never marked)',not o[0].get('quoted') and w==[])
o,w=run([(10,16),(16.5,30)],[seg(10,16)])
check('quotation: speech on ONE side only (a recitation that ends with a prayer) is not flagged',not o[0].get('quoted') and w==[])
chain=[seg(10+10*i,19.8+10*i,su=3,ay=190+i,w=(1,10)) for i in range(7)]          # 70 s of consecutive verses of one surah between two talks
o,w=run([(0,9.5),(10,80),(80.5,100)],chain)
check('quotation: a long continuous recitation (70 s, verse after verse) between two talks is a recitation, never flagged',not any(d.get('quoted') for d in o) and w==[])
prayer=[seg(10,21,2,201,(4,14)),seg(21.4,32,3,192,(1,7)),seg(32.3,45,3,193,(1,16)),seg(45.4,62,3,194,(1,14)),seg(62.4,100,2,286,(13,49))]          # the shape of the taraweeh closing prayer: 90 s, the text jumps to another surah and back
o,w=run([(0,9.5),(10,100),(100.5,120)],prayer)
check('quotation: several chains strung together (the text jumps to another surah and back) between speech: a quotation block of 90 s is flagged',all(d.get('quoted') for d in o) and len(w)==1 and w[0]['ranges']==[[10.0,100.0]],(o,w))
o,w=run([(0,9.5),(10,100),(100.5,120)],prayer[:1]+prayer[3:4]+prayer[2:3])
check('quotation: a skip FORWARD inside one surah is no jump (3:194 before 3:193 is, and is flagged only because the text goes back)',all(d.get('quoted') for d in o))
fw=[seg(10,21,3,190,(1,10)),seg(21.4,32,3,192,(1,7)),seg(32.3,45,3,194,(1,16))]
o,w=run([(0,9.5),(10,100),(100.5,120)],fw*0+[seg(10,40,3,190,(1,10)),seg(40.4,70,3,192,(1,7)),seg(70.4,100,3,194,(1,16))])
check('quotation: verses skipped inside one surah (190, 192, 194) are one recitation: a 90 s block without a jump back is not flagged',not any(d.get('quoted') for d in o) and w==[])
long_block=[seg(10+60*i,69+60*i,2,201+i%2*85,(1,9)) for i in range(5)]
o,w=run([(0,9.5),(10,310),(310.5,330)],long_block)
check('quotation: a block longer than 180 s is never flagged, jumps or not',not any(d.get('quoted') for d in o))
o,w=run([(0,9.5),(10,13),(13.8,17),(17.5,30)],[seg(10,13,2,201,(4,6)),seg(13.8,17,2,201,(7,9))])
check('quotation: two captions 0.8 s apart with no sound between are ONE block',all(d.get('quoted') for d in o) and len(w[0]['ranges'])==1,(o,w))
o,w=run([(0,9.5),(10,13),(13.2,20),(20.2,23),(23.5,40)],[seg(10,13,2,201,(4,6)),seg(20.2,23,3,8,(1,4))])
check('quotation: 7 s of voiced sound that no caption explains between two captions (more than a hole inside a chain) makes two blocks',all(d.get('quoted') for d in o) and len(w[0]['ranges'])==2,(o,w))
o,w=run([(0,9.5),(10,13),(13.2,20),(20.2,23),(23.5,40)],[seg(10,13,2,201,(4,6)),seg(20.2,23,2,201,(7,9))])
check('quotation: ... also when the second goes on in the text (2:201:4-6, 7 s, 2:201:7-9): the text runs on ONE side of each block only',all(d.get('quoted') for d in o) and len(w[0]['ranges'])==2,(o,w))
o,w=run([(0,9.5),(10,10.4),(10.5,30),(30.5,35),(35.5,60)],[seg(10,10.4,34,4,(8,8)),seg(30.5,35,34,5,(1,11))])
check('quotation: a phantom word of the verse before (34:4:8) does not turn the quotation of 34:5 into a recitation',any(d.get('quoted') and d['ayah']==5 for d in o),(o,w))
o,w=run([(0,9.5),(10,16),(16.5,30)],[seg(10,16,typ='basmala')])
check('quotation: a basmala caption is not a quotation',not o[0].get('quoted') and w==[])
check('quotation: no voice-flow layer, no flag',QJ._audit_quotations(dict(dur=10.0),[seg(1,2)])==[])
o,w=run([(0,9.5),(10,16),(16.5,30)],[seg(10,16)]); b=seg(10,16)
check('quotation: nothing but the flag is added to a segment (the helper keys are removed)',{k:v for k,v in o[0].items() if k!='quoted'}==b,o[0])
# a hole INSIDE a chain (the repeat folded into one caption: 3.6 s between 2:286:44-45 and 2:286:44-49) does not split the block; it is judged as one
holey=[seg(10,21,2,201,(4,14)),seg(21.4,32,3,192,(1,7)),seg(32.4,66,2,286,(13,45)),seg(69.6,78,2,286,(44,49))]
o,w=run([(0,9.5),(10,78),(78.5,100)],holey)
check('quotation: a 3.6 s hole between two captions that go on in the text does not split the block: the whole block is flagged',all(d.get('quoted') for d in o) and len(w[0]['ranges'])==1 and w[0]['ranges'][0]==[10.0,78.0],(o,w))
holey_rec=[seg(10,40,3,190,(1,10)),seg(43.6,70,3,190,(11,20)),seg(73.6,100,3,191,(1,12))]          # a RECITATION (the text goes on) with two holes of 3.6 s, 90 s, between talks
o,w=run([(0,9.5),(10,100),(100.5,120)],holey_rec)
check('quotation: a long recitation with holes in it is ONE long chain between two talks: never flagged',not any(d.get('quoted') for d in o) and w==[])
o,w=run([(0,9.5),(10,16),(21,27),(27.5,40)],[seg(10,16,2,201,(4,8)),seg(21,27,2,201,(9,14))])
check('quotation: a hole of 5 s between captions that continue each other joins them (one 17 s block between speech)',all(d.get('quoted') for d in o) and len(w[0]['ranges'])==1,(o,w))
o,w=run([(0,9.5),(10,45)],[seg(10,16,2,201,(4,8)),seg(22.5,28.5,3,5,(1,6))],dur=60.0)
check('quotation: a hole before a JUMP to another surah is no hole inside a chain: two blocks',len(w)==1 and len(w[0]['ranges'])==2 and all(d.get('quoted') for d in o),(o,w))
# ---- 6. the Fatiha between takbirs; every word of a quotation is heard
import numpy as np; from quran_engine.core import probe as PB,ctcdec as C
o,w=run([(0,9.5),(10,40),(40.5,60)],[seg(10,13,1,2,(1,4)),seg(13.4,16,1,3,(1,2)),seg(16.4,40,1,7,(1,9))])
check('quotation: a chain that OPENS a surah (the Fatiha from 1:2, between takbirs) is a recitation, never marked',not any(d.get('quoted') for d in o) and w==[],(o,w))
o,w=run([(0,9.5),(10,40),(40.5,60)],[seg(10,25,36,12,(1,8)),seg(25.4,40,36,13,(1,6))])
check('quotation: ... a short chain from the middle of a surah between speech still is one',all(d.get('quoted') for d in o))
FR=0.02; V=len(C.VOCAB)
def synth(spec,total):
    n=int(total/FR); lp=np.full((n,V),np.log(1e-8),np.float32); lp[:,0]=np.log(0.98)
    for a,b,g in spec:
        Ls=[int(x) for x in PB.word_letters(g)]
        for i,t_ in enumerate(Ls):
            f=int((a+(b-a)*(i+0.5)/len(Ls))/FR); lp[f,:]=np.log(1e-8); lp[f,t_]=np.log(0.97)
    return lp
class VF2:
    def __init__(s,u): s.u=u
    def units(s,m): return s.u
# a prayer: speech 0-20 s, 'al-masjid al-aqsa' said at 21-22.4 s, speech 23-40 s; the reader laid 17:1:6-11 over 20.0-22.4 s
lay=[W(17,1,6,20.0,20.3),W(17,1,7,20.3,20.6),W(17,1,8,20.6,20.9),W(17,1,9,20.9,21.0),W(17,1,10,21.0,21.7),W(17,1,11,21.7,22.4)]
lp=synth([(21.0,21.7,G(17,1,10)),(21.7,22.4,G(17,1,11))],45.0)
an={'vf':VF2([(0,19.8),(20.0,22.4),(23.0,40.0)]),'dur':45.0}; d=[]
r=RP.pass_quoted_words(an,lp,[dict(w) for w in lay],d)
check('quoted words: 17:1:6-9 (not in the sound) go, and the 2 heard words left are no quotation: nothing of 17:1 stays',r==[] and d and d[0]['p']=='QW',[lab(w) for w in r])
# a real quotation: 2:201:4-14 all said, inside speech
qs=[(20.0+0.8*i,20.7+0.8*i,G(2,201,4+i)) for i in range(11)]
lp2=synth(qs,45.0); an2={'vf':VF2([(0,19.8),(20.0,29.0),(29.5,45.0)]),'dur':45.0}
r2=RP.pass_quoted_words(an2,lp2,[W(2,201,4+i,a,b) for i,(a,b,g) in enumerate(qs)],[])
check('quoted words: a real quotation whose words are all heard is untouched',len(r2)==11)
# the same unheard words in a RECITATION (no speech around): untouched (the pass acts only on quotation blocks)
an3={'vf':VF2([(10.0,22.4)]),'dur':45.0}          # all the voiced sound is the recitation
r3=RP.pass_quoted_words(an3,lp,[W(17,1,1,10,11),W(17,1,2,11,12),W(17,1,3,12,13),W(17,1,4,13,14),W(17,1,5,14,20)]+[dict(w) for w in lay],[])
check('quoted words: outside a quotation block nothing is touched',len(r3)==11)
# a real quotation whose FIRST word is weak in the sound (7:178:1 'man') keeps it; a verse paused inside (2:128:12-13 | 1.6 s | 14-17) is one piece
qs=[(20.0+0.8*i,20.7+0.8*i,G(7,178,1+i)) for i in range(10)]
lp4=synth(qs[1:],45.0); an4={'vf':VF2([(0,19.8),(20.0,28.0),(28.5,45.0)]),'dur':45.0}
r4=RP.pass_quoted_words(an4,lp4,[W(7,178,1+i,a,b) for i,(a,b,g) in enumerate(qs)],[])
check('quoted words: a single weak word at the start of a heard quotation stays (exact beginnings)',len(r4)==10,[lab(w) for w in r4])
qs=[(20.0,20.4,G(2,128,12)),(20.5,21.2,G(2,128,13))]+[(22.8+0.8*i,23.5+0.8*i,G(2,128,14+i)) for i in range(4)]
lp5=synth(qs,45.0); an5={'vf':VF2([(0,19.8),(20.0,26.0),(26.5,45.0)]),'dur':45.0}
r5=RP.pass_quoted_words(an5,lp5,[W(2,128,12+i,a,b) for i,(a,b,g) in enumerate(qs)],[])
check('quoted words: two heard words that go on in the text after a 1.6 s pause are part of the quotation',len(r5)==6,[lab(w) for w in r5])
# two copies of 'la 'ilma lana' (a phantom at 20 s whose first word is not in the sound, the said one at 23 s) and the end of the verse said at 25.5 s: the end goes on from the NEAR copy, the far one is a fragment
qs=[(20.0,20.3,G(5,109,9)),(20.3,20.6,G(5,109,10)),(20.6,21.0,G(5,109,11)),(23.0,23.4,G(5,109,9)),(23.5,24.0,G(5,109,10)),(24.1,24.5,G(5,109,11))]+[(25.5+0.7*i,26.1+0.7*i,G(5,109,12+i)) for i in range(4)]
lp6=synth(qs[1:],45.0); an6={'vf':VF2([(0,19.8),(20.0,28.4),(29.0,45.0)]),'dur':45.0}
r6=RP.pass_quoted_words(an6,lp6,[W(5,109,9 if i in (0,3) else (10 if i in (1,4) else (11 if i in (2,5) else 12+i-6)),a,b) for i,(a,b,g) in enumerate(qs)],[])
check('quoted words: the rest of a verse continues the NEAREST copy of its words; the far copy is a fragment and goes',sorted(round(w['start'],1) for w in r6)==[23.0,23.5,24.1,25.5,26.2,26.9,27.6],[(lab(w),w['start']) for w in r6])
# the far copy's words overlap by a few frames (pass G): still one piece, still a fragment
r7=RP.pass_quoted_words(an6,lp6,[W(5,109,9 if i in (0,3) else (10 if i in (1,4) else (11 if i in (2,5) else 12+i-6)),a-(0.004 if i==1 else 0),b) for i,(a,b,g) in enumerate(qs)],[])
check('quoted words: words that overlap by a few frames still follow each other (the far copy goes whole)',sorted(round(w['start'],1) for w in r7)==[23.0,23.5,24.1,25.5,26.2,26.9,27.6],[(lab(w),w['start']) for w in r7])
# a noisy recitation 41:30 | unexplained voice | 41:31 | unexplained voice | 41:32: the text runs through, no quotation
o,w=run([(0,9.5),(10,40),(40.5,70),(70.5,80)],[seg(1,9.5,41,30,(1,10)),seg(20,38,41,31,(1,16)),seg(70.5,80,41,32,(1,4))])
check('quotation: a chain between two holes whose neighbours go on in the text (41:30 -> 41:31 -> 41:32) is a recitation',not any(d.get('quoted') for d in o) and w==[],(o,w))
print('\n%d check(s) failed: %s'%(len(bad),bad) if bad else '\nall passed'); sys.exit(1 if bad else 0)
