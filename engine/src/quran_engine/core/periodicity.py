"""Frame-wise periodicity (voicing strength): max normalised autocorrelation in the pitch range (70-500 Hz), 10 ms hop, 40 ms window.  ~1 = steady pitched sound (sung/held vowel), ~0 = noise / silence / breath.
usage: periodicity.py <id-prefix> <t0> <t1> [t0 t1 ...]   -> mean periodicity, median level (dB) per region"""
import sys,os,glob,tempfile,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import numpy as np,soundfile as sf
PER_BLOCK=1000          # frames (10 s) per block: the memory of these functions is that of ONE block, not of the recording (a whole-file frame matrix needed 0.36 GB per minute of audio; docs/ISSUES.md Round 22); this size is also the fastest
def _ac(fr,n):
    """autocorrelation of every row (float32 FFT of length n)"""
    import torch
    S=torch.fft.rfft(fr,n); return torch.fft.irfft(S.real**2+S.imag**2,n)
def periodicity(x,sr=16000,hop=160,win=640,fmin=70,fmax=500):
    import torch
    x=torch.from_numpy(np.ascontiguousarray(x,np.float32)); n=(len(x)-win)//hop; out=np.zeros(max(n,0),np.float32)
    N=1<<int(np.ceil(np.log2(2*win)))
    # correct for the shrinking overlap at larger lags (triangular bias): divide by the autocorrelation of the window
    h=torch.from_numpy(np.hanning(win).astype(np.float32)); wa=_ac(h[None],N)[0,:win]; wa=wa/wa[0]
    lo,hi=int(sr/fmax),int(sr/fmin)
    for i0 in range(0,n,PER_BLOCK):
        i1=min(n,i0+PER_BLOCK)
        fr=x[i0*hop:(i1-1)*hop+win].unfold(0,win,hop); fr=(fr-fr.mean(1,keepdim=True))*h
        ac=_ac(fr,N)[:,:win]; r0=ac[:,0]+1e-9
        out[i0:i1]=torch.clamp((ac[:,lo:hi]/(r0[:,None]*wa[None,lo:hi])).amax(1),0,1.2).numpy()
    return out
def _yin_block(F,sr,lo,hi,thr):
    """YIN (de Cheveigne & Kawahara 2002) of the frames F (n x frame_length): librosa.yin's definition (cumulative mean normalised difference, parabolic interpolation, first trough under the threshold else the global minimum)"""
    import torch
    ac=_ac(F,2*F.shape[1])[:,:hi+1]
    e=torch.cumsum(F[:,:hi+1].double()**2,1).float()
    d=torch.zeros_like(ac); d[:,1:hi+1]=2*(ac[:,0:1]-ac[:,1:hi+1])-e[:,0:hi]
    cm=torch.cumsum(d[:,1:hi+1],1)/torch.arange(1,hi+1,dtype=torch.float32)
    y=d[:,lo:hi+1]/(cm[:,lo-1:hi]+torch.finfo(torch.float32).tiny)
    a=y[:,2:]+y[:,:-2]-2*y[:,1:-1]; b=(y[:,2:]-y[:,:-2])/2; s=-b/a
    shift=torch.zeros_like(y); shift[:,1:-1]=torch.where(torch.abs(b)>=torch.abs(a),torch.zeros_like(s),s)
    tr=torch.zeros_like(y,dtype=torch.bool)
    tr[:,1:-1]=(y[:,1:-1]<y[:,:-2])&(y[:,1:-1]<=y[:,2:]); tr[:,0]=y[:,0]<y[:,1]; tr[:,-1]=y[:,-1]<y[:,-2]
    th=tr&(y<thr)
    per=torch.where(th.any(1),torch.argmax(th.int(),1),torch.argmin(y,1))
    return (sr/(lo+per+shift.gather(1,per[:,None])[:,0])).numpy()
def yin(x,sr=16000,hop=160,frame_length=1024,fmin=70,fmax=500,thr=0.1):
    """f0 (Hz) per frame, frame i CENTRED on sample i*hop (zeros beyond the ends), len(x)//hop+1 frames: the values of librosa.yin, about 5 x faster (float32 FFT, block by block)"""
    import torch
    n=len(x)//hop+1; out=np.zeros(n,np.float32); h=frame_length//2
    lo=int(np.floor(sr/fmax)); hi=min(int(np.ceil(sr/fmin)),frame_length-1)
    y=torch.from_numpy(np.pad(np.asarray(x,np.float32),(h,h)))
    for i0 in range(0,n,PER_BLOCK):
        i1=min(n,i0+PER_BLOCK)
        out[i0:i1]=_yin_block(y[i0*hop:(i1-1)*hop+frame_length].unfold(0,frame_length,hop),sr,lo,hi,thr)
    return out
if __name__=='__main__':
    import quran_timeline as QT,analyze_video as AV
    pre=sys.argv[1]; R=[(float(sys.argv[i]),float(sys.argv[i+1])) for i in range(2,len(sys.argv)-1,2)]
    f=[x for x in sorted(glob.glob(ROOT+'/quran_sample/*')) if os.path.basename(x).startswith(pre)][0]
    with tempfile.TemporaryDirectory() as td: QT.extract_wav(f,td+'/a.wav'); x,sr=sf.read(td+'/a.wav',dtype='float32')
    p=periodicity(x); db=np.load(ROOT+'/work/exp/audit_feats/'+os.path.basename(f)[:32]+'.npz')['db'] if os.path.exists(ROOT+'/work/exp/audit_feats/'+os.path.basename(f)[:32]+'.npz') else AV.audio_feats(os.path.basename(f)[:32],None)['db']
    for t0,t1 in R: a,b=int(t0*100),int(t1*100); print(f"{pre} {t0:6.1f}-{t1:6.1f}s: periodicity mean {p[a:b].mean():.2f}  p25 {np.percentile(p[a:b],25):.2f}  frames>0.6: {100*(p[a:b]>0.6).mean():3.0f}%   level median {np.median(db[a:b]):6.1f} dB")
