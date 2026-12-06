"""Frame-wise periodicity (voicing strength): max normalised autocorrelation in the pitch range (70-500 Hz), 10 ms hop, 40 ms window.  ~1 = steady pitched sound (sung/held vowel), ~0 = noise / silence / breath.
usage: periodicity.py <id-prefix> <t0> <t1> [t0 t1 ...]   -> mean periodicity, median level (dB) per region"""
import sys,os,glob,tempfile,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import numpy as np,soundfile as sf
PER_BLOCK=4000          # frames (40 s) per block: the memory of this function is that of ONE block, not of the recording (a whole-file frame matrix needed 0.36 GB per minute of audio; docs/ISSUES.md Round 22)
def _per_frames(x,i0,i1,sr,hop,win,fmin,fmax,N,wa):
    """periodicity of the frames i0..i1-1 (frame i = samples i*hop .. i*hop+win)"""
    fr=np.lib.stride_tricks.sliding_window_view(x[i0*hop:(i1-1)*hop+win],win)[::hop].astype(np.float32); fr=fr-fr.mean(1,keepdims=True); fr=fr*np.hanning(win)[None,:]
    F=np.fft.rfft(fr,N,axis=1); ac=np.fft.irfft(np.abs(F)**2,N,axis=1)[:,:win]; r0=ac[:,0]+1e-9
    lo,hi=int(sr/fmax),int(sr/fmin)
    pk=(ac[:,lo:hi]/(r0[:,None]*wa[None,lo:hi])).max(1)
    return np.clip(pk,0,1.2).astype(np.float32)
def periodicity(x,sr=16000,hop=160,win=640,fmin=70,fmax=500):
    n=(len(x)-win)//hop; out=np.zeros(max(n,0),np.float32)
    N=1<<int(np.ceil(np.log2(2*win)))
    # correct for the shrinking overlap at larger lags (triangular bias): divide by the autocorrelation of the window
    wa=np.fft.irfft(np.abs(np.fft.rfft(np.hanning(win),N))**2,N)[:win]; wa=wa/wa[0]
    for i0 in range(0,n,PER_BLOCK):
        i1=min(n,i0+PER_BLOCK); out[i0:i1]=_per_frames(x,i0,i1,sr,hop,win,fmin,fmax,N,wa)
    return out
if __name__=='__main__':
    import quran_timeline as QT,analyze_video as AV
    pre=sys.argv[1]; R=[(float(sys.argv[i]),float(sys.argv[i+1])) for i in range(2,len(sys.argv)-1,2)]
    f=[x for x in sorted(glob.glob(ROOT+'/quran_sample/*')) if os.path.basename(x).startswith(pre)][0]
    with tempfile.TemporaryDirectory() as td: QT.extract_wav(f,td+'/a.wav'); x,sr=sf.read(td+'/a.wav',dtype='float32')
    p=periodicity(x); db=np.load(ROOT+'/work/exp/audit_feats/'+os.path.basename(f)[:32]+'.npz')['db'] if os.path.exists(ROOT+'/work/exp/audit_feats/'+os.path.basename(f)[:32]+'.npz') else AV.audio_feats(os.path.basename(f)[:32],None)['db']
    for t0,t1 in R: a,b=int(t0*100),int(t1*100); print(f"{pre} {t0:6.1f}-{t1:6.1f}s: periodicity mean {p[a:b].mean():.2f}  p25 {np.percentile(p[a:b],25):.2f}  frames>0.6: {100*(p[a:b]>0.6).mean():3.0f}%   level median {np.median(db[a:b]):6.1f} dB")
