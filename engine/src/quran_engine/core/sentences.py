"""SENTENCE CAPTIONS (optional: --sentence-captions, worker field sentence_captions; default off).
Under every Arabic caption the viewer sees the WHOLE sentence(s) of the published translation that the caption's Arabic words belong to, instead of the piece cut out for exactly those words.  A published verse-by-verse text cannot be
reordered, so in a language whose word order differs from the Arabic a piece often stands under the neighbouring words or reads as half a thought; the sentence does not.  The price is longer text that stays on screen over several captions.
  units(tid,s,a)        the sentences of the translator's verse text as token ranges.  A stretch of at most 3 tokens ('Lo!', 'De ki:') joins the sentence after it.  A sentence longer than MAXC characters is split into balanced parts at
                        the translator's clause punctuation; one longer than HARDC without such a place at a free phrase boundary of the phrase model (data/chunks); never inside a bracketed insertion.
  word_ranges(tid,s,a)  which Arabic words each unit translates: the units in their order take consecutive word ranges (every unit at least one word), chosen so that the token-word affinity of the caption splitter is highest.
  text(tid,s,a,w1,w2)   the units that words w1..w2 of the verse fall in, as published (an insertion bracket cut by a split is closed with an ellipsis, as in piece captions)
Every word belongs to one unit and every unit owns a word, so a verse recited in full shows its whole translation; nothing is reworded."""
import re,functools,collections
MAXC=180            # characters of one unit above which it is split at the translator's own clause punctuation (about four subtitle lines on a vertical video): graded blind with this split, 99 % of captions kept their full meaning
HARDC=300           # ... and above which it is split even where there is no punctuation (about seven lines): a split in the middle of a clause separates the verb again (90 % on the captions it touched), so only a unit that does not fit the screen gets one
MINC=25             # a split never leaves a part shorter than this
READ_CPS=20         # reading speed a viewer can keep up with (characters per second; Netflix: 20 for adults, the BBC about 15-17): a text on screen faster than this is cut (clauses, then phrase boundaries) or, if no allowed cut helps, replaced by the piece for the captions' own words.  A second, laxer limit (25) was tried and read blind on 1 789 changed captions: texts at 20-25 characters per second lost to the pieces 64 % to 30 %, those above 25 66 % to 25 %, those at or below 20 won 47 % to 40 %
MIN_FIT=60          # a text of at most this many characters is never judged by speed
MIN_SHOW=1.0       # seconds a text of at least 15 characters stays on screen at least (subtitling guidelines: about 5/6 s minimum): a caption of 0.3-0.5 s at a clip's end showed a whole phrase for 66 characters per second; taken from the hold, so only where there is room
HOLD=1.0           # seconds a text may stay on screen after the last word of its last caption (never into the next caption, 0.1 s kept clear): the text must not vanish EARLY, lingering is standard subtitling; written as `hold` on that caption and counted by the reading-speed rule
FALLBACK_CPS=22     # the hard limit: a screen that no allowed cut brings below this makes its verse show the normal pieces (READ_CPS is what the cuts aim for).  Read blind with the true on-screen time shown (231 captions above 20 cps): 20-22 cps the sentence text ties the pieces (50 % : 49 %, meaning gained in 29 captions, lost in 2), 22-25 cps it loses (34 % : 66 %), above 25 it loses 9 : 91
OPENERS=frozenset(('lo','behold','verily','nay','alas','woe','hark'))          # English interjections that OPEN a clause ('flee unto Allah; lo! I am a plain warner'): the '!' after them does not end a sentence
SENT=re.compile(r'[.?!।۔؟]["”’»)\]]*$'); CLAUSE=re.compile(r'[,;:،؛—–]["”’»)\]]*$|^[—–-]+$')

def _depths(E):
    """bracket depth after each token (the translator's insertions are never split)"""
    d=0; out=[]
    for t in E:
        d=max(0,d+t.count('(')+t.count('[')-t.count(')')-t.count(']')); out.append(d)
    return out

