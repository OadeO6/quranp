"""Sequence-level CTC likelihood utilities (relative evidence).
 ll_batch(lpw, token_seqs)      -> log-likelihood (sum over ALL alignments) of each token sequence in the log-prob window (T x V), one batched call
 null_stats(lpw, n, m, seed)    -> mean/sd of LL-per-letter of m random Quran letter strings of length n in the SAME window
 z_rel(lpw, toks)               -> z = (LL/letter - mean_null)/sd_null
 delta_ll(lpw, base_toks, ext_toks) -> (LL(ext) - LL(base)) / (len(ext)-len(base))  : likelihood cost PER ADDED LETTER of extending a hypothesis (true neighbouring words ~ 0, absent words ~ -6)"""
import numpy as np,torch
import probe as PB
_LS=PB.LETTER_STREAM
def ll_batch(lpw,seqs):
    T=lpw.shape[0]; N=len(seqs)
    if N==0: return np.zeros(0)
    L=max(len(s) for s in seqs); tg=torch.zeros(N,L,dtype=torch.long); tl=torch.zeros(N,dtype=torch.long)
    for i,s in enumerate(seqs): tg[i,:len(s)]=torch.from_numpy(np.asarray(s,np.int64)); tl[i]=len(s)
    lt=torch.from_numpy(np.ascontiguousarray(lpw,dtype=np.float32))[:,None,:].expand(T,N,lpw.shape[1]).contiguous()
    return (-torch.nn.functional.ctc_loss(lt,tg,torch.full((N,),T,dtype=torch.long),tl,blank=0,reduction='none',zero_infinity=True)).numpy()
_NC={}
def null_stats(lpw,n,m=40,seed=7):
    rng=np.random.RandomState(seed+n); st=rng.randint(0,len(_LS)-n-1,size=m)
    nl=ll_batch(lpw,[_LS[s:s+n] for s in st])/n; return float(nl.mean()),float(nl.std())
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
