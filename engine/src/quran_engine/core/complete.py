"""COMPLETION of the captions by what the sound and the structure demand (round 21): evidence that does not depend on the acoustic models understanding the words.
  repeat_by_example   a repeat is found by its SOUND: a decoded instance (a chain of consecutive words) is a template; subsequence DTW (dtwmatch.py) against a suspect stretch says whether the stretch says it again
  opening_words       a surah is recited from its first word: a chain that opens at word k > 1 of verse 1 lacks words 1..k-1 when voiced sound, pace and the ears agree
  mask_islands / probe_masked   alignment of words over the VOICED ISLANDS of a stretch only (slots.py), used by pass L for the words of a hole
All functions take plain word lists (dicts g, start, end) and return new lists; the engine (repair.pass_P / pass_Y / pass_L) and the offline harnesses call the same code."""
import numpy as np
from qtext import WORDS,VERSE_START,Q
import dtwmatch as DM,slots as SL

# WHERE THE NUMBERS COME FROM (docs/MODEL_SWAP.md Round 21): tools/dtwmatch on the 532 truth repeats of the dev set (clean .. hard-combo .. talk_bg): the cost of a true repeat has median 0.02 (clean) .. 0.14 (talk_bg), p95 0.2; the same
# template against a unit with other words costs 0.19 - 0.36 (median 0.36); a short template (< 2.5 s) discriminates far worse than a long one, so the cost bar, the tempo band and the z against the recording's own null get
# stricter as the template gets shorter; two false matches found on real recordings (a held vowel read as Fatiha at cost 0.277; a rhyming verse end at 0.23) fixed the 0.24 bar for long templates and rel_null 0.5.
P_TIERS=((2.5,dict(max_cost=0.15,tempo=(0.8,1.25),z_null=8.0)),(5.0,dict(max_cost=0.20,tempo=(0.7,1.45),z_null=5.0)),(1e9,dict(max_cost=0.24,tempo=(0.6,1.7),z_null=4.0)))
P_GATE=dict(max_templates=60,max_cells=8e6,cell_budget=3e8,tmpl_z=0.0,arb_margin=1.0,veto=0.3,pad_rel=0.5,top_k=6,merge_gap=1.0,chain_gap=1.0,phrase_gap=0.3,min_tmpl=1.2,max_tmpl=45.0,min_words=2,region_min=1.0,stretch_extra=1.0,pad=1.0,rel_null=0.5,tempo=(0.6,1.7),voiced=0.6,
            net=0.4,gap_voiced=0.8,max_rounds=6,overlap_drop=0.3,min_rest=0.15,n_null=8,sd_floor=0.03)
def nlet(g):
    import probe as PB
    return len(PB.word_letters(g))
def chains(words,gap):
    real=sorted([w for w in words if WORDS[w['g']][0]>0],key=lambda w:w['start']); out=[]
    for w in real:
        if out and w['g']==out[-1][-1]['g']+1 and w['start']-out[-1][-1]['end']<=gap and w['start']>=out[-1][-1]['start']: out[-1].append(w)
        else: out.append([w])
    return out
def templates(words,G,ears=None):
    """every run of whole phrases (words split at pauses >= phrase_gap) of every chain that lasts min_tmpl..max_tmpl s and has min_words words"""
    out=[]
    for c in chains(words,G['chain_gap']):
        cuts=[0]+[i+1 for i in range(len(c)-1) if c[i+1]['start']-c[i]['end']>=G['phrase_gap']]+[len(c)]
        for a in range(len(cuts)-1):
            for b in range(a+1,len(cuts)):
                ws=c[cuts[a]:cuts[b]]; d=ws[-1]['end']-ws[0]['start']
                if d>G['max_tmpl']: break          # (a longer run only grows: the loop is bounded by max_tmpl s per start, not by the length of the chain)
                if len(ws)>=G['min_words'] and d>=G['min_tmpl']: out.append(ws)
    if ears is not None:
        # a template copies its words: the words at its ends that no ear finds in their own span (z < tmpl_z) are not copied (the decoder's own stray at the end of an instance)
        zc={}
        def zw(w):
            k=(w['g'],round(w['start'],3),round(w['end'],3))
            if k not in zc: zc[k]=_ez(ears,w['start'],w['end'],[w['g']],stop=G['tmpl_z'])
            return zc[k]
        res=[]; seen=set()
        for ws in out:
            a,b=0,len(ws)
            while b-a>G['min_words'] and (zw(ws[a]) is not None and zw(ws[a])<G['tmpl_z']): a+=1
            while b-a>G['min_words'] and (zw(ws[b-1]) is not None and zw(ws[b-1])<G['tmpl_z']): b-=1
            ws=ws[a:b]; key=(id(ws[0]),id(ws[-1]))
            if len(ws)>=G['min_words'] and G['min_tmpl']<=ws[-1]['end']-ws[0]['start']<=G['max_tmpl'] and key not in seen: seen.add(key); res.append(ws)
        out=res
    return out