def _split_long(E,a,b,dep,flags,limit=None,hard=None,strong=True):
    """cuts a unit above `limit` characters: at the translator's clause punctuation; above `hard` characters also at a free boundary of the phrase model, then at a soft one (a modifier and its head), and (strong=True) anywhere.
    strong=False never cuts at a strong boundary (a function word and the word it belongs to) and needs the phrase model."""
    size=lambda x,y: len(' '.join(E[x:y]))
    limit=MAXC if limit is None else limit; hard=HARDC if hard is None else hard
    if size(a,b)<=limit: return [(a,b)]
    ok=[c for c in range(a+1,b) if dep[c-1]==0 and size(a,c)>=MINC and size(c,b)>=MINC]
    tiers=[[c for c in ok if CLAUSE.search(E[c-1])]]
    if size(a,b)>hard:
        tiers+=[[c for c in ok if flags is not None and c<len(flags) and flags[c]==0],[c for c in ok if (flags is None and strong) or (flags is not None and c<len(flags) and flags[c]==1)]]
        if strong: tiers+=[ok]
    for cand in tiers:
        if cand:
            c=min(cand,key=lambda c:abs(size(a,c)-size(c,b)))
            return _split_long(E,a,c,dep,flags,limit,hard,strong)+_split_long(E,c,b,dep,flags,limit,hard,strong)
    return [(a,b)]

@functools.lru_cache(maxsize=None)
def units(tid,s,a,cuts=()):
    from quran_engine.core import translation as TRN,sahih_split2 as SS
    from quran_engine.core.sahih_split import etoks
    E=etoks(TRN.get(tid).text(s,a)); dep=_depths(E); raw=[]; x=0
    for j,t in enumerate(E):
        if SENT.search(t) and dep[j]==0 and not (j+1<len(E) and E[j+1][:1].islower()) and re.sub(r'\W','',t).lower() not in OPENERS: raw.append((x,j+1)); x=j+1          # in a script with capital letters a sentence does not begin with a small one: 'flee unto Allah; lo! I am for you...' goes on after the '!'
    if x<len(E): raw.append((x,len(E)))
    joined=[]
    for p,q in raw:
        if joined and joined[-1][1]-joined[-1][0]<=3: joined[-1]=(joined[-1][0],q)
        else: joined.append((p,q))
    if len(joined)>1 and joined[-1][1]-joined[-1][0]<=1: last=joined.pop(); joined[-1]=(joined[-1][0],last[1])
    flags=SS._chunk_flags(s,a,tid)
    res=[u for p,q in joined for u in _split_long(E,p,q,dep,flags)]
    for c in cuts:                                                  # extra clause cuts asked for by the reading-speed rule (fit_reading_speed)
        for i,(p,q) in enumerate(res):
            if p<c<q: res[i:i+1]=[(p,c),(c,q)]; break
    return E,tuple(res)

@functools.lru_cache(maxsize=None)
def word_ranges(tid,s,a,cuts=()):
    """(tokens, units, [(first word, last word) of each unit]), words counted from 1"""
    from quran_engine.core import sahih_split2 as SS
    E,U=units(tid,s,a,cuts); U=list(U); _,_,_,aff,n,M=SS._affinity_x(s,a,tid)
    while len(U)>n:                       # more sentences than Arabic words (rare): neighbours merge, the shortest pair first
        i=min(range(len(U)-1),key=lambda i:U[i+1][1]-U[i][0]); U[i:i+2]=[(U[i][0],U[i+1][1])]
    K=len(U); NEG=-1e18; best=[[NEG]*(n+1) for _ in range(K+1)]; back=[[0]*(n+1) for _ in range(K+1)]; best[0][0]=0.0
    for u,(x,y) in enumerate(U):
        W=[[aff[j][i]-abs((i+0.5)/n-(j+0.5)/M) for i in range(n)] for j in range(x,y)]        # the same weak positional prior as the caption splitter
        for k1 in range(u,n):
            if best[u][k1]==NEG: continue
            run=[NEG]*len(W)
            for k2 in range(k1+1,n-(K-u-1)+1):          # the unit takes words k1+1 .. k2; the units after it keep at least one word each
                score=0.0
                for t,row in enumerate(W):
                    if row[k2-1]>run[t]: run[t]=row[k2-1]
                    score+=run[t]
                v=best[u][k1]+score-0.05*(k2-k1)
                if v>best[u+1][k2]: best[u+1][k2]=v; back[u+1][k2]=k1
    cut=[0]*(K+1); cut[K]=n
    for u in range(K,0,-1): cut[u-1]=back[u][cut[u]]
    return E,tuple(U),tuple((cut[u]+1,cut[u+1]) for u in range(K))

def text(tid,s,a,w1,w2,cuts=()):
    from quran_engine.core import qjson2 as QJ
    E,U,R=word_ranges(tid,s,a,cuts); hit=[u for u,(lo,hi) in enumerate(R) if not (hi<w1 or lo>w2)]
    return QJ._bal(' '.join(E[U[hit[0]][0]:U[hit[-1]][1]]),tid,[(s,a)])

