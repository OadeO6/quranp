"""COMPLETION of the captions by what the sound and the structure demand (round 21): evidence that does not depend on the acoustic models understanding the words.
  repeat_by_example   a repeat is found by its SOUND: a decoded instance (a chain of consecutive words) is a template; subsequence DTW (dtwmatch.py) against a suspect stretch says whether the stretch says it again
  opening_words       a surah is recited from its first word: a chain that opens at word k > 1 of verse 1 lacks words 1..k-1 when voiced sound, pace and the ears agree
  mask_islands / probe_masked   alignment of words over the VOICED ISLANDS of a stretch only (slots.py), used by pass L for the words of a hole
All functions take plain word lists (dicts g, start, end) and return new lists; the engine (repair.pass_P / pass_Y / pass_L) and the offline harnesses call the same code."""
import numpy as np
from quran_engine.core.qtext import WORDS,VERSE_START,Q,SK
from quran_engine.core import dtwmatch as DM,slots as SL

# WHERE THE NUMBERS COME FROM (docs/MODEL_SWAP.md Round 21): tools/dtwmatch on the 532 truth repeats of the dev set (clean .. hard-combo .. talk_bg): the cost of a true repeat has median 0.02 (clean) .. 0.14 (talk_bg), p95 0.2; the same
# template against a unit with other words costs 0.19 - 0.36 (median 0.36); a short template (< 2.5 s) discriminates far worse than a long one, so the cost bar, the tempo band and the z against the recording's own null get
# stricter as the template gets shorter; two false matches found on real recordings (a held vowel read as Fatiha at cost 0.277; a rhyming verse end at 0.23) fixed the 0.24 bar for long templates and rel_null 0.5.
P_TIERS=((2.5,dict(max_cost=0.15,tempo=(0.8,1.25),z_null=8.0)),(5.0,dict(max_cost=0.20,tempo=(0.7,1.45),z_null=5.0)),(1e9,dict(max_cost=0.24,tempo=(0.6,1.7),z_null=4.0)))
P_GATE=dict(restart_s=2.0,max_templates=60,max_cells=8e6,cell_budget=3e8,tmpl_z=0.0,arb_margin=1.0,veto=0.3,pad_rel=0.5,top_k=6,merge_gap=1.0,chain_gap=1.0,phrase_gap=0.3,min_tmpl=1.2,max_tmpl=45.0,min_words=2,region_min=1.0,stretch_extra=1.0,pad=1.0,rel_null=0.5,tempo=(0.6,1.7),voiced=0.6,
            net=0.4,gap_voiced=0.8,max_rounds=6,overlap_drop=0.3,min_rest=0.15,n_null=8,sd_floor=0.03,agree_cost=0.12,agree_reach=30.0,agree_share=0.75,agree_per_min=20)
def nlet(g):
    from quran_engine.core import probe as PB
    return len(PB.word_letters(g))
def chains(words,gap):
    real=sorted([w for w in words if WORDS[w['g']][0]>0],key=lambda w:w['start']); out=[]
    for w in real:
        if out and w['g']==out[-1][-1]['g']+1 and w['start']-out[-1][-1]['end']<=gap and w['start']>=out[-1][-1]['start']: out[-1].append(w)
        else: out.append([w])
    return out
