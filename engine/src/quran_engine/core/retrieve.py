"""Map a CTC transcript (list of recognized words) to Quran spans: windowed seed voting + Viterbi chain (handles repeats/jumps/non-Quran)."""
import sys,collections,numpy as np
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
from qtext import SK,WORDS,skel,skel_idx
# global skeleton char stream of the Quran
N_Q=77429
FORMULA={'istiadha':['أعوذ','بالله','من','الشيطان','الرجيم'],'basmala':['بسم','الله','الرحمن','الرحيم']}
FORM_IDS={}   # name -> (first global id, count)
SKX=list(SK[:N_Q])
for name,ws in FORMULA.items():
    FORM_IDS[name]=(len(SKX),len(ws))
    for w in ws: SKX.append(skel(w))
def formula_of(g):
    for name,(a,n) in FORM_IDS.items():
        if a<=g<a+n: return name,g-a+1
    return None
QS=''.join(SK[:N_Q])
QW=[]  # char -> global word index
for i,w in enumerate(SK[:N_Q]): QW.extend([i]*len(w))
QW=np.array(QW)
K=6
IDX=collections.defaultdict(list)
for i in range(len(QS)-K+1): IDX[QS[i:i+K]].append(i)
WSTART=np.zeros(N_Q+1,int)
for i,w in enumerate(SK[:N_Q]): WSTART[i+1]=WSTART[i]+len(w)
def rec_stream(rwords):
    """recognized words -> skeleton char stream RS, map char->recognized word idx"""
    RS=''; rmap=[]
    for i,w in enumerate(rwords):
        s=skel(w['text'] if isinstance(w,dict) else w)
        RS+=s; rmap.extend([i]*len(s))
    return RS,np.array(rmap,int)
def formula_frames(rwords,rmap,a,b,pause=None,gap=1.0):
    """Frames (start, end) of the letters of the skeleton range a..b of the stream (a formula that detect_formulas found).  The greedy decode writes a word separator only where the model emits one, so a formula often shares a recognized word with the
    recitation next to it ('al-mursalin|bismi', 'al-rahim|majid'): the frames of the whole word would hide that recitation.  The letters are split where two neighbours are more than `gap` s apart AND `pause(t0, t1)` finds a pause between them (a held
    syllable is one spike and blanks with the sound going on, the next verse starts after silence); a group of only a few letters (<= 3, or <= a quarter of the match) is what the matcher borrowed from the next verse across a pause and is left out; the bigger groups are the formula (kept whole when a breath splits it).  None when a word's skeleton and its
    characters do not line up."""
    pts=[]
    for si in range(a,b):
        wi=int(rmap[si]); first=int(np.argmax(rmap==wi)); sk,idx=skel_idx(rwords[wi]['text'])
        if len(idx)!=int((rmap==wi).sum()): return None
        ch=rwords[wi]['chars'][idx[si-first]]; pts.append((ch[1],ch[2]))
    groups=[[pts[0]]]
    for p0,p1 in zip(pts,pts[1:]):
        if pause is not None and (p1[0]-p0[1])*0.02>gap and pause(p0[1]*0.02,p1[0]*0.02): groups.append([])
        groups[-1].append(p1)
    big=[g for g in groups if len(g)>max(3,0.25*len(pts))] or [max(groups,key=len)]          # a few letters are borrowed from the next verse; a formula split by a breath (bismi-llah | ar-rahman ar-rahim) is kept whole
    return big[0][0][0],big[-1][-1][1]