def caption(tid,parts,cuts=None):
    """the text of one caption: parts = [[surah,ayah,first word,last word],...] (a caption may span two verses); cuts = {(surah,ayah): extra cut positions}"""
    seen=[]
    for s,a,w1,w2 in parts:
        t=text(tid,s,a,w1,w2,tuple((cuts or {}).get((s,a),())))
        if t not in seen: seen.append(t)
    return ' '.join(seen)

def find_run(E,tk,shown=()):
    """start of the occurrence of the token run tk in the verse tokens E, or -1.  A run can occur twice in a verse ('denildi.'): the first occurrence that is not yet fully shown is meant (captions come in the order of the verse)"""
    hits=[q for q in range(len(E)-len(tk)+1) if E[q:q+len(tk)]==tk]
    if not hits: return -1
    for q in hits:
        if not set(range(q,q+len(tk)))<=set(shown): return q
    return hits[0]

def _cover(tid,v,idx,segs,show,cuts,has_piece):
    """grows `show` (captions that show their normal piece) until every word of the translator's text of verse v is on screen somewhere, for a verse that is recited in full; if that cannot be reached, the whole verse shows pieces"""
    from quran_engine.core import translation as TRN
    from quran_engine.core.sahih_split import etoks
    from quran_engine.core.qtext import Q
    s,a=v; E,U,R=word_ranges(tid,s,a,tuple(cuts.get(v,()))); E=list(E); tr=TRN.get(tid)
    got=set()
    for i in idx: got.update(range(segs[i]['parts'][0][2],segs[i]['parts'][0][3]+1))
    if len(got)<len(Q[str(s)]['verses'][a-1]['words']): return                 # recited in part: no word can be lost
    def run(i,shown=()):
        tk=[t for t in etoks(segs[i]['piece'][tid].replace(tr.open+'…','').replace('…'+tr.close,'')) if t!='…']
        return (find_run(E,tk,shown),len(tk)) if tk else (-1,0)
    for _ in range(len(idx)+1):
        shown=set()
        for i in idx:
            w1,w2=segs[i]['parts'][0][2:4]
            if i in show:
                q,n=run(i,shown)
                if q>=0: shown.update(range(q,q+n))
            else:
                hit=[u for u,(lo,hi) in enumerate(R) if not (hi<w1 or lo>w2)]
                if hit: shown.update(range(U[hit[0]][0],U[hit[-1]][1]))
        lost=[t for t in range(len(E)) if t not in shown]
        if not lost: return
        cand=None
        for i in idx:
            if i in show or not has_piece(i): continue
            q,n=run(i)
            if q>=0 and any(q<=t<q+n for t in lost): cand=i; break
        if cand is None: break
        show.add(cand)
    show.update(i for i in idx if has_piece(i))                                  # not closable: the whole verse