def templates(words,G,ears=None):
    """every run of whole phrases (words split at pauses >= phrase_gap and at the start of every verse) of every chain that lasts min_tmpl..max_tmpl s and has min_words words"""
    out=[]
    for c in chains(words,G['chain_gap']):
        cuts=[0]+[i+1 for i in range(len(c)-1) if c[i+1]['start']-c[i]['end']>=G['phrase_gap'] or WORDS[c[i+1]['g']][2]==1]+[len(c)]          # (cut at the pauses AND at the verse boundaries: a repeat is a verse, and a verse recited without a pause before the next one - 114:5 into 114:6 - is a template only if it can be cut out)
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
def disagreements(F,words,tm,dur,G):
    """A phrase that is heard again VERY exactly (DTW cost <= `agree_cost`) next to its first instance, where the captions show something else - other words, or only part of the phrase - is a suspect stretch too:
    the decoder laid the words of one pass over two, or two words over four.  Templates of 3 words or more, looked for within `agree_reach` s on both sides."""
    out=[]; real=sorted([w for w in words if WORDS[w['g']][0]>0],key=lambda w:w['start']); seen={}
    for tw in tm:
        if len(tw)<3: continue
        a,b=tw[0]['start'],tw[-1]['end']; want={w['g'] for w in tw}; q=int(a//60)
        if seen.get(q,0)>=G['agree_per_min']: continue          # (a bound per minute of audio, not per recording: a long recording is examined to its end)
        seen[q]=seen.get(q,0)+1
        for r0,r1 in ((b+0.05,min(dur,b+G['agree_reach'])),(max(0.0,a-G['agree_reach']),a-0.05)):
            if r1-r0<0.8*(b-a): continue
            for m in DM.match(F,a,b,r0,r1,top=3):
                if m['cost']>G['agree_cost'] or not 0.75<=(m['end']-m['start'])/(b-a)<=1.35: continue
                have={w['g'] for w in real if m['start']-0.2<=0.5*(w['start']+w['end'])<=m['end']+0.2}
                if len(want&have)<G['agree_share']*len(want): out.append(('disagree',m['start'],m['end']))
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
    from quran_engine.core import probe as PB
    if ears is None or t1-t0<0.1: return None
    z=PB.probe(ears[0],t0,t1,gs,m=40)['z']
    if stop is not None and z>=stop: return z
    e2=ears[1]() if len(ears)>1 and callable(ears[1]) else (ears[1] if len(ears)>1 else None)
    if e2 is not None: z=max(z,PB.probe(e2,t0,t1,gs,m=40)['z']-1.0)
    return z
def _pick_templates(tm,t0,t1,G):
    """the templates worth matching against the stretch [t0,t1]: none whose middle lies in it, the nearest two instances of every text (a repeat is usually next to what it repeats), the nearest max_templates in all"""
    near={}
    for tw in tm:
        a,b=tw[0]['start'],tw[-1]['end']
        if t0<0.5*(a+b)<t1: continue          # (a template whose middle lies inside the stretch IS the stretch; one that only reaches into its edge - the stretch of a 'disagree' suspect may run over the first second of the instance it repeats - is the repeat's example, matched in the region up to / after it)
        d=max(a-t1,t0-b,0.0); near.setdefault((tw[0]['g'],tw[-1]['g'],len(tw)),[]).append((d,tw))
    out=[x for v in near.values() for x in sorted(v,key=lambda y:y[0])[:2]]
    return [tw for _,tw in sorted(out,key=lambda y:y[0])[:G['max_templates']]]
def held_ends(cur,templates_,rows):
    """the next-verse words at the end of a template whose copies were refused (every other instance is followed by a restart of the verse): when they do not finish that next verse they are the template verse's last word
    held - they go and the last word of the verse keeps their time.  A next verse that the template finishes is kept (a reciter who goes on after the last repeat)"""
    gone=set(); ext={}
    for tw in templates_:
        V=tuple(WORDS[tw[0]['g']][:2]); last=max((w for w in cur if any(w is x for x in tw) and tuple(WORDS[w['g']][:2])==V),key=lambda w:w['start'],default=None)
        if last is None: continue
        tail=sorted([w for w in cur if WORDS[w['g']][0]==V[0] and WORDS[w['g']][1]==V[1]+1 and last['end']-0.05<=w['start']<=last['end']+3.0],key=lambda w:w['start'])
        if not tail or WORDS[tail[0]['g']][2]!=1: continue
        nv=len(Q[str(V[0])]['verses'][V[1]]['words']) if V[1]<len(Q[str(V[0])]['verses']) else 0
        if max(WORDS[w['g']][2] for w in tail)>=nv: continue          # the next verse is finished: the reciter went on
        for w in tail: gone.add(id(w))
        ext[id(last)]=max(w['end'] for w in tail)
        rows.append(dict(kind='held-end',region=(round(tail[0]['start'],2),round(tail[-1]['end'],2)),template=(round(tw[0]['start'],2),round(tw[-1]['end'],2)),words=[tuple(WORDS[w['g']][:3]) for w in tail],match=(tail[0]['start'],tail[-1]['end']),cost=0.0,null=(0.0,0.0),z=0.0))
    out=[]
    for w in cur:
        if id(w) in gone: continue
        out.append(dict(w,end=round(ext[id(w)],3)) if id(w) in ext else w)
    return out
def repeat_by_example(words,units,F,dur,cover=(),G=None,ears=None):
    """words: list of dict(g,start,end[,src]).  Returns (new word list, rows).  A stretch that is unexplained / stretched / a voiced gap inside the text order is matched against the decoded phrases elsewhere
    in the recording; the best template that is far below the null (the same template against windows that hold other sound) says the stretch is its repeat: the template's words are laid over the stretch by the
    DTW path, and the words that stood there (the stretched word the decoder gave the repeat's sound to) give way.  Work is bounded by a budget of DP cells for the whole recording."""
    G=G or P_GATE; cur=[dict(w) for w in words]; rows=[]; refused=[]; cells=[0.0]; Fget=F if callable(F) else (lambda: F); Fm=[None]          # F: the log-mel frames of the recording, or a function that makes them (only a recording with a suspect stretch and a template needs them)
    def cost(a,b,r0,r1): return ((b-a)/0.02)*((r1-r0)/0.02)
    for _round in range(G['max_rounds']):
        sus=suspects(cur,units,cover,dur,G)
        tm_all=templates(cur,G,ears)
        if not tm_all or (not sus and len(tm_all)<2): break          # (no stretch to explain and hardly a phrase to compare: nothing to do)
        if Fm[0] is None: Fm[0]=Fget()
        F=Fm[0]
        regions=sorted(super_regions(sus+disagreements(F,cur,tm_all,dur,G),G),key=lambda s:-(s[1]-s[0]))
        if not regions: break
        chn=chains(cur,G['chain_gap']); added=False; touched=[]
        for t0,t1,kinds in regions:
            kind='+'.join(sorted(kinds))
            if any(t1>x0 and t0<x1 for x0,x1 in touched): continue          # (a stretch that this round already repaired is judged again in the next round, with the new words in place)
            cands=[]
            for tw in _pick_templates(tm_all,t0,t1,G):
                a,b=tw[0]['start'],tw[-1]['end']; r0=max(0.0,t0-G['pad']-G['pad_rel']*(b-a)); r1=min(dur,t1+G['pad']+G['pad_rel']*(b-a))
                mid=0.5*(t0+t1)
                if b<=t0+0.5 or b<=mid: r0=max(r0,b+0.05)          # a template that precedes the stretch (or ends before its middle): the region starts after it (the template would match itself)
                if a>=t1-0.5 or a>=mid: r1=min(r1,a-0.05)          # (the stretch of a 'disagree' suspect may reach beyond the template's start: 114:5 repeated right after itself, the template's own sound lay inside the region and was its best match)
                if (b-a)>G['tempo'][1]*(r1-r0): continue          # a template that cannot fit the stretch
                if cost(a,b,r0,r1)>G['max_cells'] or cells[0]>G['cell_budget']*max(1.0,dur/600.0): continue          # the DP matrix stays below a few million cells; the recording below its budget (which grows with its length)
                cells[0]+=cost(a,b,r0,r1)
                ms=DM.match(F,a,b,r0,r1,top=1,want_path=True)
                if not ms: continue
                m=ms[0]; T_=tier(b-a)
                if min(m['end'],b)-max(m['start'],a)>0.5*(b-a): continue          # the template found ITSELF (its own sound lies in the search region): no example of a repeat, and with cost 0 it would take the place of a real candidate among the best few
                if m['cost']>T_['max_cost']: continue
                if not (T_['tempo'][0]<=(m['end']-m['start'])/(b-a)<=T_['tempo'][1]): continue
                if min(m['end'],t1)-max(m['start'],t0)<0.3*(m['end']-m['start']): continue          # the match must lie on the suspect stretch, not beside it
                cands.append((tw,m,r0,r1))
            good=[]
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
                good.append((score,len(good),tw,m,mu,sd,zn))
            for _,_,tw,m,mu,sd,zn in sorted(good,key=lambda x:(-x[0],x[1])):          # the best first; one that the words standing there veto gives its turn to the next (a template without the phrase's last word is vetoed by that word; the full phrase is not)
              a,b=tw[0]['start'],tw[-1]['end']
              vo=sum(max(0.0,min(y,m['end'])-max(x,m['start'])) for x,y in units)/max(m['end']-m['start'],1e-6)
              if vo<G['voiced']: continue
              tt=_map_times(m['path'],[(w['start'],w['end']) for w in tw],a)
              new=[dict(g=w['g'],start=round(max(s,m['start']),3),end=round(min(e,m['end']),3),src='rep') for w,(s,e) in zip(tw,tt) if min(e,m['end'])-max(s,m['start'])>=0.06]
              if not new: continue
              # words that are already there (the same word at the same time) stay as they are; the rest of the template is the gain
              same=lambda w,n: w['g']==n['g'] and min(w['end'],n['end'])-max(w['start'],n['start'])>=0.5*min(w['end']-w['start'],n['end']-n['start'])
              have=[next((w for w in cur if same(w,n)),None) for n in new]; fresh=[n for n,h in zip(new,have) if h is None]
              # (Round 28) a template that runs on into the NEXT verse lays those words only where the reciter goes on: an instance that is followed by a restart of the template's verse (96:6 said three times in PA reverb:
              # 'layatgha' held, then 96:6:1 again) did not say two words of the next verse and go back - that sound is the held end of the verse, and the template's own unfinished next-verse words are the same sound
              V=tuple(WORDS[tw[0]['g']][:2]); nxt=[n for n in fresh if WORDS[n['g']][0]==V[0] and WORDS[n['g']][1]==V[1]+1]
              if nxt:
                  after=sorted([w for w in cur if WORDS[w['g']][0]>0 and m['end']-0.3<=w['start']<=m['end']+G['restart_s']],key=lambda w:w['start'])
                  if after and tuple(WORDS[after[0]['g']][:2])==V and WORDS[after[0]['g']][2]<=2:
                      ids={id(n) for n in nxt}; fresh=[n for n in fresh if id(n) not in ids]; new=[n for n in new if id(n) not in ids]
                      if not any(tw is x for x in refused): refused.append(tw)
                      if not fresh: continue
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
              break
        if not added: break
    if refused:
        cur=held_ends(cur,refused,rows)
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
    from quran_engine.core import probe as PB
    nl=[len(PB.word_letters(g)) for g in gs]; i=0; ft=[]; lt=[]
    for c in nl: ft.append(float(times[i])); lt.append(float(times[i+c-1])); i+=c
    out=[]
    for j,g in enumerate(gs):
        e=ft[j+1] if j+1<len(gs) and ft[j+1]-lt[j]<=hold else lt[j]+floor
        out.append((g,ft[j],e))
    return out
def probe_masked(L,isl,t0,t1,gs):
    """probe z of the words gs laid over the islands (absolute seconds) of [t0,t1] on the ear L=(lp,offset_s: the time of the array's first frame): (z, [(g,start,end)]) or (None,None)"""
    from quran_engine.core import probe as PB
    off=L[1]; W,f0=mask_islands(L[0],t0-off,t1-off,[(a-off,b-off) for a,b in isl])
    if len(W)<len(PB.letters_of(gs)): return None,None
    r=PB.probe(W,0.0,len(W)*0.02,gs,m=40)
    if len(r['times'])!=r['n']: return None,None
    return r['z'],place_words(gs,[t+f0*0.02+off for t in r['times']])

# ------------------------------------------------------------------ the pace of a recitation ------------------------------------------------------------------
def _local_rate(real,t,win):
    from quran_engine.core import probe as PB
    r=[len(PB.word_letters(w['g']))/(w['end']-w['start']) for w in real if abs(0.5*(w['start']+w['end'])-t)<=win and 0.15<=w['end']-w['start']<=1.5]
    return float(np.median(r)) if len(r)>=3 else None
# ------------------------------------------------------------------ the opening words of a surah ------------------------------------------------------------------
MUQATTAAT=frozenset((2,3,7,10,11,12,13,14,15,19,20,26,27,28,29,30,31,32,36,38,40,41,42,43,44,45,46,50,68))          # the surahs that open with spelled letters
O_GATE=dict(adjacent=0.5,rho=0.45,z=1.5,pad=0.05,min_island=0.2,min_word=0.08,max_back=6.0,short_first=3,z_short=3.0,adjacent_short=1.5,letters_back=12.0,z_letters=-1.0,adjacent_letters=2.0,letters_after=2.0,letters_heard=1.5,letters_slack=2,letters_min_heard=1,letters_density=0.25,letters_min_s=1.6)          # short_first: verse 1 of up to 3 words counts with verse 2 (z_short: of 78 chains that open at verse >= 2 with nothing of their surah before them only 2 are openings, both with z >= 3.9; every quotation stays below 3)
def opening_words(words,units,cover,ears=None,G=None):
    """A surah is recited from its first word: a chain that opens at word k > 1 of VERSE 1 of its surah (after the basmala, or at the start of the audio, or after another surah) lacks words 1..k-1 unless the reciter
    clipped them off, and a clipped recitation has no voiced sound in front of its first word.  Voiced sound that no word explains right before the chain (within `adjacent` s of it) with a letter count that fits it at
    the recitation's pace (|log rate ratio| < rho) and words that the ears find in it (z >= z, either ear: the weakest evidence of any rule, because the structure is the strongest prior there) is those words.
    -> (words, rows)"""
    from quran_engine.core import probe as PB
    G=G or O_GATE; cur=[dict(w) for w in words]; rows=[]
    real=sorted([w for w in cur if WORDS[w['g']][0]>0],key=lambda w:w['start']); spans=[(w['start'],w['end']) for w in cur]+list(cover); add=[]
    for i,b in enumerate(real):
        s,ay,wi=WORDS[b['g']]
        short1=ay==2 and wi==1 and len(Q[str(s)]['verses'][0]['words'])<=G['short_first']          # verse 2 right after a one-to-three-word verse 1 (the spelled letters of a surah opening, 'Al-Qari'a'): that verse is the surah's opening too
        if not ((ay==1 and wi>1) or short1): continue
        a=real[i-1] if i>0 else None
        if a is not None and WORDS[a['g']][0]==s and a['end']<=b['start']: continue          # the surah's own words before it: a hole / another slot, not an opening
        miss=list(range(VERSE_START[(s,1)],b['g']))
        zmin=G['z_short'] if short1 else G['z']; adj=G['adjacent_short'] if short1 else G['adjacent']; back=G['max_back']
        # THE SPELLED LETTERS AFTER A BASMALA.  A surah that opens with spelled letters, recited from its basmala: what sounds between the basmala and the chain that begins after the letters can only be the letters
        # (nothing else stands there), so the ears need only not contradict them, and the letters, held for seconds, are looked for over the whole pause-to-chain stretch
        bm=max([w for w in cur if WORDS[w['g']][0]==0 and w['end']<=b['start']+1e-6],key=lambda w:w['end'],default=None)
        letters=s in MUQATTAAT and bm is not None and b['start']-bm['end']<=G['letters_back'] and (a is None or a['end']<=bm['start']+1e-6) and all(g==VERSE_START[(s,1)] or (s==42 and g==VERSE_START[(42,2)]) for g in miss)
        if letters: zmin=G['z_letters']; adj=max(adj,G['adjacent_letters']); back=G['letters_back']
        prev_end=max([e for (x,e) in spans if e<=b['start']+1e-6 and (x,e)!=(b['start'],b['end'])]+[0.0])
        isl=SL.islands(units,spans,max(prev_end,b['start']-back),b['start'],G['pad'],G['min_island'])
        isl_all=isl; isl=[iv for iv in isl if b['start']-iv[1]<=adj]
        if not isl: continue
        cl=SL.clusters(isl_all,0.8)
        c=[x for x in cl if b['start']-x[1]<=adj]
        if not c: continue
        c0,c1=c[-1]; ii=[iv for iv in isl if c0-1e-6<=iv[0] and iv[1]<=c1+1e-6]; V=sum(y-x for x,y in ii)
        rl=_local_rate(real,b['start'],20.0) or _local_rate(real,b['start'],60.0)
        if rl is None: continue
        nl=len(PB.letters_of(miss)); rho=abs(np.log(max(nl/V/rl,1e-3)))
        if (nl/V>1.6*rl) if (short1 or letters) else (rho>=G['rho']): continue          # (spelled letters are HELD for seconds: for them only 'too fast to be that word' counts)
        if ears is None: continue
        z1,t=probe_masked((ears[0],0.0),ii,c0-G['pad'],c1+G['pad'],miss)
        e2=ears[1]() if len(ears)>1 and callable(ears[1]) else (ears[1] if len(ears)>1 else None)
        z2=probe_masked((e2,0.0),ii,c0-G['pad'],c1+G['pad'],miss)[0] if e2 is not None else None
        z=max([v for v in (z1,None if z2 is None else z2-1.0) if v is not None],default=None)
        if letters:          # the letters follow the basmala directly, and a handful of letters sounds there - not a sentence (an announcement between the basmala and the second verse is speech, not 'Alif Lam Mim')
            lt_=_letter_times(ears[0],c0-0.1,c1+0.1,True); hl=len(lt_); own=set(''.join(SK[g] for g in miss))          # (the letters the model hears there, with their identity)
            if (c0-bm['end']>G['letters_after'] or hl>G['letters_heard']*nl+G['letters_slack'] or hl<max(G['letters_min_heard'],G['letters_density']*V) or V<G['letters_min_s']
                    or not any(ch in own for _,ch in lt_)): continue          # the model hears letters there, at the pace of held letter names, and at least one of them is the opener's own          # (and the model hears SOMETHING there: a breath, a cough, a hum is not the letters either)          # (the letter names are recited long: 'Ha-Mim', 'Sad' take seconds; a second of talk is not them)
        if letters and len(miss)==1 and t is not None: t=[(miss[0],c0,min(c1,b['start']))]          # (spelled letters are held through the whole stretch: the word is the stretch, not the spot where their consonants peak)
        if z is None or z<zmin or t is None or any(e-st<G['min_word'] for _,st,e in t) or t[-1][2]>b['start']+1e-6: continue
        add+=[dict(g=g,start=round(st,3),end=round(e,3),src='open') for g,st,e in t]
        rows.append(dict(chain=WORDS[b['g']][:3],added=[WORDS[g][:3] for g in miss],rho=round(float(rho),2),z=round(float(z),1),island=(round(c0,2),round(c1,2))))
    return sorted(cur+add,key=lambda w:w['start']),rows

# ---------------------------------------------------------------- VERBATIM VERSES
VERBATIM=dict(max_units=3,gap=1.2,min_dur=1.5,max_dur=30.0,min_letters=10,ratio=0.85,len_slack=3,len_rel=0.2,cover=0.4,z=6.0,shortlist=40,word=-3.0,inside=-3.0,edge=0.3,repeat_reach=30.0,repeat_ratio=0.85,formula_reach=10.0)
_VX=[None]
def _verse_index():
    """(skeleton text of every verse, 4-gram -> verses), built once"""
    if _VX[0] is None:
        from quran_engine.core.qtext import SK,Q,VERSE_START
        import collections
        VS={(s,v['ayah']):''.join(SK[VERSE_START[(s,v['ayah'])]+i] for i in range(len(v['words']))) for s in range(1,115) for v in Q[str(s)]['verses']}
        IDX=collections.defaultdict(set)
        for v,t in VS.items():
            for i in range(len(t)-3): IDX[t[i:i+4]].add(v)
        _VX[0]=(VS,IDX)
    return _VX[0]
def spelled_verses(g,G=None):
    """the verses whose consonant skeleton is (nearly) the letter string g: -> [(ratio, (surah, ayah))] best first"""
    import difflib,collections
    G=G or VERBATIM; VS,IDX=_verse_index()
    if len(g)<G['min_letters']: return []
    cnt=collections.Counter()
    for i in range(len(g)-3):
        for v in IDX.get(g[i:i+4],()): cnt[v]+=1
    out=[]
    for v,_ in cnt.most_common(G['shortlist']):
        t=VS[v]
        if abs(len(t)-len(g))>max(G['len_slack'],G['len_rel']*len(t)): continue
        r=difflib.SequenceMatcher(None,g,t,autojunk=False).ratio()
        if r>=G['ratio']: out.append((r,v))
    return sorted(out,key=lambda x:(-x[0],x[1]))
def _nearly_in(g,t,ratio):
    """is the letter string g (nearly) a stretch of the string t?"""
    import difflib
    if not t: return False
    n=len(g)
    for w in (n,n+2,max(1,n-2)):
        for i in range(0,max(1,len(t)-w+1)):
            if difflib.SequenceMatcher(None,g,t[i:i+w],autojunk=False).ratio()>=ratio: return True
    return False
def _goes_on(g,gs,g_prev,g_next,ratio):
    """does the letter string g spell the text right after word g_prev (or right before word g_next) while the words gs are some other place?"""
    import difflib
    from quran_engine.core.qtext import SK,WORDS
    def spells(ids):
        return bool(ids) and difflib.SequenceMatcher(None,g,''.join(SK[i] for i in ids),autojunk=False).ratio()>=ratio
    for anchor,step in ((g_prev,1),(g_next,-1)):
        if anchor is None or WORDS[anchor][0]<=0: continue
        ids=[]; i=anchor+step
        while 0<=i<len(SK) and i<77429 and WORDS[i][0]==WORDS[anchor][0] and sum(len(SK[x]) for x in ids)<len(g)-1:
            ids.append(i); i+=step
        ids=sorted(ids)
        if spells(ids) and ids!=gs[:len(ids)] and ids!=gs[-len(ids):]: return True
        if spells(ids) and not (set(ids)<=set(gs)): return True
    return False
def verbatim_verses(words,units,lp,G=None,retrieved=()):
    """A WHOLE VERSE SPELLED BY SOUND THE CAPTIONS DO NOT HOLD.  A short verse quoted inside speech, or a verse among many look-alike candidates, can be heard letter by letter by the acoustic model and still be lost: the
    decoder lets many candidate verses compete word by word and the fragments are filtered away.  For every stretch of sound (one to `max_units` sound units less than `gap` apart) of which the captions cover at most
    `cover`, the letters of the plain greedy decode are compared with every verse.  A verse is taken when its skeleton is nearly that string (ratio, at least `min_letters` letters), the sound supports its letters (z) and
    EVERY ONE of its words (a verse recited with a word left out is never captioned whole), the string is not just something captioned within `repeat_reach` s said again (a repeated verse ending is the repeat pass's
    business, not another verse that happens to read the same), and the words that stood in the stretch give way to it (they were fragments of its decode).  Al-Fatiha's first verse is the basmala: before another surah it
    is the formula, as the formula detection would have captioned it.  `retrieved`: [(first word, last word, start s, end s)] of the spans the letter-stream retrieval finds in the recording (the rescue step captions
    those, and the whole run at once): a verse that such a span contains and goes beyond (the end of the verse before it, the start of the next) is left to it - captioning it here would make its first and last words
    lone edge words that the rescue judges more strictly (a real video lost the first word of its clip that way).  -> (words to add [src 'quote'], words to remove, rows)"""
    from quran_engine.core import ctcdec as C,probe as PB,ctcll as CL,retrieve as R
    from quran_engine.core.qtext import WORDS,VERSE_START,Q,skel,SK
    G=G or VERBATIM; units=sorted(units); real=sorted([w for w in words if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    spans=sorted((w['start'],w['end']) for w in words); starts=[x for x,_ in spans]; cands=[]
    import bisect
    def covered(a,b):
        i=max(0,bisect.bisect_left(starts,a)-8); j=bisect.bisect_left(starts,b)
        return sum(max(0.0,min(b,y)-max(a,x)) for x,y in spans[i:j])
    for i in range(len(units)):
        for k in range(1,G['max_units']+1):
            if i+k>len(units) or any(units[j+1][0]-units[j][1]>G['gap'] for j in range(i,i+k-1)): break
            a,b=units[i][0],units[i+k-1][1]
            if b-a<G['min_dur'] or b-a>G['max_dur']: continue
            if covered(a,b)>G['cover']*(b-a): continue
            g=''.join(skel(w['text']) for w in C.greedy(lp[int(a/0.02):int(b/0.02)]))
            m=spelled_verses(g,G)
            if m: cands.append((m[0][0],len(g),a,b,m,g))
    taken=[]; add=[]; drop=[]; rows=[]
    tok=lambda gs:[x for gi in gs for x in PB.word_letters(gi)]
    for ratio,nl,a,b,m,g in sorted(cands,key=lambda c:(-c[0],-c[1],c[2])):
        if any(a<y and b>x for x,y in taken): continue
        inside=[w for w in words if WORDS[w['g']][0]>0 and min(b,w['end'])-max(a,w['start'])>=0.5*(w['end']-w['start']) and w['start']>=a-G['edge']]          # (a word that begins well before the stretch is not part of it: 'tamanna' held from 0.3 s into a stretch that begins at 1.3 s)
        outside=[w for w in real if all(w is not x for x in inside)]
        lo=max([w['end'] for w in outside if w['start']<b and w['end']>a-0.1]+[a-0.1])          # a captioned word that reaches into the stretch keeps its sound: the verse is laid after it
        near_text=''.join(SK[w['g']] for w in outside if w['end']>=a-G['repeat_reach'] and w['start']<=b+G['repeat_reach'])
        if _nearly_in(g,near_text,G['repeat_ratio']): continue
        prv=[w for w in outside if w['end']<=a+0.3]; nxt=[w for w in outside if w['start']>=b-0.3]
        near=lambda v: (0 if prv and VERSE_START[v]==prv[-1]['g']+1 else (1 if nxt and VERSE_START[v]+len(Q[str(v[0])]['verses'][v[1]-1]['words'])==nxt[0]['g'] else 2))
        top=[v for r,v in m if r>=ratio-1e-9]; v=sorted(top,key=lambda v:(near(v),v))[0]          # verses with identical text: the one the neighbouring captions continue into
        gs=[VERSE_START[v]+i for i in range(len(Q[str(v[0])]['verses'][v[1]-1]['words']))]; label=None          # (label: the ids the words are captioned with, when not the verse's own)
        # the string may be nothing but the text GOING ON after the caption before it (or leading up to the one after it): the end of a verse recited for the first time reads like another, shorter verse.  Then it is
        # not that verse; the continuity pass completes the chain.
        if _goes_on(g,gs,prv[-1]['g'] if prv and a-prv[-1]['end']<=G['repeat_reach'] else None,nxt[0]['g'] if nxt and nxt[0]['start']-b<=G['repeat_reach'] else None,G['repeat_ratio']): continue
        if v==(1,1):          # the basmala: Al-Fatiha's first verse only when Al-Fatiha goes on (1:2 follows); anywhere else it is the formula (its own entries: the letters are the same)
            n0=nxt[0] if nxt and nxt[0]['start']-b<=G['formula_reach'] else None
            if n0 is None or n0['g']!=VERSE_START[(1,2)]: label=[R.FORM_IDS['basmala'][0]+i for i in range(R.FORM_IDS['basmala'][1])]
        if any(q0<=gs[0] and gs[-1]<=q1 and (q0<gs[0] or gs[-1]<q1) and ts<b and te>a for q0,q1,ts,te in retrieved if v!=(1,1)): continue          # (retrieval finds this text AND more around it: its own business)
        toks=tok(gs); f0=max(0,int(lo/0.02)); w_=lp[f0:int((b+0.1)/0.02)]
        if len(w_)<len(toks) or len(toks)<2: continue
        sc,fr=PB.spot(w_,toks); mu,sd=PB.null_stats(w_,len(toks),24); z=float((sc-mu)/max(sd,0.25))
        if z<G['z']: continue
        if len(gs)>1:
            weakest=min(float(CL.delta_ll(w_,tok(gs[:k]+gs[k+1:]),toks)) for k in range(len(gs)))
            if weakest<G['word']: continue          # a word of the verse is not in the sound
        # a captioned word in the stretch gives way only when it is part of this verse's own decode, or when the sound does not hold it ON TOP of the verse: a short word or verse really recited next to this one
        # ('Ya-Sin' before 36:2) is never thrown out - then the stretch is not this verse alone and nothing is done
        held=False
        for w in inside:
            if w['g'] in gs: continue
            pos_t=int(round(len(gs)*max(0.0,min(1.0,(0.5*(w['start']+w['end'])-a)/max(b-a,1e-6)))))
            if max(float(CL.delta_ll(w_,toks,tok(gs[:q]+[w['g']]+gs[q:]))) for q in {0,pos_t,len(gs)})>G['inside']: held=True; break
        if held: continue
        al=_forced_words(lp,lo,b+0.1,gs)
        if al is None: continue
        taken.append((a,b)); drop+=inside
        for q_,(gi,s0,e0) in enumerate(al): add.append(dict(g=label[q_] if label else gi,start=round(max(0.0,s0),3),end=round(e0,3),src='quote'))
        rows.append(dict(match=(round(a,2),round(b,2)),verse=v,ratio=round(ratio,2),z=round(z,1),letters=nl,removed=[WORDS[w['g']][:3] for w in inside]))
    return add,drop,rows
def _letter_times(lp,a,b,ident=False):
    """times of the letters the plain greedy decode emits in [a,b] (marks and word separators not counted); with ident: (time, letter skeleton)"""
    from quran_engine.core import ctcdec as C
    from quran_engine.core.qtext import skel
    inv=C.VOCAB if isinstance(C.VOCAB,list) else {v:k for k,v in C.VOCAB.items()}
    f0=max(0,int(a/0.02)); ids=lp[f0:max(f0,int(b/0.02))].argmax(1); prev=0; out=[]
    for i,x in enumerate(ids):
        if x!=prev and x!=0 and skel(inv[int(x)]): out.append(((f0+i)*0.02,skel(inv[int(x)])) if ident else (f0+i)*0.02)
        prev=x
    return out
def _forced_words(lp,a,b,gs):
    """(word, start, end) of the words gs forced onto the posteriors of [a,b] (seconds)"""
    from quran_engine.core import ctcdec as C,probe as PB
    f0=max(0,int(a/0.02)); w_=lp[f0:int(b/0.02)]; toks=[]; owner=[]
    for gi in gs:
        for x in PB.word_letters(gi): toks.append(int(x)); owner.append(gi)
    if len(w_)<len(toks) or not toks: return None
    first,last,_,_=C.forced_align(np.ascontiguousarray(w_,dtype=np.float32),toks)
    out=[]
    for gi in gs:
        idx=[j for j,o in enumerate(owner) if o==gi and first[j]>=0]
        if not idx: return None
        out.append((gi,(f0+first[idx[0]])*0.02,(f0+last[idx[-1]]+1)*0.02))
    return out

# ---------------------------------------------------------------- LOOK-ALIKES BETWEEN TWO RUNS OF ONE SURAH
ALIKE=dict(anchor=3,reach=4,max_words=40,max_gap=40.0,len_lo=0.4,len_hi=2.5,back=60,ahead=3,near=0.3,margin=-0.2,ctx=4,ratio_lo=0.7,ratio_hi=1.4,outside_rel=0.2,outside=3,support=-2.0)
def lookalikes(words,lp,G=None,dropped=()):
    """A RECITATION OF ONE SURAH THAT SEEMS TO LEAVE IT AND COME BACK.  Two runs of consecutive words of one surah with, between them, words of ANOTHER place - a look-alike verse of another surah, a twin phrase two
    verses further, or the surah's own verses in the wrong order - are a mis-reading unless the sound says otherwise: reciters do not quote another verse in the middle of one and continue where they left.  The words the
    text expects between the two runs are tried on the same sound; they replace the others when their likelihood (CTC, per letter, in the context of the neighbouring words) is not below the shown words' by more than
    `margin`.  A repeat or a step back (words just recited, in `back`..`ahead` of the runs) is never touched.  Census over 551 outputs: true mis-readings score -0 .. +4.5 for the expected text, legitimate returns
    -10 and below.  `dropped`: (t0, t1, words) that an earlier pass removed (they were part of what was shown in that stretch: their sound is not 'something else being said', Round 25).  -> (new word list, rows)"""
    from quran_engine.core import ctcll as CL,probe as PB
    from quran_engine.core.qtext import WORDS,VERSE_START
    G=G or ALIKE; tok=lambda gs:[x for g in gs for x in PB.word_letters(g)]
    cur=sorted(words,key=lambda w:w['start']); rows=[]
    real=[w for w in cur if WORDS[w['g']][0]>0]; chains=[]
    for w in real:
        if chains and w['g']==chains[-1][-1]['g']+1: chains[-1].append(w)
        else: chains.append([w])
    strong=[c for c in chains if len(c)>=G['anchor']]; pos={id(w):i for i,w in enumerate(real)}
    gone=set(); add=[]          # one sweep over all pairs of runs (no cap on the number of replacements: a long recording may hold many)
    for x in range(len(strong)):
        for y in range(x+1,min(x+1+G['reach'],len(strong))):
            A_,B_=strong[x],strong[y]; p,n=A_[-1],B_[0]; gp,gn=p['g'],n['g']; m=gn-gp-1
            if WORDS[gp][0]!=WORDS[gn][0] or not 1<=m<=G['max_words'] or n['start']-p['end']>G['max_gap'] or n['start']<p['end']-0.05: continue
            mid=real[pos[id(p)]+1:pos[id(n)]]
            taken=[d for d in dropped if d[0]>=p['end']-0.3 and d[1]<=n['start']+0.3]; ntaken=sum(len(d[2]) for d in taken)
            if not mid or not (G['len_lo']*m<=len(mid)+ntaken<=G['len_hi']*m+2) or any(id(w) in gone for w in mid+[p,n]): continue
            shown=[w['g'] for w in mid]; exp=list(range(gp+1,gn))
            if shown==exp: continue
            near=sum(1 for g in shown if gp-G['back']<=g<=gn+G['ahead'])/len(shown)
            if not (near<=G['near'] or sorted(shown)==exp): continue
            tm,te=tok(shown),tok(exp)
            nshown=len(tm)+sum(len(tok(d[2])) for d in taken)          # the letters of everything that was shown there, removed words included
            if not G['ratio_lo']<=len(te)/max(1,nshown)<=G['ratio_hi']: continue          # a mis-reading has about the length of what was said
            heard=[t for t in _letter_times(lp,p['end'],n['start']) if not any(w['start']-0.2<=t<=w['end']+0.2 for w in mid) and not any(d[0]-0.2<=t<=d[1]+0.2 for d in taken)]
            if len(heard)>G['outside']+G['outside_rel']*nshown: continue          # much more is said there than the shown words: speech, a quotation inside a talk - not a mis-reading to be rewritten
            before=A_[-G['ctx']:]; after=B_[:G['ctx']]
            a=before[0]['start']; b=after[-1]['end']; lpw=lp[max(0,int((a-0.1)/0.02)):int((b+0.1)/0.02)+1]
            s1=tok([w['g'] for w in before]+exp+[w['g'] for w in after]); s2=tok([w['g'] for w in before]+shown+[w['g'] for w in after])
            if len(lpw)<max(len(s1),len(s2)): continue
            ll=CL.ll_batch(lpw,[s1,s2]); d=float(ll[0]-ll[1])/max(1,len(tok(exp)))
            if d<G['margin']: continue
            if list(te)!=list(tm):          # (identical letters: the sound cannot tell, the text order decides) otherwise the expected words must be IN the sound, not merely less absent than the shown ones
                if CL.delta_ll(lpw,tok([w['g'] for w in before]+[w['g'] for w in after]),s1)<G['support']: continue
            new=_forced_words(lp,p['end']+0.02,n['start']-0.02,exp)
            if new is None: continue
            gone.update(id(w) for w in mid)
            add+=[dict(g=g,start=round(s0,3),end=round(max(e0,s0+0.06),3),src='alike') for g,s0,e0 in new]
            rows.append(dict(match=(round(p['end'],2),round(n['start'],2)),shown=[WORDS[g][:3] for g in shown],expected=[WORDS[g][:3] for g in exp],dll=round(d,2)))
            break
    if gone: cur=sorted([w for w in cur if id(w) not in gone]+add,key=lambda w:w['start'])
    return cur,rows
