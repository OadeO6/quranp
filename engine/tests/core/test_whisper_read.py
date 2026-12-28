"""tests/test_whisper_read.py - a Whisper reading that hits the decoder's token limit is never returned cut off (docs/ISSUES.md Round 24).
  1. a window below the limit: ONE call, the model's text unchanged
  2. a window at the limit: read in pieces until no piece is at the limit; every second of audio is read once, in order
  3. a pause near the middle is where the cut goes
  4. a loop that never gets below the limit stops (depth / shortest piece)
usage: python tests/test_whisper_read.py      (no model is loaded: a fake one)"""
import sys,os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
import numpy as np,analyze_video as AV
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''),flush=True)
    if not ok: bad.append(name)
SR=16000
class Seg:
    def __init__(s,text,n,seek=0): s.text=text; s.tokens=[0]*n; s.seek=seek
class Fake:
    """'speaks' 18 tokens per second of audio (fast diacritized recitation); the text names the seconds of the audio (its samples hold the second they belong to)"""
    def __init__(s,rate=18): s.rate=rate; s.calls=[]
    def transcribe(s,x,**kw):
        s.calls.append(len(x)/SR); n=min(224,int(len(x)/SR*s.rate))
        secs=sorted({int(round(float(v)*1000)) for v in x[::SR//4] if v>0})
        if n>=224: secs=secs[:int(224/s.rate)]          # what is past the limit is never transcribed
        return iter([Seg(' '.join(str(v) for v in secs),n)]),None
def audio(seconds,pause_at=None):
    x=np.concatenate([np.full(SR,(i+1)/1000,np.float32) for i in range(seconds)])
    if pause_at is not None: x[int(pause_at*SR):int((pause_at+0.4)*SR)]=0.0
    return x
def run(x,fake,beam=1):
    AV._WH[0]=fake
    return AV.whisper_read(x,SR,beam)
f=Fake(); t=run(audio(10),f)
check('below the limit: one call',len(f.calls)==1,f.calls)
check('below the limit: the text of the model, unchanged',t==' '.join(str(i) for i in range(1,11)),t)
f=Fake(); t=run(audio(29),f); got=[int(v) for v in t.split()]
check('at the limit: the whole window comes back (all 29 seconds)',sorted(set(got))==list(range(1,30)),got)
check('at the limit: in order',got==sorted(got),got)
check('at the limit: no piece that was kept is at the limit',all(min(224,int(c*18))<220 for c in f.calls[-2:]),f.calls)
f=Fake(); run(audio(18,pause_at=11.0),f)
check('the cut goes into a pause near where a piece should end',len(f.calls)>=3 and abs(f.calls[1]-11.2)<0.4,f.calls)
class TwoChunks:
    """a 50 s file: the first 30 s chunk is complete, the second (seek 3000) is cut off"""
    def __init__(s): s.calls=[]
    def transcribe(s,x,**kw):
        s.calls.append(round(len(x)/SR,1))
        if len(x)>30*SR: return iter([Seg('first-chunk',100,0),Seg('cut',224,3000)]),None
        return iter([Seg('piece',50,0)]),None
f=TwoChunks(); t=run(audio(50),f)
check('a long file: the complete chunk keeps its text, only the cut one is read again',t.split()[0]=='first-chunk' and 'cut' not in t.split() and t.split().count('piece')==3,(t,f.calls))
check('a long file: only the 20 s of the cut chunk are read again',abs(sum(f.calls[1:])-20.0)<0.2,f.calls)
f=Fake(rate=500); t=run(audio(30),f)
check('a reading that never gets below the limit stops',len(f.calls)<40,len(f.calls))
AV._WH[0]=None
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
