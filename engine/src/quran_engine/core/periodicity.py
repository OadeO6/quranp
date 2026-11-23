"""Frame-wise periodicity (voicing strength): max normalised autocorrelation in the pitch range (70-500 Hz), 10 ms hop, 40 ms window.  ~1 = steady pitched sound (sung/held vowel), ~0 = noise / silence / breath.
usage: periodicity.py <id-prefix> <t0> <t1> [t0 t1 ...]   -> mean periodicity, median level (dB) per region"""
import sys,os,glob,tempfile,warnings; warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import numpy as np,soundfile as sf
def periodicity(x,sr=16000,hop=160,win=640,fmin=70,fmax=500):
    n=(len(x)-win)//hop; fr=np.lib.stride_tricks.sliding_window_view(x,win)[::hop][:n].astype(np.float32); fr=fr-fr.mean(1,keepdims=True); fr=fr*np.hanning(win)[None,:]
    N=1<<int(np.ceil(np.log2(2*win))); F=np.fft.rfft(fr,N,axis=1); ac=np.fft.irfft(np.abs(F)**2,N,axis=1)[:,:win]; r0=ac[:,0]+1e-9
    lo,hi=int(sr/fmax),int(sr/fmin)
    # correct for the shrinking overlap at larger lags (triangular bias): divide by the autocorrelation of the window
    wa=np.fft.irfft(np.abs(np.fft.rfft(np.hanning(win),N))**2,N)[:win]; wa=wa/wa[0]
    pk=(ac[:,lo:hi]/(r0[:,None]*wa[None,lo:hi])).max(1)
    return np.clip(pk,0,1.2).astype(np.float32)
if __name__=='__main__':
    import quran_timeline as QT,analyze_video as AV
    pre=sys.argv[1]; R=[(float(sys.argv[i]),float(sys.argv[i+1])) for i in range(2,len(sys.argv)-1,2)]
    f=[x for x in sorted(glob.glob(ROOT+'/quran_sample/*')) if os.path.basename(x).startswith(pre)][0]
    with tempfile.TemporaryDirectory() as td: QT.extract_wav(f,td+'/a.wav'); x,sr=sf.read(td+'/a.wav',dtype='float32')
    p=periodicity(x); db=np.load(ROOT+'/work/exp/audit_feats/'+os.path.basename(f)[:32]+'.npz')['db'] if os.path.exists(ROOT+'/work/exp/audit_feats/'+os.path.basename(f)[:32]+'.npz') else AV.audio_feats(os.path.basename(f)[:32],None)['db']
    for t0,t1 in R: a,b=int(t0*100),int(t1*100); print(f"{pre} {t0:6.1f}-{t1:6.1f}s: periodicity mean {p[a:b].mean():.2f}  p25 {np.percentile(p[a:b],25):.2f}  frames>0.6: {100*(p[a:b]>0.6).mean():3.0f}%   level median {np.median(db[a:b]):6.1f} dB")
