"""VOICED ISLANDS: the voiced sound inside a stretch that no word explains.  A missing Quran word is never laid over a pause or over the held tail of its neighbour as a whole stretch: it is tried in each island on its own
(a reciter's pause is not a place where Quran words are, and a held tail has its own owner).  Used by repair.pass_L (hole words per island) and complete.py (suspect stretches, opening words).
  islands(units, spans, t0, t1)   the voiced sound of [t0, t1] that no span (a word's own time, widened by pad) covers
  clusters(intervals, gap)        intervals that lie less than gap s apart are one"""

def clusters(iv,gap):
    """merge intervals that are less than gap s apart"""
    out=[]
    for a,b in sorted(iv):
        if out and a-out[-1][1]<gap: out[-1]=(out[-1][0],max(out[-1][1],b))
        else: out.append((a,b))
    return out

def islands(units,spans,t0,t1,pad=0.05,min_len=0.2):
    """the voiced sound inside [t0,t1] that no span (a word's own time, widened by pad) covers: one sweep over the merged spans, O((units + spans) log spans)"""
    iv=sorted((max(a,t0),min(b,t1)) for a,b in units if b>t0 and a<t1)
    if not iv: return []
    mg=[]
    for s_,e_ in sorted((s_-pad,e_+pad) for s_,e_ in spans if e_+pad>t0 and s_-pad<t1):
        if mg and s_<=mg[-1][1]: mg[-1][1]=max(mg[-1][1],e_)
        else: mg.append([s_,e_])
    out=[]; j=0
    for a,b in iv:
        cur=a
        while j<len(mg) and mg[j][1]<=cur: j+=1
        k=j
        while k<len(mg) and mg[k][0]<b:
            if mg[k][0]>cur: out.append((cur,mg[k][0]))
            cur=max(cur,mg[k][1]); k+=1
        if cur<b: out.append((cur,b))
    return [(a,b) for a,b in out if b-a>=min_len]