def candidates(RS,W=24,S=8,topk=5,maxhits=400):
    n=len(RS); res=[]
    for r0 in range(0,max(1,n-W+1),S):
        votes=collections.Counter()
        for r in range(r0,min(r0+W,n)-K+1):
            hits=IDX.get(RS[r:r+K])
            if not hits or len(hits)>maxhits: continue
            for p in hits: votes[(p-r)//2]+=1     # diagonal bin of width 2
        cand=[(d*2,c) for d,c in votes.most_common(topk) if c>=2]
        res.append((r0,cand))
    return res
def window_score(RS,r0,W,d):
    """fraction of chars matching along diagonal d (allow +-2 shift)"""
    best=0
    seg=RS[r0:r0+W]
    for sh in (-2,-1,0,1,2):
        p0=r0+d+sh
        if p0<0 or p0+W>len(QS): continue
        m=sum(1 for a,b in zip(seg,QS[p0:p0+W]) if a==b)
        best=max(best,m)
    return best/max(1,len(seg))
def chain(RS,W=24,S=8,jump_pen=1.2,drift_pen=0.04,none_score=0.30):
    cands=candidates(RS,W,S)
    T=len(cands)
    if T==0: return []
    # nodes per window: 'none' (d=None) + candidates with score = match fraction
    nodes=[]
    for r0,cd in cands:
        L=[(None,none_score)]
        for d,c in cd:
            L.append((d,window_score(RS,r0,W,d)))
        nodes.append(L)
    NEG=-1e9
    best=[[NEG]*len(L) for L in nodes]; bp=[[0]*len(L) for L in nodes]
    for j,(d,s) in enumerate(nodes[0]): best[0][j]=s
    for t in range(1,T):
        for j,(d,s) in enumerate(nodes[t]):
            bs=NEG;bi=0
            for i,(pd,ps) in enumerate(nodes[t-1]):
                if d is None or pd is None:
                    pen=0.15 if d!=pd else 0.0
                else:
                    diff=abs(d-(pd+0))   # same diagonal expected (indels small)
                    if diff<=4: pen=drift_pen*diff
                    elif d>=pd+0 and d-pd<40 and False: pen=0.4
                    else: pen=jump_pen
                v=best[t-1][i]-pen
                if v>bs: bs=v;bi=i
            best[t][j]=bs+s; bp[t][j]=bi
    j=int(np.argmax(best[-1])); path=[j]
    for t in range(T-1,0,-1): j=bp[t][j]; path.append(j)
    path=path[::-1]
    states=[nodes[t][path[t]][0] for t in range(T)]
    spans=[]  # (r_start,r_end,d)
    cur=None
    for t,(r0,_) in enumerate(cands):
        d=states[t]
        if d is None:
            if cur: spans.append(cur); cur=None
            continue
        if cur and abs(d-cur[2])<=4: cur=(cur[0],r0+W,d)
        else:
            if cur: spans.append(cur)
            cur=(r0,r0+W,d)
    if cur: spans.append(cur)
    return spans
def refine_span(RS,rmap,r0,r1,d,rwords):
    """trim a span to chars that match the Quran along diagonal d, resyncing only on 4-gram anchors"""
    n=len(RS); ok=np.zeros(n,bool); pos=np.full(n,-1)
    r0=max(0,r0-24); r1=min(n,r1+24); off=d; r=r0
    while r<r1:
        p=r+off
        if 0<=p<len(QS) and QS[p]==RS[r]: ok[r]=True; pos[r]=p
        else:
            for sh in (1,-1,2,-2,3,-3,4,-4,5,-5,6,-6):
                q=r+off+sh
                if 0<=q and q+4<=len(QS) and RS[r:r+4]==QS[q:q+4] and len(RS[r:r+4])==4:
                    off+=sh; ok[r]=True; pos[r]=q; break
        r+=1
    # keep the longest dense stretch: trim ends where local match density is low
    idx=np.where(ok[r0:r1])[0]
    if len(idx)<8: return None
    # density trimming (window 8)
    okc=ok.astype(int); dens=np.convolve(okc,np.ones(8),'same')/8
    good=np.where((dens>=0.5)&ok)[0]
    good=good[(good>=r0)&(good<r1)]
    if len(good)<8: return None
    ra,rb=int(good[0]),int(good[-1])
    # word-level trim: first/last recognized word must be mostly matched
    def wfrac(wi):
        idx=np.where(rmap==wi)[0]; return ok[idx].mean() if len(idx) else 0
    while ra<=rb and wfrac(rmap[ra])<0.6:
        ra=int(np.where(rmap==rmap[ra])[0][-1])+1
        while ra<=rb and not ok[ra]: ra+=1
    while rb>=ra and wfrac(rmap[rb])<0.6:
        rb=int(np.where(rmap==rmap[rb])[0][0])-1
        while rb>=ra and not ok[rb]: rb-=1
    if rb-ra<8: return None
    def local_pos(r,forward):
        ref=pos[r] if pos[r]>=0 else r+d
        best=None
        for o in range(-10,11):
            p0=ref+o
            if forward: a_,b_=r,min(n,r+10); q0=p0
            else: a_,b_=max(0,r-9),r+1; q0=p0-(r-a_)
            if q0<0 or q0+(b_-a_)>len(QS): continue
            m=sum(1 for x,y in zip(RS[a_:b_],QS[q0:q0+(b_-a_)]) if x==y)
            key=(m,-abs(o))
            if best is None or key>best[0]: best=(key,p0)
        return best[1] if best else ref
    pa=local_pos(ra,True); pb=local_pos(rb,False)
    return dict(rw0=int(rmap[ra]),rw1=int(rmap[rb]),qw0=int(QW[min(pa,len(QW)-1)]),qw1=int(QW[min(pb,len(QW)-1)]),frac=float(ok[ra:rb+1].mean()))
import difflib
def detect_formulas(RS,rmap):
    hits=[]
    for name,ws in FORMULA.items():
        F=''.join(skel(w) for w in ws); L=len(F); best=None
        first=skel(ws[0])
        for i in range(0,len(RS)-L+8):
            for ln in (L-3,L,L+4):
                seg=RS[i:i+ln]
                if len(seg)<L-4: continue
                if len(set(seg[:3])&set(F[:3]))<2: continue
                r=difflib.SequenceMatcher(None,F,seg).ratio()
                if r>=0.72 and (best is None or r>best[0]): best=(r,i,i+len(seg))
        if best:
            sm=difflib.SequenceMatcher(None,F,RS[best[1]:best[2]])
            bl=[b_ for b_ in sm.get_matching_blocks() if b_.size]
            a0=best[1]+bl[0].b; b0=best[1]+bl[-1].b+bl[-1].size
            hits.append((name,a0,b0,best[0]))
    # drop overlapping weaker hits
    return hits
def decode(rwords,formulas=True):
    RS,rmap=rec_stream(rwords)
    fhits=detect_formulas(RS,rmap) if formulas else []
    RSm=RS
    for name,a,b,r in fhits: RSm=RSm[:a]+'ـ'*(b-a)+RSm[b:]
    spans=chain(RSm); RS=RSm
    out=[]
    for (r0,r1,d) in spans:
        s=refine_span(RS,rmap,r0,r1,d,rwords)
        if s and s['frac']>=0.6 and (s['rw1']-s['rw0']>=2): out.append(s)
    for name,a,b,r in fhits:
        g0=FORM_IDS[name][0]; out.append(dict(rw0=int(rmap[a]),rw1=int(rmap[b-1]),qw0=g0,qw1=g0+FORM_IDS[name][1]-1,frac=float(r),formula=name))
    # merge spans that continue each other (contiguous in Quran and in the transcript)
    out.sort(key=lambda x:x['rw0'])
    merged=[]
    for s in out:
        if merged and not s.get('formula') and not merged[-1].get('formula'):
            m=merged[-1]
            if m['qw0']<=s['qw0']<=m['qw1']+4 and s['qw1']>m['qw1'] and s['rw0']<=m['rw1']+3:
                m['qw1']=s['qw1']; m['rw1']=max(m['rw1'],s['rw1']); m['frac']=(m['frac']+s['frac'])/2; continue
            if s['qw1']<=m['qw1'] and s['qw0']>=m['qw0'] and s['rw0']<=m['rw1']: continue   # contained duplicate
        merged.append(dict(s))
    return merged
