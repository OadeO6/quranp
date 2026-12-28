"""High-band (2-5 kHz) re-attack features per adjacent word boundary: how long the high band had decayed before the next word's attack, and how sharp the attack is."""
import sys,glob,pickle,warnings,json,os; warnings.filterwarnings('ignore')
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import numpy as np,soundfile as sf
from scipy import signal
from qtext import WORDS
R=_ENGINE_ROOT; FR=0.01
HF_BLOCK=6000          # frames (60 s) per block: the spectrogram of a whole recording took 0.13 GB per minute of audio (docs/ISSUES.md Round 22); the frames are independent, so the blocks give the same numbers
def hf_level(k,wav=None):
    x,sr=sf.read(wav or f'{R}/data/audio/{k}.wav',dtype='float32'); x=x if x.ndim==1 else x.mean(1)
    nper=int(0.032*sr); hop=nper-int(0.022*sr); n=(len(x)-nper)//hop+1          # 10 ms hop
    if n<=0: return np.zeros(0)
    out=[]
    for i0 in range(0,n,HF_BLOCK):
        i1=min(n,i0+HF_BLOCK)
        f,t,S=signal.spectrogram(x[i0*hop:(i1-1)*hop+nper],sr,nperseg=nper,noverlap=nper-hop,mode='psd')
        m=(f>=2000)&(f<=5000); out.append(10*np.log10(S[m].sum(0)+1e-12))
    return np.concatenate(out)
def feats(e,a,b):
    n=len(e); i1=int(b['start']/FR)
    lo=max(0,i1-60); hi=min(n,i1+12)
    if hi-lo<20: return None
    seg=e[lo:hi]
    ref=np.percentile(e[max(0,i1-150):min(n,i1+150)],90)
    # attack: biggest 60 ms rise inside [b.start-0.15,b.start+0.12]
    best=(0,None)
    for i in range(max(lo,i1-15),min(hi-6,i1+12)):
        r=e[i+6]-e[i]
        if r>best[0]: best=(r,i)
    if best[1] is None: return None
    ia=best[1]
    j=ia
    while j>max(0,ia-80) and e[j]<ref-10: j-=1          # contiguous decayed stretch before the attack (high band >=10 dB below its recent p90)
    trough=(ia-j)*FR
    return dict(rise=round(float(best[0]),1),trough=round(trough,2),at=round(ia*FR,2))
if __name__=='__main__':
    rows=[]; 
    for f in sorted(glob.glob(R+'/work/analysis2/v2_*.pkl')):
        an=pickle.load(open(f,'rb')); k=an['k']; e=hf_level(k)
        ws=sorted([w for sp in an['spans'] for w in sp['words'] if WORDS[w['g']][0]>0],key=lambda w:w['start'])
        for a,b in zip(ws,ws[1:]):
            if b['start']-a['end']<0.12: continue
            ft=feats(e,a,b)
            if ft: ft.update(video=k[:8],a=WORDS[a['g']][1:3],b=WORDS[b['g']][1:3],gap=round(float(b['start']-a['end']),2),pause=bool(an['vf'].pauses_in(a['end']-0.05,b['start']+0.05,0.3)),t=round(float(b['start']),2)); rows.append(ft)
    json.dump(rows,open(R+'/work/hf_features.json','w'),default=str); print(len(rows))
    for r in rows:
        if r['video']=='9c8e3fd5' and 11<r['t']<23: print(r)
