"""the whole-file frame features of the code before round 22 (reference for tests/test_long.py) and a synthetic recitation-like signal"""
import sys,os
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__)))+'/tools')
import numpy as np
SR=16000
def voiced(seconds,seed=1):
    """a synthetic recitation-like signal: harmonic tones with a moving pitch, pauses, background noise"""
    rng=np.random.RandomState(seed); n=int(seconds*SR); t=np.arange(n)/SR; f0=140+25*np.sin(2*np.pi*0.3*t)+10*np.sin(2*np.pi*1.7*t)
    ph=2*np.pi*np.cumsum(f0)/SR; x=sum(np.sin(h*ph)/h for h in range(1,7)); env=(np.sin(2*np.pi*t/3.1)>-0.35).astype(np.float64)
    return (0.25*x*env+0.01*rng.randn(n)).astype(np.float32)
# the whole-file formulas of the earlier code (reference)
def ref_feats(a,sr=SR):
    import librosa
    hop=160; n=(len(a)-400)//hop
    fr=np.lib.stride_tricks.sliding_window_view(a,400)[::hop][:n]; db=20*np.log10(np.sqrt((fr**2).mean(1))+1e-6)
    f0=librosa.yin(a,fmin=70,fmax=500,sr=sr,frame_length=1024,hop_length=hop)
    win=640; fmin=70; fmax=500; nn=(len(a)-win)//hop; fr=np.lib.stride_tricks.sliding_window_view(a,win)[::hop][:nn].astype(np.float32); fr=fr-fr.mean(1,keepdims=True); fr=fr*np.hanning(win)[None,:]
    N=1<<int(np.ceil(np.log2(2*win))); F=np.fft.rfft(fr,N,axis=1); ac=np.fft.irfft(np.abs(F)**2,N,axis=1)[:,:win]; r0=ac[:,0]+1e-9
    lo,hi=int(sr/fmax),int(sr/fmin); wa=np.fft.irfft(np.abs(np.fft.rfft(np.hanning(win),N))**2,N)[:win]; wa=wa/wa[0]
    pk=(ac[:,lo:hi]/(r0[:,None]*wa[None,lo:hi])).max(1); per=np.clip(pk,0,1.2).astype(np.float32); per=np.pad(per,(0,max(0,n-len(per))),constant_values=0)[:n]
    return dict(db=db.astype(np.float32),f0=f0[:n].astype(np.float32),per=per.astype(np.float32))
def ref_logmel(x):
    import dtwmatch as DM
    x=np.asarray(x,np.float32); n=1+(len(x)-DM.WIN)//DM.HOP
    fr=np.lib.stride_tricks.as_strided(x,shape=(n,DM.WIN),strides=(x.strides[0]*DM.HOP,x.strides[0])).copy(); fr*=np.hanning(DM.WIN).astype(np.float32); P=np.abs(np.fft.rfft(fr,axis=1))**2
    M=np.log(P@DM._fb().T+1e-8); M-=np.median(M,axis=0,keepdims=True); return (M/(np.linalg.norm(M,axis=1,keepdims=True)+1e-6)).astype(np.float32)
def ref_hf_level(x,sr=SR):
    """hf_features.hf_level of the code before round 22 (the spectrogram of the whole recording in one piece)"""
    from scipy import signal
    f,t,S=signal.spectrogram(x,sr,nperseg=int(0.032*sr),noverlap=int(0.022*sr),mode='psd'); m=(f>=2000)&(f<=5000); return 10*np.log10(S[m].sum(0)+1e-12)