def fit_reading_speed(segs,tid,cps=READ_CPS):
    """segs: the captions in order (dicts with type, parts, start, end, tr{id: sentence text}, piece{id: piece text}).  A text that stays on screen over consecutive captions is one SCREEN; a screen read faster than `cps` is cut at the translator's
    clause punctuation, else at a free or soft boundary of the phrase model (never inside a bracket, never at a strong boundary, never a part shorter than MINC) and its words re-assigned; one with no such place shows the piece for its own captions'
    words instead.  Why not clauses alone: a caption of a few words that straddles two units shows both whole units (264 characters in 8 s), and the only cut that helps is inside the unit.  Returns (splits, pieces)."""
    cuts={}; verse=[i for i,sg in enumerate(segs) if sg['type']=='verse']
    def screens():
        out=[]
        for i in verse:
            t=caption(tid,segs[i]['parts'],cuts)
            if out and out[-1]['text']==t and out[-1]['idx'][-1]==i-1 and segs[i]['start']-segs[out[-1]['idx'][-1]]['end']<1.0: out[-1]['idx'].append(i)
            else: out.append(dict(text=t,idx=[i]))
        for b in out:
            b['dur']=max(0.6,segs[b['idx'][-1]]['end']-segs[b['idx'][0]]['start']); j=b['idx'][-1]+1
            b['hold']=max(0.0,min(HOLD,(segs[j]['start']-segs[b['idx'][-1]]['end']-0.1) if j<len(segs) else HOLD)); b['eff']=b['dur']+b['hold']          # the time a viewer can read it
        return out
    bad=lambda b: len(b['text'])>MIN_FIT and len(b['text'])/b['eff']>cps
    for _ in range(10):
        viol=[b for b in screens() if bad(b)]; moved=False
        for b in viol:
            best=None
            for i in b['idx']:
                for s,a,w1,w2 in segs[i]['parts']:
                    E,U,R=word_ranges(tid,s,a,tuple(cuts.get((s,a),())))
                    for u,(lo,hi) in enumerate(R):
                        if hi<w1 or lo>w2: continue
                        n=len(' '.join(E[U[u][0]:U[u][1]]))
                        if n>=2*MINC and (best is None or n>best[0]): best=(n,s,a,U[u])
            if best is None: continue
            n,s,a,(p,q)=best; E,_=units(tid,s,a,tuple(cuts.get((s,a),()))); dep=_depths(E)
            from quran_engine.core import sahih_split2 as SS
            parts=_split_long(E,p,q,dep,SS._chunk_flags(s,a,tid),limit=int(n*0.62),hard=0,strong=False)
            if len(parts)>1:
                cuts[(s,a)]=tuple(sorted(set(cuts.get((s,a),()))|{x for x,_ in parts[1:]})); moved=True
        if not moved: break
    # a screen that is still too fast has no cut to make.  Its captions (not the whole verse) show the normal-mode pieces; the rest of the verse keeps its sentences.  Pieces and sentence texts cut a verse differently, so a word that the
    # sentence text of a neighbour does not carry can be shown nowhere ('...ilah mi | var!'): _cover grows the set of piece captions until no word of a fully recited verse is lost, and falls back to the whole verse if it cannot.
    show=set()
    for b in screens():
        if len(b['text'])>MIN_FIT and len(b['text'])/b['eff']>FALLBACK_CPS: show.update(b['idx'])
    has_piece=lambda i: bool(segs[i].get('piece')) and tid in segs[i]['piece'] and bool(re.search(r'\w',segs[i]['piece'][tid]))          # a piece that is only the continuation mark '…' (its words were folded into a neighbour's clause) is never shown instead of the sentence text
    show={i for i in show if has_piece(i)}
    by_verse=collections.defaultdict(list)
    for i in verse:
        for s_,a_,_,_ in segs[i]['parts']: by_verse[(s_,a_)].append(i)
    same=collections.defaultdict(list)          # the same words of the same verse recited again (a repeated pass) must show the same text
    for i in verse: same[tuple(tuple(p) for p in segs[i]['parts'])].append(i)
    changed=True
    while changed:
        changed=False
        for g in same.values():
            if any(i in show for i in g) and not all(i in show or not has_piece(i) for i in g): show.update(i for i in g if has_piece(i)); changed=True
        for v,idx in by_verse.items():
            if not any(i in show for i in idx): continue
            n0=len(show)
            if any(len(segs[i]['parts'])>1 for i in idx): show.update(i for i in idx if has_piece(i))          # a caption that spans two verses: the whole verse and its neighbour
            else: _cover(tid,v,idx,segs,show,cuts,has_piece)
            if len(show)!=n0: changed=True
    pieces=0
    for i in verse:
        if i in show: segs[i]['tr'][tid]=segs[i]['piece'][tid]; pieces+=1
        else: segs[i]['tr'][tid]=caption(tid,segs[i]['parts'],cuts)
    # the hold: only as long as the final text needs to reach READ_CPS, on the last caption of each screen
    final=[]
    for i in verse:
        t=segs[i]['tr'][tid]
        if final and final[-1]['text']==t and final[-1]['idx'][-1]==i-1 and segs[i]['start']-segs[final[-1]['idx'][-1]]['end']<1.0: final[-1]['idx'].append(i)
        else: final.append(dict(text=t,idx=[i]))
    for b in final:
        last=b['idx'][-1]; segs[last].setdefault('holds',{}).setdefault(tid,0.0); dur=max(0.6,segs[last]['end']-segs[b['idx'][0]]['start']); j=last+1
        room=max(0.0,min(HOLD,(segs[j]['start']-segs[last]['end']-0.1) if j<len(segs) else HOLD)); need=len(b['text'])/cps-dur if len(b['text'])>=15 else 0.0          # the hold is not a cut: even a short text gets reading time where there is room (MIN_FIT only protects short texts from being chopped)
        if len(b['text'])>=15: need=max(need,MIN_SHOW-(segs[last]['end']-segs[b['idx'][0]]['start']))
        if need>0.05 and room>0.05: segs[last]['holds'][tid]=round(min(room,need),2)
    return sum(len(v) for v in cuts.values()),pieces

def fit_all(segs,tids):
    """reading-speed rule for every requested source; sg['en'] follows the primary one"""
    out={t:fit_reading_speed(segs,t) for t in tids}
    for sg in segs:
        sg['en']=sg['tr'][tids[0]]
        h=max(sg.pop('holds',{}).values(),default=0.0)          # several sources shown together: the longest need
        if h>0.05: sg['hold']=h
    return out
