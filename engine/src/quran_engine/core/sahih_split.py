"""Map Arabic word ranges of a verse to the matching piece of the Sahih International verse text.
Monotone DP alignment between per-word glosses (quran.com word-by-word) and Sahih tokens."""
import re,sys,json,functools
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
from qtext import Q
FUNC=set("the a an and of to in on at by for with from that which who whom whose those these this it its he she they them his her their we our you your i my me us is are was were be been being will shall would should can could may might do does did not no nor but or so then than as if when while upon into over under between among after before him himself themselves indeed".split())
SYN={ 'lord':['rabb','master','sustainer'],'allah':['god'],'believe':['faith','believer','belief','believed','believers'],
 'disbelieve':['disbeliever','kafir','unbeliever'],'paradise':['garden','gardens','jannah'],'day':['days'],'heaven':['sky','heavens'],
 'earth':['land'],'fire':['hellfire'],'punishment':['torment','chastisement','penalty'],'servant':['slave','worshipper'],
 'reward':['recompense','wage'],'righteous':['good','pious','pious'],'sin':['wrong','wrongdoing','evil'],'guide':['guidance','guided'],
 'merciful':['mercy','compassionate'],'forgive':['forgiveness','forgiving','pardon'],'say':['said','tell','told','says'],
 'ever':['always','forever','eternally','abiding'],'people':['nation','folk','men','community'],'messenger':['apostle','prophet'],
}
def stem(w):
    w=w.lower().replace('’',"'")
    w=re.sub(r"[^a-z0-9']","",w)
    for suf in ("ing","ed","es","s","ly","ful","ness"):
        if len(w)>len(suf)+2 and w.endswith(suf): w=w[:-len(suf)]; break
    return w
SYNMAP={}
for k,vs in SYN.items():
    for v in vs: SYNMAP[stem(v)]=stem(k)
def norm(w):
    s=stem(w); return SYNMAP.get(s,s)
def etoks(text):
    # tokens keep original punctuation attached for faithful re-joining
    return text.split()
def core(t): return re.sub(r"[^A-Za-z0-9']","",t).lower()
def is_func(t): return core(t) in FUNC or core(t)==''
@functools.lru_cache(maxsize=None)
def align_verse(s,a):
    """returns list of English-token end offsets: ends[i]=index (exclusive) of English token range after word i (0-based words)."""
    v=Q[str(s)]['verses'][a-1]; words=v['words']; E=etoks(v['sahih']); M=len(E); n=len(words)
    En=[norm(core(t)) for t in E]; Ef=[is_func(t) for t in E]
    G=[[norm(x) for x in re.findall(r"[A-Za-z']+",(w.get('g') or '')) if norm(x)] for w in words]
    Gc=[[x for x in g if x not in {norm(f) for f in FUNC}] for g in G]
    def score(i,p,q):  # word i takes E[p:q]
        gset=set(Gc[i]); sc=0.0
        toks=[En[j] for j in range(p,q) if not Ef[j]]
        for t in toks: sc+= 1.0 if t in gset else -0.35
        if gset:
            hit=len(gset & set(toks)); sc-=0.25*(len(gset)-hit)
        return sc
    NEG=-1e9; L=7
    dp=[[NEG]*(M+1) for _ in range(n+1)]; bp=[[0]*(M+1) for _ in range(n+1)]
    dp[0][0]=0
    for i in range(n):
        for p in range(M+1):
            if dp[i][p]==NEG: continue
            for q in range(p,min(M,p+L)+1):
                sc=dp[i][p]+score(i,p,q)-0.02*abs((q-p)-max(1,len(G[i])))
                if sc>dp[i+1][q]: dp[i+1][q]=sc; bp[i+1][q]=p
    # last word must end at M (prefer); pick best end then extend
    q=M if dp[n][M]>NEG else max(range(M+1),key=lambda x:dp[n][x])
    ends=[0]*n; cur=q
    for i in range(n,0,-1):
        ends[i-1]=cur; cur=bp[i][cur]
    # refine boundaries: leading function words attach to the next word; trailing punctuation to previous
    for i in range(n-1):
        b=ends[i]
        # move boundary left over leading function words (they belong to next word) but not past previous end
        lo=ends[i-1] if i>0 else 0
        while b>lo+1 and Ef[b-1] and not re.search(r"[,;:.\-—!?\"”)\]]$",E[b-1]): b-=1
        # move boundary right over bare punctuation tokens
        while b<M and re.fullmatch(r"[,;:.\-—!?\"”)\]]+",E[b]): b+=1
        ends[i]=b
    return E,ends
def english_for(s,a,w1,w2):
    """Sahih text for Arabic words w1..w2 (1-based, inclusive)."""
    E,ends=align_verse(s,a)
    start=0 if w1==1 else ends[w1-2]
    end=ends[w2-1]
    return " ".join(E[start:end])
if __name__=="__main__":
    s,a=int(sys.argv[1]),int(sys.argv[2]); v=Q[str(s)]['verses'][a-1]
    print(v['sahih']); E,ends=align_verse(s,a)
    prev=0
    for i,w in enumerate(v['words']):
        print(w['i'],w['u'],'|',w['g'],'->',' '.join(E[prev:ends[i]])); prev=ends[i]
