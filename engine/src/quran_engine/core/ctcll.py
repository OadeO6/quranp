"""Sequence-level CTC likelihood utilities (relative evidence).
 ll_batch(lpw, token_seqs)      -> log-likelihood (sum over ALL alignments) of each token sequence in the log-prob window (T x V), one batched call
 null_stats(lpw, n, m, seed)    -> mean/sd of LL-per-letter of m random Quran letter strings of length n in the SAME window
 z_rel(lpw, toks)               -> z = (LL/letter - mean_null)/sd_null
 delta_ll(lpw, base_toks, ext_toks) -> (LL(ext) - LL(base)) / (len(ext)-len(base))  : likelihood cost PER ADDED LETTER of extending a hypothesis (true neighbouring words ~ 0, absent words ~ -6)"""
from quran_engine import marks
import os,hashlib,numpy as np,numba
from quran_engine.core import probe as PB
_LS=PB.LETTER_STREAM
@numba.njit(cache=True,nogil=True)
def _ctc_forward(P,tg,tl,out):
    """CTC forward algorithm (blank 0) in scaled probabilities: out[n] = log P(tg[n,:tl[n]] | P), -inf when no alignment fits"""
    T=P.shape[0]; N=tg.shape[0]; Smax=2*tg.shape[1]+1
    a=np.zeros(Smax); b=np.zeros(Smax); z=np.zeros(Smax,np.int64)
    for n in range(N):
        S=2*tl[n]+1
        for s in range(S):
            z[s]=tg[n,s//2] if s&1 else 0
            a[s]=0.0
        a[0]=P[0,0]
        if S>1: a[1]=P[0,z[1]]
        mx=a[0]
        if S>1 and a[1]>mx: mx=a[1]
        if mx<=0.0:
            out[n]=-np.inf; continue
        for s in range(min(S,2)): a[s]/=mx
        sc=np.log(mx); dead=False
        for t in range(1,T):
            lo=max(0,S-2*(T-t)); hi=min(S,2*t+2); mx=0.0          # states that can be reached by now and can still reach the end
            for s in range(lo,hi):
                v=a[s]
                if s>0:
                    v+=a[s-1]
                    if (s&1) and s>1 and z[s-2]!=z[s]: v+=a[s-2]
                v*=P[t,z[s]]
                b[s]=v
                if v>mx: mx=v
            if mx<=0.0:
                dead=True; break
            inv=1.0/mx
            for s in range(lo,hi): a[s]=b[s]*inv
            for s in range(0,lo): a[s]=0.0
            sc+=np.log(mx)
        if dead:
            out[n]=-np.inf; continue
        r=a[S-1]+(a[S-2] if S>1 else 0.0)
        out[n]=sc+np.log(r) if r>0.0 else -np.inf
_DEV=[None]
def device():
    """where ll_batch runs: QURAN_LL_DEVICE (tools/device.py sets 'cuda' for the GPU switch), 'cpu' otherwise and whenever CUDA is not there.  On a GPU it is torch's ctc_loss (about 3 x cheaper per call there than the CPU routine
    below); the two agree to 2.5e-4"""
    if _DEV[0] is None:
        d=os.environ.get('QURAN_LL_DEVICE','cpu')
        if d!='cpu':
            import torch
            if not torch.cuda.is_available(): d='cpu'
        _DEV[0]=d
    return _DEV[0]
def _ll_gpu(lpw,seqs,d):
    import torch
    T=lpw.shape[0]; N=len(seqs); L=max(len(s) for s in seqs); tg=torch.zeros(N,L,dtype=torch.long); tl=torch.zeros(N,dtype=torch.long)
    for i,s in enumerate(seqs): tg[i,:len(s)]=torch.from_numpy(np.asarray(s,np.int64)); tl[i]=len(s)
    lt=torch.from_numpy(np.ascontiguousarray(lpw,dtype=np.float32)).to(d)[:,None,:].expand(T,N,lpw.shape[1])
    return (-torch.nn.functional.ctc_loss(lt,tg.to(d),torch.full((N,),T,dtype=torch.long),tl,blank=0,reduction='none',zero_infinity=True)).cpu().numpy()
def ll_batch(lpw,seqs):
    """log-likelihood of each token sequence over ALL alignments in the window; 0.0 for a sequence that cannot be aligned (on the CPU the numba routine above: the values of torch's ctc_loss with zero_infinity to 2e-5, about 5 x faster)"""
    N=len(seqs)
    if N==0 or lpw.shape[0]==0: return np.zeros(N,np.float32)
    marks.alive(); d=device()
    if d!='cpu': return _ll_gpu(lpw,seqs,d)
    L=max(len(s) for s in seqs); tg=np.zeros((N,L),np.int64); tl=np.zeros(N,np.int64)
    for i,s in enumerate(seqs): tg[i,:len(s)]=s; tl[i]=len(s)
    out=np.empty(N); _ctc_forward(np.exp(np.asarray(lpw,dtype=np.float64)),tg,tl,out)
    out[~np.isfinite(out)]=0.0
    return out.astype(np.float32)
_NC={}          # (digest of the window, n, m, seed) -> (mean, sd): the passes ask the same window for the same length again and again (half of all null calls on a 15 minute recording)
def null_stats(lpw,n,m=40,seed=7):
    w=np.ascontiguousarray(lpw,dtype=np.float32); key=(hashlib.blake2b(w.data,digest_size=16).digest(),w.shape[0],n,m,seed)
    r=_NC.get(key)
    if r is None:
        rng=np.random.RandomState(seed+n); st=rng.randint(0,len(_LS)-n-1,size=m)
        nl=ll_batch(w,[_LS[s:s+n] for s in st])/n; r=(float(nl.mean()),float(nl.std()))
        if len(_NC)>=200000: _NC.clear()          # (a persistent worker: the cache never grows without bound)
        _NC[key]=r
    return r
def z_rel(lpw,toks,m=40):
    n=len(toks)
    if n<3: return -9.0
    mu,sd=null_stats(lpw,n,m); return float((ll_batch(lpw,[toks])[0]/n-mu)/max(sd,0.05))
def delta_ll(lpw,base,ext):
    l=ll_batch(lpw,[base,ext]); return float((l[1]-l[0])/max(1,len(ext)-len(base)))

def append_z(lpw,base_toks,add_toks,side,m=40,seed=11):
    """DIFFERENTIAL z of extending a hypothesis: how much better is appending the TRUE letters than appending random Quran letter strings of the same length at the same edge?
    z = (dLL_true - mean(dLL_null)) / sd(dLL_null), dLL per added letter, null = m random slices of the Quran letter stream.  (An absolute dLL gate is unfair to sung recitation
    where even the right word costs -3..-5 per letter; against random letters, which cost about -8, it still stands out.)  returns (z, dll_true, mean_null, sd_null)"""
    na=len(add_toks); base=list(base_toks); rng=np.random.RandomState(seed+na); st=rng.randint(0,len(_LS)-na-1,size=m)
    mk=(lambda x: base+list(x)) if side=='tail' else (lambda x: list(x)+base)
    seqs=[mk(add_toks)]+[mk(_LS[s:s+na]) for s in st]; ll=ll_batch(lpw,[base]+seqs); d=(ll[2:]-ll[0])/na; t=(ll[1]-ll[0])/na
    mu,sd=float(d.mean()),float(d.std()); return float((t-mu)/max(sd,0.3)),float(t),mu,sd