def cap_hold(g): return max(2.5,1.0+0.3*nlet(g))
def tier(d):
    for lim,t in P_TIERS:
        if d<lim: return t
def suspects(words,units,cover,dur,G):
    """stretches of sound the captions do not explain: (kind, t0, t1)"""
    spans=[(w['start'],w['end']) for w in words]+list(cover); out=[]
    for a,b in SL.clusters(SL.islands(units,spans,0.0,dur,min_len=0.3),0.4):
        out.append(('free',a,b))
    real=sorted([w for w in words if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    for w in real:
        if w['end']-w['start']>cap_hold(w['g'])+G['stretch_extra']: out.append(('stretch',w['start'],w['end']))
    for a,b in zip(real,real[1:]):
        if b['g']==a['g']+1 and b['start']-a['end']>=G['gap_voiced']:
            v=sum(y-x for x,y in SL.islands(units,spans,a['end'],b['start'],0.05,0.1))          # voiced sound that NOTHING explains (a basmala between two surahs is not one)
            if v>=G['gap_voiced']: out.append(('gap',a['end'],b['start']))
    return out
def super_regions(sus,G):
    """suspects that lie less than merge_gap apart are one stretch (the sound of a repeat is cut by the decoder into a stretched word, free islands and a gap); a stretch needs region_min s of suspect sound"""
    out=[]
    for k,a,b in sorted(sus,key=lambda s:s[1]):
        if out and a-out[-1][1]<=G['merge_gap']: out[-1][1]=max(out[-1][1],b); out[-1][2]+=(b-a); out[-1][3].add(k)
        else: out.append([a,b,b-a,{k}])
    return [(a,b,kinds) for a,b,sm,kinds in out if sm>=G['region_min']]
def _map_times(path,t_words,tmpl_t0):
    """template word spans -> region times through the DTW path (frame pairs): word start = the region frame of the template frame at its start, end likewise"""
    ti,rj=path; res=[]
    for s,e in t_words:
        fs=int(round(s/0.02)); fe=int(round(e/0.02)); a=np.searchsorted(ti,fs,side='left'); b=np.searchsorted(ti,fe,side='right')-1
        a=min(max(a,0),len(ti)-1); b=min(max(b,0),len(ti)-1)
        res.append((float(rj[a])*0.02,float(rj[b]+1)*0.02))
    return res
def _ez(ears,t0,t1,gs,stop=None):
    """how well the letters of the words gs are found in [t0,t1]: the better of the two ears (the second one with its penalty of 1).  With `stop` the second ear is not asked when the first already reaches it (it runs a whole
    model over the recording, so it is loaded only when a decision needs it)"""
    import probe as PB
    if ears is None or t1-t0<0.1: return None
    z=PB.probe(ears[0],t0,t1,gs,m=40)['z']
    if stop is not None and z>=stop: return z
    e2=ears[1]() if len(ears)>1 and callable(ears[1]) else (ears[1] if len(ears)>1 else None)
    if e2 is not None: z=max(z,PB.probe(e2,t0,t1,gs,m=40)['z']-1.0)
    return z
def _pick_templates(tm,t0,t1,G):
    """the templates worth matching against the stretch [t0,t1]: none that overlaps it, the nearest two instances of every text (a repeat is usually next to what it repeats), the nearest max_templates in all"""
    near={}
    for tw in tm:
        a,b=tw[0]['start'],tw[-1]['end']
        if min(b,t1)-max(a,t0)>min(0.5,0.15*(t1-t0)): continue
        d=max(a-t1,t0-b,0.0); near.setdefault((tw[0]['g'],tw[-1]['g'],len(tw)),[]).append((d,tw))
    out=[x for v in near.values() for x in sorted(v,key=lambda y:y[0])[:2]]
    return [tw for _,tw in sorted(out,key=lambda y:y[0])[:G['max_templates']]]
def repeat_by_example(words,units,F,dur,cover=(),G=None,ears=None):
    """words: list of dict(g,start,end[,src]).  Returns (new word list, rows).  A stretch that is unexplained / stretched / a voiced gap inside the text order is matched against the decoded phrases elsewhere
    in the recording; the best template that is far below the null (the same template against windows that hold other sound) says the stretch is its repeat: the template's words are laid over the stretch by the
    DTW path, and the words that stood there (the stretched word the decoder gave the repeat's sound to) give way.  Work is bounded by a budget of DP cells for the whole recording."""
    G=G or P_GATE; cur=[dict(w) for w in words]; rows=[]; cells=[0.0]
    def cost(a,b,r0,r1): return ((b-a)/0.02)*((r1-r0)/0.02)
    for _round in range(G['max_rounds']):
        regions=sorted(super_regions(suspects(cur,units,cover,dur,G),G),key=lambda s:-(s[1]-s[0]))
        if not regions: break
        tm_all=templates(cur,G,ears)
        if not tm_all: break
        chn=chains(cur,G['chain_gap']); added=False; touched=[]
        for t0,t1,kinds in regions:
            kind='+'.join(sorted(kinds))
            if any(t1>x0 and t0<x1 for x0,x1 in touched): continue          # (a stretch that this round already repaired is judged again in the next round, with the new words in place)
            cands=[]
            for tw in _pick_templates(tm_all,t0,t1,G):
                a,b=tw[0]['start'],tw[-1]['end']; r0=max(0.0,t0-G['pad']-G['pad_rel']*(b-a)); r1=min(dur,t1+G['pad']+G['pad_rel']*(b-a))
                if b<=t0+0.5: r0=max(r0,b+0.05)          # a template that precedes the stretch: the region starts after it (the template would match itself)
                if a>=t1-0.5: r1=min(r1,a-0.05)
                if (b-a)>G['tempo'][1]*(r1-r0): continue          # a template that cannot fit the stretch
                if cost(a,b,r0,r1)>G['max_cells'] or cells[0]>G['cell_budget']: continue          # the DP matrix stays below a few million cells; the whole recording below the budget
                cells[0]+=cost(a,b,r0,r1)
                ms=DM.match(F,a,b,r0,r1,top=1,want_path=True)
                if not ms: continue
                m=ms[0]; T_=tier(b-a)
                if m['cost']>T_['max_cost']: continue
                if not (T_['tempo'][0]<=(m['end']-m['start'])/(b-a)<=T_['tempo'][1]): continue
                if min(m['end'],t1)-max(m['start'],t0)<0.3*(m['end']-m['start']): continue          # the match must lie on the suspect stretch, not beside it
                cands.append((tw,m,r0,r1))
            best=None
            for tw,m,r0,r1 in sorted(cands,key=lambda c:c[1]['cost'])[:G['top_k']]:
                a,b=tw[0]['start'],tw[-1]['end']; gs={w['g'] for w in tw}
                avoid=[(a,b),(r0,r1)]+[(x[0]['start'],x[-1]['end']) for x in chn if {w['g'] for w in x}&gs]
                nlen=min(max(r1-r0,(b-a)*1.3),3.0*(b-a)+4.0)          # (the null windows are as long as the search region, up to a few template lengths)
                cells[0]+=G['n_null']*cost(a,b,0.0,nlen)
                nl=DM.null_cost(F,a,b,avoid,units,n=G['n_null'],length=nlen)
                if nl is None: continue
                mu,sd=nl; zn=(mu-m['cost'])/max(sd,G['sd_floor'])
                if zn<tier(b-a)['z_null'] or m['cost']>G['rel_null']*mu: continue
                score=(m['end']-m['start'])*(1.0-m['cost']/mu)          # the stretch it explains, discounted by how close it is to the null
                if best is None or score>best[0]: best=(score,tw,m,mu,sd,zn)
            if best is None: continue
            _,tw,m,mu,sd,zn=best; a,b=tw[0]['start'],tw[-1]['end']
            vo=sum(max(0.0,min(y,m['end'])-max(x,m['start'])) for x,y in units)/max(m['end']-m['start'],1e-6)
            if vo<G['voiced']: continue
            tt=_map_times(m['path'],[(w['start'],w['end']) for w in tw],a)
            new=[dict(g=w['g'],start=round(max(s,m['start']),3),end=round(min(e,m['end']),3),src='rep') for w,(s,e) in zip(tw,tt) if min(e,m['end'])-max(s,m['start'])>=0.06]
            if not new: continue
            # words that are already there (the same word at the same time) stay as they are; the rest of the template is the gain
            same=lambda w,n: w['g']==n['g'] and min(w['end'],n['end'])-max(w['start'],n['start'])>=0.5*min(w['end']-w['start'],n['end']-n['start'])
            have=[next((w for w in cur if same(w,n)),None) for n in new]; fresh=[n for n,h in zip(new,have) if h is None]
            if len(fresh)<max(1,G['net']*len(new)): continue
            stay={id(h) for h in have if h is not None}
            tg={w['g'] for w in tw}
            # words of ANOTHER text in the stretch (even a long one: the spelled letters of a surah opening are held for 5 s) are the ears' to judge; the template's own words stood there misplaced by the decoder
            old=[w for w in cur if id(w) not in stay and WORDS[w['g']][0]>0 and w['g'] not in tg and min(w['end'],m['end'])-max(w['start'],m['start'])>=0.5*(w['end']-w['start'])]
            if sum(w['end']-w['start'] for w in old)>G['veto']:
                # a text that the sound already carries is replaced only when the ears clearly prefer the template's words (a verse that shares most of its words with the template - 'tilka ayatu l-kitab' of 13:1 and 31:2 - matches it at a low cost)
                c0,c1=min(w['start'] for w in old),max(w['end'] for w in old); gn=[n['g'] for n in fresh if min(n['end'],c1)-max(n['start'],c0)>0.05]
                zo=_ez(ears,c0,c1,[w['g'] for w in sorted(old,key=lambda w:w['start'])]); zw=_ez(ears,c0,c1,gn) if gn else None
                if zo is None or zw is None or zw<zo+G['arb_margin']: continue
            # the other words that stood in the matched stretch give way (their sound is the repeat's): inside -> dropped, partly inside -> trimmed
            keep=[]; dropped=[]; ng={n['g'] for n in new}
            for w in cur:
                ov=min(w['end'],m['end'])-max(w['start'],m['start'])
                if id(w) in stay or ov<=0.02 or WORDS[w['g']][0]==0: keep.append(w); continue
                if ov>=G['overlap_drop']*(w['end']-w['start']):
                    if w['g'] in ng: dropped.append(('drop',w['g']))          # what is left of a word the template lays again is its duplicate, not a word
                    elif w['start']<m['start']-G['min_rest']: keep.append(dict(w,end=round(m['start'],3))); dropped.append(('trim-end',w['g']))
                    elif w['end']>m['end']+G['min_rest']: keep.append(dict(w,start=round(m['end'],3))); dropped.append(('trim-start',w['g']))
                    else: dropped.append(('drop',w['g']))
                else: keep.append(w)
            # no kept word overlaps a laid word: the side of it that lies over the laid word goes (a word that is left with less than 0.06 s goes altogether)
            out=[]
            for w in keep:
                if WORDS[w['g']][0]>0 and id(w) not in stay:
                    for n in fresh:
                        if min(w['end'],n['end'])-max(w['start'],n['start'])>0.02:
                            if 0.5*(w['start']+w['end'])<0.5*(n['start']+n['end']): w=dict(w,end=round(min(w['end'],n['start']),3))
                            else: w=dict(w,start=round(max(w['start'],n['end']),3))
                if w['end']-w['start']>=0.06 or WORDS[w['g']][0]==0 or id(w) in stay: out.append(w)
            cur=sorted(out+fresh,key=lambda w:w['start']); added=True; touched.append((m['start']-1.0,m['end']+1.0))
            rows.append(dict(kind=kind,region=(round(t0,2),round(t1,2)),template=(round(a,2),round(b,2)),words=[WORDS[w['g']][:3] for w in tw][:1]+['..']+[WORDS[tw[-1]['g']][:3]],match=(m['start'],m['end']),cost=m['cost'],null=(round(mu,3),round(sd,3)),z=round(zn,1),fresh=len(fresh),dropped=dropped))
        if not added: break
    return cur,rows


# ------------------------------------------------------------------ forced completion of structural slots (tools/slots.py) ------------------------------------------------------------------
def mask_islands(lp,t0,t1,isl,pad=0.04):
    """the posteriors of [t0,t1] (seconds of the array) with every frame outside the voiced islands made blank-only: an alignment on it can put letters in the islands and nowhere else (a pause is not a place for Quran words)"""
    f0=int(max(0,t0)/0.02); f1=min(len(lp),int(t1/0.02)+1); W=np.array(lp[f0:f1],dtype=np.float32,copy=True); keep=np.zeros(len(W),bool)
    for a,b in isl: keep[max(0,int((a-pad)/0.02)-f0):max(0,int((b+pad)/0.02)+1-f0)]=True
    W[~keep]=-30.0; W[~keep,0]=0.0
    return W,f0
def place_words(gs,times,hold=0.6,floor=0.06):
    """letter times (probe) -> word spans: start = the word's first letter, end = its last letter + floor, or the next word's start when the letters of the two are no more than `hold` apart"""
    import probe as PB
    nl=[len(PB.word_letters(g)) for g in gs]; i=0; ft=[]; lt=[]
    for c in nl: ft.append(float(times[i])); lt.append(float(times[i+c-1])); i+=c
    out=[]
    for j,g in enumerate(gs):
        e=ft[j+1] if j+1<len(gs) and ft[j+1]-lt[j]<=hold else lt[j]+floor
        out.append((g,ft[j],e))
    return out
def probe_masked(L,isl,t0,t1,gs):
    """probe z of the words gs laid over the islands (absolute seconds) of [t0,t1] on the ear L=(lp,offset_s: the time of the array's first frame): (z, [(g,start,end)]) or (None,None)"""
    import probe as PB
    off=L[1]; W,f0=mask_islands(L[0],t0-off,t1-off,[(a-off,b-off) for a,b in isl])
    if len(W)<len(PB.letters_of(gs)): return None,None
    r=PB.probe(W,0.0,len(W)*0.02,gs,m=40)
    if len(r['times'])!=r['n']: return None,None
    return r['z'],place_words(gs,[t+f0*0.02+off for t in r['times']])

# ------------------------------------------------------------------ the pace of a recitation ------------------------------------------------------------------
def _local_rate(real,t,win):
    import probe as PB
    r=[len(PB.word_letters(w['g']))/(w['end']-w['start']) for w in real if abs(0.5*(w['start']+w['end'])-t)<=win and 0.15<=w['end']-w['start']<=1.5]
    return float(np.median(r)) if len(r)>=3 else None
# ------------------------------------------------------------------ the opening words of a surah ------------------------------------------------------------------
O_GATE=dict(adjacent=0.5,rho=0.45,z=1.5,pad=0.05,min_island=0.2,min_word=0.08,max_back=6.0,short_first=3,z_short=3.0,adjacent_short=1.5)          # short_first: verse 1 of up to 3 words counts with verse 2 (z_short: of 78 chains that open at verse >= 2 with nothing of their surah before them only 2 are openings, both with z >= 3.9; every quotation stays below 3)
def opening_words(words,units,cover,ears=None,G=None):
    """A surah is recited from its first word: a chain that opens at word k > 1 of VERSE 1 of its surah (after the basmala, or at the start of the audio, or after another surah) lacks words 1..k-1 unless the reciter
    clipped them off, and a clipped recitation has no voiced sound in front of its first word.  Voiced sound that no word explains right before the chain (within `adjacent` s of it) with a letter count that fits it at
    the recitation's pace (|log rate ratio| < rho) and words that the ears find in it (z >= z, either ear: the weakest evidence of any rule, because the structure is the strongest prior there) is those words.
    -> (words, rows)"""
    import probe as PB
    G=G or O_GATE; cur=[dict(w) for w in words]; rows=[]
    real=sorted([w for w in cur if WORDS[w['g']][0]>0],key=lambda w:w['start']); spans=[(w['start'],w['end']) for w in cur]+list(cover); add=[]
    for i,b in enumerate(real):
        s,ay,wi=WORDS[b['g']]
        short1=ay==2 and wi==1 and len(Q[str(s)]['verses'][0]['words'])<=G['short_first']          # verse 2 right after a one-to-three-word verse 1 (the spelled letters of a surah opening, 'Al-Qari'a'): that verse is the surah's opening too
        if not ((ay==1 and wi>1) or short1): continue
        a=real[i-1] if i>0 else None
        if a is not None and WORDS[a['g']][0]==s and a['end']<=b['start']: continue          # the surah's own words before it: a hole / another slot, not an opening
        miss=list(range(VERSE_START[(s,1)],b['g']))
        zmin=G['z_short'] if short1 else G['z']; adj=G['adjacent_short'] if short1 else G['adjacent']
        prev_end=max([e for (x,e) in spans if e<=b['start']+1e-6 and (x,e)!=(b['start'],b['end'])]+[0.0])
        isl=SL.islands(units,spans,max(prev_end,b['start']-G['max_back']),b['start'],G['pad'],G['min_island'])
        isl=[iv for iv in isl if b['start']-iv[1]<=adj]
        if not isl: continue
        cl=SL.clusters([iv for iv in SL.islands(units,spans,max(prev_end,b['start']-G['max_back']),b['start'],G['pad'],G['min_island'])],0.8)
        c=[x for x in cl if b['start']-x[1]<=adj]
        if not c: continue
        c0,c1=c[-1]; ii=[iv for iv in isl if c0-1e-6<=iv[0] and iv[1]<=c1+1e-6]; V=sum(y-x for x,y in ii)
        rl=_local_rate(real,b['start'],20.0) or _local_rate(real,b['start'],60.0)
        if rl is None: continue
        nl=len(PB.letters_of(miss)); rho=abs(np.log(max(nl/V/rl,1e-3)))
        if (nl/V>1.6*rl) if short1 else (rho>=G['rho']): continue          # (spelled letters are HELD for seconds: for them only 'too fast to be that word' counts)
        if ears is None: continue
        z1,t=probe_masked((ears[0],0.0),ii,c0-G['pad'],c1+G['pad'],miss)
        e2=ears[1]() if len(ears)>1 and callable(ears[1]) else (ears[1] if len(ears)>1 else None)
        z2=probe_masked((e2,0.0),ii,c0-G['pad'],c1+G['pad'],miss)[0] if e2 is not None else None
        z=max([v for v in (z1,None if z2 is None else z2-1.0) if v is not None],default=None)
        if z is None or z<zmin or t is None or any(e-st<G['min_word'] for _,st,e in t) or t[-1][2]>b['start']+1e-6: continue
        add+=[dict(g=g,start=round(st,3),end=round(e,3),src='open') for g,st,e in t]
        rows.append(dict(chain=WORDS[b['g']][:3],added=[WORDS[g][:3] for g in miss],rho=round(float(rho),2),z=round(float(z),1),island=(round(c0,2),round(c1,2))))
    return sorted(cur+add,key=lambda w:w['start']),rows
