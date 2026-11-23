"""Sahih splitter v2: IBM-1/2 style lexicon learned from all verses (seeded by glosses) + monotone DP."""
import re,sys,json,math,os,pickle,functools
sys.path.insert(0,'/home/ubuntu/quran_exp/engine1-fork/tools')
from qtext import Q,skel
from sahih_split import norm,core,is_func,etoks,FUNC
PK='/home/ubuntu/quran_exp/engine1-fork/data/ibm.pkl'
def arab_unit(u):
    s=skel(u)
    return s
def build():
    pairs=[]
    for s in range(1,115):
        for v in Q[str(s)]['verses']:
            A=[arab_unit(w['u']) for w in v['words']]
            E=[norm(core(t)) for t in etoks(v['sahih'])]
            E=[e if e else '<p>' for e in E]
            G=[[norm(x) for x in re.findall(r"[A-Za-z']+",(w.get('g') or ''))] for w in v['words']]
            pairs.append((A,E,G))
    from collections import defaultdict
    t=defaultdict(lambda: defaultdict(float))
    # init: uniform over co-occurring + gloss prior
    for A,E,G in pairs:
        for i,a in enumerate(A):
            for e in set(E): t[a][e]+=0.05
            for g in G[i]: t[a][g]+=2.0
    for a in t:
        z=sum(t[a].values())
        for e in t[a]: t[a][e]/=z
    for it in range(6):
        cnt=defaultdict(lambda: defaultdict(float)); tot=defaultdict(float)
        for A,E,G in pairs:
            n=len(A); m=len(E)
            for j,e in enumerate(E):
                ws=[]
                for i,a in enumerate(A):
                    pr=math.exp(-5.0*abs((i+0.5)/n-(j+0.5)/m))
                    ws.append(t[a].get(e,1e-9)*pr)
                z=sum(ws)
                if z<=0: continue
                for i,a in enumerate(A):
                    c=ws[i]/z; cnt[a][e]+=c
        for a in cnt:
            z=sum(cnt[a].values())+1e-12
            for e in cnt[a]: t[a][e]=cnt[a][e]/z
        print("EM iter",it,file=sys.stderr)
    # background english freq
    bg={}
    for A,E,G in pairs:
        for e in E: bg[e]=bg.get(e,0)+1
    T=sum(bg.values())
    tt={a:dict(d) for a,d in t.items()}
    pickle.dump((tt,{e:c/T for e,c in bg.items()}),open(PK,'wb'))
if not os.path.exists(PK): build()
TT,BG=pickle.load(open(PK,'rb'))
@functools.lru_cache(maxsize=None)
def align_verse(s,a):
    v=Q[str(s)]['verses'][a-1]; words=v['words']; E=etoks(v['sahih']); M=len(E); n=len(words)
    En=[norm(core(t)) or '<p>' for t in E]; Ef=[is_func(t) for t in E]
    A=[arab_unit(w['u']) for w in words]
    G=[[norm(x) for x in re.findall(r"[A-Za-z']+",(w.get('g') or ''))] for w in words]
    # token-word affinity (PMI-like)
    aff=[[0.0]*n for _ in range(M)]
    for j in range(M):
        e=En[j]; bg=BG.get(e,1e-5)
        for i in range(n):
            p=TT.get(A[i],{}).get(e,0.0)
            if e in G[i]: p=max(p,0.5)
            aff[j][i]=min(3.0,math.log((p+1e-4)/bg*0.02+1e-9)) if p>0 else -0.5
    NEG=-1e9; L=8
    pre=[[0.0]*(M+1) for _ in range(n)]
    for i in range(n):
        for j in range(M): pre[i][j+1]=pre[i][j]+aff[j][i]
    dp=[[NEG]*(M+1) for _ in range(n+1)]; bp=[[0]*(M+1) for _ in range(n+1)]; dp[0][0]=0
    for i in range(n):
        for p in range(M+1):
            if dp[i][p]==NEG: continue
            for q in range(p,min(M,p+L)+1):
                sc=dp[i][p]+(pre[i][q]-pre[i][p])-0.05*(q-p) +(0.15 if q>p else -0.15)
                if sc>dp[i+1][q]: dp[i+1][q]=sc; bp[i+1][q]=p
    q=M if dp[n][M]>NEG else max(range(M+1),key=lambda x:dp[n][x])
    ends=[0]*n; cur=q
    for i in range(n,0,-1): ends[i-1]=cur; cur=bp[i][cur]
    for i in range(n-1):
        b=ends[i]; lo=ends[i-1] if i>0 else 0
        while b>lo+1 and Ef[b-1] and not re.search(r"[,;:.\-—!?\"”)\]]$",E[b-1]): b-=1
        while b<M and re.fullmatch(r"[,;:.\-—!?\"”)\]]+",E[b]): b+=1
        ends[i]=b
    return E,ends
def english_for(s,a,w1,w2):
    E,ends=align_verse(s,a)
    start=0 if w1==1 else ends[w1-2]; end=ends[w2-1]
    return " ".join(E[start:end])
if __name__=="__main__":
    s,a=int(sys.argv[1]),int(sys.argv[2]); v=Q[str(s)]['verses'][a-1]; E,ends=align_verse(s,a); prev=0
    for i,w in enumerate(v['words']): print(w['i'],w['u'],'|',w['g'],'->',' '.join(E[prev:ends[i]])); prev=ends[i]
