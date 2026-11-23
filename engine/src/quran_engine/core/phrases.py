import numpy as np
LEN_COUNTS={1:10,2:46,3:66,4:72,5:65,6:32,7:17,8:9,9:3,10:2,11:1,12:2,13:1,14:1,15:1,16:1}
_tot=sum(LEN_COUNTS.values())+20
def logprior(n):
    return np.log((LEN_COUNTS.get(n,0)+0.5)/_tot)
def segment(seq,p,lam=1.5,max_words=12,max_dur=14.0,hard=None,min_gap_break=2.0,bias=1.0):
    """seq: word dicts (start,end,span); p[i]: prob of break after word i (len n-1). returns list of (i,j) inclusive."""
    n=len(seq)
    if n==0: return []
    p=np.clip(np.asarray(p,float),1e-3,1-1e-3)
    if bias: p=1/(1+np.exp(-(np.log(p/(1-p))+bias)))
    hard=set(hard or [])
    for i in range(n-1):
        if seq[i]['span']!=seq[i+1]['span'] or seq[i+1]['start']-seq[i]['end']>=min_gap_break: hard.add(i)
    cs=np.concatenate(([0],np.cumsum(np.log(1-p))))   # cs[k]=sum_{t<k} log(1-p_t)
    lb=np.log(p)
    NEG=-1e18; best=[NEG]*(n+1); bp=[0]*(n+1); best[0]=0.0
    for j in range(1,n+1):         # phrase = words i..j-1
        for i in range(j-1,max(-1,j-max_words-1),-1):
            if i<j-1 and any(t in hard for t in range(i,j-1)): break   # cannot span a hard break
            if seq[j-1]['end']-seq[i]['start']>max_dur and j-i>1: continue
            if best[i]==NEG: continue
            interior=cs[j-1]-cs[i]             # gaps i..j-2 are non-breaks
            endb=(lb[j-1] if (j<n and (j-1) not in hard) else 0.0)
            # boundary before this phrase is accounted when previous phrase ended
            sc=best[i]+interior+endb+lam*logprior(j-i)
            if sc>best[j]: best[j]=sc; bp[j]=i
    out=[];j=n
    while j>0:
        i=bp[j]; out.append((i,j-1)); j=i
    return out[::-1]

def snap_breaks(ph,rows,seq,min_sil=0.25,max_shift=1):
    """voice-flow refinement: a break with no audible pause moves to an adjacent gap that has one"""
    br=[j for i,j in ph if j<len(seq)-1]; out=set(br)
    starts=sorted(set([0]+[j+1 for j in br]))
    for j in br:
        r=rows[j]
        if r['sil_run']>=0.15 or r['gap']>=0.3 or r['span_change'] or r['verse_end']: continue
        best=None
        for d in range(-max_shift,max_shift+1):
            t=j+d
            if d==0 or t<0 or t>=len(rows) or t in out: continue
            if rows[t]['sil_run']>=min_sil and rows[t]['waqf_sm']+rows[t]['prev_func']==0:
                if best is None or rows[t]['sil_run']>rows[best]['sil_run']: best=t
        if best is not None:
            out.discard(j); out.add(best)
    b=sorted(out); res=[];s=0
    for j in b: res.append((s,j)); s=j+1
    res.append((s,len(seq)-1)); return res
