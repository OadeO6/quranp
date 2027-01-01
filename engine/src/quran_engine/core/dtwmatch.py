"""Acoustic matching of a repeat by EXAMPLE: does a stretch of sound say again what an already decoded stretch said?

A reciter repeats verses and clauses (the same words, the same voice, the same room, nearly the same pace).  Under heavy reverberation / noise / a second voice the acoustic models are deaf in places, but two
instances of the same words still SOUND alike, whatever is done to the sound, because they share words, voice and room.  So a decoded instance is a TEMPLATE for its repeats: subsequence DTW of the template's
log-mel frames against the sound of a suspect stretch finds where (and whether) the template is said again; the words of the template (and their times, through the DTW path) are then the repeat's words.
  features(x)                        log-mel frames (40 bins, 25 ms window, 20 ms hop), median-removed over the whole recording's frames (what is the same in every frame: room, channel, noise floor), unit length per frame
  match(F,t0,t1,r0,r1)               subsequence DTW of the template F[t0:t1] against the region F[r0:r1]: the best matches (start, end, normalised cost, z against the cost profile of the region) and the path
Pure numpy + numba (numba is already a dependency of probe.py)."""
import numpy as np
from numba import njit
from quran_engine import marks
SR=16000; HOP=320; WIN=400; NMEL=40
_FB={}
def _fb():
    if 'fb' not in _FB:
        nf=WIN//2+1; f=np.linspace(0,SR/2,nf)
        h2m=lambda h: 2595*np.log10(1+h/700.0); m2h=lambda m: 700*(10**(m/2595.0)-1)
        hz=m2h(np.linspace(h2m(60.0),h2m(7600.0),NMEL+2)); fb=np.zeros((NMEL,nf),np.float32)
        for i in range(NMEL):
            l,c,r=hz[i],hz[i+1],hz[i+2]; fb[i]=np.clip(np.minimum((f-l)/(c-l),(r-f)/(r-c)),0,None)
        _FB['fb']=fb
    return _FB['fb']
FEAT_BLOCK=6000          # frames (2 min) per block of features(): the memory is that of one block, not of the recording (docs/ISSUES.md Round 22)
def features(x):
    """(frames, NMEL) unit-length mean-removed log-mel of the whole recording (20 ms hop; frame i = time i*0.02 s).  Computed block by block; the median that is removed is that of ALL frames"""
    x=np.asarray(x,np.float32); n=1+(len(x)-WIN)//HOP
    if n<=0: return np.zeros((0,NMEL),np.float32)
    M=np.empty((n,NMEL),np.float32); win=np.hanning(WIN).astype(np.float32)
    for i0 in range(0,n,FEAT_BLOCK):
        i1=min(n,i0+FEAT_BLOCK)
        fr=np.lib.stride_tricks.as_strided(x[i0*HOP:],shape=(i1-i0,WIN),strides=(x.strides[0]*HOP,x.strides[0])).copy()
        fr*=win; P=np.abs(np.fft.rfft(fr,axis=1))**2
        M[i0:i1]=np.log(P@_fb().T+1e-8); marks.alive()
    M-=np.median(M,axis=0,keepdims=True)
    return (M/(np.linalg.norm(M,axis=1,keepdims=True)+1e-6)).astype(np.float32)
@njit(cache=True)
def _dp(C):
    n,m=C.shape; INF=np.float32(1e9); D=np.full((n,m),INF,np.float32); P=np.zeros((n,m),np.int8)
    for j in range(m): D[0,j]=C[0,j]
    for i in range(1,n):
        for j in range(1,m):
            b=D[i-1,j-1]; p=1
            if j>=2 and D[i-1,j-2]<b: b=D[i-1,j-2]; p=2          # the region goes twice as fast
            if i>=2 and D[i-2,j-1]<b: b=D[i-2,j-1]; p=3          # the template goes twice as fast
            D[i,j]=C[i,j]+b; P[i,j]=p
    return D,P
def _path(P,i,j):
    """the DTW path ending at template frame i / region frame j: arrays (template frame, region frame) in order"""
    ti=[i]; rj=[j]
    while i>0:
        p=P[i,j]
        if p==1: i-=1; j-=1
        elif p==2: i-=1; j-=2
        else: i-=2; j-=1
        if j<0: break
        ti.append(i); rj.append(j)
    return np.array(ti[::-1]),np.array(rj[::-1])
def _start(P,i,j):
    while i>0:
        p=P[i,j]
        if p==1: i-=1; j-=1
        elif p==2: i-=1; j-=2
        else: i-=2; j-=1
        if j<0: return 0
    return j
def match(F,t0,t1,r0,r1,top=4,min_sep=0.6,want_path=False):
    """subsequence DTW of the template frames F[t0:t1] (seconds) against the region F[r0:r1]: -> list of dict(start,end,cost,z) best first (times in seconds of the recording).
    cost = mean cosine distance along the path (per template frame); z = (median - cost) / (1.4826 MAD) of the region's end-cost profile"""
    a0,a1=int(t0/0.02),int(t1/0.02); b0,b1=int(r0/0.02),int(r1/0.02); T=F[a0:a1]; R=F[b0:min(b1,len(F))]
    if len(T)<20 or len(R)<len(T)//2: return []
    marks.alive(); C=(1.0-T@R.T).astype(np.float32); D,P=_dp(C); prof=D[-1]/len(T)
    med=float(np.median(prof)); mad=float(np.median(np.abs(prof-med))*1.4826)+1e-6
    order=np.argsort(prof); out=[]
    for j in order:
        if len(out)>=top: break
        if prof[j]>=med: break
        if any(abs(j-o['_j'])*0.02<min_sep for o in out): continue
        s=_start(P,len(T)-1,int(j)); o=dict(start=round((b0+s)*0.02,2),end=round((b0+int(j)+1)*0.02,2),cost=round(float(prof[j]),3),z=round((med-float(prof[j]))/mad,1),_j=int(j))
        if want_path:
            ti,rj=_path(P,len(T)-1,int(j)); o['path']=(a0+ti,b0+rj)          # template frame -> region frame (absolute frames of F)
        out.append(o)
    for o in out: o.pop('_j')
    return out
def null_cost(F,t0,t1,avoid,units,n=6,length=None,seed=1):
    """the best subsequence cost of the template F[t0:t1] against n windows of the recording that hold voiced sound and lie away from the `avoid` intervals (the template itself, the stretch tested):
    -> (mean, sd).  A template that matches a wrong place at 0.30 +- 0.03 and its own repeat at 0.1 is far from the null; one whose null is 0.2 +- 0.05 is not discriminative."""
    rng=np.random.RandomState(seed); dur=len(F)*0.02; L=length or (t1-t0)*1.3; costs=[]; tries=0
    while len(costs)<n and tries<60:
        tries+=1; a=rng.uniform(0,max(0.1,dur-L)); b=a+L
        if any(a<y and b>x for x,y in avoid): continue
        if sum(max(0,min(y,b)-max(x,a)) for x,y in units)<0.5*L: continue
        m=match(F,t0,t1,a,b,top=1)
        if m: costs.append(m[0]['cost'])
    if len(costs)<3: return None
    return float(np.mean(costs)),float(np.std(costs))
