"""tests/test_narrative.py - tools/narrative.py: the story of the recitation places a phrase whose sound stands in several places of the text (Round 27).
  1. 'awla laka fa-awla' after 'thumma' is 75:35:2-4, not a restart of 75:34 (the story with the whole verse 35 and no verse left unfinished is cheaper); a verse that is the tail of another ('tilka ayatu l-kitabi l-hakim')
     is the whole verse 31:2 rather than the end of 10:1 whose first word was never heard; one word that opens two verses ('wa-fi' 51:19 / 51:20) goes on into the run after it
  2. nothing else moves: a clean recitation, a repeat of a whole verse, a run whose label came from independent evidence, a phrase with too many look-alikes, a surah that opens after the basmala
usage: python tests/test_narrative.py"""
import sys,os,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import narrative as NA
from qtext import VERSE_START,WORDS
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''))
    if not ok: bad.append(name)
def run(s,a,w0,w1,t0,src='q',step=0.5):
    """the words w0..w1 of s:a, one every `step` s from t0"""
    return [dict(g=VERSE_START[(s,a)]+w-1,start=round(t0+(w-w0)*step,3),end=round(t0+(w-w0)*step+0.4,3),src=src) for w in range(w0,w1+1)]
lab=lambda ws: [WORDS[w['g']][:3] for w in sorted(ws,key=lambda w:w['start'])]
# 1a. 75:34 (3 words), then 'thumma' (75:35:1), then the same three sounds labelled 75:34 again, then 75:35:1-4: the second 75:34 is 75:35:2-4
ws=run(75,33,1,5,10.0)+run(75,34,1,3,20.2)+run(75,35,1,1,23.0)+run(75,34,1,3,23.5)+run(75,35,1,4,27.4)+run(75,36,1,5,31.5)
out,moved=NA.place(ws); L=lab(out)
check('a phrase that is the end of the next verse goes on from the word before it (75:34:1-3 -> 75:35:2-4)',[(75,35,2),(75,35,3),(75,35,4)]==L[L.index((75,35,1))+1:L.index((75,35,1))+4] and len(moved)==1,moved)
# 1b. a whole verse that is the end of another verse: 31:2 (4 words) decoded as 10:1:2-5, between runs of other surahs
ws=run(29,3,6,11,90.0)+run(10,1,2,5,104.8)+run(7,1,1,1,118.0)
out,moved=NA.place(ws); L=lab(out)
check('a whole verse is more likely than the end of another verse whose beginning was never heard (10:1:2-5 -> 31:2)',L[6:10]==[(31,2,1),(31,2,2),(31,2,3),(31,2,4)],L)
# 1c. a single word is never moved by this pass (repair.relabel_orphans is for words; a one-word move turned a breath into a second word of the next verse)
ws=run(51,18,1,4,50.0)+run(51,20,1,1,60.2)+run(51,19,2,4,62.1)
out,moved=NA.place(ws); L=lab(out)
check('one word that opens two verses stays where the decoder put it (no one-word moves)',(51,20,1) in L and moved==[],L)
# 1d. going on INSIDE a verse after a pause is no evidence: a montage of fragments jumps there too
ws=run(9,129,1,4,10.0)+run(3,2,1,5,14.0)+run(3,3,1,3,20.0)
out,moved=NA.place(ws); check('a run that could go on inside a verse after a long pause stays (a montage of fragments)',moved==[] and lab(out)==lab(ws),moved)
ws=run(9,129,1,4,10.0)+run(3,2,1,5,12.0)+run(3,3,1,3,20.0)
out,moved=NA.place(ws); check('  ... right behind the words before it (a flow of 0.1 s) it does go on (the twin of 3:2:1-5 is 9:129:5-9)',len(moved)==1 and moved[0][1]==VERSE_START[(9,129)]+4,moved)
# 2. controls
ws=run(75,30,1,4,0.0)+run(75,31,1,4,6.0)+run(75,32,1,3,10.0)+run(75,33,1,5,14.0)
out,moved=NA.place(ws); check('a clean recitation is not touched',moved==[] and lab(out)==lab(ws))
ws=run(75,35,1,4,20.0)+run(75,35,1,4,27.0)+run(75,36,1,5,32.0)
out,moved=NA.place(ws); check('a repeat of a whole verse is not touched',moved==[] and lab(out)==lab(ws),moved)
ws=run(75,33,1,5,10.0)+run(75,34,1,3,20.2)+run(75,35,1,1,23.0)+run(75,34,1,3,23.5,src='quote')+run(75,35,1,4,27.4)
out,moved=NA.place(ws); check('a run whose label IS the evidence (a quotation found by its letters) keeps its label',moved==[] and lab(out)==lab(ws),moved)
ws=run(75,33,1,5,10.0)+run(75,34,1,3,20.2)+run(75,35,1,1,23.0)+run(75,34,1,3,23.5,src='W')+run(75,35,1,4,27.4)
out,moved=NA.place(ws); check('a run that Whisper found by its letters moves between letter-for-letter twins (the same text supports both places)',len(moved)==1 and moved[0][1]==VERSE_START[(75,35)]+1,moved)
ws=run(2,255,1,4,5.0)+run(2,255,1,4,15.0)
out,moved=NA.place(ws); check('a phrase with look-alikes that no neighbour decides stays where it is',moved==[],moved)
# the basmala opens a surah: the first verse after it is where it should be
bas=dict(g=next(i for i in range(len(WORDS)) if WORDS[i][0]==0),start=9.0,end=10.0,src='q')
ws=run(100,2,1,2,5.0)+[bas]+run(100,1,1,2,12.0)+run(100,2,1,2,13.2)
out,moved=NA.place(ws); check('a surah that opens after the basmala is placed at its first verse (nothing moved)',moved==[] and any(WORDS[w['g']][0]==0 for w in out),moved)
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
