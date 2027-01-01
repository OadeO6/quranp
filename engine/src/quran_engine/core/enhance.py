"""Speech enhancement for reverberant / noisy recordings: dereverberation (WPE) + non-stationary spectral gating, numpy / scipy only.
Used as a FALLBACK by analysis2.enhance_fill when the first analysis explains little of the sound (a recitation in a reverberant hall, loud background): the acoustic model was trained on cleaner audio, and on such a
recording it hears too few letters for the constrained decoder to find the verse (a real video with RT60 2 s returned no caption at all).  Never applied to a recording that the first pass explains.
  dereverb_wpe(x)   weighted prediction error (Nakatani et al. 2010; the algorithm of the nara_wpe package, MIT): per frequency bin, the late reverberation of a frame is predicted from the frames `delay` .. `delay+taps`
                    before it by a linear filter estimated iteratively, and subtracted.  Single channel, 16 kHz, STFT 512 / hop 128, taps 10, delay 3, 3 iterations; processed in chunks of CHUNK_S seconds.
  denoise_gate(x)   non-stationary spectral gate (the algorithm of the noisereduce package, MIT): a time-frequency bin below `thresh` times its own time-smoothed level (time constant 2 s) is attenuated by a sigmoid mask,
                    smoothed over 500 Hz x 50 ms; processed in chunks of GATE_CHUNK_S seconds like the WPE (memory).
  enhance(x)        gate(wpe(x)), peak-normalised to 0.9."""
from quran_engine import marks
import numpy as np
from scipy.signal import stft,istft,filtfilt,fftconvolve
SR=16000; CHUNK_S=60.0
def dereverb_wpe(x,taps=10,delay=3,iters=3,nperseg=512,noverlap=384):
    x=np.asarray(x,np.float32); n=len(x); out=np.zeros(n,np.float32); step=int(CHUNK_S*SR)
    for a in range(0,n,step):
        seg=x[a:a+step]
        if len(seg)<nperseg*4: out[a:a+len(seg)]=seg; continue
        _,_,Y=stft(seg,SR,nperseg=nperseg,noverlap=noverlap); Y=Y.astype(np.complex64)            # (F,T)
        F,T=Y.shape; Yt=np.zeros((F,taps,T),np.complex64)
        for k in range(taps):                                                                       # Y_tilde[f,k,t] = Y[f,t-delay-k]
            s=delay+k
            if s<T: Yt[:,k,s:]=Y[:,:T-s]
        X=Y
        for _ in range(iters):
            pw=np.abs(X)**2; inv=1.0/np.maximum(pw,1e-10*pw.max(axis=1,keepdims=True)+1e-30)             # per-frequency floor like nara_wpe
            Ytw=Yt*inv[:,None,:]
            R=np.einsum('fkt,fjt->fkj',Ytw,np.conj(Yt)); P=np.einsum('fkt,ft->fk',Ytw,np.conj(Y))
            R=R+1e-8*np.eye(taps,dtype=np.complex64)[None]*np.maximum(np.real(np.einsum('fkk->f',R)),1e-12)[:,None,None]
            G=np.linalg.solve(R,P[...,None])[...,0]                                                   # (F,taps)
            X=Y-np.einsum('fk,fkt->ft',np.conj(G),Yt)
        _,y=istft(X,SR,nperseg=nperseg,noverlap=noverlap); y=y[:len(seg)]; out[a:a+len(y)]=y; marks.reached()
    return out
def _smooth_filter(n_f,n_t):
    f=np.outer(np.concatenate([np.linspace(0,1,n_f+2)[1:-1],[1],np.linspace(1,0,n_f+2)[1:-1]]),np.concatenate([np.linspace(0,1,n_t+2)[1:-1],[1],np.linspace(1,0,n_t+2)[1:-1]]))
    return f/f.sum()
def _gate(x,n_fft=1024,time_constant_s=2.0,thresh=2.0,slope=10.0,freq_smooth_hz=500,time_smooth_ms=50,prop_decrease=0.9):
    x=np.asarray(x,np.float32); hop=n_fft//4
    _,_,S=stft(x,SR,nperseg=n_fft,noverlap=n_fft-hop,padded=False); A=np.abs(S)
    t_frames=time_constant_s*SR/float(hop); b=(np.sqrt(1+4*t_frames**2)-1)/(2*t_frames**2)
    sm=filtfilt([b],[1,b-1],A,axis=-1,padtype=None)
    mult=(A-sm)/np.maximum(sm,1e-12); mask=1.0/(1.0+np.exp(-(mult-thresh)*slope))
    n_f=max(1,int(freq_smooth_hz/(SR/(n_fft/2)))); n_t=max(1,int(time_smooth_ms/((hop/SR)*1000)))
    mask=fftconvolve(mask,_smooth_filter(n_f,n_t),mode='same'); mask=mask*prop_decrease+(1.0-prop_decrease)
    _,y=istft(S*mask,SR,nperseg=n_fft,noverlap=n_fft-hop); out=np.zeros(len(x),np.float32); m=min(len(x),len(y)); out[:m]=y[:m]; return out
GATE_CHUNK_S=300.0; GATE_OVERLAP_S=10.0
def denoise_gate(x,**kw):
    """the gate in chunks of GATE_CHUNK_S seconds with GATE_OVERLAP_S of context on each side (memory is ~2.5 MB per second of audio; the level it compares with is smoothed over 2 s, so 10 s of context is far more than the
    seam needs); a recording of up to GATE_CHUNK_S + GATE_OVERLAP_S seconds is one chunk"""
    x=np.asarray(x,np.float32); n=len(x); step=int(GATE_CHUNK_S*SR); ov=int(GATE_OVERLAP_S*SR)
    if n<=step+ov: return _gate(x,**kw)
    out=np.zeros(n,np.float32)
    for a in range(0,n,step):
        b=min(n,a+step); lo=max(0,a-ov); hi=min(n,b+ov); y=_gate(x[lo:hi],**kw); out[a:b]=y[a-lo:b-lo]; marks.reached()
    return out
def enhance(x):
    y=denoise_gate(dereverb_wpe(x)); return (y/(np.abs(y).max()+1e-9)*0.9).astype(np.float32)
