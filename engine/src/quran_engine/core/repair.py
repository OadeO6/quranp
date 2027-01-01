"""v2 repair passes on top of the pause-constrained decode (analysis2.analyze2). Every pass is evidence based: a candidate is
accepted only if its letters are found in the CTC posteriors (token spotting, probe.py) with a score above an absolute gate
AND a z-score above the null distribution of random Quran letter sequences. Passes (flags in PASSES):
  B  probe unexplained sound (not covered by decoded words) for repeats / restarts / missing words        (RC1,RC2,RC8)
  C1 letter-name openings (Ya-Seen, Ta-Ha, Alif-Lam-Mim ...) before the first span of the surah          (RC5)
  C2 basmala / isti'adha that the greedy transcript missed                                               (RC6)
  D  arbitration of short wrong-verse stretches (back-jump to a sound-alike while the true words are skipped) (RC7b)
The result keeps the v1 structure: an['spans'] = list of dict(words=[dict(g,id,start,end)], ...); an['diag'] logs insertions.
"""
from quran_engine.places import DATA,WORK
from quran_engine import marks
import sys,os,json,numpy as np,unicodedata
from collections import Counter as collections_Counter
from quran_engine.core import probe as PB,ctcdec as C,retrieve as R,voiceflow as VFM
from quran_engine.core.qtext import WORDS,VERSE_START,Q,FORMULA_TEXT
NQ=77429
GATE_S=-2.8; GATE_Z=3.5; GATE_Z_LONG=4.0; GATE_Z_PRIOR=2.5; FR=0.02
PASSES=dict(B=True,C=True,D=True,A=False,E=True,W=True,U=True,J=True,L=True,P=True,Y=True)
NOM_REL=float(os.environ.get('QURAN_NOM_REL','0.6')); NOM_K=int(os.environ.get('QURAN_NOM_K','4'))      # pass W: verses within NOM_REL of the top vote count (max NOM_K) are all confirmed acoustically
def zapp_edge(lpw,base_ws,add_g,side):
    """z of APPENDING the true letters of word add_g at the edge of the run base_ws vs appending random Quran letters there (ctcll.append_z): the relative marginal evidence of one more word"""
    from quran_engine.core import ctcll as CL
    bt=list(run_tokens(base_ws)[0]); at=list(PB.word_letters(add_g))
    return CL.append_z(lpw,bt,at,side)[0] if len(at)>=2 and len(bt)>=2 and len(lpw)>=len(bt)+len(at) else -9.0
NOM_ZTIE=float(os.environ.get('QURAN_NOM_ZTIE','0.3'))
ALT_MARGIN=float(os.environ.get('QURAN_ALT_MARGIN','1.0'))
_WNG={}
def word_ngram_occurrences(ws):
    """global indices where the same sequence of (letter-identical) words starts anywhere in the Quran (index over word trigrams, built once)"""
    if not _WNG:
        keys=[PB.word_letters(g).tobytes() for g in range(NQ)]
        for g in range(NQ-2):
            if WORDS[g][0]>0 and WORDS[g+1][0]==WORDS[g][0] and WORDS[g+2][0]==WORDS[g][0]: _WNG.setdefault((keys[g],keys[g+1],keys[g+2]),[]).append(g)
        _WNG['_k']=keys
    k=_WNG['_k']; return _WNG.get((k[ws[0]],k[ws[1]],k[ws[2]]),[])
W_GATE=dict(z=1.0,z_hi=float(__import__('os').environ.get('QURAN_W_ZHI','3.0')),onset_dz=1.0,onset_ds=0.5,score=float(__import__('os').environ.get('QURAN_W_SCORE','-5.0')),min_piece=0.8,hold=0.5,pad=0.15,ctx=1.5,maxlen=10,max_regions=24,min_hits=9,min_frac=0.6,rate_min=1.0,rate_max=14.0)
E_GATE=dict(plain=2.5,mirror=1.8,score=-3.5,maxlen=4,maxwin=4.5,bridge_z=1.0,bridge_score=-5.5,bridge_max_gap=8.0,bridge_max_miss=6,bridge_read_min=3,bridge_read_surplus=0.25,prior_maxlen=0,prior_min_sound=0.4,prior_min_z=0.0,prior_word=0.9)   # edge completion thresholds (z, absolute score, run length, window s)
# ---------------------------------------------------------------- helpers
def flat(an):
    out=[]
    for si,sp in enumerate(an['spans']):
        for w in sp['words']: out.append(dict(g=w['g'],start=w['start'],end=w['end'],src=sp.get('formula','q')))
    return sorted(out,key=lambda w:w['start'])
def regroup(words,max_gap=6.0):
    """words (time sorted) -> spans; new span when not contiguous (g==prev+1), a formula changes, or a long time gap"""
    spans=[]; cur=None
    for w in words:
        ww=dict(g=w['g'],id=WORDS[w['g']],start=w['start'],end=w['end'],src=w.get('src','q'))
        if cur is not None:
            pg=cur[-1]['g']; same=(w['g']==pg+1) and (WORDS[w['g']][0]>0)==(WORDS[pg][0]>0) and w['start']-cur[-1]['end']<=max_gap
            if WORDS[w['g']][0]<=0 and WORDS[pg][0]==WORDS[w['g']][0] and w['g']==pg+1: same=True
            if not same: spans.append(cur); cur=None
        if cur is None: cur=[]
        cur.append(ww)
    if cur: spans.append(cur)
    out=[]
    for ws in spans:
        sp=dict(qw0=ws[0]['g'],qw1=ws[-1]['g'],frac=1.0,score=0.0,words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end'])
        if WORDS[ws[0]['g']][0]<=0: sp['formula']='istiadha' if WORDS[ws[0]['g']][0]==-1 else 'basmala'
        out.append(sp)
    return out
def covered(words,pad=0.12):
    return [(w['start']-pad,w['end']+pad) for w in words]
def free_pieces(units,cov,min_len):
    """sound units minus covered intervals -> list of (a,b)"""
    out=[]
    for (u0,u1) in units:
        pieces=[(u0,u1)]
        for (c0,c1) in cov:
            if c1<=u0 or c0>=u1: continue
            nxt=[]
            for (a,b) in pieces:
                if c1<=a or c0>=b: nxt.append((a,b)); continue
                if c0>a: nxt.append((a,c0))
                if c1<b: nxt.append((c1,b))
            pieces=nxt
        out+= [(a,b) for a,b in pieces if b-a>=min_len]
    return sorted(out)
def run_words(a,L):
    ws=list(range(a,a+L))
    if a<0 or ws[-1]>=NQ: return None
    s=WORDS[ws[0]][0]
    if s<=0 or any(WORDS[g][0]!=s for g in ws): return None
    return ws
def run_tokens(ws,off=0):
    parts=[PB.word_letters(g) for g in ws]
    if off: parts[0]=parts[0][off:]
    parts=[p for p in parts if len(p)]
    return (np.concatenate(parts) if parts else np.zeros(0,np.int32)),[len(p) for p in parts]
def best_run(lp,t0,t1,starts,max_len=8,m=24,gate_s=GATE_S,gate_z=GATE_Z,offsets=(0,2,3),fixed=None,anchors=(),long_rules=True):
    """search contiguous runs; returns dict(z,score,words,times,off) or None.  fixed = explicit list of (words,off) to try"""
    f0=max(0,int((t0)/FR)); f1=min(len(lp),int((t1)/FR)+1); lpw=lp[f0:f1]; T=len(lpw)
    if T<8: return None
    cap=int(22*(T*FR))+3; nullc={}; best=None
    cands=[]
    if fixed is None:
        for a in sorted(starts):
            for L in range(1,max_len+1):
                ws=run_words(a,L)
                if ws is None: break
                for off in offsets:
                    if off and len(PB.word_letters(ws[0]))<5: continue
                    cands.append((ws,off))
    else: cands=fixed
    for ws,off in cands:
        toks,cnt=run_tokens(ws,off); n=len(toks)
        if n<3 or n>cap: continue
        sc,fr=PB.spot(lpw,toks)
        gs=gate_s if (T*FR<=4.0 or not long_rules) else max(gate_s,-2.2)       # long windows give random letters more chances: stricter
        if sc<gs: continue
        nb=int(round(n/2.0))*2
        if nb not in nullc: nullc[nb]=PB.null_stats(lpw,nb,m)
        mu,sd=nullc[nb]; z=(sc-mu)/max(sd,0.25)
        gz=gate_z if (n<=8 or not long_rules) else max(gate_z,GATE_Z_LONG)
        dist=min([abs(ws[0]-x) for x in anchors]+[abs(ws[-1]-x) for x in anchors]) if anchors else 0
        key=z-0.12*min(dist,20)
        if z>=gz and (best is None or key>best['key']):
            best=dict(z=float(z),score=float(sc),words=ws,off=off,n=n,frames=[f0+x for x in fr],cnt=cnt,key=key)
    return best
def times_from(best):
    """per word (g,start,end) from the matched letter frames"""
    out=[]; i=0
    ws=best['words']; cnt=best['cnt']; fr=best['frames']
    for g,c in zip(ws,cnt):
        if c==0: continue
        a=fr[i]*FR; b=fr[i+c-1]*FR+0.06; out.append((g,a,b)); i+=c
    return out
# ---------------------------------------------------------------- invariant: no word (from any source) spans a real pause
STRAND=dict(glue=0.4,reach=0.4)
def clamp_pauses(words,vf,min_dur=0.45):
    out=[]; words=sorted(words,key=lambda w:w['start'])
    for q,w in enumerate(words):
        w=dict(w)
        if w.get('span_ok'): out.append(w); continue          # a word the occurrence audit (pass M) MERGED: the CTC likelihood shows its letters on both sides of a breath inside a held word ('u | laa'ika' 40:40, 'wa | n-nahari' 91:3); cutting it at the pause leaves the second half of the sound without a caption
        prv=out[-1] if out else None; nxt=words[q+1] if q+1<len(words) else None
        if prv is not None and nxt is not None and WORDS[w['g']][0]>0 and WORDS[w['g']][2]==1 and w['start']-prv['end']<STRAND['glue'] and not vf.pauses_in(prv['end'],w['start'],0.12):
            # A VERSE DOES NOT BEGIN ON THE LAST BREATH OF THE ONE BEFORE.  A verse's first word that touches the previous word (no pause between), stops at a long breath, while the verse goes on after the breath, was placed on a
            # stray letter of the held ending: it begins after the breath (all such cases of 551 recordings: the verse starts after the breath).
            for p in vf.pauses:
                if p['dur']>=min_dur and 0<p['t0']-w['start']<=STRAND['reach'] and w['end']<=p['t0']+0.06 and nxt['start']>=p['t1']-0.1 and nxt['g']==w['g']+1 and nxt['start']>p['t1']+0.06:
                    w['start']=p['t1']; w['end']=nxt['start']-0.02; break
        for p in vf.pauses:
            if p['dur']<min_dur: continue
            if w['start']<p['t0']-0.05 and w['end']>p['t0']+0.05: w['end']=max(w['start']+0.06,p['t0'])         # word cannot run on into the pause
            elif p['t0']-0.05<=w['start']<p['t1'] and w['end']>p['t1']: w['start']=min(w['end']-0.06,p['t1'])   # word cannot start inside a pause
        out.append(w)
    return out
import os as _os
def cap_holds(words,base=float(_os.environ.get('V2_CAP_BASE','1.0')),per_letter=float(_os.environ.get('V2_CAP_PER','0.3')),floor=float(_os.environ.get('V2_CAP_FLOOR','2.5'))):
    """no word is held longer than a plausible hold; the rest of the sound is unexplained and is examined by the later passes"""
    out=[]
    for w in words:
        w=dict(w)
        if WORDS[w['g']][0]>0:
            cap=max(floor,base+per_letter*len(PB.word_letters(w['g'])))
            if w['end']-w['start']>cap: w['end']=w['start']+cap
        out.append(w)
    return out
# ---------------------------------------------------------------- pass B
def pass_B(an,lp,diag,min_piece=0.5,iters=4):
    vf=an['vf']; words=flat(an); units=vf.units(0.25)
    for it in range(iters):
        cov=covered(words); pieces=free_pieces(units,cov,min_piece); added=False
        for (a,b) in pieces:
            prev=sorted([w for w in words if w['end']<=a+0.5],key=lambda w:w['end']); nxt=sorted([w for w in words if w['start']>=b-0.5],key=lambda w:w['start'])      # by time: `words` grows as this pass adds words
            starts=set(); anc=[]
            if prev and WORDS[prev[-1]['g']][0]>0: g=prev[-1]['g']; starts|=set(range(g-7,g+2)); anc.append(g+1)
            if nxt and WORDS[nxt[0]['g']][0]>0: g=nxt[0]['g']; starts|=set(range(g-8,g)); anc.append(g-1)
            if not starts: continue
            best=best_run(lp,a-0.1,b+0.1,starts,anchors=anc); wa,wb=a,b
            if not best:                       # blurred by short dips/blips: try the sound runs between pauses >=0.12 s (longest first)
                cuts=[a]+[x for p_ in vf.pauses_in(a,b,0.12) for x in (p_['t0'],p_['t1'])]+[b]
                subs=sorted([(cuts[i],cuts[i+1]) for i in range(0,len(cuts)-1,2) if cuts[i+1]-cuts[i]>=0.5],key=lambda x:-(x[1]-x[0]))
                subs=[x for x in subs if (x[1]-x[0])<(b-a)-0.05]
                for (sa,sb) in subs:
                    best=best_run(lp,sa-0.05,sb+0.1,starts,anchors=anc)
                    if best: wa,wb=sa,sb; break
            if best:
                a,b=wa,wb
                tw=times_from(best)
                tw=[(g,max(s,a-0.1),min(e,b+0.1)) for g,s,e in tw]
                # restart after a pause: the word is sounded from the onset of the sound, not from its first spotted letter
                pz=vf.pause_at(a-0.05) or any(abs(p['t1']-a)<0.15 for p in vf.pauses if p['dur']>=0.25)
                if pz and tw and tw[0][1]-a<=1.3: tw[0]=(tw[0][0],a,tw[0][2])
                for g,s,e in tw: words.append(dict(g=g,start=s,end=max(e,s+0.06),src='B'))
                diag.append(dict(p='B',win=(round(a,2),round(b,2)),z=round(best['z'],1),score=round(best['score'],2),words=[WORDS[g][:3] for g,_,_ in tw],t=[round(s,2) for _,s,_ in tw]))
                words=sorted(words,key=lambda w:w['start']); added=True; break      # recompute pieces after each insertion
        if not added: break
    return words
# ---------------------------------------------------------------- pass E: edge completion of sung chains
def pass_E(an,lp,words,diag,G=None,k=None,wav=None):
    """Words at the edges of a sung chain are weak (held/melismatic): the tail after the last decoded word and the lead-in before the
    first one.  Probe the continuation (tail) / the preceding words (head) in the sound that belongs to the chain's unit.
    Priors: a tail that the NEXT pass (a repeat after a pause) also contains, and a head that the PREVIOUS pass already recited, are
    likely  -> relaxed z gate (mirror class); everything else uses the plain gate."""
    G=G or E_GATE; vf=an['vf']; out=list(words); spans=regroup(words); added=[]
    def add(best,t0,t1,tag,cls):
        tw=times_from(best); tw=[(g,max(a_,t0),min(b_,t1)) for g,a_,b_ in tw]
        for g,a_,b_ in tw: out.append(dict(g=g,start=a_,end=max(b_,a_+0.06),src='E'))
        diag.append(dict(p='E',side=tag,cls=cls,z=round(best['z'],1),score=round(best['score'],2),words=[WORDS[g][:3] for g,_,_ in tw],t=[round(a_,2) for _,a_,_ in tw]))
        added.append(1)
    # ---- bridges: words between two consecutive chains must have been recited (strong structural prior)
    bridged_tail=set(); bridged_head=set()
    for si in range(len(spans)-1):
        A,B=spans[si],spans[si+1]; la,fb=A['words'][-1],B['words'][0]
        if WORDS[la['g']][0]<=0 or WORDS[fb['g']][0]<=0 or WORDS[la['g']][0]!=WORDS[fb['g']][0]: continue
        if la.get('src','q') in ('W','E') or fb.get('src','q') in ('W','E'): continue      # never bridge onto an inserted word
        m=fb['g']-la['g']-1
        if not (1<=m<=G['bridge_max_miss']): continue
        t0=la['end']+0.02; t1=fb['start']-0.02
        if not (0.15*m<=t1-t0<=G['bridge_max_gap']): continue
        miss=list(range(la['g']+1,fb['g']))
        if run_words(miss[0],len(miss)) is None: continue
        # voiced sound available in the gap?
        snd=sum(max(0.0,min(b_,t1)-max(a_,t0)) for a_,b_ in [(u0,u1) for (u0,u1) in vf.units(0.12)])
        if snd<0.12*m: continue
        best=None
        for off in (0,2,3):
            if off and len(PB.word_letters(miss[0]))<5: continue
            b=best_run(lp,t0,t1,None,fixed=[(miss,off)],gate_z=G['bridge_z'],gate_s=G['bridge_score'])
            if b and (best is None or b['z']>best['z']): best=b
        if best:
            tw=times_from(best); tw=[(g,max(a_,t0),min(b_,t1)) for g,a_,b_ in tw]; mode='probe'
        else:                                   # interpolate over the voiced sound of the gap
            if m>=G['bridge_read_min'] and k is not None and wav is not None:          # several words laid by STRUCTURE alone: some clip reader must write some of them (7:31:12-15 of a verse the reciter cut short: 4 words in the held vowel and the noise after word 11, neither reader writes a letter of them; the 6 interpolated bridges of 3+ words that the readers do write are all kept)
                sr=reader_surplus(k,wav,la['start'],fb['end'],[la['g']]+miss+[fb['g']],set(range(1,1+m)))
                if sr is not None and sr<G['bridge_read_surplus']: continue
            us=[(max(a_,t0),min(b_,t1)) for a_,b_ in vf.units(0.12) if min(b_,t1)-max(a_,t0)>0.05]; tot=sum(b_-a_ for a_,b_ in us); tw=[]; cum=0.0; dt=tot/len(miss)
            def at(x):
                acc=0.0
                for a_,b_ in us:
                    if x<=acc+(b_-a_): return a_+(x-acc)
                    acc+=b_-a_
                return us[-1][1]
            tw=[(g,at(i*dt),at((i+1)*dt)) for i,g in enumerate(miss)]; mode='interp'
        for g,a_,b_ in tw: out.append(dict(g=g,start=a_,end=max(b_,a_+0.06),src='E'))
        diag.append(dict(p='E',side='bridge',cls=mode,z=round(best['z'],1) if best else None,score=round(best['score'],2) if best else None,words=[WORDS[g][:3] for g,_,_ in tw],t=[round(a_,2) for _,a_,_ in tw]))
        bridged_tail.add(si); bridged_head.add(si+1)
    for si,sp in enumerate(spans):
        ws=sp['words']
        if WORDS[ws[0]['g']][0]<=0: continue
        prv=spans[si-1] if si>0 else None; nxt=spans[si+1] if si+1<len(spans) else None
        last,first=ws[-1],ws[0]
        # ---- tail
        t0=last['end']+0.05; lim=t0+G['maxwin']
        pe=vf.first_pause_after(last['end']-0.05,0.25); lim=min(lim,pe['t0'] if pe else lim)
        if nxt is not None: lim=min(lim,nxt['words'][0]['start']-0.1)
        if lim-t0>=0.5 and WORDS[last['g']][0]>0 and si not in bridged_tail and last.get('src','q') in ('q','B'):
            cands=[]; mirror=set()
            for L in range(1,G['maxlen']+1):
                run=run_words(last['g']+1,L)
                if run is None: break
                cands.append((run,0))
            if nxt is not None and WORDS[nxt['words'][0]['g']][0]>0 and nxt['words'][0]['g']<=last['g']<nxt['words'][-1]['g']:
                tgt=list(range(last['g']+1,min(nxt['words'][-1]['g'],last['g']+G['maxlen'])+1)); mirror={tuple(tgt[:L]) for L in range(1,len(tgt)+1)}
            best=None
            for c in cands:
                gz=G['mirror'] if tuple(c[0]) in mirror else G['plain']
                b=best_run(lp,t0,lim,None,fixed=[c],gate_z=gz,gate_s=G['score'])
                if b and (best is None or b['z']>best['z']): best=b; best['cls']='mirror' if tuple(c[0]) in mirror else 'plain'
            if best: add(best,t0,lim+0.1,'tail',best['cls'])
            elif G['prior_maxlen']>0 and mirror and (lim-t0)>=G['prior_min_sound']:                         # structural prior without acoustic proof
                tgt=sorted(mirror,key=len)[0] if False else None
                mt=max(mirror,key=len)[:G['prior_maxlen']]
                if mt:
                    toks,cnt=run_tokens(list(mt)); f0=max(0,int(t0/FR)); lpw=lp[f0:int(lim/FR)+1]
                    if len(toks)>=2 and len(lpw)>=len(toks):
                        sc_,fr_=PB.spot(lpw,toks); mu_,sd_=PB.null_stats(lpw,len(toks),24); z_=(sc_-mu_)/max(sd_,0.25)
                        if z_>=G['prior_min_z']:
                            d=min(G['prior_word'],(lim-t0-0.1)/len(mt)); tw=[(g,t0+0.1+i*d,t0+0.1+(i+1)*d) for i,g in enumerate(mt)]
                            for g,a_,b_ in tw: out.append(dict(g=g,start=a_,end=b_,src='E'))
                            diag.append(dict(p='E',side='tail',cls='prior',z=round(z_,1),score=round(sc_,2),words=[WORDS[g][:3] for g,_,_ in tw],t=[round(a_,2) for _,a_,_ in tw]))
        # ---- head
        u=vf.last_pause_before(first['start']+0.05,0.25); hs=(u['t1'] if u else 0.0)
        h0=max(hs,first['start']-G['maxwin'],(prv['words'][-1]['end']+0.1) if prv else 0.0); h1=first['start']+0.05
        if h1-h0>=0.5 and WORDS[first['g']][0]>0 and si not in bridged_head and first.get('src','q') in ('q','B'):
            cands=[]; prev_set=set(w['g'] for w in prv['words']) if prv else set()
            for L in range(1,G['maxlen']+1):
                run=run_words(first['g']-L,L)
                if run is None or run[-1]!=first['g']-1: break
                cands.append((run,0))
            best=None
            for c in cands:
                mir=all(g in prev_set for g in c[0])
                gz=G['mirror'] if mir else G['plain']
                b=best_run(lp,h0,h1,None,fixed=[c],gate_z=gz,gate_s=G['score'])
                if b and (best is None or b['z']>best['z']): best=b; best['cls']='mirror' if mir else 'plain'
            if best: add(best,h0,h1,'head',best['cls'])
            elif G['prior_maxlen']>0 and prv is not None and first['g']<=prv['words'][-1]['g'] and (h1-h0)>=G['prior_min_sound']:     # restart that skips a word the previous pass sang
                hp=[c[0] for c in cands if all(g in prev_set for g in c[0])]
                if hp:
                    ht=max(hp,key=len)[-G['prior_maxlen']:]; toks,cnt=run_tokens(list(ht)); f0=max(0,int(h0/FR)); lpw=lp[f0:int(h1/FR)+1]
                    if len(toks)>=2 and len(lpw)>=len(toks):
                        sc_,fr_=PB.spot(lpw,toks); mu_,sd_=PB.null_stats(lpw,len(toks),24); z_=(sc_-mu_)/max(sd_,0.25)
                        if z_>=G['prior_min_z']:
                            d=min(G['prior_word'],(h1-h0-0.05)/len(ht)); tw=[(g,h1-0.05-(len(ht)-i)*d,h1-0.05-(len(ht)-i-1)*d) for i,g in enumerate(ht)]
                            for g,a_,b_ in tw: out.append(dict(g=g,start=max(a_,h0),end=b_,src='E'))
                            diag.append(dict(p='E',side='head',cls='prior',z=round(z_,1),score=round(sc_,2),words=[WORDS[g][:3] for g,_,_ in tw],t=[round(a_,2) for _,a_,_ in tw]))
    return sorted(out,key=lambda w:w['start'])
# ---------------------------------------------------------------- pass W: Whisper as an independent ear for unexplained sound
import os as _os0,time as _t0
_WSFX=('_e2fp32' if _os0.environ.get('QURAN_EAR2_DEVICE','cpu').startswith('cuda') else '')+('' if (_os0.environ.get('QURAN_WHISPER_DEVICE','cpu'),_os0.environ.get('QURAN_WHISPER_COMPUTE','int8'))==('cpu','int8') else '_%s_%s'%(_os0.environ.get('QURAN_WHISPER_DEVICE','cpu'),_os0.environ.get('QURAN_WHISPER_COMPUTE','int8')))   # texts depend on device+precision: never mix them in one cache
_CROOT=_os0.environ.get('QURAN_WHISPER_CACHE',WORK)     # cache folders whisper_regions/ and whisper_u1/ live here (default: work/)
WSTAT=dict(calls=0,sec=0.0,audio=0.0,calls_u=0,calls_w=0)                                  # cache MISSES only: how many Whisper calls / seconds / audio seconds were really run
_WCACHE={}
@marks.failures_told()
def whisper_text(k,wav,a,b,full=False):
    """Whisper's text of [a,b].  full=True: never cut off at the decoder's token limit (analyze_video.whisper_read) - for a caller that takes a word's absence from the text as a reason to DELETE it (pass_Q).  The callers
    that nominate or add words keep the plain reading they were calibrated on (docs/ISSUES.md Round 24: re-reading their long speech windows in pieces captioned look-alike verses in place of a quoted one)"""
    import json as _j,os as _os
    key=f"{a:.2f}-{b:.2f}"+(':full' if full else ''); fn=f'{_CROOT}/whisper_regions{_WSFX}/{k}.json'
    d=_WCACHE.get(k)
    if d is None:
        d=_j.load(open(fn)) if _os.path.exists(fn) else {}; _WCACHE[k]=d
    if key in d: return d[key]
    import soundfile as sf; from quran_engine.core import analyze_video as AV
    seg,sr=AV.read_window(wav,a,b)
    _t=_t0.time()
    if full:
        first=[]; txt=AV.whisper_read(seg,sr,5,plain=first); d.setdefault(f"{a:.2f}-{b:.2f}",first[0])          # the plain reading of the same window comes for free
    else: segs,_=AV.whisper_model().transcribe(seg,language='ar',beam_size=5,condition_on_previous_text=False); txt=' '.join(sg.text for sg in segs)
    WSTAT['calls']+=1; WSTAT['calls_w']+=1; WSTAT['sec']+=_t0.time()-_t; WSTAT['audio']+=len(seg)/sr; d[key]=txt; _os.makedirs(_os.path.dirname(fn),exist_ok=True); _j.dump(d,open(fn,'w'),ensure_ascii=False); return txt
def _interp_times(blk,cnt,vf,ra,rb):
    """spread the words of a block over the sound of the region (no acoustic confirmation available)"""
    L=sum(cnt); T=max(0.3,rb-ra)
    us=[(max(x0,ra),min(x1,rb)) for x0,x1 in vf.units(0.12) if min(x1,rb)-max(x0,ra)>0.05]
    tot=sum(x1-x0 for x0,x1 in us) or T
    rate=max(3.0,min(10.0,L/tot)); span=min(tot,L/rate); t_=ra+0.1; tw=[]; sl=sum(c for c in cnt if c>0)
    for g,c in zip(blk,cnt):
        if c==0: continue
        d=span*c/sl; tw.append((g,t_,t_+d)); t_+=d
    return tw
def pass_W(an,lp,words,diag,k,wav,G=None):
    """Whisper as an independent ear for unexplained sound.  Every stretch of sound that no decoded word explains (beyond a normal hold)
    is transcribed ON ITS OWN (+-ctx s); the text is mapped to Quran runs.
      anchored   : runs inside the local verse range of the neighbouring words; accepted if >=min_hits letter 3-mers match (>=min_frac of
                   Whisper's letters), the letter rate is plausible, the run is structurally consistent with the neighbours (continuation /
                   restart after a pause / lead-in) and words already decoded next to the region are removed.  Timing from the CTC probe
                   (relaxed gate) if it confirms, otherwise spread over the sound.
      unanchored : nothing accepted above (or no neighbours, e.g. a montage): Whisper nominates the verse over the whole Quran and the CTC probe
                   must confirm the words acoustically (z>=2.5, mean log-prob>=-4): there is no structural consistency to lean on."""
    from quran_engine.core import fuzzy as FZ
    G=G or W_GATE; vf=an['vf']; out=list(words); dur=an['dur']
    cov=[(w['start']-G['pad'],w['end']+G['hold']) for w in out]
    seen_={}; regs=[]          # a bound per 10-minute stretch of audio, not per recording: the end of a long recording is examined like its beginning
    for a_,b_ in free_pieces(vf.units(0.25),cov,G['min_piece']):
        q_=int(a_//600.0); seen_[q_]=seen_.get(q_,0)+1
        if seen_[q_]<=G['max_regions']: regs.append((a_,b_))
    def anchored(ra,rb,a,b,txt,q):
        near=[w for w in out if a-4<=w['start']<=b+4 and WORDS[w['g']][0]>0]
        if not near: return False
        sur=collections_Counter([WORDS[w['g']][0] for w in near]).most_common(1)[0][0]
        gs=[w['g'] for w in near if WORDS[w['g']][0]==sur]; gl,gh=min(gs)-14,max(gs)+25
        v0=VERSE_START[(sur,1)]; vN=VERSE_START[(sur,len(Q[str(sur)]['verses']))]+len(Q[str(sur)]['verses'][-1]['words'])-1
        gl=max(gl,v0); gh=min(gh,vN)
        runs=[r for r in FZ.whisper_runs(txt.split(),gl,gh,min_hits=5) if (r[2]>=G['min_hits'] and r[2]/max(1,len(q)-2)>=G['min_frac']) or (r[2]>=6 and r[2]/max(1,len(q)-2)>=0.75) or (r[2]>=12 and r[2]/max(1,len(q)-2)>=0.4)]
        have={w['g'] for w in out if a-0.2<=w['start']<=b+0.2}
        for g0,g1,n in sorted(runs,key=lambda r:-r[2])[:2]:
            run=[g for g in range(g0,g1+1) if g not in have][:G['maxlen']+4]; blk=[]
            for g in run:
                if blk and g!=blk[-1]+1: break
                blk.append(g)
            if not blk or run_words(blk[0],len(blk)) is None: continue
            pv=sorted([w for w in out if w['end']<=ra+0.3 and WORDS[w['g']][0]>0],key=lambda w:w['end']); nx=sorted([w for w in out if w['start']>=rb-0.3 and WORDS[w['g']][0]>0],key=lambda w:w['start'])      # BY TIME: words this pass added for earlier regions are appended at the end of `out`
            pg=pv[-1]['g'] if pv else None; ng=nx[0]['g'] if nx else None; ok=False
            # IDENTICAL TEXT: the words Whisper heard may be the same words of several verses (59:22 and 59:23 both begin 'huwa llahu lladhi la ilaha illa huwa'); the decoded neighbours decide which occurrence this is (the one next to them)
            if len(blk)>=3 and (pg is not None or ng is not None):
                def _nd(a_,L_):
                    d_=[abs(a_-(pg+1))] if (pg is not None and WORDS[pg][0]==WORDS[a_][0]) else []
                    if ng is not None and WORDS[ng][0]==WORDS[a_][0]: d_.append(abs(a_+L_-ng))
                    return min(d_) if d_ else 10**6
                best_oc,best_d=blk[0],_nd(blk[0],len(blk))
                for oc in word_ngram_occurrences(blk[:3]):
                    wsx=run_words(oc,len(blk))
                    if wsx is None or oc==blk[0] or any(PB.word_letters(x_).tobytes()!=PB.word_letters(y_).tobytes() for x_,y_ in zip(wsx,blk)): continue
                    d_=_nd(oc,len(blk))
                    if d_<best_d: best_oc,best_d=oc,d_
                if best_oc!=blk[0]: blk=list(range(best_oc,best_oc+len(blk)))
            # Whisper's run may start with words that were just decoded (it heard the whole phrase): trim them, keep the continuation
            while blk and pg is not None and blk[0]<=pg and pg-blk[0]<=4 and not vf.pauses_in(pv[-1]['end']-0.1,ra+0.25,0.2): blk=blk[1:]
            if not blk or run_words(blk[0],len(blk)) is None: continue
            if pg is not None and WORDS[pg][0]==WORDS[blk[0]][0] and (blk[0]==pg+1 or pg-10<=blk[0]<=pg):
                ok=True if blk[0]==pg+1 else bool(vf.pauses_in(pv[-1]['end']-0.1,ra+0.25,0.2))
            if ng is not None and WORDS[ng][0]==WORDS[blk[0]][0] and (blk[-1]==ng-1 or blk[0]<=ng<=blk[-1]+1): ok=True
            if not ok: continue
            # duplicate guard: a word may not be added again shortly after its previous occurrence unless a pause separates the two
            dup=False
            for g in blk:
                prev=[w['end'] for w in out if w['g']==g and w['end']<=ra+0.2 and ra-w['end']<8.0]
                if prev and not vf.pauses_in(max(prev)-0.1,ra+0.25,0.2): dup=True; break
                nxt_=[w['start'] for w in out if w['g']==g and w['start']>=rb-0.2 and w['start']-rb<8.0]
                if nxt_ and not vf.pauses_in(rb-0.25,min(nxt_)+0.1,0.2): dup=True; break
            if dup: continue
            toks,cnt=run_tokens(blk); L=len(toks); T=max(0.3,rb-ra)
            if not (G['rate_min']<=L/T<=G['rate_max']): continue
            f0=max(0,int((ra-0.1)/FR)); lpw=lp[f0:min(len(lp),int((rb+0.1)/FR)+1)]; mode='interp'; z_=sc_=None
            if len(lpw)>=L:
                sc_,fr_=PB.spot(lpw,toks); mu_,sd_=PB.null_stats(lpw,L,24); z_=(sc_-mu_)/max(sd_,0.25)
                # ONSET in the previous word's HOLD zone (found by 2:254 'ya'tiya | yawmun': the sound within 0.5 s after a decoded word is treated as that word's hold, so the next word was only looked for from the free sound on and
                # got the unit start 0.44 s late - which made a caption boundary between a verb and its subject).  The window may reach back to the previous word's end; an earlier start is adopted only on RELATIVE evidence: the z-score
                # of the run against random Quran letter sequences rises by >= onset_dz and the mean log-prob by >= onset_ds.
                if _os.environ.get('QURAN_W_ONSET','1')=='1' and pv and ra-pv[-1]['end']>0.12:
                    best_=(z_,sc_,f0,fr_)
                    lo=ra-0.2; lo_min=max(pv[-1]['end']-0.05,ra-0.1-G['hold']-0.2)
                    while lo>=lo_min-1e-9:
                        f0b=max(0,int(lo/FR)); lpb=lp[f0b:min(len(lp),int((rb+0.1)/FR)+1)]
                        if len(lpb)>=L:
                            sc2,fr2=PB.spot(lpb,toks); mu2,sd2=PB.null_stats(lpb,L,24); z2=(sc2-mu2)/max(sd2,0.25)
                            if z2>best_[0]+1e-9: best_=(z2,sc2,f0b,fr2)
                        lo-=0.1
                    if best_[2]!=f0 and best_[0]>=z_+G['onset_dz'] and best_[1]>=sc_+G['onset_ds']:
                        if _os.environ.get('QURAN_W_LEAD_LOG'): open(_os.environ['QURAN_W_LEAD_LOG'],'a').write(json.dumps(dict(k=k[:8],kind='onset',unit=[round(ra,2),round(rb,2)],words=[list(WORDS[g][:3]) for g in blk],z=[round(float(z_),2),round(float(best_[0]),2)],score=[round(float(sc_),2),round(float(best_[1]),2)],start=[round(f0*FR,2),round(best_[2]*FR,2)]),ensure_ascii=False)+'\n')
                        z_,sc_,f0,fr_=best_; lpw=lp[f0:min(len(lp),int((rb+0.1)/FR)+1)]
                if z_>=G['z'] and (sc_>=G['score'] or z_>=G['z_hi']):      # RELATIVE evidence decides: a run far above random letter sequences (z >= z_hi) is timed from the sound even when the absolute mean log-prob is low (sung / garbled)
                    i=0; tw=[]
                    for g,c in zip(blk,cnt):
                        if c==0: continue
                        a_=(f0+fr_[i])*FR; b_=(f0+fr_[i+c-1])*FR+0.06; i+=c; tw.append((g,a_,b_))
                    mode='probe'
            if mode=='interp': tw=_interp_times(blk,cnt,vf,ra,rb)
            # LEAD word (found by 39:55 'min qabli': Whisper heard 'dhir qabli', the matcher kept 'qabli' and threw the leftover away, the interpolation then gave 'qabli' the sound of the word before it).  Whisper letters
            # left over BEFORE the matched words, of the length of the verse's PREVIOUS word, which is not decoded there, with voiced room for it before the matched words' acoustic onset (joint alignment of the
            # previous word + the block, relative evidence z >= 1) = that word was recited and mis-heard: it is added, and the whole block is timed from the sound.  Corpus: 4 situations in 101 videos, 3 accepted
            # (53:23 w5, 10:98 w6, 39:55 w8: room 2.9 / 1.3 / 0.7 s, lengths 9/8, 7/7, 2/2), 1 rejected (2:254: room 0.05 s, lengths 3/7).
            if _os.environ.get('QURAN_W_LEAD','1')=='1':
                try:
                    import difflib
                    L_blk=[int(t) for g in blk for t in PB.word_letters(g)]; qq=[int(t) for t in q]; mb=[b for b in difflib.SequenceMatcher(None,L_blk,qq,autojunk=False).get_matching_blocks() if b.size]
                    lead=(mb[0].b-mb[0].a) if mb else 0; gp=blk[0]-1
                    def _why(x):
                        if _os.environ.get('QURAN_W_LEAD_LOG'): open(_os.environ['QURAN_W_LEAD_LOG'],'a').write(json.dumps(dict(k=k[:8],unit=[round(ra,2),round(rb,2)],blk=[list(WORDS[g][:3]) for g in blk],pred=list(WORDS[gp][:3]) if gp>=0 else None,lead=int(lead),declined=x),ensure_ascii=False)+'\n')
                    # the word before the block is 'free' unless an occurrence of it was decoded right next to the region WITHOUT a pause in between (the same occurrence); an occurrence after a pause is a repeat
                    adj=[w for w in out if w['g']==gp and ((w['end']<=ra+0.2 and ra-w['end']<8.0 and not vf.pauses_in(w['end']-0.1,ra+0.25,0.2)) or (w['start']>=ra and w['start']-ra<0.3))] if (gp>=0 and lead>=2) else []
                    if lead>=2 and not (gp>=0 and WORDS[gp][:2]==WORDS[blk[0]][:2] and WORDS[gp][0]>0): _why('no predecessor in the verse')
                    elif lead>=2 and adj: _why('the predecessor is decoded right there (same occurrence)')
                    elif lead>=2 and pv and pv[-1]['g']==gp and ra-pv[-1]['end']<1.0: _why('the predecessor ends the previous words')
                    if lead>=2 and gp>=0 and WORDS[gp][:2]==WORDS[blk[0]][:2] and WORDS[gp][0]>0 and not adj and not (pv and pv[-1]['g']==gp and ra-pv[-1]['end']<1.0):
                        npred=len(PB.word_letters(gp))
                        if abs(lead-npred)>max(2,int(round(0.3*npred))): _why(f'length: leftover {lead} letters vs predecessor {npred}')
                        if abs(lead-npred)<=max(2,int(round(0.3*npred))):
                            tk2=np.concatenate([PB.word_letters(g) for g in [gp]+blk]); f2=max(0,int((ra-0.1)/FR)); lpw2=lp[f2:min(len(lp),int((rb+0.1)/FR)+1)]
                            if len(lpw2)>=len(tk2):
                                sc2,fr2=PB.spot(lpw2,tk2); mu2,sd2=PB.null_stats(lpw2,len(tk2),24); z2=(sc2-mu2)/max(sd2,0.25); room=(f2+fr2[npred])*FR-ra
                                if not (z2>=G['z'] and max(0.2,0.1*npred)<=room<=0.5*npred+0.8): _why(f'evidence: z {z2:.2f} room {room:.2f} s for {npred} letters')
                                if z2>=G['z'] and max(0.2,0.1*npred)<=room<=0.5*npred+0.8:
                                    cn2=[len(PB.word_letters(g)) for g in [gp]+blk]; i=0; tw=[]
                                    for g,c in zip([gp]+blk,cn2):
                                        a_=(f2+fr2[i])*FR; b_=(f2+fr2[i+c-1])*FR+0.06; i+=c; tw.append((g,a_,b_))
                                    tw[0]=(tw[0][0],min(tw[0][1],ra+0.1),tw[0][2]); mode='lead'; blk=[gp]+blk
                except Exception: pass
            if _os.environ.get('QURAN_W_LEAD_LOG'):      # EVIDENCE LOG ONLY (no behaviour): Whisper letters left over BEFORE the matched words + the verse predecessor that is free + the voiced room before the words' acoustic onset
                try:
                    import difflib
                    L_blk=[int(t) for g in blk for t in PB.word_letters(g)]; qq=[int(t) for t in q]; sm=difflib.SequenceMatcher(None,L_blk,qq,autojunk=False); mb=[b for b in sm.get_matching_blocks() if b.size]
                    lead=(mb[0].b-mb[0].a) if mb else 0
                    gp=blk[0]-1
                    if lead>=2 and WORDS[gp][0]==WORDS[blk[0]][0] and gp not in have:
                        f0_=max(0,int((ra-0.1)/FR)); lpw_=lp[f0_:min(len(lp),int((rb+0.1)/FR)+1)]; tk_=np.concatenate([PB.word_letters(g) for g in blk])
                        sc2,fr2=PB.spot(lpw_,tk_) if len(lpw_)>=len(tk_) else (None,[])
                        spot_t=(f0_+fr2[0])*FR if len(fr2) else None
                        open(_os.environ['QURAN_W_LEAD_LOG'],'a').write(json.dumps(dict(k=k[:8],unit=[round(ra,2),round(rb,2)],blk=[list(WORDS[g][:3]) for g in blk],pred=list(WORDS[gp][:3]),pred_letters=len(PB.word_letters(gp)),lead_letters=int(lead),whisper=txt[:80],z=None if z_ is None else round(float(z_),2),score=None if sc_ is None else round(float(sc_),2),interp_start=round(tw[0][1],2),spot_start=None if spot_t is None else round(float(spot_t),2),room_spot=None if spot_t is None else round(float(spot_t-ra),2)),ensure_ascii=False)+'\n')
                except Exception as ex_: pass
            for g,a_,b_ in tw: out.append(dict(g=g,start=a_,end=max(b_,a_+0.06),src='W'))
            diag.append(dict(p='W',mode=mode,win=(round(ra,2),round(rb,2)),z=round(z_,1) if z_ is not None else None,score=round(sc_,2) if sc_ is not None else None,words=[WORDS[g][:3] for g,_,_ in tw],t=[round(a_,2) for _,a_,_ in tw],hits=n,whisper=txt[:70]))
            return True
        return False
    def unanchored(ra,rb,txt):
        # Whisper's vote is only a NOMINATION: verses that share a phrase (e.g. "... jannati 'adnin tajri min tahtiha l-anhar") end in near-ties, and a garbled
        # reading (float32 / GPU / another CPU) can flip the tie.  So every nominated verse within NOM_REL of the top vote count is confirmed acoustically
        # (CTC probe) and the best confirmed one wins; the top-1 vote alone used to decide (the cause of 98:8 / 55:14 being lost in 26d26dbf when the tie flipped).
        noms=FZ.nominate(txt.split(),min_votes=8)
        if not noms: return False
        top=noms[0][1]; cands=[(v,c) for v,c in noms if c>=NOM_REL*top][:NOM_K]; found=[]
        for (su,ay),votes in cands:
            if (su,ay) in ((1,1),(27,30)): continue                           # basmala-equivalent: handled by the formula pass (C)
            v0=max(VERSE_START[(su,1)],VERSE_START[(su,ay)]-3); vN=VERSE_START[(su,ay)]+len(Q[str(su)]['verses'][ay-1]['words'])+3
            for g0,g1,n in sorted(FZ.whisper_runs(txt.split(),v0,vN,min_hits=6),key=lambda r:-r[2])[:1]:
                blk=list(range(g0,g1+1))[:G['maxlen']+4]
                if len(blk)<3 or run_words(blk[0],len(blk)) is None: continue
                # the window may hold only PART of the run Whisper mapped into this verse (the rest lies in the next unexplained piece): every contiguous sub-run (>= 3 words) of the run is tried and the best fitting one
                # represents the verse; the verse-level evidence (votes of the whole text) then decides between verses whose words in THIS window are identical (homophones)
                best=best_run(lp,ra-0.1,rb+0.1,None,fixed=[(blk,0)],gate_z=2.5,gate_s=-4.0,long_rules=False)
                if best: found.append((best['z'],votes,n,best))
                else:                                                  # only when the whole run does not fit the window
                  subs=[(blk[i:j],0) for i in range(len(blk)) for j in range(i+min(3,len(blk)),len(blk)+1)]
                  best=best_run(lp,ra-0.1,rb+0.1,None,fixed=subs,gate_z=2.5,gate_s=-4.0,long_rules=False)
                  if best:
                    ws_=list(best['words']); f0_=max(0,int((ra-0.2)/FR)); lpw_=lp[f0_:min(len(lp),int((rb+0.2)/FR)+1)]           # a short sub-run fits best on z: extend it by the run's next words while they pass the relative test
                    while ws_[-1]+1<=blk[-1] and ws_[-1]+1 in blk and zapp_edge(lpw_,ws_,ws_[-1]+1,'tail')>=G_FILL['ext_z']: ws_.append(ws_[-1]+1)
                    if ws_!=list(best['words']):
                        b2=best_run(lp,ra-0.1,rb+0.1,None,fixed=[(ws_,0)],gate_z=2.5,gate_s=-4.0,long_rules=False)
                        if b2: best=b2
                    found.append((best['z'],votes,n,best))
        if not found: return False
        # HOMOPHONE VERSES: Whisper (or the garbling of one device) often hears only the phrase that many verses share ('khalaqa l-insana min ...' 16:4 / 55:14 / 96:2 ...); the nominated verse may be the wrong one
        # of them although the audio goes on with the other's words.  Every other occurrence of the heard word sequence is therefore tried as a (longer) candidate run and the CTC probe decides (z).
        z0,v0,n0,b0=max(found,key=lambda f:(f[0],f[1])); bw=list(b0['words'])
        if len(bw)>=3:
            for oc in word_ngram_occurrences(bw[:3]):
                if oc==bw[0]: continue
                for L in range(len(bw),min(G['maxlen']+4,len(bw)+6)+1):
                    wsx=run_words(oc,L)
                    if wsx is None: break
                    bx=best_run(lp,ra-0.1,rb+0.1,None,fixed=[(wsx,0)],gate_z=2.5,gate_s=-4.0,long_rules=False)
                    if bx and bx['z']>=z0+ALT_MARGIN: found.append((bx['z'],0,0,bx))
        zmax=max(f[0] for f in found); z_,votes,n,best=max([f for f in found if f[0]>=zmax-NOM_ZTIE],key=lambda f:(f[1],f[0]))      # z within NOM_ZTIE = tied: the verse with more votes (evidence beyond this window) wins
        tw=times_from(best)
        for g,a_,b_ in tw: out.append(dict(g=g,start=max(a_,ra-0.1),end=max(min(b_,rb+0.1),a_+0.06),src='W'))
        diag.append(dict(p='W',mode='unanchored',win=(round(ra,2),round(rb,2)),z=round(best['z'],1),score=round(best['score'],2),words=[WORDS[g][:3] for g,_,_ in tw],t=[round(a_,2) for _,a_,_ in tw],hits=n,whisper=txt[:70],nominated=len(cands),confirmed=len(found)))
        return True
    for (ra,rb) in regs:
        a=max(0.0,ra-G['ctx']); b=min(dur,rb+G['ctx'])
        txt=whisper_text(k,wav,a,b); q=FZ.letters_of_text(txt.split())
        if len(q)<8: continue
        if not anchored(ra,rb,a,b,txt,q): unanchored(ra,rb,txt)
    return sorted(out,key=lambda w:w['start'])
# ---------------------------------------------------------------- pass U: unit completion (Whisper per sound unit)
_UCACHE={}
FC_UNIT_S=8.0          # a unit shorter than this is read by the second model (ear2.read_text), not by Whisper, when the acoustic decode found a word in it and its transcript is dense enough (FC_MIN_RATE); measured: see docs/MODEL_SWAP.md
_PREFETCH={}          # audio id -> {cache key: future of the second model's reading}
_NO_FC=[False]          # set while pass R asks for the unit text: its reading is Whisper's (a flag, not a parameter, so that a replaced `unit_text` keeps its 4-argument signature)
FC_MIN_RATE=3.0        # letters per second of the unit: the second model drops words of a multi-word unit (QAB raad-mid4 13:18, a 4.7 s unit read as 14 letters: the repair passes lost the held tail of the word before it), so a sparser transcript is not trusted and Whisper reads the unit
_DECODED={}          # audio id -> sorted (start,end) of the words the ACOUSTIC stages found (decode, prior, spot), set by repair(): the second model reads a unit only where one of them lies
def _decoded_in(k,a,b,min_ov=0.2):
    """True when a word found by the acoustic decode overlaps the unit [a,b] by at least min_ov seconds"""
    return any(min(e,b)-max(st,a)>=min_ov for st,e in _DECODED.get(k,()) if st<b and e>a)
def _dump_unit_cache(fn,d):
    """the unit cache is written atomically (a second process that loads the same audio id while this one writes must never see half a file)"""
    import json as _j,os as _os
    _os.makedirs(_os.path.dirname(fn),exist_ok=True); tmp=f'{fn}.{_os.getpid()}.tmp'
    with open(tmp,'w') as fh: _j.dump(d,fh,ensure_ascii=False)
    _os.replace(tmp,fn)
@marks.failures_told()
def unit_text(k,wav,a,b):
    """The text of ONE sound unit (+-0.3 s), cached in work/whisper_u1/<id>.json under the unit bounds: Whisper (beam 1), or - for a unit shorter than FC_UNIT_S seconds in which the acoustic decode found a word, when the second model files are present and its transcript has at least FC_MIN_RATE letters per second of the unit - the second model's own transcript (key prefix 'fc:'; same cache file: both depend on the machine).  A sparser transcript means the second model dropped words: Whisper reads the unit."""
    import json as _j,os as _os
    fn=f'{_CROOT}/whisper_u1{_WSFX}/{k}.json'; d=_UCACHE.get(k)
    if d is None: d=_j.load(open(fn)) if _os.path.exists(fn) else {}; _UCACHE[k]=d
    key=f"{a:.2f}-{b:.2f}"
    if not _NO_FC[0] and (b-a)<FC_UNIT_S and _decoded_in(k,a,b):          # a unit in which the decode found nothing (speech, a supplication that quotes a verse) keeps Whisper's reading, which the passes were tuned on
        from quran_engine.core import ear2 as _E2
        if _E2.available():
            fk='fc:'+key
            if fk not in d:
                from quran_engine.core import analyze_video as AV
                seg,sr=AV.read_window(wav,a-0.3,b+0.3,mono=True)
                _t=_t0.time()
                ahead=_PREFETCH.get(k,{}).pop(fk,None)          # on a GPU the unit may already have been read on the idle CPU cores (pipeline2._alongside): the same text
                try: d[fk]=ahead.result() if ahead is not None else (_E2.read_text(seg) if len(seg)>=int(0.4*sr) else '')
                except Exception as e:          # like the second ear's posteriors: a failure of the second model (memory, onnx runtime) never costs the recording its result - Whisper reads this unit (logged once)
                    marks.failed(e)          # (one that was read ahead failed in another thread)
                    if not WSTAT.get('fc_fail'): import sys as _sys; _sys.stderr.write(f'second model failed to read a unit ({type(e).__name__}: {str(e)[:120]}): Whisper reads it\n')
                    WSTAT['fc_fail']=WSTAT.get('fc_fail',0)+1; d[fk]=None
                if d[fk] is not None:
                    WSTAT['calls_f']=WSTAT.get('calls_f',0)+1; WSTAT['sec_f']=WSTAT.get('sec_f',0.0)+_t0.time()-_t; _dump_unit_cache(fn,d)
                else: del d[fk]
            if fk in d:
                from quran_engine.core import fuzzy as _FZ
                txt=_E2.engine_spelling(d[fk])
                if len(_FZ.letters_of_text(txt.split()))>=FC_MIN_RATE*(b-a): return txt
    if key not in d:
        import soundfile as sf; from quran_engine.core import analyze_video as AV
        seg,sr=AV.read_window(wav,a-0.3,b+0.3)
        _t=_t0.time(); segs,_=AV.whisper_model().transcribe(seg,language='ar',beam_size=1,condition_on_previous_text=False)
        d[key]=' '.join(sg.text for sg in segs); WSTAT['calls']+=1; WSTAT['calls_u']+=1; WSTAT['sec']+=_t0.time()-_t; WSTAT['audio']+=len(seg)/sr; _dump_unit_cache(fn,d)
    return d[key]
def second_unit_text(k,wav,a,b):
    """What the SECOND model writes for the sound unit a..b (the text unit_text returns for a short unit in which the decode found a word), cached under the unit bounds with the other unit texts ('fc:'); None when the second
    model is not there or fails.  The formula and letter-opener tests ask both readers (Round 26: in a noisy recording Whisper wrote 'idh ilahun rahmani r-rahim' for a basmala that the second model wrote word for word)."""
    from quran_engine.core import ear2 as _E2
    if not _E2.available(): return None
    import json as _j,os as _os
    fn=f'{_CROOT}/whisper_u1{_WSFX}/{k}.json'; d=_UCACHE.get(k)
    if d is None: d=_j.load(open(fn)) if _os.path.exists(fn) else {}; _UCACHE[k]=d
    fk=f"fc:{a:.2f}-{b:.2f}"
    if fk not in d:
        from quran_engine.core import analyze_video as AV
        try:
            seg,sr=AV.read_window(wav,a-0.3,b+0.3,mono=True); d[fk]=_E2.read_text(seg) if len(seg)>=int(0.4*sr) else ''
        except Exception: return None
        _dump_unit_cache(fn,d)
    return _E2.engine_spelling(d[fk]) if d.get(fk) else None
def pass_S(an,words,diag,k,wav,min_dur=1.0,min_side=0.25,ratio=0.7):
    """Split a long word that is sung twice across a pause.  The decoder joins the end of one pass and the start of the next into ONE long word
    when a clause is repeated.  A long decoded word (>=1 s) with a pause (>=0.2 s) inside it is split when Whisper, run separately on the sound
    unit left of the pause AND the unit right of it, hears that same word at the END of the left unit and at the START of the right unit."""
    import difflib; from quran_engine.core import fuzzy as FZ
    vf=an['vf']; units=vf.units(0.25); out=list(words); from quran_engine.core import probe as PB
    def match(wl,txt,tail):
        q=[int(t) for t in FZ.letters_of_text(txt.split())]
        q=q[-(len(wl)+3):] if tail else q[:len(wl)+3]
        sm=difflib.SequenceMatcher(None,wl,q,autojunk=False); return sum(b.size for b in sm.get_matching_blocks())/max(1,len(wl))
    for w in list(out):
        if WORDS[w['g']][0]<=0 or w.get('src','q') not in ('q','B') or w['end']-w['start']<min_dur: continue
        pz=[q_ for q_ in vf.pauses if q_['dur']>=0.2 and q_['t0']-w['start']>=min_side and w['end']-q_['t1']>=min_side]
        if not pz: continue
        pz=max(pz,key=lambda q_:q_['dur'])
        L=[u for u in units if u[0]<pz['t0']<=u[1]+0.05]; Rr=[u for u in units if u[0]-0.05<=pz['t1']<u[1]]
        if not L or not Rr: continue
        L=L[-1]; Rr=Rr[0]
        if L[1]-L[0]<G_S_MIN or Rr[1]-Rr[0]<G_S_MIN: continue
        wl=[int(t) for t in PB.word_letters(w['g'])]
        if len(wl)<4: continue
        if match(wl,unit_text(k,wav,*L),True)>=ratio and match(wl,unit_text(k,wav,*Rr),False)>=ratio:
            nw=dict(w,start=pz['t1'],src='U'); w['end']=pz['t0']; out.append(nw)
            diag.append(dict(p='S',unit=(round(L[0],2),round(Rr[1],2)),added=[('split',[WORDS[w['g']][:3]])],removed=[],whisper=''))
    return sorted(out,key=lambda x:x['start'])
G_S_MIN=0.8

def pass_O(an,words,diag,k,wav,ratio=0.75,min_dur=0.4,max_gap=1.2,maxw=3):
    """Orphan units.  A short sound unit (0.4-2 s) with no word in it, right before (or after) a decoded word, whose Whisper text matches the
    1-3 words that PRECEDE (follow) that word in the Quran: the clause head (tail) that the decoder dropped, typical for a repeated clause whose
    first word is sung alone before a pause.  Needs >=4 letters matched at >=ratio; words are spread over the unit by letter count."""
    import difflib; from quran_engine.core import fuzzy as FZ,probe as PB
    vf=an['vf']; out=sorted(words,key=lambda x:x['start']); real=[w for w in out if WORDS[w['g']][0]>0]
    def score(cand,txt):
        wl=[int(t) for g in cand for t in PB.word_letters(g)]; q=[int(t) for t in FZ.letters_of_text(txt.split())]
        sm=difflib.SequenceMatcher(None,wl,q,autojunk=False); m=sum(b.size for b in sm.get_matching_blocks()); return m/max(1,len(wl)),m,len(q)
    for (u0,u1) in vf.units(0.25):
        if u1-u0<min_dur or u1-u0>2.0: continue
        if any(w['start']<u1-0.1 and w['end']>u0+0.1 for w in out): continue                    # any word overlapping the unit: not an orphan
        nxt=sorted([w for w in real if w['start']>=u1-0.05],key=lambda w:w['start']); prv=sorted([w for w in real if w['end']<=u0+0.05],key=lambda w:w['end'])
        txt=unit_text(k,wav,u0,u1); nq=len(FZ.letters_of_text(txt.split()))
        if nq<4: continue
        best=None
        if nxt and nxt[0]['start']-u1<=max_gap:
            g0=nxt[0]['g']
            for n in range(1,maxw+1):
                cand=list(range(g0-n,g0))
                if g0-n<0 or WORDS[cand[0]][0]!=WORDS[g0][0]: continue
                r,m,_=score(cand,txt)
                if r>=ratio and m>=4 and abs(m-nq)<=max(2,0.35*nq) and (best is None or (r,n)>(best[0],best[1])): best=(r,n,cand,'head')
        if best is None and prv and u0-prv[-1]['end']<=max_gap:
            g0=prv[-1]['g']
            for n in range(1,maxw+1):
                cand=list(range(g0+1,g0+1+n))
                if g0+n>=len(WORDS) or WORDS[cand[-1]][0]!=WORDS[g0][0]: continue
                r,m,_=score(cand,txt)
                if r>=ratio and m>=4 and abs(m-nq)<=max(2,0.35*nq) and (best is None or (r,n)>(best[0],best[1])): best=(r,n,cand,'tail')
        if best is None: continue
        r,n,cand,side=best; L=[max(1,len(PB.word_letters(g))) for g in cand]; tot=sum(L); t=u0; ws=[]
        if (u1-u0)<0.12*len(cand): continue
        for g,l in zip(cand,L):
            d=(u1-u0)*l/tot; ws.append(dict(g=g,start=round(t,3),end=round(t+d-0.02,3),src='U')); t+=d
        out.extend(ws); diag.append(dict(p='O',unit=(round(u0,2),round(u1,2)),added=[(side,[WORDS[g][:3] for g in cand])],removed=[],whisper=txt[:60],ratio=round(r,2)))
    return sorted(out,key=lambda x:x['start'])
R_GATE=dict(min_room=0.45,ratio=0.5,min_m=2,z=1.5,min_unit=1.0)
def pass_R(an,lp,words,diag,k,wav,G=None,dry=False):
    """Room recovery.  A clause edge word that Whisper hears only GARBLED (so the coverage gate of pass U drops it) is still recoverable when three
    independent things agree: (1) there is unexplained voiced room (>=0.45 s) between the unit edge and the first/last output word,
    (2) the Whisper text of the unit has leftover letters beyond the matched words that resemble the Quran word that continues the clause
    (LCS ratio >= 0.5, >=2 letters), (3) the CTC probe finds that word's letters in the room (z >= 1.5 against random Quran letter sequences)."""
    import difflib; from quran_engine.core import fuzzy as FZ,probe as PB
    G=G or R_GATE; vf=an['vf']; out=sorted(words,key=lambda x:x['start']); rows=[]
    real=lambda: sorted([w for w in out if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    def kpos(q,wl,first):
        ks=[tuple(wl[i:i+3]) for i in range(len(wl)-2)]; ks=ks if first else ks[::-1]
        for km in ks:
            for i in (range(len(q)-2) if first else range(len(q)-3,-1,-1)):
                if tuple(q[i:i+3])==km: return i if first else i+3
        return None
    for (u0,u1) in vf.units(0.25):
        if u1-u0<G['min_unit']: continue
        ins=[w for w in real() if w['start']<u1-0.05 and w['end']>u0+0.05]
        if not ins: continue
        txt=None
        for side in ('head','tail'):
            seq=ins if side=='head' else ins[::-1]; w=seq[0]; room=(w['start']-u0) if side=='head' else (u1-w['end'])
            if room<G['min_room']: continue
            g=w['g']-1 if side=='head' else w['g']+1
            if g<0 or g>=len(WORDS) or WORDS[g][0]!=WORDS[w['g']][0] or any(x['g']==g and x['start']<u1 and x['end']>u0 for x in ins): continue
            wl=[int(t) for t in PB.word_letters(g)]
            if len(wl)<3: continue
            t0,t1=(u0,w['start']) if side=='head' else (w['end'],u1)
            z=PB.probe(lp,t0,t1,[g],m=40)['z']
            if not dry and z<G['z']: continue          # gate (3) first: it does not depend on the text, and a word the sound does not hold can be added by no reading (Round 25: most of pass R's Whisper readings could change nothing)
            if txt is None:          # WHISPER's reading of the unit, only for a unit with a room to recover: this pass is built on what Whisper hears GARBLED (the second model's fuller transcript completes the clause and a room would be filled with one word where pass H places several), and its call is not paid for units without a room
                _NO_FC[0]=True
                try: txt=unit_text(k,wav,u0,u1)
                finally: _NO_FC[0]=False
                q=[int(t) for t in FZ.letters_of_text(txt.split())]
            if len(q)<6: continue
            skipped=0; p=None
            for x in seq[:4]:                                   # first following word with >=3 letters locates the matched part in the Whisper letters
                xl=[int(t) for t in PB.word_letters(x['g'])]
                if len(xl)>=3:
                    p=kpos(q,xl,side=='head')
                    if p is not None: break
                skipped+=len(xl)
            if p is None: continue
            left=q[:max(0,p-skipped)] if side=='head' else q[p+skipped:]
            if len(left)<2: continue
            sm=difflib.SequenceMatcher(None,wl,left,autojunk=False); m=sum(b.size for b in sm.get_matching_blocks()); ratio=m/max(1,min(len(wl),len(left)+1))
            row=dict(video=k[:8],side=side,g=g,word=WORDS[g][1:3],room=round(room,2),ratio=round(ratio,2),m=m,z=round(float(z),1),t=(round(t0,2),round(t1,2)),whisper=txt[:70])
            rows.append(row)
            if dry or ratio<G['ratio'] or m<G['min_m'] or z<G['z']: continue
            d=(t1-t0)-0.02; out.append(dict(g=g,start=round(t0+0.02,3),end=round(t1-0.02,3),src='U'))
            diag.append(dict(p='R',unit=(round(u0,2),round(u1,2)),added=[(side,[WORDS[g][:3]])],removed=[],whisper=txt[:60],ratio=row['ratio'],z=row['z']))
            ins=[x for x in real() if x['start']<u1-0.05 and x['end']>u0+0.05]
    return rows if dry else sorted(out,key=lambda x:x['start'])
K_GATE=dict(max_skip=3,min_per_word=0.12,min_z=-2.0,pause=0.2)
def pass_K(an,lp,words,diag,k,wav,G=None,dry=False):
    """No silent skips.  Two consecutive output words (in time) that are NOT consecutive in the Quran (1-3 Quran words missing between them, same surah)
    mean that the clause was recited without those words only if the reciter jumped, and a jump inside a clause comes with a pause.  So the missing words
    are inserted when (1) no pause >=0.2 s lies between the two words, (2) the sound between them can hold every word (>=0.12 s each; when the first word's
    end is not decoded - pass B/W/E words, which stretch to the next word - the room is counted from its START and shared by letter count), and
    (3) the CTC probe does not contradict the missing words in their slot (z >= -2)."""
    from quran_engine.core import probe as PB
    G=G or K_GATE; vf=an['vf']; out=sorted(words,key=lambda x:x['start']); rows=[]
    i=0
    while i<len(out)-1:
        a=next((w for w in out[i:i+1] if WORDS[w['g']][0]>0),None)
        if a is None: i+=1; continue
        j=i+1
        while j<len(out) and WORDS[out[j]['g']][0]<=0: j+=1
        if j>=len(out): break
        b=out[j]; d=b['g']-a['g']
        if 2<=d<=G['max_skip']+1 and b['start']>=a['start'] and all(WORDS[g][0]==WORDS[a['g']][0] for g in range(a['g'],b['g']+1)):
            miss=list(range(a['g']+1,b['g'])); decoded_end=a.get('src','q') in ('q',)
            t0=a['end'] if decoded_end else a['start']; t1=b['start']
            ls=[max(1,len(PB.word_letters(g))) for g in ([] if decoded_end else [a['g']])+miss]; tot=sum(ls)
            ps=vf.pauses_in(t0+0.05,t1-0.02,G['pause'])
            room=t1-t0; ok=(not ps) and room>=G['min_per_word']*len(ls) and all(room*l/tot>=G['min_per_word'] for l in ls)
            z=None
            if ok:
                # slot of the missing words
                tt=t0; slots=[]
                for g,l in zip(([] if decoded_end else [a['g']])+miss,ls): slots.append((g,tt,tt+room*l/tot)); tt+=room*l/tot
                ms=[x for x in slots if x[0] in miss]; z=PB.probe(lp,ms[0][1],ms[-1][2],miss,m=40)['z']; ok=z>=G['min_z']
            rows.append(dict(video=k[:8],a=WORDS[a['g']][1:3],b=WORDS[b['g']][1:3],miss=[WORDS[g][1:3] for g in miss],room=round(room,2),pause=bool(ps),z=None if z is None else round(float(z),1),ok=bool(ok)))
            if ok and not dry:
                new=[]
                for g,t_a,t_b in slots:
                    if g==a['g']: a['end']=round(t_b-0.02,3)
                    else: new.append(dict(g=g,start=round(t_a+0.02,3),end=round(t_b-0.02,3),src='U'))
                out.extend(new); out.sort(key=lambda x:x['start'])
                diag.append(dict(p='K',unit=(round(t0,2),round(t1,2)),added=[('skip',[WORDS[g][:3] for g in miss])],removed=[],whisper='',z=round(float(z),1)))
                i=out.index(a)+1+len(new)-0; continue
        i=j if j>i else i+1
    return rows if dry else sorted(out,key=lambda x:x['start'])
U_GATE=dict(min_hits=8,min_frac=0.5,strong_hits=12,strong_frac=0.4,maxhead=4,maxtail=3,min_room=0.12,word_dur=0.6,orphan_gap=1.2,min_unit=1.0,probe_z=1.5,max_rate=14.0,pad=0.1,hold=0.6,one_letter_p=0.3,donor_drop=1.0,edge_touch=0.15,edge_room=0.12,edge_word=0.6,dup_gap=float(_os.environ.get('QURAN_DUP_GAP','0.45')))
import itertools as _it
_UC=_it.count(1)
def _u_take(out,donor,side,new,dn):
    """pass U adds words next to a decoded neighbour and may take time from it (the neighbour's new interval `dn`).  The new words carry a tag and the neighbour a record of what it gave up, so that
    `give_back` can return the time when the words are gone at the end (a later pass merged / removed them: the neighbour must not stay short of the sound it really has)"""
    tag=next(_UC)
    for g,s_,e_ in new: out.append(dict(g=g,start=s_,end=e_,src='U',u_tag=tag))
    if dn is not None:
        donor.setdefault('u_rec',[]).append(dict(tag=tag,side=side,old=(donor['start'],donor['end']),new=tuple(dn)))
        donor['start'],donor['end']=dn
def give_back(words):
    """the time a pass-U word took from its neighbour returns to the neighbour when that word is no longer in the output (merged into another word by pass M, dropped by F / Q / T / N): the neighbour's start (head word)
    / end (tail word) goes back to what the decode had, as far as the words around it (of any kind) leave room"""
    live={w.get('u_tag') for w in words if w.get('u_tag')}
    anyw=sorted(words,key=lambda w:w['start']); real=[w for w in anyw if WORDS[w['g']][0]>0]
    for w in real:
        for rec in w.pop('u_rec',[]):
            if rec['tag'] in live: continue
            if rec['side']=='head' and abs(w['start']-rec['new'][0])<1e-3:
                lo=max([x['end'] for x in anyw if x is not w and x['end']<=w['start']+1e-6]+[0.0])
                if rec['old'][0]<w['start']: w['start']=max(rec['old'][0],lo)
                w['start']=min(w['start'],w['end']-0.06)
            elif rec['side']=='tail' and abs(w['end']-rec['new'][1])<1e-3:
                hi=min([x['start'] for x in anyw if x is not w and x['start']>=w['end']-1e-6]+[1e9])
                if rec['old'][1]>w['end']: w['end']=min(rec['old'][1],hi)
                w['end']=max(w['end'],w['start']+0.06)
    return words
def pass_U(an,lp,words,diag,k,wav,G=None):
    """Unit completion.  Every sound unit is transcribed on its own; the text is mapped to a Quran run next to the words decoded in the unit.
    * a run that continues BEFORE the first decoded word / AFTER the last one gives the missing head / tail words (the pattern: a clause sung at
      the end of one pass and again at the start of the next, where each pass lost its edge word);
    * words in the unit that were added by other passes (not decoded) but lie outside the run are removed (overshoot).
    The added words are PLACED by a CTC letter alignment together with the decoded neighbour (`joint`), and are kept only when their own letters are found in the sound they get; at most maxhead/maxtail words."""
    from quran_engine.core import fuzzy as FZ,probe as PB
    G=G or U_GATE; vf=an['vf']; out=list(words); dur=an['dur']
    why=[]          # why the last joint() failed: 'weak' = the letter evidence / alignment did not settle it (the glued placement may still stand), 'other' = it is impossible (a neighbour that loses its sound, no time)
    def joint(side,new,donor,t_lo,t_hi,padded=True):
        """Where the words that the transcript adds at the edge of a unit really are.  The decoded neighbour (`donor`: the first / last decoded word of the run) and the new words are laid over the unit's sound TOGETHER by a monotone CTC
        letter alignment (window t_lo..t_hi: the unit's start .. the donor's end, or the donor's start .. the unit's end): a held or stretched neighbour gives up the time its own letters do not use, while a word that the transcript knows
        from a fragment at the edge of the NEXT unit, or a word repeated after a pause, finds no letters here.  Word times follow the letters (start = its first letter, end = its last letter + 0.06 s, never past the next word's start).
        Accepted when the new words alone are found in their aligned span (z >= probe_z against random Quran letter strings, like pass R's gate; a single letter: its posterior >= one_letter_p), the decoded neighbour keeps its own evidence (its z in the new span is at most donor_drop below its z in the old one), and a group of 4 or more letters is spoken at a human rate (<= max_rate letters / s: a word squeezed into a
        fraction of a second is not there; a held word may leave a long gap before the next).  Returns ([(g,start,end)] of the new words, (start,end) of the donor) or None."""
        why[:]=['other']; gs=new+[donor['g']] if side=='head' else [donor['g']]+new
        r=PB.probe(lp,t_lo-(G['pad'] if side=='head' and padded else 0.0),t_hi+(G['pad'] if side=='tail' and padded else 0.0),gs,m=40); tm=r['times']          # the unit's edge comes from the energy: a letter's spike may lie a few frames outside it
        if len(tm)!=r['n']: return None
        nl=[len(PB.letters_of([g])) for g in gs]; i=0; ft=[]; lt=[]
        for c in nl: ft.append(float(tm[i])); lt.append(float(tm[i+c-1])); i+=c
        end=lambda j: (ft[j+1] if ft[j+1]-lt[j]<=G['hold'] else lt[j]+0.06) if j+1<len(gs) else lt[j]+0.06          # a word ends where the next one starts (a held syllable belongs to the word it is held in) unless a real gap of > hold s lies between: then 0.06 s after its last letter
        if side=='head': t=[(g,ft[j],end(j)) for j,g in enumerate(new)]; dn=(ft[-1],donor['end'])
        else: t=[(g,ft[j+1],min(t_hi,end(j+1))) for j,g in enumerate(new)]; dn=(donor['start'],min(donor['end'],ft[1]) if donor['end']>donor['start'] else end(0))          # the decoded neighbour keeps its held end up to the start of the next word
        nn,nd=len(PB.letters_of(new)),len(PB.letters_of([donor['g']]))
        if dn[1]-dn[0]<=0 or any(e_<=s_ for _,s_,e_ in t): return None          # (a letter found in the pad beyond the unit's end leaves a word without time)
        if (nd>=4 and nd/(dn[1]-dn[0])>G['max_rate']) or (nn>=4 and nn/(t[-1][2]-t[0][1])>G['max_rate']): return None          # (the span of a word of 2-3 letters is the 0.1 s between two spikes: no rate to test)
        if nn<2:          # one letter ('Sad', 'Qaf', 'Nun'): no likelihood ratio, the letter's own posterior at its aligned frame must be clear
            fr=int(round(t[0][1]/0.02))
            if float(np.exp(lp[max(0,fr-1):fr+2,int(PB.letters_of(new)[0])].max()))<G['one_letter_p']: why[:]=['weak']; return None
        elif PB.probe(lp,t[0][1],t[-1][2],new,m=40)['z']<G['probe_z']: why[:]=['weak']; return None
        if PB.probe(lp,dn[0],dn[1],[donor['g']],m=20)['z']<PB.probe(lp,donor['start'],donor['end'],[donor['g']],m=20)['z']-G['donor_drop']: return None          # the neighbour must keep its own sound
        return t,dn
    def glue(side,new,donor,u0,u1):
        """The words sit in the room between the unit's edge and the decoded neighbour, one after the other from the neighbour outwards (at most word_dur s each; a neighbour with no room gives up to 45 % of its time).  No letter evidence: for a candidate that
        the transcript vouches for and the alignment cannot confirm in degraded sound (noise, reverberation, a slowed recitation: the weak z is the sound, not the word).  Not for a group of 4+ letters squeezed into the room (> max_rate letters / s).
        Returns ([(g,start,end)], (start,end) of the neighbour) or None."""
        room=(donor['start']-u0) if side=='head' else (u1-donor['end']); steal=0.0; span=donor['end']-donor['start']
        if room<G['min_room']*len(new):
            steal=min(0.45*span,G['min_room']*len(new)-room+0.05)
            if span-steal>=0.15: room+=steal
            else: steal=0.0
        if room<G['min_room']*len(new): return None
        nn=len(PB.letters_of(new))
        if nn>=4 and nn/room>G['max_rate']: return None
        d=min(G['word_dur'],max(0.12,room/len(new))); res=[]
        if side=='head':
            t=donor['start']+steal; dn=(t,donor['end'])
            for g in reversed(new): res.append((g,max(u0,t-d),t)); t=max(u0,t-d)
            return res[::-1],dn
        t=donor['end']-steal; dn=(donor['start'],t)
        for g in new: res.append((g,t,min(u1,t+d))); t=min(u1,t+d)
        return res,dn
    units_=vf.units(0.25)
    def orphan_next_to(side,u0,u1):
        """A short sound unit with no word (0.4-2 s) right before (head) / after (tail) this unit is pass O's: the words that belong to it are placed there from its own text, not glued to this unit's neighbour"""
        i=[q for q,(a_,b_) in enumerate(units_) if abs(a_-u0)<1e-6 and abs(b_-u1)<1e-6]
        if not i: return False
        q=i[0]+(-1 if side=='head' else 1)
        if not 0<=q<len(units_): return False
        a_,b_=units_[q]; gap=(u0-b_) if side=='head' else (a_-u1)
        return gap<=G['orphan_gap'] and 0.4<=b_-a_<=2.0 and not any(w['start']<b_-0.1 and w['end']>a_+0.1 for w in out)
    def edge_words(side,new,donor,u0,u1):
        """A unit that touches the START / END of the audio may end in a word that the clip cut in half: the sound left is too short for the letter alignment to find its letters (a word started 0.3 s before the end of the audio),
        the transcript is the only witness.  The new words then share the sound between the decoded neighbour and the cut (>= edge_room s each, at most edge_word s each: exact beginnings, a started word is shown).  Returns [(g,start,end)] or None."""
        if side=='head':
            if u0>G['edge_touch']: return None
            room=donor['start']-u0
        else:
            if u1<dur-G['edge_touch']: return None
            room=u1-donor['end']
        if room<G['edge_room']*len(new): return None
        if len(new)>1: return None          # only ONE word is cut in half by a clip: several words in a room that the sound does not hold are not a cut word
        d=min(G['edge_word'],max(G['edge_room'],room/len(new))); res=[]
        if side=='head':
            t=donor['start']
            for g in reversed(new): res.append((g,max(u0,t-d),t)); t=max(u0,t-d)
            return res[::-1]
        t=donor['end']
        for g in new: res.append((g,t,min(u1,t+d))); t=min(u1,t+d)
        return res
    for (u0,u1) in vf.units(0.25):
        if u1-u0<G['min_unit']: continue
        inside=[w for w in out if WORDS[w['g']][0]>0 and u0-0.05<=(w['start']+w['end'])/2<=u1+0.05]
        dec=[w for w in inside if w.get('src','q') in ('q','B')]
        if len(dec)<1: continue
        txt=unit_text(k,wav,u0,u1); q=FZ.letters_of_text(txt.split())
        if len(q)<8: continue
        sur=collections_Counter([WORDS[w['g']][0] for w in dec]).most_common(1)[0][0]; gs=[w['g'] for w in dec if WORDS[w['g']][0]==sur]
        v0=VERSE_START[(sur,1)]; vN=VERSE_START[(sur,len(Q[str(sur)]['verses']))]+len(Q[str(sur)]['verses'][-1]['words'])-1
        gl=max(v0,min(gs)-8); gh=min(vN,max(gs)+8)
        runs=FZ.whisper_runs_cov(txt.split(),gl,gh,min_hits=4)
        best=None
        for r0,r1,n,cv in runs:
            strong=(n>=G['min_hits'] and n/max(1,len(q)-2)>=G['min_frac']) or (n>=G['strong_hits'] and n/max(1,len(q)-2)>=G['strong_frac'])
            ov=len({g for g in gs if r0<=g<=r1})
            if ov<2 and not (ov==1 and strong and n>=12): continue      # anchored on >=2 decoded words (1 suffices for a strong run of >=12 matched letters)
            if not strong:                                       # a weak (garbled) run may still extend the decoded words if the extension words are themselves well matched
                dmin=min(g for g in gs if r0<=g<=r1); dmax=max(g for g in gs if r0<=g<=r1)
                r0=max(r0,dmin) if any(cv.get(g,0)<0.6 for g in range(r0,dmin)) else r0
                r1=min(r1,dmax) if any(cv.get(g,0)<0.6 for g in range(dmax+1,r1+1)) else r1
                if n<4 or (r0==dmin and r1==dmax): continue
            if best is None or ov>best[0]: best=(ov,r0,r1,n)
        if best is None: continue
        _,r0,r1,n=best; inrun=[w for w in dec if r0<=w['g']<=r1]
        d0=min(w['g'] for w in inrun); d1=max(w['g'] for w in inrun)
        first=min((w for w in inrun if w['g']==d0),key=lambda w:w['start']); last=max((w for w in inrun if w['g']==d1),key=lambda w:w['end'])
        present={w['g'] for w in inside}
        # a word that straddles the unit edge (decoded across a short pause) is not missing: skip heads/tails that already exist at the edge
        dg=G.get('dup_gap',0.25)          # a decoded occurrence of the same word within this distance of the unit edge is the SAME occurrence (a dip shorter than PAUSE_MIN=0.45 s is not a pause), not a repeat after a pause
        edge_head={w['g'] for w in out if WORDS[w['g']][0]>0 and w['end']>u0-dg and w['start']<u0+0.45}
        edge_tail={w['g'] for w in out if WORDS[w['g']][0]>0 and w['end']>u1-0.45 and w['start']<u1+dg}
        present_head=present|edge_head; present_tail=present|edge_tail
        added=[]
        head=[g for g in range(max(r0,d0-G['maxhead']),d0) if g not in present_head]
        if r0<d0 and head and len(head)==d0-max(r0,d0-G['maxhead']) and run_words(head[0],len(head)) is not None:
            lo=min(u0,first['start']); pw=[w['end'] for w in out if w is not first and WORDS[w['g']][:2]==WORDS[first['g']][:2] and w['g']<head[0] and u0-0.05<=w['start'] and w['end']<=first['start']+0.05]
            if pw: lo=max(lo,max(pw))          # the earlier words of the same verse that already stand between the unit's edge and the neighbour are not moved over: the new words go into what is left (a stray of another verse there is the new words' to overlap, pass N decides)
            why[:]=['weak']; j=joint('head',head,first,lo,first['end'],padded=not pw) if first['end']-lo>0.2 else None          # (the window holds the neighbour and what is left of the room: the neighbour may give up time)
            if j:
                _u_take(out,first,'head',j[0],j[1]); added.append(('head',head))
            else:
                gl=glue('head',head,first,u0,u1) if why==['weak'] and not orphan_next_to('head',u0,u1) else None
                if gl:
                    _u_take(out,first,'head',gl[0],gl[1]); added.append(('head',head))
                else:
                    ed=edge_words('head',head,first,u0,u1)
                    if ed:
                        for g,s_,e_ in ed: out.append(dict(g=g,start=s_,end=e_,src='U'))
                        added.append(('head',head))
        tail=[g for g in range(d1+1,min(r1,d1+G['maxtail'])+1) if g not in present_tail]
        if r1>d1 and tail and len(tail)==min(r1,d1+G['maxtail'])-d1 and run_words(tail[0],len(tail)) is not None:
            hi=u1; nw=[w['start'] for w in out if w is not last and WORDS[w['g']][:2]==WORDS[last['g']][:2] and w['g']>tail[-1] and w['start']>=last['end']-0.05 and w['end']<=u1+0.05]
            if nw: hi=min(hi,min(nw))
            why[:]=['weak']; j=joint('tail',tail,last,last['start'],hi,padded=not nw) if hi-last['start']>0.2 else None
            if j:
                _u_take(out,last,'tail',j[0],j[1]); added.append(('tail',tail))
            else:
                gl=glue('tail',tail,last,u0,u1) if why==['weak'] and not orphan_next_to('tail',u0,u1) else None
                if gl:
                    _u_take(out,last,'tail',gl[0],gl[1]); added.append(('tail',tail))
                else:
                    ed=edge_words('tail',tail,last,u0,u1)
                    if ed:
                        for g,s_,e_ in ed: out.append(dict(g=g,start=s_,end=e_,src='U'))
                        added.append(('tail',tail))
        # overshoot: words added by other passes (not decoded) that lie outside the heard run
        drop=[w for w in inside if w.get('src','q') in ('W','E','D') and not (r0<=w['g']<=r1) and WORDS[w['g']][0]==sur and w['g']-r1<=4 and r0-w['g']<=4]
        for w in drop:
            if w in out: out.remove(w)
        if added or drop: diag.append(dict(p='U',unit=(round(u0,2),round(u1,2)),run=(WORDS[r0][:3],WORDS[r1][:3],n),added=[(sd,[WORDS[g][:3] for g in gl_]) for sd,gl_ in added],removed=[WORDS[w['g']][:3] for w in drop],whisper=txt[:60]))
    return sorted(out,key=lambda w:w['start'])
# ---------------------------------------------------------------- pass G: unexplained sung stretch, by RELATIVE evidence
G_FILL=dict(min_piece=1.5,z=5.0,z_rep=6.5,prune_z=1.0,ext_z=3.0,max_ext=2,grid_z=2.5,min_n=6,rate_min=1.0,rate_max=14.0,maxlen=8,m=32,min_sub=1.2)
def pass_G(an,lp,words,diag,k,G=None,dry=False):
    """A sound stretch that no word covers (>= 1.5 s) next to decoded words.  Candidates = the runs pass B uses (1-8 words continuing the previous word, restarting before it, or ending at / just after
    the next one); windows = the whole stretch and its prefixes up to every internal pause (the recitation may fill only the first part of it).
    Pass B's gate is ABSOLUTE (mean log-prob per letter >= -2.8, stricter in long windows) - sung / held recitation scores -3..-5 per letter and is lost, although the right words stand 5-8 sd above random
    Quran text of the same length in the same window (sequence-level CTC likelihood over all alignments, ctcll.py).  So the candidates are scored RELATIVELY and accepted when
      * z >= 5   and the run is exactly the CONTINUATION of the previous word (first = prev+1) or the LEAD-IN of the next one (last = next-1)           (structure anchors it)
      * z >= 6.5 and the run is a REPEAT of the opening of the next chain (ends at next .. next+3, starts at or before next): the reciter sang the phrase before continuing;
    and the words are not decoded right before / after it (no duplicate)."""
    from quran_engine.core import ctcll as CL
    G=G or G_FILL; vf=an['vf']; out=sorted(words,key=lambda w:w['start']); rows=[]
    lpfull=an.get('lpraw',lp); ear=an.get('ear')
    for it in range(4):
        cov=covered(out); pieces=free_pieces(vf.units(0.25),cov,G['min_piece']); added=False
        for (a,b) in pieces:
            prev=sorted([w for w in out if w['end']<=a+0.5 and WORDS[w['g']][0]>0],key=lambda w:w['end']); nxt=sorted([w for w in out if w['start']>=b-0.5 and WORDS[w['g']][0]>0],key=lambda w:w['start'])      # by time: `out` grows as this pass adds words
            pg=prev[-1]['g'] if prev else None; ng=nxt[0]['g'] if nxt else None
            starts=set(); anc=[]
            if pg is not None: starts|=set(range(pg-7,pg+2)); anc.append(pg+1)
            if ng is not None: starts|=set(range(ng-8,ng+3)); anc.append(ng-1)
            if not starts: continue
            def eval_windows(wins_):
                best_=None; zwhole=None
                for (wa,wb) in wins_:
                    f0=max(0,int((wa-0.1)/FR)); lpw=lpfull[f0:min(len(lpfull),int((wb+0.1)/FR)+1)]; T=len(lpw)*FR
                    if len(lpw)<10: continue
                    cands=[]; by2_={}
                    for s0 in sorted(starts):
                        for Ln in range(1,G['maxlen']+1):
                            ws=run_words(s0,Ln)
                            if ws is None: break
                            cont=pg is not None and ws[0]==pg+1; lead=ng is not None and ws[-1]==ng-1; rep=ng is not None and ws[0]<=ng<=ws[-1]<=ng+1
                            kind='cont' if cont else ('lead' if lead else ('repeat' if rep else None))
                            if kind is None: continue                  # only structurally anchored candidates are scored at all
                            toks,cnt=run_tokens(ws)
                            if 3<=len(toks)<=int(22*T)+3: cands.append((ws,toks,kind))
                    if not cands: continue
                    lls=CL.ll_batch(lpw,[t for _,t,_ in cands]); nullc={}; zs_=[]
                    for i_,(ws,toks,kind) in enumerate(cands):
                        n=len(toks); nb=max(4,int(round(n/2.0))*2)
                        if nb not in nullc: nullc[nb]=CL.null_stats(lpw,nb,G['m'])
                        mu,sd=nullc[nb]; zs_.append(float((lls[i_]/n-mu)/max(sd,0.05)))
                    # the second ear (ear2.py) is asked when no candidate passes its own bar with the first: its z counts when it is EAR2_PEN higher than the first ear's would have to be (a sung, reverberant stretch the first model hardly hears)
                    l2w=None
                    if ear and not any(z_>=(G['z_rep'] if c_[2]=='repeat' else G['z']) for z_,c_ in zip(zs_,cands)):
                        l2=ear()
                        if l2 is not None: l2w=l2[f0:min(len(l2),int((wb+0.1)/FR)+1)]
                    if l2w is not None and len(l2w)==len(lpw):
                        lls2=CL.ll_batch(l2w,[t for _,t,_ in cands]); null2={}
                        for i_,(ws,toks,kind) in enumerate(cands):
                            n=len(toks); nb=max(4,int(round(n/2.0))*2)
                            if nb not in null2: null2[nb]=CL.null_stats(l2w,nb,G['m'])
                            mu,sd=null2[nb]; z2_=float((lls2[i_]/n-mu)/max(sd,0.05))
                            ws_i=cands[i_][0]; near_p=bool(prev) and wa-prev[-1]['end']<=EAR2_ANCHOR_S; near_n=bool(nxt) and nxt[0]['start']-wb<=EAR2_ANCHOR_S
                            anch=(pg is not None and ws_i[0]==pg+1 and near_p) or (ng is not None and ws_i[-1]==ng-1 and near_n) or (ng is not None and ws_i[0]<=ng<=ws_i[-1]<=ng+1 and near_n)          # the structure that anchors a candidate (the word it continues, the word it leads into, the chain it repeats) must be NEAR the window: a 'continuation' of a word 19 s earlier is no continuation
                            if anch and z2_-EAR2_PEN>zs_[i_]: zs_[i_]=z2_-EAR2_PEN; by2_[i_]=True
                    for i_,(ws,toks,kind) in enumerate(cands):
                        z_=zs_[i_]; need=G['z_rep'] if kind=='repeat' else G['z']
                        if (wa,wb)==wins_[0] and (zwhole is None or z_>zwhole): zwhole=z_
                        c_=dict(z=z_,ws=ws,toks=toks,kind=kind,win=(wa,wb),need=need,ok=z_>=need,by2=bool(by2_.get(i_)))
                        if best_ is None or (c_['ok'],z_)>(best_['ok'],best_['z']): best_=c_          # among the hypotheses that pass their OWN threshold the strongest z wins (z-need would favour the kind with the lower bar)
                return best_,zwhole
            L_=b-a; best_all,zwhole=eval_windows([(a,b)])
            if L_>=G['min_sub']+0.6 and zwhole is not None and zwhole>=G['grid_z']:      # something real inside: look for the part of the stretch it fills (prefix / suffix windows on a 0.5-s grid)
                grid=[round(a+G['min_sub']+0.5*i,2) for i in range(int((L_-G['min_sub'])/0.5)+1) if a+G['min_sub']+0.5*i<=b-0.3]
                b2,_=eval_windows([(a,e) for e in grid]+[(round(b-(e-a),2),b) for e in grid])
                if b2 is not None and (best_all is None or (b2['ok'],b2['z'])>(best_all['ok'],best_all['z'])): best_all=b2
            if best_all is None: continue
            ws=list(best_all['ws']); toks=best_all['toks']; zb=best_all['z']; wa,wb=best_all['win']
            # Edge words are judged by RELATIVE evidence too (the lesson of pass B's absolute gate): an edge word stays when APPENDING its true letters beats appending random Quran letters at the same edge
            # (ctcll.append_z: zapp >= prune_z); an edge word that does not (e.g. the opening of the next verse after a repeat: zapp -0.5) is dropped, and the hypothesis is EXTENDED by its next
            # Quran word(s) as long as the same test is clearly passed (zapp >= ext_z: a sung stretch holds two sibling words 'mutasaddiqin mutasaddiqat' but the best single-run z cannot tell 1 word from 2).
            if not dry:
                f0_=max(0,int((wa-0.1)/FR)); lpsrc_=ear() if best_all.get('by2') else lpfull; lpw_=lpsrc_[f0_:min(len(lpsrc_),int((wb+0.1)/FR)+1)]; kind_=best_all['kind']
                zapp_of=lambda base_ws,add_g,side_: zapp_edge(lpw_,base_ws,add_g,side_)
                while len(ws)>1:
                    z_last=zapp_of(ws[:-1],ws[-1],'tail'); z_first=zapp_of(ws[1:],ws[0],'head')
                    if z_last<G['prune_z'] and z_last<=z_first: ws=ws[:-1]
                    elif z_first<G['prune_z']: ws=ws[1:]
                    else: break
                if kind_!='lead':
                    for _ in range(G['max_ext']):
                        g_=ws[-1]+1
                        if (kind_=='repeat' and ng is not None and g_>ng+1) or g_>=NQ or WORDS[g_][0]!=WORDS[ws[-1]][0] or len(ws)>=G['maxlen']+G['max_ext']: break
                        if len(PB.word_letters(g_))+len(run_tokens(ws)[0])>int(22*(wb-wa))+3: break
                        if zapp_of(ws,g_,'tail')>=G['ext_z']: ws=ws+[g_]
                        else: break
                toks,_=run_tokens(ws)
            rate=len(toks)/max(0.3,wb-wa)
            row=dict(video=k[:8],piece=(round(a,2),round(b,2)),win=(round(wa,2),round(wb,2)),words=[WORDS[g][:3] for g in ws],n=len(toks),z=round(zb,2),kind=best_all['kind'],rate=round(rate,1))
            rows.append(row)
            if dry or zb<best_all['need'] or len(toks)<G['min_n'] or not (G['rate_min']<=rate<=G['rate_max']): continue
            dup=False
            for g in ws:
                if best_all['kind']=='repeat': break              # a repeat is a duplicate by definition; the pause structure decides below
                pv=[w['end'] for w in out if w['g']==g and w['end']<=wa+0.2 and wa-w['end']<8.0]
                if pv and not vf.pauses_in(max(pv)-0.1,wa+0.25,0.2): dup=True; break
                nx=[w['start'] for w in out if w['g']==g and w['start']>=wb-0.2 and w['start']-wb<8.0]
                if nx and not vf.pauses_in(wb-0.25,min(nx)+0.1,0.2): dup=True; break
            if dup: continue
            if best_all['kind']=='repeat':                    # the repeat must be separated from the next chain by a pause or a long gap, not touch it
                nstart=nxt[0]['start']
                if nstart-wb<0.3 and not vf.pauses_in(wb-0.1,nstart,0.12): continue
            best=best_run(ear() if best_all.get('by2') else (lp if lpfull is lp else lpfull),wa-0.1,wb+0.1,None,fixed=[(ws,0)],gate_z=-99,gate_s=-99,long_rules=False)
            if not best: continue
            tw=times_from(best)
            if best_all.get('by2'):          # carried by the second ear alone: physically possible? (three words faster than EAR2_MAXRATE letters / s are a long text squeezed over a held stretch)
                nl_=[len(PB.word_letters(g)) for g,_,_ in tw]
                if any(sum(nl_[i:i+3])/max(tw[i+2][2]-tw[i][1],0.05)>EAR2_MAXRATE for i in range(len(tw)-2)): continue
            for g,s_,e_ in tw: out.append(dict(g=g,start=max(s_,wa-0.1),end=max(min(e_,wb+0.1),s_+0.06),src='G'))
            diag.append(dict(p='G',unit=(round(wa,2),round(wb,2)),added=[(best_all['kind'],[WORDS[g][:3] for g in ws])],removed=[],whisper='',z=round(zb,1)))
            out.sort(key=lambda w:w['start']); added=True; break
        if not added: break
    return rows if dry else out
# ---------------------------------------------------------------- pass H: head / tail words lost by the decode, by RELATIVE evidence (edgecomp.py)
def _rank_rivals(cands,lp,pad=0.1):
    """The order in which pass H takes its candidates.  Candidates that want the SAME sound are RIVALS (the tail of one chain and the head of the next chain over the hole between them: after a basmala the tail 1:2:1-3 and the
    head 100:1:1-2 claimed 158.3 - 160.4 s of 'wal-'adiyati dabha'); `dll` cannot rank them - it is a change per added letter measured on each candidate's own window and chain - and took the wrong one (dll 2.1 against -0.0,
    while the whole sound fits the head 95 nats better).  Rivals are ranked by what the SAME sound says: the CTC alignment score of each one's words over the window both cover.  Candidates without a rival keep the order of
    their dll."""
    from quran_engine.core import realign as RA
    ok=[c for c in cands if c.get('ok',True)]; spans=[]
    for c in ok:
        ad=[x for x in c['spot'] if x[0] in c['add']]; spans.append((ad[0][1],ad[-1][2]) if ad else (0.0,0.0))
    grp=list(range(len(ok)))
    def find(i):
        while grp[i]!=i: grp[i]=grp[grp[i]]; i=grp[i]
        return i
    for i in range(len(ok)):
        for j in range(i+1,len(ok)):
            if spans[i][0]<spans[j][1] and spans[j][0]<spans[i][1]: grp[find(i)]=find(j)
    groups={}
    for i in range(len(ok)): groups.setdefault(find(i),[]).append(i)
    key={}
    for idx in groups.values():
        top=max(ok[i]['dll'] for i in idx)
        if len(idx)==1: key[id(ok[idx[0]])]=(-top,0.0); continue
        a=max(0.0,min(spans[i][0] for i in idx)-pad); b=max(spans[i][1] for i in idx)+pad
        w=lp[int(a/FR):int(b/FR)+1]
        for i in idx:
            try: sc=float(RA.align(w,list(ok[i]['add']),lam=1e6)['score'])
            except Exception: sc=-1e9
            key[id(ok[i])]=(-top,-sc)
    rest=[c for c in cands if id(c) not in key]
    return sorted(ok,key=lambda c:key[id(c)])+sorted(rest,key=lambda c:-c['dll'])
def pass_H(an,lp,words,diag,k,dry=False,wav=None):
    """A chain of decoded words lost its first / last Quran word(s) when the CTC likelihood of the chain WITH the extra word(s) is not lower per added letter (dll), the relative
    z rises (dz), the chain itself is well supported, the extra letters get voiced sound of their own and the word is not already decoded next to the chain (edgecomp.py).
    No Whisper involved, so the result does not depend on the Whisper precision/device.  The extension and the edge words of the chain are re-timed together by a Viterbi alignment of the whole group."""
    from quran_engine.core import edgecomp as EC
    lp=an.get('lpraw',lp)           # the formula regions (isti'adha / basmala) are masked in lpq; an edge word right after one must be judged on the real posteriors
    wavp=wav or an.get('wav') or f'{DATA}/audio/{k}.wav'
    ut=(lambda a,b: unit_text(k,wavp,a,b)) if (wav or an.get('wav')) else None          # Whisper's text of a voiced stretch (cached: pass U transcribed it already)
    out=sorted(words,key=lambda w:w['start']); units=an['vf'].units(0.25)
    def escore(side,base_w,add,a,b):
        """E4: Whisper (teacher-forced) log P of the single missing word vs 40 LENGTH-MATCHED random words and vs the filler, on the edge window with the neighbouring chain words as context"""
        if not (wav or an.get('wav')): return None
        import zlib; from quran_engine.core import wscore as WS
        nls=[len(PB.word_letters(g)) for g in add]; cand=' '.join(_im(g) for g in add)
        # STAGED (same decisions as testing everything, a fraction of the cost): the floor and the filler margin are necessary conditions of the rule and need only 2 texts; the 40 random words are scored
        # only for a candidate that passes them
        # the one and the two word extensions of the same edge share the audio window: ONE encoder pass scores both (the Whisper encoder always costs ~1.5 s per call, the texts are cheap)
        g0_,g1_=base_w[0]['g'],base_w[-1]['g']; two=[g0_-2,g0_-1] if side=='head' else [g1_+1,g1_+2]
        both=[' '.join(_im(g) for g in add)]+([' '.join(_im(g) for g in two)] if (len(add)==1 and all(0<=g<len(WORDS) and WORDS[g][0]==WORDS[g0_][0] for g in two)) else [])
        if side=='tail':
            ctxw=base_w[-3:]; ctx=' '.join(_im(w['g']) for w in ctxw); a2=max(0.0,ctxw[0]['start']-0.2)
            sc0=whisper_scores(k,wavp,a2,b,both+[FILLER_TXT_AR],ctx); lt,lf=sc0[0],sc0[-1]
        else:
            fw=base_w[:2]; foll=' '.join(_im(w['g']) for w in fw); a2=max(0.0,a); b2=min(an['dur'],fw[-1]['end']+0.1)
            sc0=whisper_scores(k,wavp,a2,b2,[foll]+[t+' '+foll for t in both+[FILLER_TXT_AR]]); lt,lf=sc0[1]-sc0[0],sc0[-1]-sc0[0]
        if lt<(EC.P['e4_floor'] if len(add)==1 else EC.P['e4_floor2']) or lt-lf<EC.P['e4_filler']: return dict(logp=lt,filler=lf,margin=-99.0,rank=99)      # a two-word sequence sums more token log-probs: its floor is lower (calibration K=2: floor -16 -> recall 56 %, decoys 0/80)
        nul=WS.length_matched_nulls_seq(nls,40,seed=zlib.crc32(k.encode())%100000+add[0],exclude=list(add))
        if side=='tail':
            sc=whisper_scores(k,wavp,a2,b,[cand,FILLER_TXT_AR]+nul,ctx); ln=sc[2:]
        else:
            sc=whisper_scores(k,wavp,a2,b2,[foll]+[t+' '+foll for t in [cand,FILLER_TXT_AR]+nul]); ln=[q-sc[0] for q in sc[3:]]
        mg=lt-max(ln); rk=1+sum(q>lt for q in ln); G=None
        if rk==1:
            # stage 2, the CONTROL that removes the language prior: the same word scored on the time-REVERSED window (same level and spectrum, no phonetic content); G = what the audio adds.  A natural next word
            # that is not recited is still likely under the language model, but the audio adds nothing (bcf28189: G 2.0; true words 18-23; natural non-recited neighbours: 90 % below 7.3)
            if side=='tail':
                r_=whisper_scores(k,wavp,a2,b,[cand],ctx,rev=True); G=lt-r_[0]
            else:
                r_=whisper_scores(k,wavp,a2,b2,[foll,cand+' '+foll],rev=True); G=lt-(r_[1]-r_[0])
        return dict(logp=lt,filler=lf,margin=mg,rank=rk,G=G)
    _n4=[0]; _e4cap=int(int(_os.environ.get('QURAN_E4_MAX','10'))*max(1.0,an['dur']/600.0))          # (per 10 minutes of audio)
    def escore_capped(side,base_w,add,a,b):
        if _n4[0]>=_e4cap: return None                   # bounded cost per video (each scorer call = one Whisper encoder pass); the cap is the safety net, a typical video uses 3-8
        _n4[0]+=1; return escore(side,base_w,add,a,b)
    cands=EC.candidates(lp,out,units,dry=dry,utext=ut,escore=escore_capped if _os.environ.get('QURAN_EDGE_E4','1')=='1' else None)
    if dry: return cands
    if _os.environ.get('QURAN_EDGE_DEBUG')=='1':
        print('H words',[(WORDS[w['g']][:3],round(w['start'],2),round(w['end'],2),w.get('src')) for w in out if 20<w['start']<27],flush=True)
        for r in EC.candidates(lp,out,units,dry=True,utext=ut):
            if r['dll']>-3.5 or 22<r['chain'][0]<23: print('H row',r['side'],r['k'],[WORDS[g][:3] for g in r['add']],r['chain'],'zb',r['zb'],'dz',r['dz'],'dll',r['dll'],'vf',r['vfrac'],r['why'],'win',r['win'],'ze',r['ze'],'spot',[(a_,b_) for g_,a_,b_ in r['added']],flush=True)
    used=[]
    for c in _rank_rivals(cands,lp):
        ad=[x for x in c['spot'] if x[0] in c['add']]; t0,t1=ad[0][1],ad[-1][2]
        _dbg=_os.environ.get('QURAN_EDGE_DEBUG')=='1'
        if _dbg: print('H cand',c['side'],[WORDS[g][:3] for g in c['add']],c['chain'],'ok',c['ok'],c['dll'],c['dz'],flush=True)
        if any(t0<b and t1>a for a,b in used): continue                                  # two edges never claim the same sound
        real=sorted([w for w in out if WORDS[w['g']][0]>0],key=lambda w:w['start'])
        inch=[next((w for w in real if w['g']==g and c['chain'][0]-0.05<=w['start']<=c['chain'][1]+0.05),None) for g in c['base']]
        if any(w is None for w in inch):
            if _dbg: print('  skip: base words not found',c['base'],[ (WORDS[w['g']][:3],round(w['start'],2)) for w in real if w['g'] in c['base']])
            continue
        gh=EC.ghosts(real)          # a one-frame decoder spike is no neighbour: it may not shorten the room of the words that are added (pass T removes it later)
        rest=[w for w in real if all(w is not x for x in inch) and id(w) not in gh]
        nxt=min([w['start'] for w in rest if w['start']>=inch[-1]['start']-0.05]+[1e9]); prv=max([w['end'] for w in rest if w['end']<=inch[0]['end']+0.05]+[0.0])
        new_t={g:(a,max(b,a+0.06)) for g,a,b in c['spot']}
        # keep the order with the neighbours: the last edge word may not run into the next word, the first not into the previous one
        gl=[g for g,_,_ in c['spot']]; a_first=new_t[gl[0]][0]; a_last,b_last=new_t[gl[-1]]
        if b_last>nxt-0.02: b_last=nxt-0.02; new_t[gl[-1]]=(a_last,b_last)
        if a_first<prv+0.0 or b_last-a_last<0.06:
            if _dbg: print('  skip: order',a_first,prv,b_last,a_last)
            continue
        for w in inch:
            a,b=new_t[w['g']]; w['start'],w['end']=a,b
        # a decoded STUB of the added word (<0.3 s, e.g. 0.08 s inside a pause) right next to the extension is the same word badly timed: replace it, do not duplicate it
        for g in c['add']:
            stubs=[w for w in out if w['g']==g and all(w is not x for x in inch) and (new_t[g][0]-1.5<=w['end']<=new_t[g][0]+0.3 if c['side']=='head' else new_t[g][1]-0.3<=w['start']<=new_t[g][1]+1.5) and w['end']-w['start']<0.3]
            for w in stubs: out.remove(w)
        out.extend(dict(g=g,start=new_t[g][0],end=new_t[g][1],src='H') for g in c['add']); used.append((t0,t1)); out.sort(key=lambda w:w['start'])
        diag.append(dict(p='H',unit=tuple(c['win']),added=[(c['side'],[WORDS[g][:3] for g in c['add']])],removed=[],whisper='',z=c['ze'],dz=c['dz'],dll=c['dll'],zapp=round(c['zapp'],2),route=c.get('tier'),vf=round(c['vfrac'],2),e4=({k_:(round(v_,1) if isinstance(v_,float) else v_) for k_,v_ in c['e4'].items()} if c.get('e4') else None)))
    return sorted(out,key=lambda w:w['start'])
# ---------------------------------------------------------------- pass T: word STUBS (a decoded word that has far too little time for its letters)
# ---------------------------------------------------------------- pass X: a word CUT by the clip boundary (clip-edge fragment)
X_FRAG=dict(min_len=0.25,max_len=1.2,touch=0.25,pause=0.15,gap=4.0,T=-12.0,TH=-6.5,F=0.0,N=40,ctxn=3,foll=2,K=3,ZA=3.0,ZB=1.5)      # calibrated by construction (tools/frag_calib.py: 96 cut-off cases): the word must be RANK 1 among N random Quran words scored on the same audio (self-calibrating: no absolute scale, so Whisper precision / device do not matter), >= T (floor), beat the filler; 20 nulls: recall 38 % (57 % at 0.5 s), false accept 1.8 %
FILLER_TXT='\u0648\u0627\u0644\u0645\u0624\u0645\u0646\u064a\u0646'       # Whisper's habitual hallucination on non-speech (outro music, noise), letters only
_SCACHE={}
def whisper_scores(k,wav,a,b,texts,ctx='',rev=False):
    """teacher-forced Whisper log P(text | audio[a,b]) for each text (tools/wscore.py), cached in whisper_scores/<id>.json (device/precision suffix like the other Whisper caches)"""
    import json as _j,os as _os
    fn=f'{_CROOT}/whisper_scores{_WSFX}/{k}.json'; d=_SCACHE.get(k)
    if d is None: d=_j.load(open(fn)) if _os.path.exists(fn) else {}; _SCACHE[k]=d
    pf='R' if rev else ''           # the reversed-audio control is cached under its own keys
    keys=[f"{pf}{a:.2f}-{b:.2f}|{ctx}|{t}" for t in texts]; miss=[t for kx,t in zip(keys,texts) if kx not in d]
    if miss:
        from quran_engine.core import analyze_video as AV,wscore as WS
        seg,sr=AV.read_window(wav,a,b)
        if rev: seg=seg[::-1].copy()
        _t=_t0.time(); sc=WS.score(seg,miss,None,ctx=ctx); marks.reached(); WSTAT['calls']+=1; WSTAT['calls_x']=WSTAT.get('calls_x',0)+1; WSTAT['sec']+=_t0.time()-_t; WSTAT['audio']+=len(seg)/sr
        for t,(lp_,n_) in zip(miss,sc): d[f"{pf}{a:.2f}-{b:.2f}|{ctx}|{t}"]=float(lp_)
        _os.makedirs(_os.path.dirname(fn),exist_ok=True); _j.dump(d,open(fn,'w'),ensure_ascii=False)
    return [d[kx] for kx in keys]
def _frag_ctc_z(lp,ctx_gs,g,side,a,b,K):
    """z (ctcll.append_z: the true letters vs random Quran letters appended at the same edge) of the K intact letters of the cut word: its FIRST K letters after the recited words (tail) / its LAST K letters before them (head),
    on the acoustic log-probs of the audio window [a,b].  None when the word is too short for K letters."""
    from quran_engine.core import ctcll as CL,probe as PB
    L_=[int(t) for t in PB.word_letters(g)]
    if len(L_)<K+1: return None
    base=[int(t) for gg in ctx_gs for t in PB.word_letters(gg)]; f0=max(0,int(a/FR)); f1=min(len(lp),int(b/FR)+1)
    if f1-f0<len(base)+K+2: return None
    return float(CL.append_z(lp[f0:f1],base,L_[:K] if side=='tail' else L_[-K:],side,m=40)[0])
def _im(g):
    s_,a_,i_=WORDS[g]; return Q[str(s_)]['verses'][a_-1]['words'][i_-1]['im']
def pass_X(an,lp,words,diag,k,wav,G=None):
    """A recitation clip is cut in the middle of a word: 0.25-1.2 s of voiced sound that no word explains touches the START / END of the audio, after a pause.  The word is the Quran word that comes right before the first /
    after the last recited word (the sequence continues).  Evidence, from an INDEPENDENT model: (1) Whisper's own reading of the fragment is speech, not its non-speech filler / empty; (2) the teacher-forced Whisper
    score of that word given what was recited (tail) / followed by the following words (head) is >= T and beats the filler hypothesis (tools/wscore.py; thresholds from tools/frag_calib.py).  A fragment that is
    not speech (outro music, noise: Whisper answers 'wal-mu'minin') or that Whisper cannot place stays uncaptioned."""
    import re; from quran_engine.core import fuzzy as FZ
    G=G or X_FRAG; vf=an['vf']; dur=an['dur']; units=vf.units(0.25); out=list(words)
    real=sorted([w for w in out if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    if len(real)<3: return out
    def speechy(a,b):
        t=re.sub(r'[^\u0621-\u064A]','',whisper_text(k,wav,max(0.0,a-0.1),min(dur,b+0.05)))
        return len(t)>=2 and t!=FILLER_TXT
    first,last=real[0],real[-1]
    # ---- tail
    tail=[u for u in units if last['end']+G['pause']<=u[0]<=last['end']+G['gap'] and u[1]>=dur-G['touch'] and G['min_len']<=u[1]-u[0]<=G['max_len']]      # the cut word FOLLOWS the recitation: sound 19 s after the last word (speech after a quoted verse) is not its continuation
    g=last['g']+1
    if tail and g<len(WORDS) and WORDS[g][0]==WORDS[last['g']][0] and not any(w['g']==g and w['start']>=last['end'] for w in out):
        u0,u1=tail[0]
        ctxw=[w for w in real if w['end']<=last['end']+1e-6][-G['ctxn']:]
        if speechy(u0,u1):
            import zlib; from quran_engine.core import wscore as WS
            ctx=' '.join(_im(w['g']) for w in ctxw); a=max(0.0,ctxw[0]['start']-0.2); nul=WS.random_nulls(1,G['N'],seed=zlib.crc32(k.encode())%100000+int(u0*100))
            sc=whisper_scores(k,wav,a,min(dur,u1+0.02),[_im(g),FILLER_TXT_AR]+nul,ctx)
            zc=_frag_ctc_z(lp,[w['g'] for w in ctxw],g,'tail',a,min(dur,u1+0.02),G['K'])         # 2nd, independent signal: the cut word's intact BEGINNING in the acoustic CTC model
            beats=sc[0]-sc[1]>=G['F']; rank1=sc[0]>=G['T'] and sc[0]>max(sc[2:])
            if beats and ((zc is not None and zc>=G['ZA']) or rank1):
                out.append(dict(g=g,start=round(u0,3),end=round(min(dur,u1),3),src='X')); diag.append(dict(p='X',side='tail',word=WORDS[g][:3],unit=(round(u0,2),round(u1,2)),logp=round(sc[0],1),filler=round(sc[1],1),null_max=round(max(sc[2:]),1),ctc_z=None if zc is None else round(zc,1)))
    # ---- head
    # the lead-in region = the voiced sound from the start of the audio to the first word (the cut word is normally followed at once by the next word: no pause needed at this end; a tail needs one, a held
    # vowel at the clip end would look like a new word)
    head=[(u[0],min(u[1],first['start'])) for u in units if u[0]<=G['touch'] and u[1]>first['start']-0.05-1e-9 or (u[0]<=G['touch'] and u[1]<=first['start']-G['pause'])]
    head=[h for h in head if G['min_len']<=h[1]-h[0]<=G['max_len'] and first['start']-h[1]<=G['gap']]
    g=first['g']-1
    if head and g>=0 and WORDS[g][0]==WORDS[first['g']][0] and not any(w['g']==g and w['end']<=first['start'] for w in out):
        u0,u1=head[-1]
        fw=[w for w in real if w['start']>=first['start']-1e-6][:G['foll']]
        if speechy(u0,u1):
            a=max(0.0,u0); b=min(dur,fw[-1]['end']+0.1); foll=' '.join(_im(w['g']) for w in fw)
            # head: the clip keeps only the END of the cut word, so the transcript cannot be required to begin with it; the evidence is how much more probable [candidate + following words] is than [following words]
            sc=whisper_scores(k,wav,a,b,[foll,_im(g)+' '+foll,FILLER_TXT_AR+' '+foll]); lt=sc[1]-sc[0]; lf=sc[2]-sc[0]; nm=None
            zc=_frag_ctc_z(lp,[w['g'] for w in fw],g,'head',a,b,G['K'])                    # 2nd, independent signal: the cut word's intact END in the acoustic CTC model (needs >= K+1 letters)
            if zc is not None and lt-lf>=G['F'] and (zc>=G['ZA'] or (zc>=G['ZB'] and lt>=G['TH'])):
                out.append(dict(g=g,start=round(u0,3),end=round(u1,3),src='X')); diag.append(dict(p='X',side='head',word=WORDS[g][:3],unit=(round(u0,2),round(u1,2)),logp=round(lt,1),filler=round(lf,1),ctc_z=round(zc,1)))
    return sorted(out,key=lambda w:w['start'])
FILLER_TXT_AR='\u0648\u064e\u0627\u0644\u0652\u0645\u064f\u0624\u0652\u0645\u0650\u0646\u0650\u064a\u0646\u064e'
# ---------------------------------------------------------------- pass L: liturgy that follows a recitation (closing formula, supplications) is not a verse
# ---------------------------------------------------------------- pass F: is this group really recited?  (open-set listening + the words before / after)
F_RULE=dict(pause=0.25,unit_pause=0.25,gap=0.8,pad=0.15,min_inner=6,reliab=0.8,P_max=0.5,P_low=0.35,dll_low=2.0,P_excess=0.55,dll_min=3.0,excess=1.8,short=30,ctx_min=5,ctx_dll=2.0,ctx_P=0.75,weak=8,near=1.0,sandwich=3.0,suspect_dll=2.0,suspect_P=0.7,link=3,hconf_min=0.0,file_hconf_min=0.85,gauge_P=0.75,off=False)
def _heard(lp,a,b,conf=False):
    """what the acoustic model FREELY hears in [a,b] s (greedy CTC, no verse text): [(letter id, time)] - an open-vocabulary transcript of the sound, independent of the Quran text.
    conf=True also returns the model's posterior of every heard letter ([(id, time, posterior)]): crisp speech is heard with ~1, noise / a competing voice / heavy singing with much less"""
    from quran_engine.core import ctcdec,fuzzy as FZ
    a=max(0.0,a); out=[]; seg=lp[int(a/0.02):int(b/0.02)+1]
    for w in ctcdec.greedy(seg):
        for ch,f0,f1 in w['chars']:
            t=FZ.letters_of_text([ch])
            if len(t): out.append((int(t[0]),a+f0*0.02,float(np.exp(seg[f0,ctcdec.VOCAB[ch]]))) if conf else (int(t[0]),a+f0*0.02))
    return out
def _omatch(a,b):
    import difflib
    ia=set(); ib=set()
    if a and b:
        for blk in difflib.SequenceMatcher(None,a,b,autojunk=False).get_matching_blocks(): ia.update(range(blk.a,blk.a+blk.size)); ib.update(range(blk.b,blk.b+blk.size))
    return ia,ib
def group_features(an,lp,words,G=None):
    """For every GROUP of decoded verse words (verse-consecutive, no pause between) the evidence that it is RECITED and not ordinary speech that shares a few words with the Quran:
     inner   the letters the model freely hears over the group's span against the group's letters: P (share of the heard letters the group explains), dll (CTC log-likelihood gap per letter between
             the heard letters and the group's letters: ~0 when the group IS what is sung, large when the sound is other words), nfree/nexp (how many letters are heard vs expected)
     context the words BEFORE / AFTER: letters heard in the same voiced unit next to the group (not inside any other decoded group) that the verse's own neighbouring words do not explain (fpre, fpost)
    returns [dict(words=[...], t0,t1, nexp,nfree,P,dll, fpre,fpost)]"""
    from quran_engine.core import ctcll
    from quran_engine.core import fuzzy as FZ
    from quran_engine.core.qtext import FORMULA_TEXT
    G=G or F_RULE; vf=an['vf']; units=vf.units(G.get('unit_pause',G['pause'])); real=sorted(words,key=lambda w:w['start'])      # verse words AND formula words (basmala / isti'adha): the same evidence applies
    if not real: return []
    groups=[[real[0]]]
    for w in real[1:]:
        p=groups[-1][-1]
        if w['g']==p['g']+1 and WORDS[w['g']][0]==WORDS[p['g']][0] and w['start']-p['end']<G['gap'] and not vf.pauses_in(p['end'],w['start'],G['pause']): groups[-1].append(w)
        else: groups.append([w])
    def L(g):
        if WORDS[g][0]>0: return [int(t) for t in PB.word_letters(g)]
        name='istiadha' if WORDS[g][0]==-1 else 'basmala'; return [int(t) for t in FZ.letters_of_text([FORMULA_TEXT[name][WORDS[g][2]-1]])]
    rows=[]
    for gr in groups:
        ws,we=gr[0]['start'],gr[-1]['end']; E=[x for w in gr for x in L(w['g'])]
        a0,a1=max(0.0,ws-G['pad']),we+G['pad']; fl=_heard(lp,a0,a1,conf=True); Fh=[x[0] for x in fl]; hconf=float(np.mean([x[2] for x in fl])) if fl else 0.0
        m=0; lle=llh=0.0
        if E and Fh and int((a1-a0)/0.02)>=max(len(E),len(Fh)):
            m=len(_omatch(E,Fh)[1]); lle,llh=[float(v) for v in ctcll.ll_batch(lp[int(a0/0.02):int(a1/0.02)+1],[E,Fh])]
        un=[u for u in units if u[0]-0.05<=ws and we<=u[1]+0.05]; u0,u1=(un[0] if un else (ws,we))
        g0,g1=gr[0]['g'],gr[-1]['g']; s0=WORDS[g0][0]
        prevw=[g for g in range(g0-1,max(g0-9,0),-1) if WORDS[g][0]==s0][::-1]; nextw=[g for g in range(g1+1,min(g1+9,len(WORDS))) if (WORDS[g][0]>0 if s0>0 else WORDS[g][0]==s0)]
        PL=[x for g in prevw for x in L(g)]; NL=[x for g in nextw for x in L(g) ] if nextw else []
        others=[(g2[0]['start']-0.1,g2[-1]['end']+0.1) for g2 in groups if g2 is not gr]; free=lambda t: not any(a<=t<=b for a,b in others)
        pre=[x for x,t in _heard(lp,max(0.0,u0-0.1),ws-G['pad']) if free(t)] if ws-G['pad']>u0+0.1 else []
        post=[x for x,t in _heard(lp,we+G['pad'],u1+0.1) if free(t)] if u1-we>0.25 else []
        foreign=lambda h,Lx: (len(h)-(len(_omatch(h,Lx)[0]) if Lx else 0)) if h else 0
        rows.append(dict(words=gr,g0=g0,g1=g1,hconf=hconf,t0=ws,t1=we,nw=len(gr),nexp=len(E),nfree=len(Fh),m=m,P=m/max(1,len(Fh)),dll=(llh-lle)/max(len(E),len(Fh),1),fpre=foreign(pre,PL),fpost=foreign(post,NL),unit=(u0,u1)))
    return rows
def group_verdict(r,G=None):
    """Why this group alone is NOT recitation of the words it was decoded as (None = no evidence against it).  Independent kinds of evidence, any one suffices:
     excess   the model hears far MORE letters than the group has (>= excess x and >= 6 more) and the group explains a minority of them: other words are being spoken
     inner    the model listens (it hears >= reliab x the group's letters), the group explains a minority of what it hears (P <= P_max) and the group's letters are much less likely than what is
              heard (dll >= dll_min: ~0 when the group IS what is sung)
     context  a SHORT group (<= `short` letters) in the middle of other, unexplained speech: >= ctx_min letters heard before/after it, in the same voiced unit, that the verse's own neighbouring
              words do not explain (the words BEFORE and AFTER are not the verse's), and a fit that is not near-perfect (dll >= ctx_dll or P < ctx_P)"""
    G=G or F_RULE
    if r.get('hconf',1.0)<G['hconf_min']: return None      # the model does not hear this sound crisply (noise, a competing voice, heavy singing): what it 'hears' is no evidence against the caption
    if r['nfree']>=max(G['excess']*r['nexp'],r['nexp']+6) and r['P']<=G['P_excess']: return 'excess'
    if r['nexp']>=G['min_inner'] and r['nfree']>=G['reliab']*r['nexp'] and ((r['P']<=G['P_max'] and r['dll']>=G['dll_min']) or (r['P']<=G['P_low'] and r['dll']>=G['dll_low'])): return 'inner'
    if r['nexp']<=G['short'] and r['fpre']+r['fpost']>=G['ctx_min'] and (r['dll']>=G['ctx_dll'] or r['P']<G['ctx_P']): return 'context'
    return None
def group_verdicts(rows,G=None):
    """verdict of every group (rows sorted by time) = its own evidence, then the WORDS AROUND IT.  Only a neighbour that CONTINUES the fragment can vouch for it: the group right after it must start
    at the verse word that follows its last word (within `link` words), the group right before it must end at the word that precedes its first (a recitation that restarts at word 1 after a lone word 5
    does not continue it).  A weak fragment (<= `weak` letters, or one the model can hardly hear: < half of its letters) takes the verdict of its continuing neighbours (< `near` s apart): all rejected ->
    rejected too ('neighbour'); a stub inside a recitation that is kept stays.  A fragment that is itself SUSPECT (its letters clearly less likely than what is heard: dll >= suspect_dll, and the group
    explains < suspect_P of what is heard) is also rejected when every continuing neighbour is rejected or suspect ('suspect').  A fragment with no neighbour at all (continuing or not) whose letters the model hardly hears,
    is rejected ('isolated').  (A version that also rejected lone stubs heard as OTHER letters, large dll, removed real words under loud background talk and was dropped.)"""
    G=G or F_RULE
    if rows and G['file_hconf_min']>0:      # how crisply does the model hear THIS recording?  mean posterior of the letters it hears, over the groups that MATCH their captions (P >= gauge_P, >= 5 letters; letter-weighted): clean recitation ~0.98, noise / a competing voice 0.6-0.8, heavy singing 0.75-0.87.  Mismatching groups are left out: they are what is being judged
        ref=[r for r in rows if r['P']>=G['gauge_P'] and r['nexp']>=5]
        if ref:
            w=np.array([r['nexp'] for r in ref],float); fh=float((w*np.array([r.get('hconf',1.0) for r in ref])).sum()/w.sum())
            if fh<G['file_hconf_min']: return [None]*len(rows)      # a degraded recording: what the model 'hears' there is no evidence against a caption, so pass F does not judge
    v=[group_verdict(r,G) for r in rows]
    # SANDWICHED RUN.  Groups judged only by the CONTEXT verdict (the speech heard around them: under a competing voice that speech is the other talker's) that together are exactly the text between two KEPT groups - the group
    # before ends at the word before the run, the group after starts at the word after it, each within `sandwich` s - are recitation: a quoted phrase does not fall between two recited words that continue it (found by
    # 51:21 'wa-fi' / 'anfusikum' between 51:20:4 and 51:21:3, recited under a competing voice: both removed, the verse shown without its first half)
    i=0
    while i<len(rows):
        if v[i]!='context': i+=1; continue
        j=i
        while j+1<len(rows) and v[j+1]=='context' and rows[j+1]['g0']==rows[j]['g1']+1 and rows[j+1]['t0']-rows[j]['t1']<G['sandwich']: j+=1
        if (i>0 and j+1<len(rows) and v[i-1] is None and v[j+1] is None and rows[i-1]['g1']+1==rows[i]['g0'] and rows[j]['g1']+1==rows[j+1]['g0']
                and rows[i]['t0']-rows[i-1]['t1']<G['sandwich'] and rows[j+1]['t0']-rows[j]['t1']<G['sandwich']): v[i:j+1]=[None]*(j-i+1)
        i=j+1
    sus=lambda r: r['nexp']<=G['weak'] and r['dll']>=G['suspect_dll'] and r['P']<G['suspect_P']
    def links(i,j):
        a,b=(rows[j],rows[i]) if j<i else (rows[i],rows[j])
        return 1<=b['g0']-a['g1']<=G['link'] and (b['t0']-a['t1'])<G['near']
    for _ in range(2):
        for i,r in enumerate(rows):
            if v[i] or not (r['nexp']<=G['weak'] or r['nfree']<0.5*r['nexp']): continue
            nb=[j for j in (i-1,i+1) if 0<=j<len(rows) and links(i,j)]
            anyn=[j for j in (i-1,i+1) if 0<=j<len(rows) and (rows[max(i,j)]['t0']-rows[min(i,j)]['t1'])<G['near']]
            if nb and all(v[j] for j in nb): v[i]='neighbour'
            elif nb and sus(r) and all(v[j] or sus(rows[j]) for j in nb): v[i]='suspect'
            elif not anyn and 2<=r['nfree']<0.5*r['nexp'] and r['P']<=G['P_max']: v[i]='isolated'      # nothing recited before or after it and the model hardly hears its letters
    return v
def pass_F(an,lp,words,diag,G=None):
    """Quran or just Arabic?  A decoded group of verse words is kept only when what the acoustic model hears (open-vocabulary, no verse text) is those words AND the sound around them is not other
    speech (see group_features / group_verdict).  Replaces the list of known supplications: any sentence that shares a few words with a verse (a supplication, a sermon, a conversation) is judged by
    what is spoken around and inside the match, never by a list.  Words of the dropped group are removed (nothing is captioned: the schema has no type for it)."""
    G=G or F_RULE
    if G.get('off'): return words
    drop=set(); cw=clamp_pauses(words,an['vf']); orig={id(c):w for c,w in zip(cw,words)}      # judged on the times the output will show: a word does not run on into a pause
    rows=group_features(an,lp,cw,G)
    for r,why in zip(rows,group_verdicts(rows,G)):
        if why:
            for c in r['words']: drop.add(id(orig[id(c)]))
            diag.append(dict(p='F',why=why,unit=(round(r['t0'],2),round(r['t1'],2)),added=[],removed=[WORDS[w['g']][:3] for w in r['words']],whisper='',nexp=r['nexp'],nfree=r['nfree'],P=round(r['P'],2),dll=round(r['dll'],2),fpre=r['fpre'],fpost=r['fpost']))
    return sorted([w for w in words if id(w) not in drop],key=lambda w:w['start'])

Q_RATE=dict(win=3,lim=11.0,pad=0.1,drop_below=0.34,anchor=0.6,min_q=4,absent=-5.0,ctx=4,reach=4.0,said=0.055)          # a speed-flagged word with a duration a mouth can make (>= `said` s per letter: 99 % of correct words) is only dropped when the SOUND rejects it as well (cost per added letter among its neighbours; pass Z's NEVER_SAID threshold); a squeezed one has no place of its own to protect
WHISPER_SRC={'W','U','R','O','S'}      # words that were ADDED because Whisper heard them (independent positive evidence)
def pass_Q(an,lp,words,diag,k,wav,G=None):
    """Physical plausibility.  Recitation never runs faster than ~11 letters/s over three words in a row (corpus: median 4, p99 7.7, over 4 000 windows); a decoded group that does is not a recitation of those
    words in that time: in a sung / melismatic word the acoustic model emits letters that the word-matcher reads as further words (and the no-skip pass then bridges the 'missing' ones).  Whisper, an
    independent ear, is asked about the group's own sound: a word of the group whose letters are NOT heard (< drop_below, ordered match) is dropped when ANOTHER word of the group IS heard (>= anchor,
    so the text really belongs to this sound), unless dropping would leave a silent skip.  The window is the group's whole stretch of sound (to the next word outside the group / the end of the voiced unit): the times of interpolated words are not reliable, a real word may sound after them.  Nothing else changes: the sound stays with the word that is heard (the held-tail rule then keeps its caption on screen)."""
    import difflib; from quran_engine.core import fuzzy as FZ
    G=G or Q_RATE; vf=an['vf']; units=vf.units(0.25); out=sorted(words,key=lambda w:w['start']); real=[w for w in out if WORDS[w['g']][0]>0]
    nl=[len(PB.word_letters(w['g'])) for w in real]; flag=set()
    for i in range(len(real)-G['win']+1):
        a=real[i]['start']; b=real[i+G['win']-1]['end']
        if sum(nl[i:i+G['win']])/max(b-a,0.05)>G['lim']: flag.update(range(i,i+G['win']))
    # excursions: 1-2 words that jump BACK >= 3 words and from there the sequence returns to the frontier at once (no pause around, and not continuing after the repeated word): recitation does not do that
    # (a repeat goes back and then continues after what it repeated); 1 case in 4 000 word transitions.  Judged by Whisper alone (the structure is the prior): kept when the excursion's letters are heard.
    exc=set()
    for i in range(1,len(real)-1):
        for L in (1,2):
            if i+L>=len(real): continue
            pv=real[i-1]; ex=real[i:i+L]; nx=real[i+L]
            if (all(WORDS[w['g']][0]==WORDS[pv['g']][0] for w in ex+[nx]) and ex[0]['g']<=pv['g']-3 and nx['g']>=pv['g']+1 and nx['g']!=ex[-1]['g']+1
                    and ex[0]['start']-pv['end']<0.6 and nx['start']-ex[-1]['end']<0.6 and not vf.pauses_in(pv['end'],nx['start'],0.25)): exc.update(range(i,i+L))
    if not flag and not exc: return out
    idx=sorted(flag|exc); runs=[]
    for i in idx:
        if runs and i==runs[-1][-1]+1: runs[-1].append(i)
        else: runs.append([i])
    from quran_engine.core import ctcll as CL
    def rejected(i):
        """does the sound say that real[i] is NOT there?  The CTC likelihood per added letter of its neighbours with the word against without it (as in pass_Z: a word that is in the sound costs about 0, an absent one -5 and below).
        A fast reciter is over the speed limit all the time: Whisper's silence about one of his words is no evidence by itself (docs/ISSUES.md Round 24)"""
        w=real[i]
        bef=[v for v in real[max(0,i-G['ctx']):i] if v['end']>w['start']-G['reach']]; aft=[v for v in real[i+1:i+1+G['ctx']] if v['start']<w['end']+G['reach']]
        a=bef[0]['start'] if bef else w['start']-0.3; b=aft[-1]['end'] if aft else w['end']+0.3
        tok=lambda ws:[x for v in ws for x in PB.word_letters(v['g'])]
        lpw=lp[max(0,int((a-0.15)/FR)):min(len(lp),int((b+0.15)/FR)+1)]; base=tok(bef+aft); one=tok(bef+[w]+aft)
        if len(base)<3 or len(lpw)<len(one): return False          # nothing to judge it by: keep the word
        return CL.delta_ll(lpw,base,one)<=G['absent']
    drop=set()
    for r in runs:
        is_exc=all(i in exc for i in r) and not any(i in flag for i in r)
        grp=[real[i] for i in r]; a=max(0.0,grp[0]['start']-G['pad']); ge=grp[-1]['end']
        # listen to the group's whole stretch of sound, not only to its (possibly interpolated, hence wrong) times: up to the next word outside the group or the end of the voiced unit
        ue=[u1 for (u0,u1) in units if u0-0.05<=ge<=u1+0.05]; nx=[w['start'] for w in real if w['start']>=ge-1e-6 and all(w is not x for x in grp)]
        b=(max(ge,min(ue[0],nx[0]) if nx else max(ge,ue[0])) if ue else ge)+G['pad']
        # a speed-flagged word with a place of its own that the sound holds stays whatever Whisper writes (the rescue below): when that is true of every word this run could delete, nothing is read (Round 25)
        if not is_exc and all(w['end']-w['start']>=G['said']*nl[i] and not rejected(i) for i,w in zip(r,grp) if w.get('src','q') not in WHISPER_SRC): continue
        whole=whisper_text(k,wav,a,b,full=True)
        txt=whisper_text(k,wav,a,b); q=[int(t) for t in FZ.letters_of_text(txt.split())]          # the decision below is taken on the plain reading, the rescue at its end on the complete one
        if len(q)<(1 if is_exc else G['min_q']): continue
        ml=[]; own=[]
        for w in grp:
            L=[int(t) for t in PB.word_letters(w['g'])]; own.append((len(ml),len(ml)+len(L))); ml+=L
        hit=[0]*len(ml)
        for blk in difflib.SequenceMatcher(None,ml,q,autojunk=False).get_matching_blocks():
            for t in range(blk.a,blk.a+blk.size): hit[t]=1
        frac=[sum(hit[x:y])/max(1,y-x) for x,y in own]
        if (max(frac)>=G['drop_below']) if is_exc else (max(frac)<G['anchor']): continue            # excursion: nothing of it heard; rate group: another word of the group must be heard (the text belongs to this sound)
        bad=[w for w,f in zip(grp,frac) if f<G['drop_below'] and w.get('src','q') not in WHISPER_SRC]       # only words whose sole support is the decoder / a structural bridge; a word a Whisper pass added because Whisper HEARD it keeps that positive evidence (one window's silence is weak: Whisper's text changes with the window)
        if not bad: continue
        keep=[w for w in real if all(w is not x for x in bad) and id(w) not in drop]
        k0=[w for w in keep if w['end']<=grp[0]['start']+1e-6][-1:]; k1=[w for w in keep if w['start']>=grp[-1]['end']-1e-6][:1]
        ok=True
        survivors=[w for w in grp if all(w is not x for x in bad)]
        seq=k0+survivors+k1
        for u,v in zip(seq,seq[1:]):
            if WORDS[u['g']][0]>0 and WORDS[v['g']][0]==WORDS[u['g']][0] and v['g']>u['g']+1 and v['g']-u['g']<=9 and v['start']-u['end']<0.35: ok=False
        if not ok: continue
        if not is_exc:          # last, so that this can only ever delete LESS: a speed-flagged word that has a place of its own stays when the complete reading holds it (the plain one may stop half way) or when the sound does
            qw=[int(t) for t in FZ.letters_of_text(whole.split())]; hitw=[0]*len(ml)          # (an excursion is a misreading of sound that IS there, judged as before)
            for blk in difflib.SequenceMatcher(None,ml,qw,autojunk=False).get_matching_blocks():
                for t in range(blk.a,blk.a+blk.size): hitw[t]=1
            held={id(w) for i,w,(x,y) in zip(r,grp,own) if w['end']-w['start']>=G['said']*nl[i] and ((whole!=txt and sum(hitw[x:y])>=G['drop_below']*max(1,y-x)) or not rejected(i))}
            kept=[w for w in bad if id(w) in held]; bad=[w for w in bad if id(w) not in held]
            if kept: diag.append(dict(p='Q-kept',unit=(round(grp[0]['start'],2),round(grp[-1]['end'],2)),added=[],removed=[],kept=[WORDS[w['g']][:3] for w in kept],whisper=txt[:60]))
            if not bad: continue
        for w in bad: drop.add(id(w))
        diag.append(dict(p='Q',unit=(round(grp[0]['start'],2),round(grp[-1]['end'],2)),added=[],removed=[WORDS[w['g']][:3] for w in bad],whisper=txt[:60],heard=[round(f,2) for f in frac]))
    return sorted([w for w in out if id(w) not in drop],key=lambda w:w['start'])
ISO_MIN=0.20      # an isolated single decoded word shorter than this is a decoder artefact
T_STUB=dict(per_letter=0.07,frac=0.6,min_letters=4,reach=0.8,min_hold=0.25,rate_ok=6.0,min_room=0.15)   # rate_ok: the typical pace (letters/s) a stub's sound is assumed to have had (corpus: words median 5.6, 3-word windows p99 7.5); it takes at most the unexplained sound on its left
def pass_T(an,lp,words,diag,k,G=None):
    """The decoder places a word where its LAST spotted letters are: a sung / held word then keeps a few ms (a 7-letter word of 0.08 s), the rest of its sound is 'unexplained', and a stub that falls into a
    pause carries no sound at all.  A decoded word with less than frac x per_letter seconds per letter (a 7-letter word under 0.3 s) is therefore given the sound that belongs to it: the voiced stretch it
    sits in (or, when it lies in a pause, the next voiced stretch within `reach` s), up to the next word, and never past the third emitted letter (letters again = another word).  The need for time is
    measured by the word's OWN letters (the slowest plausible recitation is 14 letters/s); no word is added or removed, only its time span changes."""
    from quran_engine.core import tail as TL
    G=G or T_STUB; vf=an['vf']; units=vf.units(0.25); pnb=an.get('pnb'); out=sorted(words,key=lambda w:w['start']); real=[w for w in out if WORDS[w['g']][0]>0]; changed=0
    # (0) two kinds of stub are decoder artefacts, not recitation: an ISOLATED one (neither neighbour in time continues it: 'alayhim' of another surah in a 12-s stretch of Surah ash-Shams, 0.12 s for 5
    # letters) and a stub IMMEDIATELY FOLLOWED by the same word (gap < 0.5 s: a double of the word that comes next, 0.14 s for 6 letters).  They are dropped here, before the others get their sound.
    drop=set()
    for i,w in enumerate(real):
        nl=len(PB.word_letters(w['g'])); d=w['end']-w['start']
        prv=real[i-1] if i>0 else None; nx=real[i+1] if i+1<len(real) else None
        if 2<=nl<G['min_letters']:          # a SHORT word (2-3 letters) is judged only as a double, with a wider window than the 0.5 s of longer words: under 0.05 s a letter, and the same word follows within 1.5 s at least twice as long (88:10:1 'fi' 0.08 s, 74:52:1 'bal' 0.09 s, then the word itself)
            if d<0.05*nl and nx is not None and nx['g']==w['g'] and nx['start']-w['end']<1.5 and nx['end']-nx['start']>=2*d: drop.add(id(w)); diag.append(dict(p='T',unit=(round(w['start'],2),round(w['end'],2)),added=[],removed=[('stub-double-short',[WORDS[w['g']][:3]])],whisper='',was=(round(w['start'],2),round(w['end'],2))))
            continue
        if nl<G['min_letters'] or d>=G['frac']*G['per_letter']*nl: continue
        isolated=(prv is None or prv['g']!=w['g']-1 or w['start']-prv['end']>1.5) and (nx is None or nx['g']!=w['g']+1 or nx['start']-w['end']>1.5)
        double=nx is not None and nx['g']==w['g'] and nx['start']-w['end']<0.5
        if isolated or double:
            drop.add(id(w)); diag.append(dict(p='T',unit=(round(w['start'],2),round(w['end'],2)),added=[],removed=[('stub-'+('double' if double else 'isolated'),[WORDS[w['g']][:3]])],whisper='',was=(round(w['start'],2),round(w['end'],2))))
    if drop:
        out=[w for w in out if id(w) not in drop]; real=[w for w in out if WORDS[w['g']][0]>0]
    for i,w in enumerate(real):
        nl=len(PB.word_letters(w['g'])); d=w['end']-w['start']
        if nl<G['min_letters'] or d>=G['frac']*G['per_letter']*nl: continue
        nxt=real[i+1]['start'] if i+1<len(real) else an['dur']
        if i+1<len(real) and real[i+1]['g']!=w['g']+1 and nxt-w['end']<G['reach']: continue       # a NON-consecutive word follows right away: the sound between is a jump / restart, not this word's hold (the skip guard must stay able to see it)
        uin=[u for u in units if u[0]-0.02<=w['start'] and w['end']<=u[1]+0.02]
        if uin: a0=w['end']; u1=uin[0][1]; start=w['start']
        else:
            cand=[u for u in units if u[0]>=w['end']-0.05 and u[0]-w['end']<=G['reach'] and u[0]<nxt-0.2]
            if not cand: continue
            start=cand[0][0]; a0=start; u1=cand[0][1]
        e=min(u1,nxt-0.05)
        if pnb is not None and e>a0:
            sp=TL.spikes(pnb,int(a0/0.02),int(e/0.02)+1)
            if len(sp)/max(e-a0,0.2)>TL.LET_MAX and len(sp)>4: e=min(e,sp[2]*0.02)
        if e-max(a0,start)<G['min_hold'] or e<=w['end']+0.05: continue
        diag.append(dict(p='T',unit=(round(start,2),round(e,2)),added=[('stub',[WORDS[w['g']][:3]])],removed=[],whisper='',was=(round(w['start'],2),round(w['end'],2))))
        w['start']=start; w['end']=e; changed+=1
    # (2) a stub that could not grow to the right (the next word follows at once, or the unit ends): its sound lies on its LEFT - the decoder keeps the LAST spotted letters - between the previous word's end and the stub.
    # A run of consecutive stubs shares that sound, from the right; each takes what a word of that length has at the typical pace (rate_ok), at most the unexplained sound that is there: never across a pause, never into the previous word.
    real=sorted([w for w in out if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    def _stub(w):
        n_=len(PB.word_letters(w['g'])); return n_>=G['min_letters'] and w['end']-w['start']<G['frac']*G['per_letter']*n_
    i=0
    while i<len(real):
        if not _stub(real[i]): i+=1; continue
        j=i
        while j+1<len(real) and _stub(real[j+1]) and real[j+1]['g']==real[j]['g']+1: j+=1
        grp=real[i:j+1]; prev=real[i-1] if i>0 else None
        if prev is None or grp[0]['g']!=prev['g']+1: i=j+1; continue          # the unexplained sound on the left belongs to the stub only when the stub CONTINUES the word before it (a restart / back-jump has no such link)
        L0=prev['end']; R=grp[-1]['end']
        # (2a) JOINT ALIGNMENT (the standard CTC forced alignment of known text): the previous word and the stubs are aligned together over their stretch of sound by one Viterbi path over the letter
        # posteriors, so the weak emissions of a sung word decide where the words are (the decoder's span of the previous word had swallowed the stubs' sound).  Needs a stretch without a pause.
        nx_=real[j+1] if j+1<len(real) else None
        ta=prev['start']-0.05; tb=(nx_['start']-0.04) if nx_ is not None else min(an['dur'],R+0.5)
        if vf.pauses_in(ta+0.3,grp[0]['start'],0.25): ta=None                       # a pause inside: the previous word is not part of this sung stretch
        done=False
        if ta is not None and tb-ta>0.5:
            chain=[prev]+grp; toks=[]; cnt=[]
            for w in chain: t_=[int(x) for x in PB.word_letters(w['g'])]; toks+=t_; cnt.append(len(t_))
            f0=max(0,int(ta/FR)); f1=min(len(lp),int(tb/FR)+1); lpw=lp[f0:f1]
            if len(lpw)>=len(toks)+2:
                sc_,fr_=PB.spot(lpw,np.array(toks,np.int32)); tm=[]; i0=0
                for c in cnt: tm.append(((f0+fr_[i0])*FR,(f0+fr_[i0+c-1])*FR+0.06)); i0+=c
                tm[-1]=(tm[-1][0],max(tm[-1][1],R))
                ok_=abs(tm[0][0]-prev['start'])<=0.35 and all(b_-a_>=0.04*c for (a_,b_),c in zip(tm,cnt)) and all(tm[x][1]<=tm[x+1][0]+0.07 for x in range(len(tm)-1)) and (nx_ is None or tm[-1][1]<=nx_['start']+0.02)
                if ok_:
                    for w,(a_,b_) in zip(chain[1:],tm[1:]):
                        diag.append(dict(p='T',unit=(round(a_,2),round(b_,2)),added=[('stub-joint',[WORDS[w['g']][:3]])],removed=[],whisper='',was=(round(w['start'],2),round(w['end'],2))))
                        w['start']=a_; w['end']=max(b_,a_+0.06); changed+=1
                    prev['end']=min(prev['end'],max(tm[0][1],prev['start']+0.06)) if tm[0][1]<prev['end'] else prev['end']
                    done=True
        if done: i=j+1; continue
        L0=prev['end']
        ps=vf.pauses_in(L0,grp[0]['start'],0.2)
        if ps: L0=max(L0,max(q['t1'] for q in ps))                                 # only the voiced stretch that touches the stub
        end_to=R; plan=[]
        for w in reversed(grp):
            need=len(PB.word_letters(w['g']))/G['rate_ok']; st=max(L0+0.02,end_to-need)
            if end_to-st<0.5*need or end_to-st<G['min_room'] or not any(u[0]-0.05<=st and end_to<=u[1]+0.05 for u in units): break
            plan.append((w,st,end_to)); end_to=st-0.02
        for w,st,en in plan:
            diag.append(dict(p='T',unit=(round(st,2),round(en,2)),added=[('stub-left',[WORDS[w['g']][:3]])],removed=[],whisper='',was=(round(w['start'],2),round(w['end'],2))))
            w['start']=st; w['end']=en; changed+=1
        i=j+1
    return sorted(out,key=lambda w:w['start'])
# ---------------------------------------------------------------- pass C: structure before a recitation start (RC5, RC6)
LETTER_NAMES={'ا':'ألف','ل':'لام','م':'ميم','ر':'را','ص':'صاد','ك':'كاف','ه':'ها','ي':'يا','ع':'عين','ط':'طا','س':'سين','ح':'حا','ق':'قاف','ن':'نون'}
MUQATTAAT=[(2,1),(3,1),(7,1),(10,1),(11,1),(12,1),(13,1),(14,1),(15,1),(19,1),(20,1),(26,1),(27,1),(28,1),(29,1),(30,1),(31,1),(32,1),(36,1),(38,1),(40,1),(41,1),(42,1),(42,2),(43,1),(44,1),(45,1),(46,1),(50,1),(68,1)]
def _letter_word_set():
    S=set()
    for (s,a) in MUQATTAAT:
        u=Q[str(s)]['verses'][a-1]['words'][0]['u']; base=[c for c in u if unicodedata.category(c).startswith('L')]
        if base and all(c in LETTER_NAMES for c in base): S.add(VERSE_START[(s,a)])
    return S
LETTER_WORDS=_letter_word_set(); LETTER_JOIN=1.0; LETTER_MAX_S=20.0; LETTER_PAD=0.8; LETTER_GAP=3.0
def letter_variants(g):
    s,a,i=WORDS[g]; u=Q[str(s)]['verses'][a-1]['words'][i-1]['u']; base=[c for c in u if unicodedata.category(c).startswith('L')]
    vs=[' '.join(LETTER_NAMES[c] for c in base),''.join(base),' '.join(base)]
    if base==['ي','س']: vs.append('ياسين')
    return vs
def text_tokens(s):
    return np.array([C.VOCAB[c] for c in s if c in C.VOCAB and unicodedata.category(c).startswith('L')],np.int32)
def _spot_win(lp,t0,t1,toks):
    f0=max(0,int(t0/FR)); f1=min(len(lp),int(t1/FR)+1); lpw=lp[f0:f1]
    if len(toks)<2 or len(lpw)<len(toks): return None
    sc,fr=PB.spot(lpw,toks); mu,sd=PB.null_stats(lpw,len(toks),24); return (sc-mu)/max(sd,0.25),sc,fr,f0
def _formula_words(name,fr,f0,ftxt):
    g0,nb=R.FORM_IDS[name]; cnt=[len(text_tokens(w)) for w in ftxt]; i0=0; out=[]
    for wi in range(nb):
        c=cnt[wi]
        if c==0: continue
        ts=(f0+fr[i0])*FR; te=(f0+fr[i0+c-1])*FR+0.06; i0+=c; out.append(dict(g=g0+wi,start=ts,end=max(te,ts+0.06),src='C'))
    return out
def _formula_by_whisper(k,wav,lp,us,name,diag,cov=0.7,prec=0.7,min_m=0,z_gate=None):
    """a unit whose own Whisper transcript matches the formula text (>=70 % of the formula letters, >=70 % of Whisper's letters) is that formula; timing from the CTC probe if it confirms (z>=1.5), else spread over the unit.
    cov/prec/min_m/z_gate: the structurally anchored variant (isti'adha right before a found basmala) accepts a weaker reading (cov 0.4, prec 0.6, >=8 letters) but then also needs a positive CTC probe (z >= z_gate)"""
    import difflib; from quran_engine.core import fuzzy as FZ
    ftxt=FORMULA_TEXT[name]; fl=[int(t) for t in text_tokens(' '.join(ftxt))]
    for (u0,u1) in reversed(us):
        if u1-u0<1.5: continue
        ok=False
        for txt in (unit_text(k,wav,u0,u1),second_unit_text(k,wav,u0,u1)):          # either reader that writes the formula is evidence
            if not txt: continue
            wl=[int(t) for t in FZ.letters_of_text(txt.split())]
            if len(wl)<8: continue
            sm=difflib.SequenceMatcher(None,fl,wl,autojunk=False); m=sum(b.size for b in sm.get_matching_blocks())
            if m/len(fl)>=cov and m/len(wl)>=prec and m>=min_m: ok=True; break
        if ok:
            r=_spot_win(lp,u0,u1,text_tokens(' '.join(ftxt)))
            if z_gate is not None and not (r and r[0]>=z_gate): continue
            if r and r[0]>=1.5 and r[1]>=-6.0: z,sc,fr,f0=r; fw=_formula_words(name,fr,f0,ftxt); mode='probe'
            else:
                cnt=[len(text_tokens(w)) for w in ftxt]; g0,nb=R.FORM_IDS[name]; tot=sum(cnt); t=u0+0.1; span=(u1-u0)-0.2; fw=[]
                for wi,c in enumerate(cnt):
                    d=span*c/tot; fw.append(dict(g=g0+wi,start=t,end=t+d,src='C')); t+=d
                mode='interp'
            diag.append(dict(p='C',formula=name,mode='whisper-'+mode,unit=(round(u0,2),round(u1,2)),t=round(fw[0]['start'],2)))
            return fw,(u0,u1)
    return None,None
LETTER_READ_MAX_S=12.0
def _letters_by_readers(k,wav,u0,u1,target,cov=0.7,prec=0.7):
    """True when the text of the unit u0..u1 - Whisper's or the second model's - is the letter names of `target` (a letter-opener verse such as 30:1 'alif lam mim') in one of its spellings: >= cov of the letters of the spelling
    and >= prec of the reader's letters (the same test as a formula's)."""
    import difflib; from quran_engine.core import fuzzy as FZ
    for txt in (unit_text(k,wav,u0,u1),second_unit_text(k,wav,u0,u1)):
        if not txt: continue
        wl=[int(t) for t in FZ.letters_of_text(txt.split())]
        if len(wl)<2: continue
        for v in letter_variants(target):
            fl=[int(t) for t in text_tokens(v)]
            if len(fl)<2: continue
            m=sum(b.size for b in difflib.SequenceMatcher(None,fl,wl,autojunk=False).get_matching_blocks())
            if m/len(fl)>=cov and m/len(wl)>=prec: return True
    return False
def pass_C(an,lp,words,diag,k=None,wav=None):
    """for every recitation start (a substantive span that begins >=3 s after the previous one) explain the sound before it
    from the back: letter-name opening -> basmala -> isti'adha, each accepted only on probe evidence (or, for the letter-name,
    a structural fallback: the single sound unit right before the verse)"""
    vf=an['vf']; units=vf.units(0.25); out=list(words)
    spans=regroup(words); subs=[]
    for sp in spans:          # the passages: a run of words that goes on into the NEXT surah is two (the next surah's basmala lies between them)
        if WORDS[sp['words'][0]['g']][0]<=0: continue
        cut=[0]+[j for j in range(1,len(sp['words'])) if WORDS[sp['words'][j]['g']][0]!=WORDS[sp['words'][j-1]['g']][0]]+[len(sp['words'])]
        subs+=[dict(sp,words=sp['words'][x:y]) for x,y in zip(cut,cut[1:]) if y-x>=3]
    prev_end=0.0; prev_s=None; removed=set()
    forms=[sp for sp in spans if sp.get('formula')]
    for S in subs:
        t_s=S['words'][0]['start']
        s,a,i=WORDS[S['words'][0]['g']]
        opens=a==1 and i<=2 and prev_s not in (None,s); prev_s=s          # another surah begins here: its basmala is looked for even when it follows closely (Round 25b: said in full between 67 and 68, not captioned - the last word's time had swallowed its start)
        if t_s-prev_end<3.0 and prev_end>0 and not opens: prev_end=S['words'][-1]['end']; continue
        region0=max(prev_end,t_s-45.0); have={sp['formula'] for sp in forms if region0-0.5<=sp['words'][0]['start']<t_s}
        junk=lambda w: w['end']>region0 and w['start']<t_s-0.05 and WORDS[w['g']][0]>0 and not any(w is x or (w['g']==x['g'] and abs(w['start']-x['start'])<1e-6) for sp in subs for x in sp['words'])
        # sound units in the region that are not substantive words and not formulas already found
        fcov=[(sp['words'][0]['start']-0.1,sp['words'][-1]['end']+0.1) for sp in forms if region0-0.5<=sp['words'][0]['start']<t_s]
        us=[(u0,u1) for (u0,u1) in units if u1>region0+0.2 and u1<=t_s+0.1 and not (u0<=t_s+0.05<=u1+0.1) and not any(f0<=(u0+u1)/2<=f1 for f0,f1 in fcov)]   # not the verse's own unit
        if not us: prev_end=S['words'][-1]['end']; continue
        consumed_to=len(us)          # units us[:consumed_to] still unexplained
        # (1) letter-name opening right before the verse
        target=None
        if a>=2 and VERSE_START[(s,a-1)] in LETTER_WORDS and len(Q[str(s)]['verses'][a-2]['words'])==1 and i<=2: target=VERSE_START[(s,a-1)]
        elif a==1 and i==2 and VERSE_START[(s,1)] in LETTER_WORDS: target=VERSE_START[(s,1)]
        if target is not None and not any(w['g']==target and region0<=w['start']<t_s for w in out):
            u0,u1=us[-1]
            # the verse's own unit may start before t_s: letters unit = last unit that ends before t_s-0.05
            cand=[u for u in us if u[1]<=t_s+0.1]
            if cand: u0,u1=cand[-1]; consumed_to=us.index(cand[-1])
            if u1-u0>=0.5:
                best=None
                for v in letter_variants(target):
                    r=_spot_win(lp,u0,u1,text_tokens(v))
                    if r and (best is None or r[0]>best[0][0]): best=(r,v)
                if best and best[0][0]>=2.5 and best[0][1]>=-4.0:
                    (z,sc,fr,f0),v=best; ts=(f0+fr[0])*FR; te=(f0+fr[-1])*FR+0.1
                    out.append(dict(g=target,start=min(ts,u0+0.05) if ts-u0<1.0 else ts,end=max(te,ts+0.3),src='C1')); diag.append(dict(p='C1',word=WORDS[target][:3],variant=v,z=round(z,1),score=round(sc,2),t=round(ts,2),mode='probe'))
                    us=us[:consumed_to]
                elif u1-u0<=6.0 and t_s-u1<=1.7 and (best is None or best[0][0]>=0.0):
                    out.append(dict(g=target,start=u0+0.05,end=u1-0.05,src='C1')); diag.append(dict(p='C1',word=WORDS[target][:3],z=round(best[0][0],1) if best else None,t=round(u0,2),mode='structural'))
                    us=us[:consumed_to]
                elif t_s-u1<=LETTER_GAP:
                    # Neither the voiced unit alone nor the structure decided.  Reverb and noise lower the voiced mask: a held letter's quiet onset and tail fall outside the unit (the same letters score z 0.5 in the unit and 2.9 in the unit
                    # padded by LETTER_PAD s; the quiet tail may also leave a larger gap to the verse, up to LETTER_GAP s, since the evidence test decides), and the letter NAMES (alif, lam, mim) are spelled with short pauses between them, so the opening may be a CHAIN of unexplained units.  Padded unit first, then the chain.
                    wins=[(u0,u1,consumed_to)]; c0=consumed_to; cu0=u0
                    for j in range(len(cand)-2,-1,-1):
                        if us.index(cand[j])>=c0 or cu0-cand[j][1]>LETTER_JOIN or u1-cand[j][0]>LETTER_MAX_S: break
                        cu0=cand[j][0]; c0=us.index(cand[j])
                    if c0<consumed_to: wins.append((cu0,u1,c0))
                    for (w0_,w1_,cc) in wins:
                        pa,pb=max(region0,w0_-LETTER_PAD),min(t_s-0.05,w1_+LETTER_PAD); best=None
                        for v in letter_variants(target):
                            r=_spot_win(lp,pa,pb,text_tokens(v))
                            if r and (best is None or r[0]>best[0][0]): best=(r,v)
                        if best and best[0][0]>=2.5 and best[0][1]>=-4.0:
                            (z,sc,fr,f0),v=best; ts=(f0+fr[0])*FR; te=(f0+fr[-1])*FR+0.1
                            out.append(dict(g=target,start=min(ts,w0_+0.05) if ts-w0_<1.0 else ts,end=max(te,ts+0.3),src='C1')); diag.append(dict(p='C1',word=WORDS[target][:3],variant=v,z=round(z,1),score=round(sc,2),t=round(ts,2),mode='padded' if cc==consumed_to else 'chain'))
                            us=us[:cc]; break
        # (1b) the letter names, when the probe cannot place them (a held, noisy opening of 8 s) but a READER writes them: the unit right before the verse whose own text - Whisper's or the second model's - is the letters
        if target is not None and k is not None and not any(w['g']==target and region0<=w['start']<t_s for w in out):
            cand=[u for u in us if u[1]<=t_s+0.1]
            if cand:
                u0,u1=cand[-1]
                if 1.0<=u1-u0<=LETTER_READ_MAX_S and t_s-u1<=LETTER_GAP and _letters_by_readers(k,wav,u0,u1,target):
                    out.append(dict(g=target,start=u0+0.05,end=u1-0.05,src='C1')); diag.append(dict(p='C1',word=WORDS[target][:3],t=round(u0,2),mode='readers')); us=us[:us.index(cand[-1])]
        # (2) basmala (not for surah 9; 1:1 is itself the basmala)
        if 'basmala' not in have and s not in (9,) and not (s==1 and a==1) and us:
            ftxt=FORMULA_TEXT['basmala']; toks=text_tokens(' '.join(ftxt)); best=None
            for k0 in range(len(us)):
                w0=us[k0][0]; w1=us[-1][1]
                if w1-w0<1.5 or w1-w0>25: continue
                r=_spot_win(lp,w0,w1,toks)
                if r and r[1]>=-5.5 and r[0]>=5.0 and (best is None or r[0]>best[0][0]): best=(r,k0,w0,w1)
            if not best and k is not None:
                fw,uu=_formula_by_whisper(k,wav,lp,us,'basmala',diag)
                if fw:
                    out+=fw; us=[u for u in us if u!=uu]
                    for w in list(out):          # (the words that the decode laid over the basmala's sound - the tail of it read as 41:2:3-4 'ar-rahmani r-rahim', two words of another verse - are not recitation)
                        if WORDS[w['g']][0]>0 and w['src']!='C1' and uu[0]-0.2<=w['start']<=uu[1] and not any(w is x for sp in subs for x in sp['words']): out.remove(w)
            if best:
                (z,sc,fr,f0),k0,w0,w1=best; fw=_formula_words('basmala',fr,f0,ftxt); out+=fw
                diag.append(dict(p='C2',formula='basmala',z=round(z,1),score=round(sc,2),t=round(fw[0]['start'],2)))
                for w in list(out):
                    if WORDS[w['g']][0]>0 and w['src']!='C1' and w0-0.2<=w['start']<=w1 and not any(w is x for sp in subs for x in sp['words']): out.remove(w)
                us=us[:k0]
        # (3) isti'adha at the very start of the region
        if 'istiadha' not in have and us:
            ftxt=FORMULA_TEXT['istiadha']; toks=text_tokens(' '.join(ftxt)); best=None
            for k0 in range(len(us)):
              for k1 in range(len(us),k0,-1):
                w0=us[k0][0]; w1=us[k1-1][1]
                if w1-w0<1.5 or w1-w0>25: continue
                r=_spot_win(lp,w0,w1,toks)
                if r and r[1]>=-5.5 and r[0]>=5.0 and (best is None or r[0]>best[0][0]): best=(r,k1,w0,w1)
            ist_found=bool(best)
            if best:
                (z,sc,fr,f0),k1,w0,w1=best; fw=_formula_words('istiadha',fr,f0,ftxt); out+=fw
                diag.append(dict(p='C3',formula='istiadha',z=round(z,1),score=round(sc,2),t=round(fw[0]['start'],2)))
                for w in list(out):
                    if WORDS[w['g']][0]>0 and w['src']!='C1' and w0-0.2<=w['start']<=w1 and not any(w is x for sp in subs for x in sp['words']): out.remove(w)
            if not ist_found:
                # structural fallback: the isti'adha always comes right before the basmala.  The last unexplained unit before a basmala found in this region (gap <= 3.5 s, 1.5-9 s long) is the isti'adha when its own
                # Whisper text resembles it (>= 40 % of the formula's letters, >= 60 % of Whisper's, >= 8 letters; verse units never reach that: 0 of 514, best 0.42) AND the CTC probe is positive (z >= 0.5)
                bm=[w for w in out if WORDS[w['g']][0]==0 and region0-0.5<=w['start']<t_s]
                if bm:
                    b0=min(w['start'] for w in bm); cand=[u for u in us if u[1]<=b0+0.1 and b0-u[1]<=3.5 and 1.5<=u[1]-u[0]<=9.0][-1:]
                    fw,uu=_formula_by_whisper(k,wav,lp,cand,'istiadha',diag,cov=0.4,prec=0.6,min_m=8,z_gate=0.5) if (cand and k is not None) else (None,None)
                    if fw:
                        out+=fw
                        for w in list(out):
                            if WORDS[w['g']][0]>0 and w['src']!='C1' and uu[0]-0.2<=w['start']<=uu[1] and not any(w is x for sp in subs for x in sp['words']): out.remove(w)
        prev_end=S['words'][-1]['end']
    return sorted(out,key=lambda w:w['start'])
# ---------------------------------------------------------------- pass A (optional): long held word with a re-articulation dip
def pass_A(an,words,diag,min_len=1.8,min_dip=0.12,min_depth=18.0):
    """a held word (>=min_len s) whose sound is interrupted by a clear dip is sounded in two parts: two occurrences of the word
    (the same convention the editors use when they break inside a long elongation and show the word in both captions)"""
    vf=an['vf']; out=[]
    for w in words:
        if WORDS[w['g']][0]<=0 or w['end']-w['start']<min_len: out.append(w); continue
        ps=[p for p in vf.pauses_in(w['start']+0.4,w['end']-0.3,min_dip) if p['depth']>=min_depth]
        if not ps: out.append(w); continue
        p=max(ps,key=lambda q:q['dur']*q['depth'])
        out.append(dict(w,end=p['t0'])); out.append(dict(w,start=p['t1'],src='A'))
        diag.append(dict(p='A',word=WORDS[w['g']][:3],t=(round(p['t0'],2),round(p['t1'],2))))
    return sorted(out,key=lambda w:w['start'])
# ---------------------------------------------------------------- pass D: arbitration of short wrong-verse stretches
def pass_D(an,lp,words,diag):
    """A short stretch that jumps back (no pause before it) and is followed by a forward jump over missing words is, a priori,
    far more likely to be the missing words (verse continuation) than a repeat: compare the stretch with every suffix of the
    skipped words and accept the continuation unless the back-jump is clearly (>1 z) better supported."""
    vf=an['vf']; spans=regroup(words); out=list(words); drop=set()
    def sc(lpw,ws_):
        toks,cnt=run_tokens(ws_)
        if len(toks)<2 or len(lpw)<len(toks): return -9.0,-99.0,None
        s_,fr=PB.spot(lpw,toks); mu,sd=PB.null_stats(lpw,len(toks),24); return (s_-mu)/max(sd,0.25),s_,(fr,cnt)
    for si in range(1,len(spans)-1):
        ws=spans[si]['words']
        if len(ws)>3 or WORDS[ws[0]['g']][0]<=0: continue
        pv=spans[si-1]['words'][-1]; nx=spans[si+1]['words'][0]
        if WORDS[pv['g']][0]<=0 or WORDS[nx['g']][0]<=0: continue
        if not (ws[0]['g']<=pv['g'] and nx['g']>pv['g']+1): continue
        if vf.pauses_in(pv['end'],ws[0]['start'],0.25): continue                 # after a pause a repeat is plausible: keep
        miss=list(range(pv['g']+1,nx['g']))
        if not (1<=len(miss)<=8) or run_words(miss[0],len(miss)) is None: continue
        t0=ws[0]['start']-0.1; t1=ws[-1]['end']+0.1
        if t0-pv['end']>3.0 or nx['start']-t1>3.0: continue
        f0=max(0,int(t0/FR)); f1=min(len(lp),int(t1/FR)+1); lpw=lp[f0:f1]
        z0,s0,_=sc(lpw,[w['g'] for w in ws]); best=None
        for L in range(1,len(miss)+1):                                            # suffixes: the words right before the next span
            z1,s1,info=sc(lpw,miss[-L:])
            if s1>=GATE_S and z1>=GATE_Z_PRIOR and (best is None or z1>best[0]): best=(z1,s1,info,miss[-L:])
        if best:                                   # strong structural prior: pauseless back-jump vs verse continuation
            z1,s1,(fr,cnt),run=best; i=0
            for g,c in zip(run,cnt):
                if c==0: continue
                a_=(f0+fr[i])*FR; b_=(f0+fr[i+c-1])*FR+0.06; i+=c; out.append(dict(g=g,start=a_,end=max(b_,a_+0.06),src='D'))
            for w in ws: drop.add((w['g'],round(w['start'],3)))
            diag.append(dict(p='D',replaced=[WORDS[w['g']][:3] for w in ws],by=[WORDS[g][:3] for g in run],z0=round(z0,1),z1=round(z1,1),t=round(t0,2)))
    out=[w for w in out if (w['g'],round(w['start'],3)) not in drop]
    return sorted(out,key=lambda w:w['start'])
# ---------------------------------------------------------------- basmala that is really a verse (same rule as v1)
def convert_basmala(spans):
    for i,sp in enumerate(spans):
        if WORDS[sp['words'][0]['g']][0]!=0: continue
        nxt=spans[i+1] if i+1<len(spans) else None; prv=spans[i-1] if i>0 else None; base=None
        if nxt and WORDS[nxt['words'][0]['g']][:3]==(1,2,1) and nxt['words'][0]['start']-sp['words'][-1]['end']<4.0: base=VERSE_START[(1,1)]
        elif prv and prv['words'][-1]['g']==VERSE_START[(27,30)]+3 and sp['words'][0]['start']-prv['words'][-1]['end']<1.5: base=VERSE_START[(27,30)]+4
        if base is not None:
            for j,w in enumerate(sp['words']): w['g']=base+j; w['id']=WORDS[base+j]
            sp['qw0']=base; sp['qw1']=base+len(sp['words'])-1; sp.pop('formula',None)
    return spans
# ---------------------------------------------------------------- pass M: occurrence audit
M_GATE=dict(margin=float(__import__('os').environ.get('QURAN_M_MARGIN','0.5')),max_span=8.0,pad=0.1,stub=0.4)      # max_span: how far apart (START to START: a word's END is the unreliable end of a held word - a gap of 3.02 s on the GPU path against 1.0 s on the CPU path hid 24:6 w10) two occurrences may be to be audited; the likelihood test itself, not the distance, decides
def _ctc_nll(lp,f0,f1,tokens):
    import torch
    x=torch.from_numpy(np.ascontiguousarray(lp[f0:f1],dtype=np.float32)).unsqueeze(1)
    if x.shape[0]<len(tokens)+1: return 1e4
    return float(torch.nn.functional.ctc_loss(x,torch.tensor(tokens,dtype=torch.long).unsqueeze(0),torch.tensor([x.shape[0]]),torch.tensor([len(tokens)]),blank=0,reduction='sum',zero_infinity=True))
def pass_M(an,lp,words,diag,G=None):
    """OCCURRENCE AUDIT: one word or two?  Passes S (split a long word that is 'sung twice across a pause') and B (free sound = a repeat of the previous word) and others add a SECOND occurrence of a word that the
    decoder already has right next to it, on weak evidence (Whisper's TEXT: it completes words it only half hears, and a doubled consonant - 'mut-taqin' - leaves a 0.25 s closure inside ONE word that looks like a
    pause).  Found by 43:67 'al-muttaqin' shown twice (the second 9.96-11.60 s was the held note of the first), 3:89 'wa-aslahu' twice, and audited on the 101 outputs: of 31 adjacent same-word pairs 28 are not supported.
    The acoustic model decides, on RELATIVE evidence that does not depend on the scale of the posteriors: over the stretch [first.start, second.end] the CTC likelihood of the word's full token sequence ONCE against
    TWICE.  A held or sung single word can stretch over the whole stretch (CTC lets a letter span many frames), but it cannot explain a second set of different letters; a real repeat can be explained only by two
    occurrences.  Per token: real repeats -1.4 / -1.5 / -0.2 (3:191 'subhanaka', 2:185, 19:60), unsupported ones +1.5 ... +13.  Unsupported: the two are MERGED into one word covering the stretch."""
    from quran_engine.core import qdecode as QD,ctcdec as C
    G=G or M_GATE; out=sorted(words,key=lambda w:w['start']); changed=True
    while changed:
        changed=False; real=[w for w in out if WORDS[w['g']][0]>0]
        pairs=[]
        for i,x in enumerate(real):
            for y in real[i+1:]:
                if y['start']-x['start']>G['max_span']: break
                if WORDS[y['g']][:2]!=WORDS[x['g']][:2]:
                    if y['end']-y['start']<G['stub']: continue            # a short word of ANOTHER verse inside the stretch is a stray stub of the held sound (91:3: 'narun' of 90:20 for 0.12 s inside the held 'wa-n-nahari'), not speech
                    break
                if y['g']==x['g']: pairs.append((x,y))
                break                                                      # the next word of the SAME verse decides: a word between two occurrences (a repeated phrase 'a b c a b c') makes them a phrase repeat, never a doubled word
        for x,y in pairs:
            if x['g']!=y['g'] or y['start']-x['start']>G['max_span'] or y['start']<x['start']: continue
            toks=[int(t) for t in QD.TOK[QD.WSTART[x['g']]:QD.WEND[x['g']]+1] if int(t)!=C.WORD_SEP]
            if len(toks)<2: continue
            f0=max(0,int((x['start']-G['pad'])/FR)); f1=min(len(lp),int((y['end']+G['pad'])/FR)+1)
            n1=_ctc_nll(lp,f0,f1,toks); n2=_ctc_nll(lp,f0,f1,toks+[C.WORD_SEP]+toks); d=(n2-n1)/len(toks)
            if d>G['margin']:
                # WHERE does the merged word end?  The word's letters decide (monotone letter spotting over the stretch): if they continue after the pause between the two occurrences (a breath INSIDE a held word: 'u | laa'ika'
                # 40:40, 'wa | n-nahari' 91:3, 'ja | nna' 6:76) the word spans the pause (exempt from the pause clamp: otherwise the second half of the sound has no caption); if they end with the first occurrence
                # (39:63 'wa-l-ard': the second occurrence was the start of the NEXT phrase) the word keeps its own end and the pause stays a phrase boundary.
                pr=PB.probe(lp,x['start']-G['pad'],y['end']+G['pad'],[x['g']]); t_last=(pr['times'][-1]+0.06) if len(pr.get('times',[])) else x['end']
                new_end=min(y['end'],max(x['end'],t_last)); x['span_ok']=bool(new_end>x['end']+0.25); x['end']=new_end; out.remove(y); changed=True
                diag.append(dict(p='M',word=list(WORDS[x['g']][:3]),t=(round(x['start'],2),round(x['end'],2)),per_token=round(d,2),removed_src=y.get('src','q')))
                break
    return sorted(out,key=lambda w:w['start'])
EAR2_MAXRATE=11.0      # letters / s over three words in a row that recitation never exceeds (= Q_RATE['lim'], analysis2.EAR2_MAXRATE)
EAR2_ANCHOR_S=3.0     # a candidate carried by the second ear needs its structural anchor (the word it continues / leads into) within this many seconds
EAR2_PEN=1.0          # the second ear's z must beat the first ear's bar by this much (analysis2.EAR2_PEN, the same value)
N_TWIN_OV=0.6; N_OV=0.15; N_OV_MIN=0.04; N_OV_FRAC=0.6; N_NEAR=1.5; N_TRIM_MIN=0.05; N_TRIM_KEEP=0.4; N_Z=4.0; N_ISLAND_GAP=3.0          # pass N: overlap that is a conflict (s; a shorter overlap only when it covers >= N_OV_FRAC of the shorter word); neighbour distance that still counts as continuing a verse (s)
V_GAP=1.5; V_Z=4.0; V_MARGIN=2.0; V_MAXCONT=4
def pass_V(an,lp,words,diag):
    """SKIP AND RETURN.  Recitation repeats and holds words but does not SKIP words of a verse and then go back: x -> y (the text reads further, 2+ words missing, the groups follow each other without a pause between the words of the group) ... and then the next word returns to a word BEFORE y
    (found by 51:25 repeated: 'fa-qalu' (4) / 'salamun qawmun munkarun' (7 8 9, the third in 0.06 s) / 'qala' (6) 'salamun' (7) ...: the sound of 'salaman' (5) was read as 'salamun' (7), the words the decode had for 5 and 6 were
    squeezed to 0.1 s and pass Q dropped them - the group is then the only thing the sound has).  The group's sound is read again as the TEXT CONTINUATION of x - the words between x and the returning word - and the group is
    replaced when the continuation is clearly the better reading of the same sound by relative evidence (z against random Quran letters, either ear): z >= V_Z and V_MARGIN above the group's own z."""
    from quran_engine.core import ctcll as CL
    out=sorted(words,key=lambda w:w['start']); vf=an['vf']; ear=an.get('ear'); lpf=an.get('lpraw',lp)
    def z_of(a,b,toks):
        f0,f1=max(0,int(a/FR)),int(b/FR)+1
        if len(toks)<3 or f1-f0<len(toks): return -9.0
        z=CL.z_rel(lpf[f0:f1],toks)
        if z<V_Z and ear:
            l2=ear()
            if l2 is not None: z=max(z,CL.z_rel(l2[f0:f1],toks)-EAR2_PEN)
        return z
    changed=True
    while changed:
        changed=False; real=[w for w in out if WORDS[w['g']][0]>0]
        for i in range(len(real)-2):
            x,y=real[i],real[i+1]
            if WORDS[x['g']][:2]!=WORDS[y['g']][:2] or y['g']<x['g']+2 or y['start']-x['end']>V_GAP or vf.pauses_in(x['end'],y['start'],0.25): continue
            grp=[y]; j=i+2
            while j<len(real) and real[j]['g']==grp[-1]['g']+1 and real[j]['start']-grp[-1]['end']<0.45: grp.append(real[j]); j+=1
            if j>=len(real): continue
            r=real[j]
            if any(w.get('src','q') in WHISPER_SRC for w in grp): continue          # words a Whisper pass added because Whisper HEARD them keep that positive evidence
            if WORDS[r['g']][:2]!=WORDS[y['g']][:2] or r['g']>=y['g'] or r['start']-grp[-1]['end']>2.0: continue          # the return: the next word reads BACK
            cont=list(range(x['g']+1,min(r['g'],x['g']+1+V_MAXCONT)))
            if not cont: continue
            a=x['end']; b=grp[-1]['end']+0.1; tc=[int(t) for t in PB.letters_of(cont)]; tg=[int(t) for t in PB.letters_of([w['g'] for w in grp])]
            zc=z_of(a,b,tc); zg=z_of(grp[0]['start']-0.1,b,tg)
            if zc<V_Z or zc<zg+V_MARGIN: continue
            f0=max(0,int(a/FR)); sc,fr=PB.spot(lpf[f0:int(b/FR)+1],tc)
            if len(fr)!=len(tc): continue
            new=[]; i0=0
            for g in cont:
                c=len(PB.word_letters(g)); ts=(f0+fr[i0])*FR; te=(f0+fr[i0+c-1])*FR+0.06; i0+=c; new.append(dict(g=g,start=ts,end=max(te,ts+0.06),src='V'))
            if any(sum(len(PB.word_letters(new[k_+q]['g'])) for q in range(3))/max(new[k_+2]['end']-new[k_]['start'],0.05)>EAR2_MAXRATE for k_ in range(len(new)-2)): continue          # squeezed words are no continuation
            gi={id(w) for w in grp}; out=sorted([w for w in out if id(w) not in gi]+new,key=lambda w:w['start']); changed=True
            diag.append(dict(p='V',unit=(round(a,2),round(b,2)),added=[('continuation',[WORDS[g][:3] for g in cont])],removed=[WORDS[w['g']][:3] for w in grp],whisper='',z=round(float(zc),1),z_group=round(float(zg),1)))
            break
    return out
def pass_N(an,lp,words,diag):
    """TWIN OVERLAP: two words of DIFFERENT verses never share one sound.  Verses that open with the same word ('wa-ma' 81:24 / 81:25, 'wa-anna' 72:8 / 72:9) or repeat a phrase give the decoder, the unexplained-sound fill and the
    prior spotting more than one reading of the same few letters; the readings of different passes end up over the same sound (found on the generated set: 23 pairs in 509 outputs; none on the 101 real videos or the QAB
    recordings, where no two words of different verses overlap at all).  The word that does NOT continue its own verse with the words around it loses: a word's support is the number of its two time-neighbours (the
    opponent left out) that are the previous / next word of its own verse within N_NEAR s.  Equal support: both stay (nothing decides).  Two words of the SAME verse that overlap are a timing defect, never a twin, and are left alone."""
    out=sorted(words,key=lambda w:w['start'])
    # A HELD WORD never runs over its own TEXT SUCCESSOR: when the next word in time is the next word of the text (in the same verse or the first word of the next verse), the earlier one ends where it starts - first of all, so that
    # a held last word of a verse is cut back instead of being judged against the words that follow its successor (112:2:2 held over 112:3:1-3)
    real=[w for w in out if WORDS[w['g']][0]>0]
    for x,z in zip(real,real[1:]):
        if z['g']==x['g']+1 and z['start']-x['start']>=0.06 and x['end']-z['start']>N_TRIM_MIN:
            diag.append(dict(p='N',trim=list(WORDS[x['g']][:3]),end=(round(x['end'],2),round(z['start'],2)))); x['end']=z['start']
    # AN ISLAND: a word of another verse between two CONSECUTIVE words of one verse (nothing can come between 'tushrika' and 'bi': 23:62:5 / 6:152:21 / 23:62:6, 35:6:6 / 35:5:13 / 35:6:7) is a misreading of the sound of
    # one of them or of a hold, not a word (2 of 644 audited outputs; none on the 101 real videos or the QAB recordings)
    changed=True
    while changed:
        changed=False; real=[w for w in out if WORDS[w['g']][0]>0]
        for i in range(1,len(real)-1):
            p_,w_,n_=real[i-1],real[i],real[i+1]
            if WORDS[p_['g']][:2]==WORDS[n_['g']][:2]!=WORDS[w_['g']][:2] and n_['g']==p_['g']+1 and n_['start']-p_['end']<=N_ISLAND_GAP and w_['end']-w_['start']>=ISO_MIN:          # a shorter one is an isolated stub: the end of repair() removes it (and keeps the span break the segmentation was calibrated on)
                diag.append(dict(p='N',island=list(WORDS[w_['g']][:3]),t=(round(w_['start'],2),round(w_['end'],2)),between=[list(WORDS[p_['g']][:3]),list(WORDS[n_['g']][:3])])); out=[x for x in out if x is not w_]; changed=True; break
    def support(w,rest):
        r=sorted(rest+[w],key=lambda x:x['start']); i=next(j for j,x in enumerate(r) if x is w); n=0
        if i>0 and r[i-1]['g']==w['g']-1 and WORDS[r[i-1]['g']][:2]==WORDS[w['g']][:2] and w['start']-r[i-1]['end']<N_NEAR: n+=1          # same verse only: across a verse boundary a repeated pair of verses (81:24 / 81:25) would support the stray as much as the word
        if i+1<len(r) and r[i+1]['g']==w['g']+1 and WORDS[r[i+1]['g']][:2]==WORDS[w['g']][:2] and r[i+1]['start']-w['end']<N_NEAR: n+=1
        return n
    def support_any(w,rest):
        """the same count without the time order: previous / next word of its own verse anywhere within N_NEAR s (two twins that interleave in time hide each other's neighbour from `support`)"""
        n=0
        for d in (-1,1):
            if any(r['g']==w['g']+d and WORDS[r['g']][:2]==WORDS[w['g']][:2] and -N_TWIN_OV<(w['start']-r['end'] if d<0 else r['start']-w['end'])<N_NEAR for r in rest): n+=1
        return n
    def chain_len(w,rest):
        """how many consecutive words of its own verse stand with it (each within N_NEAR s of the next one): a stray pair next to the five words of the real verse"""
        same=[r for r in rest if WORDS[r['g']][:2]==WORDS[w['g']][:2] and r['g']!=w['g']]; n=1
        for d in (-1,1):
            cur=w
            while True:
                gap=lambda r:(cur['start']-r['end']) if d<0 else (r['start']-cur['end'])
                c=[r for r in same if r['g']==cur['g']+d and -N_TWIN_OV<gap(r)<N_NEAR]          # a repeated verse has several copies of every word: the one next in time (not an earlier recitation of the verse) continues the chain
                if not c: break
                cur=min(c,key=gap); n+=1
        return n
    changed=True
    while changed:
        changed=False; real=[w for w in out if WORDS[w['g']][0]>0]
        for i,x in enumerate(real):
            for y in real[i+1:]:
                if y['start']>=x['end']: break
                if WORDS[x['g']][:2]==WORDS[y['g']][:2] or abs(x['g']-y['g'])==1: continue          # the same verse (a timing defect), or the NATURAL NEIGHBOURS across a verse boundary (the held last word of one verse and the first word of the next are never twins: see the trim below)
                ov=min(x['end'],y['end'])-max(x['start'],y['start']); md=min(x['end']-x['start'],y['end']-y['start'])
                if not (ov>N_OV or (ov>N_OV_MIN and ov>=N_OV_FRAC*md)): continue
                rest=[w for w in real if w is not x and w is not y]; sx,sy=support(x,rest),support(y,rest)
                if sx!=sy and support_any(x,rest)==support_any(y,rest):          # the two differ only in how the twins interleave in time: the verse that continues with MORE words wins
                    cx,cy=chain_len(x,rest),chain_len(y,rest)
                    if cx!=cy: sx,sy=cx,cy
                if sx==sy: continue
                lose=x if sx<sy else y; keep=y if lose is x else x
                if len(Q[str(WORDS[lose['g']][0])]['verses'][WORDS[lose['g']][1]-1]['words'])==1 and max(sx,sy)<2: continue          # the only word of a one-word verse ('Alif Lam Mim', 55:1) goes only against a word that is clearly in its context
                if lose['end']-lose['start']<ISO_MIN and not (ov>=0.9*(lose['end']-lose['start']) and max(sx,sy)>=1): continue          # a stub: an isolated one (a single-word span) is removed by the end of repair() as it always was (the span break it leaves is what the segmentation was calibrated on); a stub inside a chain stays; unless it lies entirely (90 %) under a word that has support: that is an artefact of the placement of the word over it, not a chain
                out=[w for w in out if w is not lose]; changed=True
                diag.append(dict(p='N',word=list(WORDS[lose['g']][:3]),t=(round(lose['start'],2),round(lose['end'],2)),kept=list(WORDS[keep['g']][:3]),overlap=round(ov,2)))
                break
            if changed: break
    # A HOLD never runs over the sound of the next word of its own verse: the earlier word ends where the later one starts (a word held 2.3 s whose tail lies 0.3 s over the next word, a repeat that restarts under the
    # held end of the previous pass).  Only when the earlier word keeps a real duration (>= N_TRIM_KEEP of its length and >= 0.1 s): a stack of mistimed words (the end of one is the middle of another) is not a hold and is left as the defect it is.
    real=sorted([w for w in out if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    for x,y in zip(real,real[1:]):
        if (WORDS[x['g']][:2]!=WORDS[y['g']][:2] and y['g']!=x['g']+1) or x['g']==y['g'] or x['end']-y['start']<=N_TRIM_MIN: continue
        ne=y['start']
        if ne-x['start']>=max(0.1,N_TRIM_KEEP*(x['end']-x['start'])):
            diag.append(dict(p='N',trim=list(WORDS[x['g']][:3]),end=(round(x['end'],2),round(ne,2)))); x['end']=ne
    # WHAT IS LEFT is a word that lies over the sound of its neighbours: (a) the earlier word has a LATER word of the verse (a held 'sung' word the decoder stretched over three words that the fill passes then put in front of it:
    # 35:7:6 over 35:7:3-5): it is searched again after the words it overlaps, by relative evidence (a monotone letter alignment against random Quran letters, z >= N_Z) and moved there, or kept as it is;
    # (b) the later word starts under the earlier one (a word that begins while the previous word is still sounding): the boundary is the middle of the overlap
    real=sorted([w for w in out if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    for x in list(real):
        ys=[y for y in real if y is not x and WORDS[y['g']][:2]==WORDS[x['g']][:2] and y['g']<x['g'] and y['start']>x['start'] and min(x['end'],y['end'])-y['start']>N_OV]
        if not ys: continue
        t0=max(y['end'] for y in ys); nxt=[w for w in real if w is not x and w['start']>=t0-0.05]; t1=min(nxt[0]['start']+0.1 if nxt else t0+6.0,t0+6.0); nl=len(PB.word_letters(x['g']))
        if x['end']-x['start']>=ISO_MIN and any(w['g']==x['g'] and t0-0.05<=w['start']<=t0+6.0 for w in real if w is not x):          # the same word is decoded properly right after the words it overlaps: the stretched one is its stray first reading
            diag.append(dict(p='N',dropped=list(WORDS[x['g']][:3]),t=(round(x['start'],2),round(x['end'],2)))); out=[w for w in out if w is not x]; real=[w for w in real if w is not x]; continue
        if t1-t0<0.04*nl: continue
        pr=PB.probe(lp,t0,t1,[x['g']])
        if pr['z']>=N_Z and len(pr['times'])>=2:
            a,b=float(pr['times'][0]),float(pr['times'][-1])+0.06
            diag.append(dict(p='N',moved=list(WORDS[x['g']][:3]),was=(round(x['start'],2),round(x['end'],2)),now=(round(a,2),round(b,2)),z=round(float(pr['z']),1))); x['start'],x['end']=a,b
            real.sort(key=lambda w:w['start'])
    real=sorted([w for w in out if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    for x,y in zip(real,real[1:]):
        if (WORDS[x['g']][:2]!=WORDS[y['g']][:2] and y['g']!=x['g']+1) or x['g']>=y['g'] or x['end']-y['start']<=N_OV: continue
        m=0.5*(y['start']+x['end'])          # nothing says which of the two is early / late: the boundary is the middle of the overlap
        if m-x['start']>=0.05 and y['end']-m>=max(0.1,N_TRIM_KEEP*(y['end']-y['start'])):
            diag.append(dict(p='N',boundary=[list(WORDS[x['g']][:3]),list(WORDS[y['g']][:3])],was=(round(x['end'],2),round(y['start'],2)),now=round(m,2))); x['end']=y['start']=m
    return sorted(out,key=lambda w:w['start'])
ORPHAN_GAP=4.0
# ---------------------------------------------------------------- placement audit (the end of a chain that nothing in the sound supports where it stands, with unexplained sound after it)
J_GATE=dict(free_min=3.0,min_run=3,max_run=30,min_letters=8,z_bad=2.0,z_new=3.0,gain=2.5,max_rate=14.0,hold=0.6,max_span3=45.0,first=6.0,gap=3.5,window=60.0,voiced=0.5,pause_max=0.8)
def pass_J(an,lp,words,diag,k,wav,G=None):
    """PLACEMENT.  Under heavy reverberation the decoder can put the end of a recited chain where the sound is not: the letters of nine words of 41:30 spiked within five seconds while the recitation of those words went on
    for twenty seconds after them (a slowly recited recording in a reverberant hall with loudspeaker and noise).  The words are decoded, so nothing 'misses', but they are shown where nobody says them and the sound that
    really holds them stays unexplained.  The signature: the end of a chain of consecutive Quran words of one surah (the last 3 .. 30 words, >= 8 letters) that is NOT supported where it stands (z < z_bad, the first ear, the
    second ear - EAR2_PEN) and is followed by a stretch of voiced sound that no word of any kind explains (>= free_min s up to the next word).  Those last words are laid again over the stretch between the word before
    them and the next word by a monotone CTC letter alignment (the placement of pass U and L), the number of words that gains most; they move when the words are supported there (z >= z_new, first ear, else second ear,
    else - for a recording the first two ears cannot hear - the third ear alone, asked ONCE per chain for the whole stretch), clearly better than where they stand (gain >= `gain`), at a human rate."""
    from quran_engine.core import probe as PB
    G=G or J_GATE; out=sorted(words,key=lambda w:w['start']); real=[w for w in out if WORDS[w['g']][0]>0]; ear=an.get('ear') if an.get('failing') else None; ear3=an.get('ear3'); dur=an['dur']; vf=an['vf']          # (the second ear only for a recording the first decode failed on: asking it loads it for the whole recording)
    nlet=lambda gs: len(PB.letters_of(list(gs)))
    def zp(L,t0,t1,gs): return PB.probe(L[0],t0-L[1],t1-L[1],gs,m=40)['z'] if t1-t0>0.05 and nlet(gs)>=2 else -9.0
    def zs(L,t0,t1,gs):
        z=zp(L,t0,t1,gs)
        if z<G['z_new'] and ear and L[1]==0.0 and L[0] is lp:
            l2=ear()
            if l2 is not None: z=max(z,zp((l2,0.0),t0,t1,gs)-EAR2_PEN)
        return z
    units=vf.units(0.25); i=0; chains=[]
    while i<len(real):
        j=i
        while (j+1<len(real) and real[j+1]['g']==real[j]['g']+1 and WORDS[real[j+1]['g']][0]==WORDS[real[j]['g']][0] and real[j+1]['start']>=real[j]['start']
               and real[j+1]['start']-real[j]['end']<G['free_min']): j+=1          # a chain ends where the surah or the time between consecutive words says so
        chains.append(real[i:j+1]); i=j+1
    def place(L,gs,lo,hi):
        rr=PB.probe(L[0],lo-L[1],hi-L[1],gs,m=40); tm=[x+L[1] for x in rr['times']]
        if len(tm)!=rr['n']: return None
        nl=[nlet([g]) for g in gs]; ii=0; ft=[]; lt=[]
        for c in nl: ft.append(float(tm[ii])); lt.append(float(tm[ii+c-1])); ii+=c
        end=lambda m: (ft[m+1] if ft[m+1]-lt[m]<=G['hold'] else lt[m]+0.06) if m+1<len(gs) else lt[m]+0.06
        new=[(g,max(ft[m],lo),min(end(m),hi,max(ft[m],lo)+max(2.5,1.0+0.3*nl[m]))) for m,g in enumerate(gs)]
        if any(e_-s_<0.06 for _,s_,e_ in new) or nlet(gs)/(new[-1][2]-new[0][1])>G['max_rate']: return None
        if new[0][1]-lo>G['first'] or any(b_[1]-a_[2]>G['gap'] for a_,b_ in zip(new,new[1:])): return None          # the words lie close behind the word before them and close to each other
        def _silent(s_,e_):
            if sum(max(0.0,min(b,e_)-max(a,s_)) for a,b in units)>=G['voiced']*(e_-s_): return False
            m=0.5*(s_+e_); pe=max([b for a,b in units if b<=m]+[0.0]); ns=min([a for a,b in units if a>=m]+[1e9]); return ns-pe>=G['pause_max']
        if any(_silent(s_,e_) for _,s_,e_ in new): return None          # no word lies in a pause
        return new
    for chain in chains:
        if len(chain)<G['min_run']: continue
        last=chain[-1]; nxt=[w for w in out if w['start']>=last['end']-1e-6 and all(w is not c for c in chain)]; free_end=min(nxt[0]['start'] if nxt else dur,last['end']+G['window'])          # the next word of ANY kind (the basmala and isti'adha are sound that is explained)
        free=sum(max(0.0,min(b,free_end)-max(a,last['end'])) for a,b in units)          # voiced sound after the chain that no word explains
        if free<G['free_min']: continue
        cand=[]          # (run, gs, lo, z_cur)
        for L_ in range(min(len(chain),G['max_run']),G['min_run']-1,-1):
            run=chain[-L_:]; gs=[w['g'] for w in run]
            if nlet(gs)<G['min_letters']: continue
            lo=max([w['end'] for w in out if w['end']<=run[0]['start']+1e-6 and all(w is not c for c in run)]+[0.0])
            z_cur=zs((lp,0.0),run[0]['start'],run[-1]['end'],gs)
            if z_cur>=G['z_bad'] or free_end-lo<=(run[-1]['end']-run[0]['start'])+1.0: continue
            cand.append((run,gs,lo,z_cur))
        if not cand: continue
        def best_of(L,name,zcur_of):
            best=None
            for run,gs,lo,z_cur in cand:
                new=place(L,gs,lo,free_end)
                if new is None: continue
                z_new=zp(L,new[0][1],new[-1][2],gs) if name=='ear3' else zs(L,new[0][1],new[-1][2],gs); z_c=zcur_of(run,gs,z_cur)
                if z_new>=G['z_new'] and z_new>=z_c+G['gain'] and (best is None or z_new-z_c>best[0]): best=(z_new-z_c,run,new,name,z_c,z_new)
            return best
        best=best_of((lp,0.0),'main/fc',lambda run,gs,z_cur: z_cur)
        if best is None and ear3 is not None:          # the first two ears cannot place or confirm it: the third ear, once for the widest stretch of this chain
            lo_w=min(c[2] for c in cand)
            if free_end-lo_w<G['max_span3']:
                r3=ear3(lo_w,free_end)
                if r3 is not None and r3[0] is not None: best=best_of(r3,'ear3',lambda run,gs,z_cur,r3=r3: zp(r3,run[0]['start'],run[-1]['end'],gs))
        if best:
            _,run,new,name,z_c,z_new=best
            for w,(g,s_,e_) in zip(run,new): w['start'],w['end']=round(s_,3),round(e_,3)
            diag.append(dict(p='J',unit=(round(new[0][1],2),round(new[-1][2],2)),added=[],removed=[],moved=[WORDS[g][:3] for g,_,_ in new],whisper='',z_cur=round(float(z_c),1),z_new=round(float(z_new),1),ear=name))
    return sorted(out,key=lambda w:w['start'])
# ---------------------------------------------------------------- continuity (the last word of the pipeline: nothing the recitation holds may stay unsaid)
S_GATE=dict(max_words=4,max_letters=18,fit_lo=0.55,fit_hi=2.2,long_s=1.5,min_island=0.2,min_word=0.08,stray_z=2.0,z_floor=-3.0,heard_max=0.5)          # structural fill (pass L): a hole between two captioned words of one verse that the sound has room for
L_GATE=dict(max_miss=40,probe_z=2.0,ear_pen=1.0,hold=0.6,max_rate=14.0,min_word=0.08,pad=0.05,donor_drop=1.0,stray_margin=-1.0,max_stray=2,max_span3=45.0,structural=False,only_structural=False,ext_free=1.2,ext_z=5.0,ext_z3=4.0,ext_words=60,ext_verses=2,ext_first=6.0,ext_gap=3.5,ext_window=60.0,voiced=0.5,pause_max=0.8)
held_spans=lambda an,a,b: __import__('quran_engine.core.tail',fromlist=['_']).owned_spans(an,a,b)          # (the sound next to a gap that its neighbours own: tools/tail.py)
L_STRUCT=dict(L_GATE,structural=True,only_structural=True)          # the last pass: what the structure demands and no ear confirms
def pass_L(an,lp,words,diag,k,wav,G=None):
    """CONTINUITY.  Two words that follow each other in time and in the same surah, but not in the text (Quran words missing between them), mean either that the reciter jumped over the words or that the engine
    lost them.  A reciter does not skip words inside a verse: the words are put back when the SOUND between the two words holds them, whatever pass removed them (pass F / Q / T dropped a sandwiched word, the decoder
    read only a spike of it, a twin verse took its place).  The missing words are laid over the stretch from the first neighbour to the second one TOGETHER with both neighbours by a monotone CTC letter alignment (the
    placement of pass U): word start = its first letter, end = its last letter + 0.06 s, a held neighbour gives up the time its own letters do not use.  They are accepted when their own letters are found in the span they get
    (z >= probe_z against random Quran letter strings of the same length; first ear, else the second ear - EAR2_PEN; else, for a recording the first two ears cannot hear, the third ear places and tests them alone;
    a single letter: its posterior), the neighbour keeps its evidence, and a group of 4 or more letters is spoken at no more than max_rate letters / s.  A gap that cannot hold the words (the neighbours abut: a real skip)
    gets nothing.  A word of another verse that stands in the gap (a twin's reading of the same sound) is replaced when the missing words are not clearly worse supported than it is."""
    from quran_engine.core import probe as PB
    G=G or L_GATE; out=sorted(words,key=lambda w:w['start']); real=[w for w in out if WORDS[w['g']][0]>0]; ear=an.get('ear'); ear3=an.get('ear3'); rows=[]; add=[]; drop=set(); r3c={}; vf_units=an['vf'].units(0.25) if an.get('vf') is not None else []
    nlet=lambda gs: len(PB.letters_of(list(gs)))
    def vfrac(s_,e_):          # the share of a word's span that lies in voiced sound (no voiced sound = a pause: the reciter dropped the words or the engine invents them out of noise)
        return sum(max(0.0,min(b,e_)-max(a,s_)) for a,b in vf_units)/max(e_-s_,1e-6)
    def silent(s_,e_):          # a word lies in a PAUSE: little voiced sound under it AND the gap between the voiced units around it lasts pause_max s or more (a breath of 0.6 s between two words is not one)
        if vfrac(s_,e_)>=G['voiced']: return False
        m=0.5*(s_+e_); pe=max([b for a,b in vf_units if b<=m]+[0.0]); ns=min([a for a,b in vf_units if a>=m]+[1e9])
        return ns-pe>=G['pause_max']
    def trim_silent(t,side=None):
        """the words at the ends of a placed run whose span has no voiced sound (< voiced) are dropped; an empty result = nothing to add"""
        if not vf_units: return t
        t=list(t)
        if side in (None,'tail') :
            while t and silent(t[-1][1],t[-1][2]): t.pop()
        if side in (None,'head'):
            while t and silent(t[0][1],t[0][2]): t.pop(0)
        if side is None:
            while t and silent(t[-1][1],t[-1][2]): t.pop()
        return t
    def zp(L,t0,t1,gs):
        return PB.probe(L[0],t0-L[1],t1-L[1],gs,m=40)['z'] if t1-t0>0.05 and nlet(gs)>=2 else -9.0
    def zs(L,t0,t1,gs):
        z=zp(L,t0,t1,gs)
        if z<G['probe_z'] and ear and L[1]==0.0 and L[0] is lp:          # the second ear helps the first one's alignment, never the third's
            l2=ear()
            if l2 is not None: z=max(z,zp((l2,0.0),t0,t1,gs)-G['ear_pen'])
        return z
    def ears_hear(t0,t1,V,rl):
        """the ears hear letters in the free sound at more than heard_max of the pace of the recitation: that sound is somebody's other words (speech, another recitation), not words the ears missed"""
        return len(CP._letter_times(lp,t0,t1))>S_GATE['heard_max']*rl*V
    def evaluate(a,miss,b,stray,L):
        gs=[a['g']]+miss+[b['g']]; extra=[]
        r=PB.probe(L[0],a['start']-G['pad']-L[1],b['end']+G['pad']-L[1],gs,m=40); tm=[x+L[1] for x in r['times']]
        if len(tm)!=r['n']: return None,['align'],extra
        nl=[nlet([g]) for g in gs]; i=0; ft=[]; lt=[]
        for c in nl: ft.append(float(tm[i])); lt.append(float(tm[i+c-1])); i+=c
        end=lambda j: ft[j+1] if ft[j+1]-lt[j]<=G['hold'] else lt[j]+0.06
        t=[(g,ft[j+1],end(j+1)) for j,g in enumerate(miss)]
        t=[(g,s_,min(e_,b['start'],s_+max(2.5,1.0+0.3*nlet([g])))) for g,s_,e_ in t]          # the neighbour after the gap keeps its start; no word is held longer than a plausible hold (cap_holds): over a long gap the letters of one word may be spread far apart
        if any(e_-s_<G['min_word'] for _,s_,e_ in t): return None,['room'],extra
        t=trim_silent(t)
        if not t: return None,['silent'],extra
        miss=[g for g,_,_ in t]          # the words that are laid (the ends of the run that lie in a pause are not)
        nn=nlet(miss)
        if nn>=4 and nn/(t[-1][2]-t[0][1])>G['max_rate']: return None,['rate'],extra
        a_end=min(a['end'],t[0][1]) if a['end']>t[0][1] else a['end']
        if a_end-a['start']<0.08: return None,['donor'],extra
        if a_end<a['end']-1e-6 and zp(L,a['start'],a_end,[a['g']])<zp(L,a['start'],a['end'],[a['g']])-G['donor_drop']: return None,['donor'],extra
        z=zs(L,t[0][1],t[-1][2],miss)
        if z<G['probe_z']: return (t,a_end,z),['weak'],extra
        zst=[zs(L,x['start'],x['end'],[x['g']]) for x in stray]; extra=[round(float(v),1) for v in zst]
        if any(v>z-G['stray_margin'] for v in zst): return (t,a_end,z),['stray'],extra          # a word of another verse in the gap: the missing words must not be clearly worse supported than it
        return (t,a_end,z),[],extra
    from quran_engine.core import complete as CP,slots as SL
    def evaluate_isl(a,miss,b,stray,L):
        """the missing words in the VOICED ISLANDS of the gap on their own (a pause is not a place for Quran words and the held tail of a neighbour has its own owner): each cluster of islands alone, and all islands
        together; the words are laid by an alignment that can use island frames only.  -> (placed run, z) or None"""
        spans=[(w['start'],w['end']) for w in out if WORDS[w['g']][0]==0]+[(w['start'],w['end']) for w in real if all(w is not x for x in stray)]
        isl=SL.islands(vf_units,spans,a['end'],b['start'],G['pad']); cl=SL.clusters(isl,G['pause_max'])
        if not cl: return None
        opts=[[c] for c in cl]+([cl] if len(cl)>1 else []); nn=nlet(miss); best=None
        for opt in opts:
            ii=[iv for iv in isl if any(c0-1e-6<=iv[0] and iv[1]<=c1+1e-6 for c0,c1 in opt)]; t0=opt[0][0]-G['pad']; t1=opt[-1][1]+G['pad']; dur=sum(e-s_ for s_,e in ii)
            if nn>=4 and nn/max(dur,1e-3)>G['max_rate']: continue
            z,t=CP.probe_masked(L,ii,t0,t1,miss)
            if z is None: continue
            if z<G['probe_z'] and ear and L[1]==0.0 and L[0] is lp:
                l2=ear()
                if l2 is not None:
                    z2,t2=CP.probe_masked((l2,0.0),ii,t0,t1,miss)
                    if z2 is not None and z2-G['ear_pen']>z: z,t=z2-G['ear_pen'],t2
            t=[(g,s_,min(e_,s_+max(2.5,1.0+0.3*nlet([g])))) for g,s_,e_ in t]
            if any(e_-s_<G['min_word'] for _,s_,e_ in t) or t[0][1]<a['end']-1e-6 or t[-1][2]>b['start']+1e-6: continue
            if best is None or z>best[1]: best=(t,z)
        return best
    def anchored(w,side,depth=1):
        """a word the structure can lean on: `depth` more captions of the same verse continue it on the far side (before a hole's left neighbour, after its right one), and no other caption overlaps it in time (a lone word
        of another verse, a twin phrase in the wrong place and a word that two readings share are no anchors)"""
        idx=next((q for q,x in enumerate(real) if x is w),None)
        if idx is None: return False
        for d in range(1,depth+1):
            q=idx+side*d
            if not (0<=q<len(real)) or real[q]['g']!=w['g']+side*d or abs(real[q]['start' if side>0 else 'end']-w['start' if side<0 else 'end'])>3.0: return False
        return not any(x is not w and min(x['end'],w['end'])-max(x['start'],w['start'])>0.05 for x in real)
    def structural(a,miss,b,stray):
        """STRUCTURE WITHOUT EARS.  Two captioned words of one surah with Quran words missing between them, sound between them that no caption explains and room for the words at the reciter's own pace: the words were recited
        and the ears (a cough, a pop, a stretch of reverb, a held vowel) did not hear them - a reciter does not leave words out of a verse, and a gap that fits them is the proof that they were not skipped (a skipped
        word leaves no room).  The words are laid over the voiced sound of the gap, in proportion to their letters.  Refused when there are more than max_words words, when the free sound is much shorter or longer than the
        words need at the pace of the neighbours (fit), when a word of another verse in the gap is supported by the ears (stray_z) or when the ears hear LETTERS there that contradict the words (z_floor).  -> (placed run, z) or None"""
        S=S_GATE; nn=nlet(miss)
        if not vf_units or len(miss)>S['max_words'] or nn>S['max_letters']: return None
        if not (anchored(a,-1) and anchored(b,+1)): return None
        rl=CP._local_rate(real,0.5*(a['end']+b['start']),20.0) or CP._local_rate(real,0.5*(a['end']+b['start']),60.0)
        if rl is None: return None
        gone={id(x) for x in stray}
        spans=[(w['start'],w['end']) for w in out if WORDS[w['g']][0]==0]+[(w['start'],w['end']) for w in real if id(w) not in gone]
        spans+=held_spans(an,a,b)          # a held vowel of the word before (or the sung opening of the word after) is that word's own sound, not room for words nobody said
        isl=SL.islands(vf_units,spans,a['end'],b['start'],G['pad'],S['min_island']); cl=SL.clusters(isl,G['pause_max'])
        if not cl: return None
        best=None
        for c0,c1 in cl:
            ii=[iv for iv in isl if c0-1e-6<=iv[0] and iv[1]<=c1+1e-6]; V=sum(y-x for x,y in ii)
            if best is None or V>best[0]: best=(V,ii)
        V,ii=best; fit=V*rl/nn
        if not (S['fit_lo']<=fit<=S['fit_hi']) and not (V<=nn/rl+S['long_s'] and fit>=S['fit_lo']): return None
        if ears_hear(ii[0][0],ii[-1][1],V,rl): return None
        # the words, in proportion to their letters, along the islands
        tot=sum(nlet([g]) for g in miss); t=[]; acc=0.0
        def at(x):
            r=x
            for s_,e_ in ii:
                if r<=e_-s_+1e-9: return s_+r
                r-=e_-s_
            return ii[-1][1]
        for g in miss:
            n_=nlet([g]); t.append((g,at(V*acc/tot),at(V*(acc+n_)/tot))); acc+=n_
        if any(e_-s_<S['min_word'] for _,s_,e_ in t): return None
        for x in stray:
            if zs((lp,0.0),x['start'],x['end'],[x['g']])>=S['stray_z']: return None          # the ears support the word of another verse that stands there
        z=zs((lp,0.0),t[0][1],t[-1][2],miss)
        if z<S['z_floor']: return None
        return t,z,fit
    for i,a in enumerate(real[:-1]):
        if id(a) in drop: continue          # a stray that the missing words replaced is no neighbour any more
        for s in range(G['max_stray']+1):
            if i+1+s>=len(real): break
            b=real[i+1+s]; stray=real[i+1:i+1+s]; sa=WORDS[a['g']][0]
            if WORDS[b['g']][0]!=sa or b['g']-a['g']<2 or b['g']-a['g']-1>G['max_miss'] or b['start']<a['start']: continue
            miss=list(range(a['g']+1,b['g']))
            if any(x['g'] in miss or WORDS[x['g']][0]==sa and a['g']<x['g']<b['g'] for x in stray): continue          # a decoded word of the gap itself: not a stray
            if s and any(x['g']==a['g']+1 or x['g']==b['g']-1 or x['start']<a['start'] or x['end']>b['end'] for x in stray): continue          # a stray continues neither neighbour and lies between them
            if G.get('only_structural'): res,why,extra=None,['weak'],[]; ear_used='structure'          # (the evidence passes ran before: this pass places only what the structure demands)
            else: res,why,extra=evaluate(a,miss,b,stray,(lp,0.0)); ear_used='main/fc'
            if why and why[0] in ('silent','weak','rate','room','align') and vf_units and not G.get('only_structural'):          # the whole gap holds a pause or the held tail of a neighbour: the words may stand in an island of it
                ri=evaluate_isl(a,miss,b,stray,(lp,0.0))
                if ri is not None and ri[1]>=G['probe_z'] and not (stray and any(zs((lp,0.0),x['start'],x['end'],[x['g']])>ri[1]-G['stray_margin'] for x in stray)):
                    res=(ri[0],a['end'],ri[1]); why=[]; ear_used='island'
            if why and why[0] in ('weak','align','room','rate') and ear3 is not None and not G.get('only_structural') and real[min(i+1+G['max_stray'],len(real)-1)]['end']-a['start']<G['max_span3']:          # (a deaf first ear also squeezes the placement: 'room' / 'rate' of ITS alignment are no verdict)
                if i not in r3c:          # the first two ears cannot place or confirm it: the third ear alone, ONCE per neighbour, on the widest stretch that its candidates need
                    wide=real[min(i+1+G['max_stray'],len(real)-1)]; r3c[i]=ear3(a['start']-G['pad'],wide['end']+G['pad'])
                r3=r3c[i]
                if r3 is not None and r3[0] is not None:
                    res3,why3,extra3=evaluate(a,miss,b,stray,r3)
                    if not why3: res,why,extra,ear_used=res3,why3,extra3,'ear3'
            if why and why[0] in ('weak','rate','room','align') and G.get('structural',True):          # no ear hears the words: the structure decides
                sr=structural(a,miss,b,stray)
                if sr is not None: res=(sr[0],a['end'],sr[1]); why=[]; ear_used='structure'; extra=[round(float(sr[2]),2)]
            rows.append(dict(a=WORDS[a['g']][1:3],b=WORDS[b['g']][1:3],miss=[WORDS[g][1:3] for g in miss],stray=[WORDS[x['g']][:3] for x in stray],gap=round(float(b['start']-a['end']),2),z=None if not res else round(float(res[2]),1),zstray=extra,ear=ear_used,ok=not why,why=why))
            if not why:
                t,a_end,z=res; a['end']=round(a_end,3)
                for g,s_,e_ in t: add.append(dict(g=g,start=round(s_,3),end=round(e_,3),src='L'))
                if ear_used=='structure': an.setdefault('inferred',[]).extend((g,round(s_,3),round(e_,3)) for g,s_,e_ in t)          # placed by the structure alone: the result says so (qjson2 words_inferred)
                for x in stray: drop.add(id(x))
                diag.append(dict(p='L',unit=(round(t[0][1],2),round(t[-1][2],2)),added=[('hole',[WORDS[g][:3] for g,_,_ in t])],removed=[WORDS[x['g']][:3] for x in stray],whisper='',z=round(float(z),1),ear=ear_used))
                break
    cur=sorted([w for w in out if id(w) not in drop]+add,key=lambda w:w['start'])
    # ---- EXTENSION.  A chain that ends (or starts) in the middle of its verse, with voiced sound after (before) it that no word of any kind explains and no word of the same surah further on to lead into (that would be a
    # hole, above): the recitation goes on.  ONE candidate is laid with the chain's last (first) word by the letter alignment: the words that finish the verse and the next ext_verses verses (at most ext_words words); it is cut
    # at the prefix whose z over its own span is the highest (words that nobody recited dilute the z of the whole run: the cut drops them), and taken when that z is >= ext_z (first ear; the second ear and, with ext_z3, the third ear
    # only on a recording the first decode failed on, `an['failing']`).  The new words must lie close behind the chain (the first within ext_first s, no gap of more than ext_gap s between them), at a human rate,
    # and the neighbour keeps its sound.  Nothing is added when the next word of the text is already there (a repeat that follows), and the same for the words before the first word of a chain.
    def zext(L,t0,t1,gs):
        z=zp(L,t0,t1,gs)
        if z<G['ext_z'] and failing and ear and L[1]==0.0 and L[0] is lp:
            l2=ear()
            if l2 is not None: z=max(z,zp((l2,0.0),t0,t1,gs)-G['ear_pen'])
        return z
    def ext_place(L,donor,new,side,lo,hi,gate,use_z):
        gs=([donor['g']]+new) if side=='tail' else (new+[donor['g']])
        r=PB.probe(L[0],lo-L[1],hi-L[1],gs,m=40); tm=[x+L[1] for x in r['times']]
        if len(tm)!=r['n']: return None
        nl=[nlet([g]) for g in gs]; ii=0; ft=[]; lt=[]
        for c in nl: ft.append(float(tm[ii])); lt.append(float(tm[ii+c-1])); ii+=c
        end=lambda j: (ft[j+1] if ft[j+1]-lt[j]<=G['hold'] else lt[j]+0.06) if j+1<len(gs) else lt[j]+0.06
        if side=='tail': t=[(g,max(ft[j+1],lo),min(end(j+1),hi,ft[j+1]+max(2.5,1.0+0.3*nl[j+1]))) for j,g in enumerate(new)]; dn=(donor['start'],min(donor['end'],ft[1]))
        else: t=[(g,max(ft[j],lo),min(end(j),ft[j]+max(2.5,1.0+0.3*nl[j]))) for j,g in enumerate(new)]; dn=(max(donor['start'],ft[-1]),donor['end'])
        if dn[1]-dn[0]<0.08: return None
        # the run ends where a word has no room (< min_word s) or where two new words are more than ext_gap s apart: only the words before that point (after it, for the head) are candidates
        ok=[(e_-s_>=G['min_word']) for _,s_,e_ in t]; gapok=[True]+[(b_[1]-a_[2]<=G['ext_gap']) for a_,b_ in zip(t,t[1:])]
        if side=='tail':
            q=next((q for q in range(len(t)) if not (ok[q] and gapok[q])),len(t)); t=t[:q]
        else:
            q=next((q for q in range(len(t)-1,-1,-1) if not (ok[q] and (q==len(t)-1 or gapok[q+1]))),-1); t=t[q+1:]
        if not t: return None
        if vf_units:          # the first new word (next to the neighbour) must stand in voiced sound (a pause there = the recitation stopped), the far end of the run is trimmed to voiced sound
            near=t[0] if side=='tail' else t[-1]
            if silent(near[1],near[2]): return None
            t=trim_silent(t,side)
            if not t: return None
        if (t[0][1]-donor['end'] if side=='tail' else donor['start']-t[-1][2])>G['ext_first']: return None
        n=len(t); zs_=[]
        for k in range(1,n+1):          # the prefix (tail) / suffix (head) that its own sound supports best
            part=t[:k] if side=='tail' else t[n-k:]; gk=[g for g,_,_ in part]
            if nlet(gk)<2: continue
            if nlet(gk)>=4 and nlet(gk)/(part[-1][2]-part[0][1])>G['max_rate']: continue
            z=use_z(L,part[0][1],part[-1][2],gk)
            zs_.append((z,part))
        if not zs_: return None
        zmax=max(z for z,_ in zs_); tol=max(0.5,0.05*abs(zmax))
        z,part=[(z_,p_) for z_,p_ in zs_ if z_>=zmax-tol][-1]          # the longest run whose z is within a tolerance of the best (the words that nobody recited lower it by 2 and more each)
        if z<gate: return None
        if zp(L,dn[0],dn[1],[donor['g']])<zp(L,donor['start'],donor['end'],[donor['g']])-G['donor_drop']: return None
        return z,part,dn
    def ext_cand(a,side):
        """the candidates, each laid on its own (unspoken words in front of the true ones push them out of place): the words that finish the verse, the same and the next verse, ... (before the chain: the words from the verse's
        start up to the word, the same and the previous verse, ...), at most ext_verses verses and ext_words words"""
        s_,ay,wi=WORDS[a['g']]; verses=Q[str(s_)]['verses']; nv=len(verses); out_=[]
        for q in range(0,G['ext_verses']+1):
            if side=='tail':
                v=ay+q
                if v>nv: break
                last=VERSE_START[(s_,v)]+len(verses[v-1]['words'])-1; c=list(range(a['g']+1,min(last,a['g']+G['ext_words'])+1))
            else:
                v=ay-q
                if v<1: break
                c=list(range(max(VERSE_START[(s_,v)],a['g']-G['ext_words']),a['g']))
            c=[g for g in c if WORDS[g][0]==s_]
            if c and (not out_ or c!=out_[-1]): out_.append(c)
        return out_
    def structural_edge(a,side,free_lo,free_hi,lo,hi):
        """STRUCTURE WITHOUT EARS, at the edge of a chain: a verse that stops (starts) before its last (after its first) word, with sound right behind (in front of) it that no caption explains and that is exactly what the rest
        of the verse (its beginning) needs at the pace of the recitation: those are its words (a reciter who breaks off a verse leaves a pause, not words' worth of sound; a clipped file has no sound in front of its
        first word).  Only the rest of the verse itself (at most max_words words), never beyond it.  -> (placed run, z, fit) or None"""
        S=S_GATE; s_,ay,wi=WORDS[a['g']]; verses=Q[str(s_)]['verses']
        if not anchored(a,-1 if side=='tail' else +1,2): return None          # (a lone word is no chain)
        if side=='tail': c=list(range(a['g']+1,VERSE_START[(s_,ay)]+len(verses[ay-1]['words'])))
        else: c=list(range(VERSE_START[(s_,ay)],a['g']))
        nn=nlet(c)
        if not c or len(c)>S['max_words'] or nn>S['max_letters'] or not vf_units: return None
        if any(w['g'] in c and lo-0.05<=w['start']<=hi+0.05 for w in cur): return None          # the words are on screen there already
        rl=CP._local_rate(real,a['start'] if side=='head' else a['end'],20.0) or CP._local_rate(real,a['start'] if side=='head' else a['end'],60.0)
        if rl is None: return None
        spans=[(w['start'],w['end']) for w in cur]
        isl=SL.islands(vf_units,spans,free_lo,free_hi,G['pad'],S['min_island']); cl=SL.clusters(isl,G['pause_max'])
        if not cl: return None
        adj=1.0
        if side=='tail': c0,c1=cl[0]; near=c0-free_lo<=adj
        else: c0,c1=cl[-1]; near=free_hi-c1<=adj
        if not near: return None
        ii=[iv for iv in isl if c0-1e-6<=iv[0] and iv[1]<=c1+1e-6]; V=sum(y-x for x,y in ii); fit=V*rl/nn
        if not (S['fit_lo']<=fit<=S['fit_hi']): return None
        if ears_hear(ii[0][0],ii[-1][1],V,rl): return None
        tot=sum(nlet([g]) for g in c); t=[]; acc=0.0
        def at(x):
            r=x
            for s0,e0 in ii:
                if r<=e0-s0+1e-9: return s0+r
                r-=e0-s0
            return ii[-1][1]
        for g in c:
            n_=nlet([g]); t.append((g,at(V*acc/tot),at(V*(acc+n_)/tot))); acc+=n_
        if any(e_-s0<S['min_word'] for _,s0,e_ in t): return None
        z=zs((lp,0.0),t[0][1],t[-1][2],c)
        if z<S['z_floor']: return None
        return t,z,fit
    ext_done=set(); failing=bool(an.get('failing'))
    for _round in range(2):
        for side in (('tail','head') if vf_units else ()):
            allw=sorted(cur,key=lambda w:w['start']); pos={id(w):q for q,w in enumerate(allw)}; realw=[w for w in allw if WORDS[w['g']][0]>0]
            for a in realw:
                if (side,id(a)) in ext_done: continue
                idx=pos[id(a)]
                if side=='tail':
                    nx=allw[idx+1] if idx+1<len(allw) else None
                    if nx is not None and WORDS[nx['g']][0]==WORDS[a['g']][0] and nx['g']>a['g']+1 and nx['start']>=a['start']: continue          # a hole (above), not an edge
                    if nx is not None and nx['g']==a['g']+1: continue          # the text goes on there (whatever the time between): a repeat or a held pause, not a missing continuation
                    lo=a['start']; hi=min((nx['start'] if nx is not None else an.get('dur',a['end'])),a['end']+G['ext_window']); free_lo,free_hi=a['end'],hi
                else:
                    pv_=allw[idx-1] if idx>0 else None
                    if pv_ is not None and WORDS[pv_['g']][0]==WORDS[a['g']][0] and pv_['g']<a['g']-1 and pv_['end']<=a['end']: continue
                    if pv_ is not None and pv_['g']==a['g']-1: continue
                    lo=max((pv_['end'] if pv_ is not None else 0.0),a['start']-G['ext_window']); hi=a['end']; free_lo,free_hi=lo,a['start']
                short_=G.get('only_structural') or free_hi-free_lo<G['ext_free'] or sum(max(0.0,min(b,free_hi)-max(x,free_lo)) for x,b in vf_units)<G['ext_free']          # (less sound than the z-tested extension looks at: only the structure can speak for the last word of a verse)
                if short_ and (not G.get('structural',True) or free_hi-free_lo<S_GATE['min_island']): continue
                cands=[]
                for cand in (ext_cand(a,side) if not short_ and not G.get('only_structural') else []):
                    cap=int(G['max_rate']*(free_hi-free_lo)); keep=[]; tot=0
                    for g_ in (cand if side=='tail' else cand[::-1]):          # no more letters than the free stretch can hold at max_rate (an alignment of more letters than frames is impossible)
                        if tot+nlet([g_])>cap: break
                        keep.append(g_); tot+=nlet([g_])
                    cand=keep if side=='tail' else keep[::-1]
                    inwin={w['g'] for w in cur if lo-0.05<=w['start']<=hi+0.05}
                    cand=cand[:next((q for q,g in enumerate(cand) if g in inwin),len(cand))] if side=='tail' else cand[next((q+1 for q in range(len(cand)-1,-1,-1) if cand[q] in inwin),0):]          # a word that is already there is not added again
                    if cand: cands.append(cand)
                if not cands and not short_ and not G.get('only_structural'): continue
                def pick(L,gate,use_z):
                    rs=[r for r in (ext_place(L,a,c,side,lo,hi,gate,use_z) for c in cands) if r is not None]
                    if not rs: return None
                    zb=max(r[0] for r in rs); return max([r for r in rs if r[0]>=zb-max(0.5,0.05*abs(zb))],key=lambda r:len(r[1]))          # the one with most words of those within a tolerance of the best
                r_=pick((lp,0.0),G['ext_z'],zext) if cands else None; used='main/fc'
                if r_ is None and cands and ear3 is not None and failing and hi-lo<G['max_span3']:
                    r3=ear3(lo,hi)
                    if r3 is not None and r3[0] is not None: r_=pick(r3,G['ext_z3'],zp); used='ear3'
                if r_ is None and G.get('structural',True):
                    sr_=structural_edge(a,side,free_lo,free_hi,lo,hi)
                    if sr_ is not None:
                        t_,z_,fit_=sr_
                        for g,s0,e0 in t_: cur.append(dict(g=g,start=round(s0,3),end=round(e0,3),src='L'))
                        an.setdefault('inferred',[]).extend((g,round(s0,3),round(e0,3)) for g,s0,e0 in t_)
                        ext_done.add((side,id(a))); diag.append(dict(p='L',unit=(round(t_[0][1],2),round(t_[-1][2],2)),added=[('structure-'+side,[WORDS[g][:3] for g,_,_ in t_])],removed=[],whisper='',z=round(float(z_),1),ear='structure',fit=round(float(fit_),2)))
                        allw=sorted(cur,key=lambda w:w['start']); pos={id(w):q for q,w in enumerate(allw)}
                        continue
                if r_:
                    z_,part,dn_=r_
                    if side=='tail': a['end']=round(dn_[1],3)
                    else: a['start']=round(dn_[0],3)
                    for g,s0,e0 in part: cur.append(dict(g=g,start=round(s0,3),end=round(e0,3),src='L'))
                    ext_done.add((side,id(a))); diag.append(dict(p='L',unit=(round(part[0][1],2),round(part[-1][2],2)),added=[('extend-'+side,[WORDS[g][:3] for g,_,_ in part])],removed=[],whisper='',z=round(float(z_),1),ear=used))
                    allw=sorted(cur,key=lambda w:w['start']); pos={id(w):q for q,w in enumerate(allw)}
    if _os.environ.get('QURAN_TRACE'): an['Ls_rows' if G.get('only_structural') else 'L_rows']=rows
    return sorted(cur,key=lambda w:w['start'])
def pass_P(an,lp,words,diag,k,wav,G=None):
    """REPEATS BY EXAMPLE.  A repeat says the same words in the same voice and room, so it SOUNDS like its first instance whatever the acoustic models understand of it: the decoded phrases of the recording are templates,
    and a stretch that nothing explains (voiced sound without a word, a word held far beyond a hold, a voiced gap between two consecutive words of the text) that one of them matches (subsequence DTW of log-mel frames,
    far below the same template's cost against other sound of the recording) is its repeat: the template's words are laid over it by the DTW path and the words that stood there give way unless the ears prefer them
    (tools/complete.repeat_by_example, tools/dtwmatch.py).  A recording without repeats, or whose repeats are decoded, is left as it is."""
    import soundfile as sf; from quran_engine.core import complete as CP,dtwmatch as DM
    if an.get('vf') is None or not wav or not os.path.exists(wav): return words
    inf=sf.info(wav); cover=[(w['start'],w['end']) for w in words if WORDS[w['g']][0]==0]
    def feats():          # (only when a suspect stretch and a template exist: the recording is read and its log-mel frames made then, not for every recording)
        x,_=sf.read(wav,dtype='float32'); return DM.features(x if x.ndim==1 else x.mean(1))
    new,rows=CP.repeat_by_example(words,an['vf'].units(0.25),feats,inf.frames/inf.samplerate,cover,ears=(lp,an.get('ear')))
    for r in rows: diag.append(dict(p='P',unit=r['match'],added=[('repeat',[r['words'][0],r['words'][-1]])],removed=[],whisper='',z=r['z'],ear='dtw',cost=r['cost']))
    return new
def pass_Qv(an,lp,words,diag,G=None):
    """whole verses that the sound spells letter by letter and no caption holds (tools/complete.verbatim_verses): short quoted verses inside speech, a verse lost among many candidates"""
    from quran_engine.core import complete as CP
    if an.get('vf') is None: return words
    from quran_engine.core import ctcdec as C_,align_spans as A_
    rw=C_.greedy(lp); ret=[(s_['qw0'],s_['qw1'],rw[s_['rw0']]['f0']*0.02,rw[s_['rw1']]['f1']*0.02) for s_ in A_.bounded_decode(lp,rw,margin=0.25) if not s_.get('formula') and s_.get('frac',0)>=0.8]          # what the retrieval finds (the rescue step captions those)
    add,drop,rows=CP.verbatim_verses(words,an['vf'].units(0.25),lp,G,retrieved=ret)
    for r in rows: diag.append(dict(p='quote',unit=r['match'],added=[('verbatim',[r['verse']])],removed=r['removed'],whisper='',z=r['z'],ratio=r['ratio']))
    if not add: return words
    gone={id(w) for w in drop}
    return sorted([w for w in words if id(w) not in gone]+add,key=lambda w:w['start'])
def pass_alike(an,lp,words,diag,G=None):
    """a look-alike between two runs of one surah gives way to the words the text expects (tools/complete.lookalikes)"""
    from quran_engine.core import complete as CP
    dropped=[(d['unit'][0],d['unit'][1],[VERSE_START[(su,ay)]+i-1 for su,ay,i in d['removed'] if su>0]) for d in diag if d.get('p') in ('F','Q') and d.get('removed') and d.get('unit')]          # words an earlier pass took out: part of the mis-reading, not 'other speech'
    new,rows=CP.lookalikes(words,lp,G,dropped=dropped)
    for r in rows: diag.append(dict(p='alike',unit=r['match'],added=[('expected',r['expected'][:6])],removed=r['shown'],whisper='',dll=r['dll']))
    return new
Y_INFERRED_Z=3.0          # an opening whose letters the ears confirm with z below this is reported as `words_inferred`
def pass_Y(an,lp,words,diag,k,wav,G=None):
    """THE OPENING WORDS OF A SURAH.  A surah is recited from its first word: a chain that opens at word k > 1 of verse 1 of its surah (after the basmala, at the start of the audio, after another surah) lacks words 1..k-1,
    and voiced sound that nothing explains right in front of it, at the recitation's own pace, with words the ears find in it, is those words (tools/complete.opening_words).  The only structure whose prior is strong
    enough to accept on weak acoustic evidence; every other open edge needs the evidence of pass H / L."""
    from quran_engine.core import complete as CP
    if an.get('vf') is None: return words
    seen=clamp_pauses(words,an['vf'])          # what stands where, as it will be shown: a word (the basmala's last) that runs on over a breath into the next sound does not hide that sound
    cover=[(w['start'],w['end']) for w in seen if WORDS[w['g']][0]==0]
    got,rows=CP.opening_words(seen,an['vf'].units(0.25),cover,ears=(lp,an.get('ear')))
    new=sorted(words+[w for w in got if w.get('src')=='open' and not any(w['g']==x['g'] and abs(w['start']-x['start'])<0.01 for x in words)],key=lambda w:w['start'])
    for r in rows:
        diag.append(dict(p='Y',unit=r['island'],added=[('opening',r['added'])],removed=[],whisper='',z=r['z'],ear='main/fc'))
        if r['z']<Y_INFERRED_Z:          # spelled letters that the ears barely confirm: the structure (a basmala, then the second verse of a surah that opens with letters) is the evidence; the result says so
            ids={tuple(x) for x in r['added']}; an.setdefault('inferred',[]).extend((w['g'],w['start'],w['end']) for w in new if w.get('src')=='open' and tuple(WORDS[w['g']][:3]) in ids)
    return new
def relabel_orphans(words):
    """An ORPHAN is a decoded word that continues neither of its time-neighbours in the text (the word before it is not its text predecessor, the word after it is not its text successor).  Its sound is often the same letters
    as the word that WOULD continue a neighbour: the text predecessor of the next word, or the text successor of the previous one ('al-qari3a' decoded as the second word of 101:2 and followed by 101:2:1 'ma' - it is
    101:1, the whole verse, which leads straight into 101:2:1; 69:1 / 69:2 likewise).  It takes that label when the letters are the same and the neighbour is within ORPHAN_GAP s: the continuity of the text decides a tie the
    audio cannot.  Audited on the outputs of 639 samples: one such word besides the two montage samples, and its new label was as right as the old one."""
    real=sorted([w for w in words if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    for i,w in enumerate(real):
        p_=real[i-1] if i>0 else None; n_=real[i+1] if i+1<len(real) else None
        if (p_ is not None and w['g']==p_['g']+1 and w['start']-p_['end']<=ORPHAN_GAP) or (n_ is not None and n_['g']==w['g']+1 and n_['start']-w['end']<=ORPHAN_GAP): continue
        for cand,near in (((n_['g']-1) if n_ is not None else None,n_ is not None and n_['start']-w['end']<=ORPHAN_GAP),((p_['g']+1) if p_ is not None else None,p_ is not None and w['start']-p_['end']<=ORPHAN_GAP)):
            if cand is not None and near and 0<=cand<len(WORDS) and cand!=w['g'] and WORDS[cand][0]>0 and PB.word_letters(cand).tobytes()==PB.word_letters(w['g']).tobytes(): w['g']=cand; break
def relabel_chains(words,gap=None):
    """TWIN PHRASES.  A chain of consecutive Quran words whose letters are the same as the words that lead up to the NEXT word in time ('ya ayyuha alladhina amanu anfiqu' opens 2:254 and 2:267; the next word, 'mimma' or 'min',
    says which) takes the label that makes it continue that word: the decoder cannot tell two readings of the same letters apart, the text can.  Only a whole chain of one verse that is followed within `gap` s by a word that
    does not continue it, and only when every word of the chain has the same letters under the new label (so a chain that really is what it says is never touched)."""
    gap=ORPHAN_GAP if gap is None else gap
    real=sorted([w for w in words if WORDS[w['g']][0]>0],key=lambda w:w['start']); n=0
    for i in range(len(real)-1):
        x,y=real[i],real[i+1]
        if y['g']==x['g']+1 or y['start']<x['start'] or y['start']-x['end']>gap: continue
        j=i
        while j>0 and real[j]['g']==real[j-1]['g']+1 and WORDS[real[j-1]['g']][:2]==WORDS[x['g']][:2]: j-=1
        if j>0 and real[j]['g']==real[j-1]['g']+1: continue          # the chain goes on into another verse: no whole-chain move
        chain=real[j:i+1]; new=[y['g']-(i-m+1) for m in range(j,i+1)]
        if any(c<0 or WORDS[c][0]!=WORDS[y['g']][0] or WORDS[c][:2]==WORDS[w['g']][:2] for c,w in zip(new,chain)): continue          # a twin phrase lies in ANOTHER verse: a label inside the same verse is a different word, not a twin
        if len(chain)<2 and len(PB.letters_of([w['g'] for w in chain]))<8: continue
        same=[PB.word_letters(c).tobytes()==PB.word_letters(w['g']).tobytes() for c,w in zip(new,chain)]
        if all(same): pass
        elif len(chain)>=3 and all(same[:-1]): chain,new=chain[:-1],new[:-1]          # the last word of the chain is read differently ('min' for 'mimma'): it stays a stray and the continuity pass (L) weighs it against the word the text puts there
        else: continue
        for c,w in zip(new,chain): w['g']=c
        n+=1
    return n
# ---------------------------------------------------------------- entry point
FRAGMENTS=dict(max_words=5,near=20.0,edge=1.5,join=3.0,dll=-4.0,z_group=3.0,ctx=3,reach=4.0,pad=0.1,look=8)
def pass_lone_fatiha(an,lp,words,diag,k,wav,reach=6.0,follow=1.5):
    """THE FIRST WORD OF AL-FATIHA'S SECOND VERSE AFTER A BASMALA THAT NOTHING CONTINUES.  After a basmala the decoder reads the text on (1:1 -> 1:2: 'al-hamdu') - and a letter opener that follows a basmala sounds like it: 'Ha-Mim' (41:1) was
    captioned as 1:2:1 'al-hamdu' for 4.8 s (v3_letters_1 / v4_letters_1: a wrong verse, with the translation of the Fatiha, and the real verse lost).  A recitation of the Fatiha says 'al-hamdu li-llahi rabbi l-alamin': when the
    word is alone (1:2:2 does not follow within `follow` s) and a basmala-like run of 1:1 stands right before it, it stays only when every clip reader writes it.  Pass C then reads the letters (a verse that opens with them) that the sound holds."""
    out=sorted(words,key=lambda w:w['start']); real=[w for w in out if WORDS[w['g']][0]>0]; drop=set()
    for i,w in enumerate(real):
        if WORDS[w['g']][:3]!=(1,2,1): continue
        nx=real[i+1] if i+1<len(real) else None
        if nx is not None and nx['g']==w['g']+1 and nx['start']-w['end']<=follow: continue
        if not any(WORDS[x['g']][:2]==(1,1) and 0<=w['start']-x['end']<=reach for x in real[max(0,i-5):i]): continue
        if w.get('src','q') in WHISPER_SRC: continue
        if wav and _readings_hold(k,wav,w['start'],w['end'],[w['g']],{0}): continue
        drop.add(id(w)); diag.append(dict(p='lone-fatiha',unit=(round(w['start'],2),round(w['end'],2)),added=[],removed=[WORDS[w['g']][:3]],whisper=''))
    return [w for w in out if id(w) not in drop] if drop else out
def pass_fragments(an,lp,words,diag,G=None):
    """AN ISOLATED FRAGMENT OF A VERSE MUST PROVE EVERY WORD.  A recitation says whole verses or goes on from where it was; a few words of one verse standing alone - no caption of that surah (that verse or the one
    before / after) within `near` s - are a QUOTE or a PHRASE that sounds like the verse ('bi-rahmatika ya arhama r-rahimin' of a prayer was laid over 7:151 'rahmatika wa anta arhamu r-rahimin' three times by
    passes W and G: QAB witr-muawwidhat F1 1.000 -> 0.964, once a per-recording cap on pass W was lifted for long recordings).  Measured on the 551 generated outputs: every one of the 4 isolated fragments of <= 5 words
    was wrong (0 right), the 101 real videos have none, QAB has three real ones.  Such a fragment stays only when (a) each of its words passes the likelihood test of pass Z (taking the word out of the stretch costs less
    than `dll` per letter: true words ~ 0 .. -3.2, a word that was not said <= -5) and (b) the letters of the stretch fit the sound over their own span (z_rel >= z_group).  Never touched: a whole verse, a fragment
    that touches the beginning or the end of the recording (a clip cut inside a verse)."""
    from quran_engine.core import ctcll as CL
    G=G or FRAGMENTS; out=sorted(words,key=lambda w:w['start']); real=[w for w in out if WORDS[w['g']][0]>0]; dur=an.get('dur',1e9)
    tok=lambda ws:[x for w in ws for x in PB.word_letters(w['g'])]
    drop=set(); i=0
    while i<len(real):
        v=WORDS[real[i]['g']][:2]; j=i
        while j+1<len(real) and real[j+1]['g']==real[j]['g']+1 and WORDS[real[j+1]['g']][:2]==v and real[j+1]['start']-real[j]['end']<G['join']: j+=1
        grp=real[i:j+1]; n=len(grp); nv=len(Q[str(v[0])]['verses'][v[1]-1]['words']); t0=grp[0]['start']; t1=grp[-1]['end']
        if n>G['max_words'] or (WORDS[grp[0]['g']][2]==1 and WORDS[grp[-1]['g']][2]==nv) or t0<G['edge'] or t1>dur-G['edge']: i=j+1; continue
        if any(WORDS[w['g']][0]==v[0] and abs(WORDS[w['g']][1]-v[1])<=1 and w['end']>t0-G['near'] and w['start']<t1+G['near'] for w in real[max(0,i-G['look']):i]+real[j+1:j+1+G['look']]): i=j+1; continue
        lpw=lp[max(0,int((t0-G['pad'])/FR)):min(len(lp),int((t1+G['pad'])/FR)+1)]; why=None
        if len(lpw)>=len(tok(grp)):
            for q in range(n):
                if n==1: break
                d_=CL.delta_ll(lpw,tok(grp[:q]+grp[q+1:]),tok(grp))
                if d_<=G['dll']: why=('word',WORDS[grp[q]['g']][2],round(float(d_),1)); break
            if why is None:
                z_=CL.z_rel(lpw,tok(grp))
                if z_<G['z_group']: why=('z',round(float(z_),1))
        else: why=('no room',len(lpw))
        if why is not None:
            drop.update(id(w) for w in grp)
            diag.append(dict(p='FR',unit=(round(t0,2),round(t1,2)),added=[],removed=[WORDS[w['g']][:3] for w in grp],whisper='',why=why))
        i=j+1
    return [w for w in out if id(w) not in drop] if drop else out
def _safe_pass(name,fn,words,diag):
    """the completion passes of round 23 (structure fill, skipped words) only ADD words; if one of them fails on some unforeseen input the recording keeps the words it had instead of being lost (the failure goes into diag)"""
    try: return fn()
    except Exception as e:
        marks.failed(e); diag.append(dict(p=name+'-error',unit=(0,0),added=[],removed=[],whisper='',error=type(e).__name__+': '+str(e)[:160]))
        return words
def _last_passes(an,lp,words,diag,k,wav,P,T):
    """the passes that complete what the sound holds, after every pass that removes words: the time a pass-U word took from its neighbour returns (give_back), a run no sound supports where it stands is laid where the sound
    is (J), the words between two words of one surah and at the edges of a chain are put back (L), and what the sound still holds that nothing explains is searched for repeats of the complete phrases (P)"""
    words=give_back(words); T('GB',words)
    words=pass_fragments(an,lp,words,diag); T('FR',words)          # an isolated fragment of a verse proves its words before any pass completes or copies it
    words=drop_inside_formula(words,diag); relabel_chains(words); T('F2',words)          # the formula's sound is the formula's; and the twin phrases again: later passes trimmed the chains the first relabelling saw
    words=pass_Qv(an,lp,words,diag); T('Qv',words)          # first: the whole verses it finds are chains the later passes (L, P) complete and copy
    if P['J']: words=pass_J(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('J',words)
    if P['Y']: words=pass_Y(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('Y',words)
    if P['L']: words=pass_L(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('L',words)
    words=pass_alike(an,lp,words,diag); T('alike',words)          # the chains are complete: a foreign phrase left between two of them is compared with the text's own words
    words=pass_Z(an,lp,words,diag,src=(k,wav) if wav else None); T('Z0',words)          # before the repeat pass: a template must not copy words that were never said (it runs once more after the clamp, on the final words)
    if P['P']: words=pass_P(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('P',words)          # the chains are complete (the templates too)
    return words
def drop_inside_formula(words,diag):
    """a word laid inside the time of a basmala or isti'adha word is not there: the sound is the formula's (muqattaat2_03: '46:1' and '42:4' laid inside the basmala kept the real 'Ha-Mim' from being added as the
    surah's opening)"""
    fm=[(w['start'],w['end']) for w in words if WORDS[w['g']][0]<=0]
    if not fm: return words
    out=[]; gone=[]
    for w in words:
        m=0.5*(w['start']+w['end'])
        if WORDS[w['g']][0]>0 and any(a<m<b for a,b in fm): gone.append(w)
        else: out.append(w)
    if gone: diag.append(dict(p='F2',unit=(round(gone[0]['start'],2),round(gone[-1]['end'],2)),added=[],removed=[WORDS[w['g']][:3] for w in gone],whisper=''))
    return out
NEVER_SAID=dict(note_words=3,per_letter=0.045,min_words=2,dll=-5.0,ctx=4,reach=4.0,stray_reach=3.0,stray_margin=1.0,stray_expected=-3.0,fringe_pl=0.10,fringe_reach=0.6,fringe_rounds=12,note_bonus=2.0)
Z_READ_HOLDS=0.5          # share of the removed words' letters a clip reading must write BEYOND its neighbours for them to count as said.  Round 25b, every removal of the verification: 0 % for never-said runs, at most 23 % for any other, 100 % for the phrase the main model was deaf to (2981cb0b: three of its four words lost although three other models write them)
def _readings_hold(k,wav,a,b,gs,gone):
    """True when EVERY available clip reader (the second model, Whisper) writes MORE than the other words of gs explain, and that surplus holds at least Z_READ_HOLDS of the letters of the words at the positions `gone`.
    (Not merely 'their letters are found': words squeezed beside an earlier pass over the same phrase are found in the reading of that pass - a mujawwad recitation showed 73:16:1-3 twice.)"""
    import difflib; from quran_engine.core import fuzzy as FZ,ctcdec as C,probe as PB,ear2 as E2,analyze_video as AV
    inv={i:c for c,i in C.VOCAB.items()}; want=[]; mine=[]
    for j,g in enumerate(gs):
        L=[int(x) for x in FZ.letters_of_text([''.join(inv[int(t)] for t in PB.word_letters(g))])]; want+=L; mine+=[j in gone]*len(L)
    a_,b_=max(0.0,a-0.3),b+0.3
    rest=[l for l,m in zip(want,mine) if not m]
    def holds(txt):
        h=[int(x) for x in FZ.letters_of_text(txt.split())]
        matched=lambda L: sum(m.size for m in difflib.SequenceMatcher(None,L,h,autojunk=False).get_matching_blocks() if m.size>=2)
        return matched(want)-matched(rest)>=Z_READ_HOLDS*max(1,sum(mine))
    try:
        if E2.available() and not holds(E2.engine_spelling(AV.second_read(AV.read_window(wav,a_,b_,mono=True)[0],16000))): return False
        return holds(whisper_text(k,wav,a_,b_))
    except Exception: return False
def reader_view(k,wav,a,b,gs,gone):
    """What each available clip reader (the second model, Whisper) writes for the window a..b whose words are gs: [(surplus, neighbours)] per reader - surplus = the share of the letters of the words at positions `gone` that the
    reading holds BEYOND what the other words explain (0.0 = none of them, 1.0 = all), neighbours = the share of the OTHER words' letters it holds (how well the reader works in this window)."""
    import difflib; from quran_engine.core import fuzzy as FZ,ctcdec as C,probe as PB,ear2 as E2,analyze_video as AV
    inv={i:c for c,i in C.VOCAB.items()}; want=[]; mine=[]
    for j,g in enumerate(gs):
        L=[int(x) for x in FZ.letters_of_text([''.join(inv[int(t)] for t in PB.word_letters(g))])]; want+=L; mine+=[j in gone]*len(L)
    rest=[l for l,m in zip(want,mine) if not m]; a_,b_=max(0.0,a-0.3),b+0.3; res=[]
    def one(txt):
        h=[int(x) for x in FZ.letters_of_text(txt.split())]
        mt=lambda L: sum(m.size for m in difflib.SequenceMatcher(None,L,h,autojunk=False).get_matching_blocks() if m.size>=2)
        return ((mt(want)-mt(rest))/max(1,sum(mine)),mt(rest)/max(1,len(rest)))
    try:
        if E2.available(): res.append(one(E2.engine_spelling(AV.second_read(AV.read_window(wav,a_,b_,mono=True)[0],16000))))
    except Exception: pass
    try: res.append(one(whisper_text(k,wav,a_,b_)))
    except Exception: pass
    return res
def reader_surplus(k,wav,a,b,gs,gone):
    """The largest surplus over the available readers (reader_view): 0.0 = none of them writes any of the letters, >= 1.0 = all; None when no reader is there.  (_readings_hold asks whether EVERY reader writes them; this asks whether ANY does.)"""
    v=reader_view(k,wav,a,b,gs,gone); return max(x for x,_ in v) if v else None
def _retime(an,ws,t0,t1):
    """give the words ws the sound [t0,t1]: by the third model's letter alignment where it is at hand, else shared by their letters"""
    from quran_engine.core import probe as PB
    gs=[w['g'] for w in ws]; nl=[max(1,len(PB.word_letters(g))) for g in gs]; times=None
    get=an.get('ear3')
    if get is not None:
        r3=get(max(0.0,t0-0.2),t1+0.2)
        if r3 is not None and r3[0] is not None:
            sc,fr=PB.spot(r3[0][max(0,int((t0-r3[1])/FR)):int((t1-r3[1])/FR)+1],PB.letters_of(gs))
            if len(fr)==sum(nl):
                i=0; times=[]
                for n_ in nl: times.append(t0+float(fr[i])*FR); i+=n_
    if times is None or any(y-x<0.15 for x,y in zip(times,times[1:]+[t1])):
        times=[t0+(t1-t0)*sum(nl[:j])/sum(nl) for j in range(len(ws))]
    for j,w in enumerate(ws): w['start']=round(times[j],3); w['end']=round(times[j+1] if j+1<len(ws) else t1,3)
def pass_Z(an,lp,words,diag,G=None,src=None):
    """NEVER SAID.  A reciter who breaks off inside a verse and goes back leaves the decoder (and the bridging passes) free to lay the REST of the verse - or the next verse - into the instant before the restart or over a
    held last vowel: words that were never said, faster than any recitation.  Two or more words that share less than `per_letter` s per letter (corpus: 99 % of correct words have >= 0.055; the squeezed runs
    measured on 551 outputs against truth and clean copies fall in two groups: real words badly timed cost -3.2 per letter or less, words that are not in the sound -5.4 or more (two cut-off first words aside)) are tested by
    likelihood, word by word from the END of the run: the CTC log-likelihood per added letter of the neighbours and the words before WITH the word against WITHOUT it (ctcll.delta_ll: true words ~ 0, absent words ~ -6 and
    below).  The beginning of the run that IS in the sound stays (a word cut off by the break), the rest goes.  Words Whisper added because it heard them stay (independent evidence).  Runs after the pause clamp, on the final words."""
    from quran_engine.core import ctcll as CL
    G=G or NEVER_SAID; out=sorted(words,key=lambda w:w['start']); real=[w for w in out if WORDS[w['g']][0]>0]; nl=[len(PB.word_letters(w['g'])) for w in real]
    tok=lambda ws:[x for w in ws for x in PB.word_letters(w['g'])]
    drop=set(); i=0
    while i<len(real):
        j=i; L=nl[i]
        while j+1<len(real) and real[j+1]['end']-real[i]['start']<=G['per_letter']*(L+nl[j+1]): L+=nl[j+1]; j+=1
        if j-i+1<G['min_words']: i+=1; continue
        run=real[i:j+1]; t0=run[0]['start']; t1=run[-1]['end']
        before=[w for w in real[max(0,i-G['ctx']):i] if w['end']>t0-G['reach']]; after=[w for w in real[j+1:j+1+G['ctx']] if w['start']<t1+G['reach']]
        a=before[0]['start'] if before else t0-0.3; b=after[-1]['end'] if after else t1+0.3
        lpw=lp[max(0,int((a-0.15)/FR)):min(len(lp),int((b+0.15)/FR)+1)]; base=tok(before+after)
        if len(base)<3 or len(lpw)<len(base)+len(tok(run)): i=j+1; continue
        keep=len(run); steps=[]
        while keep>0:          # trim from the end: a word goes when adding it to the neighbours and the words before it costs more than `dll` per letter (it is not in the sound); the first word that is stays, with all before it
            d_=CL.delta_ll(lpw,tok(before+run[:keep-1]+after),tok(before+run[:keep]+after)); steps.append(round(float(d_),2))
            if d_>G['dll']: break
            keep-=1
        bad=[w for w in run[keep:] if w.get('src','q') not in WHISPER_SRC]
        if bad and src is not None:          # the first ear's verdict is not the last word: where both clip readers write these words they were said, and the word after them was laid over their sound
            around=before[-2:]+run+after[:2]; gone={j for j,w in enumerate(around) if any(w is x for x in bad)}
            if _readings_hold(src[0],src[1],around[0]['start'],around[-1]['end'],[w['g'] for w in around],gone):
                tail_=after[:1] if after and after[0]['g']==run[-1]['g']+1 else []
                _retime(an,run+tail_,t0,tail_[0]['end'] if tail_ else t1)
                diag.append(dict(p='Z-said',unit=(round(t0,2),round(t1,2)),added=[],removed=[],kept=[WORDS[w['g']][:3] for w in bad],whisper=''))
                bad=[]
        if bad:
            drop.update(id(w) for w in bad)
            diag.append(dict(p='Z',unit=(round(t0,2),round(t1,2)),added=[],removed=[WORDS[w['g']][:3] for w in bad],whisper='',dll=steps[:-1][::-1] if keep else steps[::-1],kept=keep))
        i=j+1
    out=[w for w in out if id(w) not in drop] if drop else out
    # THE FRINGE OF WHAT WAS NEVER SAID, and the words inside one held vowel.  Pass Z above finds the words a join in a recitation squeezes into a second; the words at the edge of such a run are squeezed a little less and
    # stay - and every pass that follows treats them as anchors (a 'slip' of two words between them is put back: Round 26, 5 words cut out of 5:60 were all on screen again).  A word that is squeezed (< fringe_pl s per
    # letter) and stands next to a word that this pass or pass Q removed, or that BEGINS inside a steady note that was already running (a held vowel holds no second word), is tested the same way (leave-one-out: its own letters added to
    # the words around it), worst first, in the context that is clean after each removal; below `dll` (-5 per letter; -3 inside a held vowel) it goes - never when it was added because Whisper heard it, never when EVERY
    # clip reader writes it.  (Tried and NOT adopted: the same test for EVERY word below -8.  Over the 729 generated recordings it removes 84 true words for 12 absent ones, clean recordings included - a word masked by noise
    # costs as much as one that was not said, and only ROOM tells them apart; that is the structure fill's business, which puts a masked word back where the sound has room for it.)
    FR_=G.get('fringe_pl',0.10)
    if FR_:
        gone_t=[(d_['unit'][0],d_['unit'][1]) for d_ in diag if d_.get('p') in ('Z','Q') and d_.get('removed') and d_.get('unit') and d_['unit'][1]>d_['unit'][0]]+[(w['start'],w['end']) for w in real if id(w) in drop]
        real=sorted([w for w in out if WORDS[w['g']][0]>0],key=lambda w:w['start']); said=set(); dropf=[]; score={}
        from quran_engine.core import tail as TL_; fe_=an.get('feats') or {}; notes=TL_.steady_notes(fe_['f0'],fe_['per']) if fe_.get('f0') is not None and fe_.get('per') is not None else []
        def in_note(w):          # a word that BEGINS inside a steady note that was already running (the held vowel of the word before it) is no separate word.  (A word whose own long vowel IS the note starts the note itself - 101:2 'al-qari3a' - and the held tail of the acoustic model's letters rule is no proof: a sung word after a held vowel looks the same.)
            return any(n0<=w['start']-0.2 and w['end']<=n1+0.1 for n0,n1 in notes)
        vf_=an.get('vf'); pz=[(q['t0'],q['t1']) for q in (vf_.pauses if vf_ is not None else []) if q['dur']>=G.get('pause_min',0.45)]
        def in_pause(w):          # a word that lies INSIDE a silence of half a second or more: the sound holds no voice there for it (31:18:11-12 at 7.79-8.29 s, in the 0.7 s pause where the reciter jumped over three words)
            return any(a-0.05<=w['start'] and w['end']<=b+0.05 for a,b in pz)
        near=lambda w: any(a-G['fringe_reach']<=w['end'] and w['start']<=b+G['fringe_reach'] for a,b in gone_t)
        # (Tried and NOT adopted, Round 27: the same test for the LAST word of a chain that is squeezed and stands right before a pause, for the 0.12 s stub that the decoder lays after the last word of a verse the reciter cut (5:67:21).
        # Run over the census it removed two TRUE words of one noisy recording (101:2:1 'ma' 0.13 s, 101:6:1 0.27 s: leave-one-out -5.9 / -8.1, no reader writes a word in that noise): a fast 'ma' next to a pause costs as much as a
        # stub, and the likelihood cannot tell a masked word from an absent one.)
        def loo(i,w):
            nl_=len(PB.word_letters(w['g']))
            before=[x for x in real[max(0,i-G['ctx']):i] if x['end']>w['start']-G['reach']]; after=[x for x in real[i+1:i+1+G['ctx']] if x['start']<w['end']+G['reach']]
            if nl_<1 or len(before)+len(after)<2: return None
            a=before[0]['start'] if before else w['start']-0.3; b=after[-1]['end'] if after else w['end']+0.3
            lpw=lp[max(0,int((a-0.15)/FR)):min(len(lp),int((b+0.15)/FR)+1)]; base=tok(before+after)
            if len(base)<3 or len(lpw)<len(base)+nl_: return None
            return float(CL.delta_ll(lpw,base,tok(before+[w]+after))),before,after
        # A HELD NOTE HOLDS ONE WORD.  A steady note (flat pitch, one voiced stretch of a second or more) is the long vowel of ONE word: the decoder, which must put the words of the text somewhere, spreads the next words of the verse
        # over its tail (31:21:6-10 at 0.5 s each over the held 'amanu' before a pause: pause_section_1 of the Round 27 set).  Of 766 steady notes of 226 recordings, 705 hold no whole decoded word, 60 hold one, 1 holds two,
        # NONE holds three: when three or more whole words lie in one note, the first is the note's own word and the others were never said - unless Whisper heard them or every clip reader writes them.
        # (Tried and NOT adopted, Round 27: the same for a stretch of two seconds or more that is periodic in every frame whatever its glides - five whole words in it - which would also hide 31:21:6-10 over a falling held 'amanu'.  The 226 recordings of the census hold no such stretch with five words, but on the 18 minute sung recitation of Fatir it removed eight true words of 35:32 that the melody spreads over one voiced phrase: a sung true word cannot be told from a held one by the pitch.)
        for n0,n1 in notes:
            inside=[w for w in real if w['start']>=n0-0.05 and w['end']<=n1+0.1 and id(w) not in said and id(w) not in drop and all(w is not x for x in dropf)]
            if len(inside)<G.get('note_words',3): continue
            rest=[w for w in inside[1:] if w.get('src','q') not in WHISPER_SRC and not w.get('span_ok')]
            if not rest: continue
            if src is not None and _readings_hold(src[0],src[1],inside[0]['start'],inside[-1]['end'],[w['g'] for w in inside],set(range(1,len(inside)))): continue
            for w in rest: dropf.append(w)
            real=[w for w in real if all(w is not x for x in rest)]
            diag.append(dict(p='Z',unit=(round(rest[0]['start'],2),round(rest[-1]['end'],2)),added=[],removed=[WORDS[w['g']][:3] for w in rest],whisper='',dll=[],kept=1,why='held-run'))
        for _round in range(G.get('fringe_rounds',8)+1):
            cand=[]
            for i,w in enumerate(real):
                if id(w) in said or w.get('src','q') in WHISPER_SRC or w.get('span_ok'): continue
                nl_=len(PB.word_letters(w['g'])); squeezed=(w['end']-w['start'])<FR_*nl_
                held=in_note(w) or in_pause(w)
                if not ((squeezed and near(w)) or held): continue          # (the likelihood is measured only for a word that has a reason: squeezed next to a removal, inside a held vowel, inside a pause)
                if id(w) not in score:
                    score[id(w)]=loo(i,w)
                r=score[id(w)]
                if r is None: continue
                bar=G['dll']+(G['note_bonus'] if held else 0.0)
                if r[0]<=bar: cand.append((r[0]-bar,r[0],i,w,r[1],r[2]))
            if not cand or _round>=G.get('fringe_rounds',8): break
            _,d_,i,w,before,after=min(cand,key=lambda x:x[0]); 
            if src is not None:
                around=before[-2:]+[w]+after[:2]
                if _readings_hold(src[0],src[1],around[0]['start'],around[-1]['end'],[x['g'] for x in around],{next(j for j,x in enumerate(around) if x is w)}):
                    said.add(id(w)); continue          # both clip readers write it: it was said
            dropf.append(w); gone_t.append((w['start'],w['end'])); real=[x for x in real if x is not w]
            for x in real[max(0,i-G['ctx']-1):i+G['ctx']+1]: score.pop(id(x),None)          # (the words around it are scored again in the clean context)
            diag.append(dict(p='Z',unit=(round(w['start'],2),round(w['end'],2)),added=[],removed=[WORDS[w['g']][:3]],whisper='',dll=[round(d_,2)],kept=0,why='fringe'))
        if dropf: ids_={id(w) for w in dropf}; out=[w for w in out if id(w) not in ids_]
    # (Tried and NOT adopted, Round 26: ABSENT RUNS - after a cut the decoder lays the next words of the verse's text over the sound of other words with consecutive labels (7:40:18-20, 9:48:7-9, 35:37:5-7 at 0.1 - 1 s per word), and
    # neither clip reader writes a letter of them while both write the words around.  Run over the 729 generated recordings with the real readers (leave-one-out likelihood <= -3, readers' surplus < 0.1 with neighbours >= 0.6, a
    # pace >= 8.5 letters/s): it removed 21 true words for 6 absent ones - words that a dropout, a noise burst or reverb mask and that the decoder squeezed look exactly like them to both readers.)
    # A LONE WORD OF AL-FATIHA'S BASMALA is no recitation of it: 'Allah' of a takbir, 'ar-rahim' inside a sentence decoded as 1:1:2 / 1:1:4 (a prayer recording showed four).  A verse is not one word of its middle on its own: the
    # word stays only when a neighbour continues it (1:1:x-1, 1:1:x+1 or 1:2:1).  (The basmala before a surah is the formula's own entry, not these words.)
    seq=sorted(out,key=lambda w:w['start']); lone=set()
    for i,w in enumerate(seq):
        if WORDS[w['g']][:2]!=(1,1): continue
        a=seq[i-1] if i>0 else None; b=seq[i+1] if i+1<len(seq) else None
        if not ((a is not None and a['g']==w['g']-1 and w['start']-a['end']<=G['stray_reach']) or (b is not None and b['g']==w['g']+1 and b['start']-w['end']<=G['stray_reach'])): lone.add(id(w))
    if lone:
        diag.append(dict(p='Z',unit=(0,0),added=[],removed=[WORDS[w['g']][:3] for w in seq if id(w) in lone],whisper='',why='lone basmala word'))
        out=[w for w in out if id(w) not in lone]
    # A LONE STRAY.  A single word that neither continues the word before it nor is continued by the word after it, right after a verse that was not finished: the expected next word of that verse is tried on the same
    # sound, and takes the stray's place when its likelihood in the context is higher by more than `stray_margin` per letter (a stray of another verse that a probe laid over a held vowel; late_end_03 71:7:12 for 71:9:7)
    real=[w for w in out if WORDS[w['g']][0]>0]
    for i in range(1,len(real)-1):
        p_,w,n=real[i-1],real[i],real[i+1]
        if w['g']==p_['g']+1 or n['g']==w['g']+1 or w['g']==p_['g'] or w.get('src','q') in WHISPER_SRC or WORDS[w['g']][:2]==(1,1) or w['start']-p_['end']>G['stray_reach']: continue
        sv,av,wv=WORDS[p_['g']][:3]
        if wv>=len(Q[str(sv)]['verses'][av-1]['words']): continue                      # the previous word ends its verse
        exp=dict(g=p_['g']+1)
        before=[x for x in real[max(0,i-G['ctx']):i] if x['end']>w['start']-G['reach']]; after=[x for x in real[i+1:i+1+G['ctx']] if x['start']<w['end']+G['reach']]
        if len(before)+len(after)<2: continue
        a=before[0]['start'] if before else w['start']-0.3; b=after[-1]['end'] if after else w['end']+0.3
        lpw=lp[max(0,int((a-0.15)/FR)):min(len(lp),int((b+0.15)/FR)+1)]; base=tok(before+after); full=tok(before+[w]+after); alt=tok(before+[exp]+after)
        if len(base)<3 or len(lpw)<max(len(full),len(alt)): continue
        d_w=CL.delta_ll(lpw,base,full); d_e=CL.delta_ll(lpw,base,alt)
        if d_e>d_w+G['stray_margin'] and d_e>G['stray_expected']:          # the expected word must really be in the sound, not merely less absent than the stray
            diag.append(dict(p='Z',unit=(round(w['start'],2),round(w['end'],2)),added=[('stray',[WORDS[exp['g']][:3]])],removed=[WORDS[w['g']][:3]],whisper='',dll=round(float(d_w),2),dll_expected=round(float(d_e),2)))
            nw=dict(w,g=exp['g'],src='Z'); out[next(q for q,x in enumerate(out) if x is w)]=nw; real[i]=nw          # (a new dict: the caller's words are never changed in place)
    return out
SKIP_GATE=dict(max_words=2,pause_max=0.8,min_word=0.08,per_word=0.10,anchor_gap=3.0,near=30.0,min_chain=3,ctx_max=6,edge_gap=4.0,free_max=0.4,pad=0.05,anchor_per_letter=0.03,near_whole=8.0)
_SKIDX=[None]
def _skel_index():
    """first-word skeleton -> every position of the Quran that starts with it (built once): the 'could this sound be somewhere else' test of pass_skip"""
    if _SKIDX[0] is None:
        from quran_engine.core.qtext import SK
        d={}
        for q,x in enumerate(SK): d.setdefault(x,[]).append(q)
        _SKIDX[0]=d
    return _SKIDX[0]
def skel_ambiguous(g,L,side):
    """True when the L words that END at word g (side 'after': what follows them is asked) or START at word g (side 'before': what precedes them) also stand somewhere else in the Quran with a DIFFERENT neighbour word: the chain
    could be that other place, and a word recovered next to it could belong to another verse (a twin phrase).  The words are compared by their letter skeleton."""
    from quran_engine.core.qtext import SK
    idx=_skel_index(); n=len(SK)
    if side=='after':
        s0=g-L+1
        if s0<0 or g+1>=n: return True
        ctx=SK[s0:g+1]; nxt=SK[g+1]
        for p in idx.get(ctx[0],()):
            if p!=s0 and p+L<n and SK[p:p+L]==ctx and SK[p+L]!=nxt: return True
    else:
        if g<1 or g+L>n: return True
        ctx=SK[g:g+L]; prv=SK[g-1]
        for p in idx.get(ctx[0],()):
            if p!=g and p>=1 and p+L<=n and SK[p:p+L]==ctx and SK[p-1]!=prv: return True
    return False
def skel_hole_ambiguous(a_g,LA,b_g,LB,max_mid=4):
    """True when the text 'the LA words that end at word a_g ... the LB words that start at word b_g' (a_g and b_g in ONE text, the words between them missing) also stands somewhere else in the Quran with DIFFERENT words in the middle (a twin
    pair: the chains could be that other place, and the words recovered between them could belong to another verse).  A chain whose words stand elsewhere on ONE side only is no danger: the other side fixes the place."""
    from quran_engine.core.qtext import SK
    idx=_skel_index(); n=len(SK); a0=a_g-LA+1
    if a0<0 or b_g+LB>n: return True
    ctxA=SK[a0:a_g+1]; ctxB=SK[b_g:b_g+LB]; mid=SK[a_g+1:b_g]
    for p in idx.get(ctxA[0],()):
        if p==a0 or SK[p:p+LA]!=ctxA: continue
        for m2 in range(0,max_mid+1):
            q=p+LA+m2
            if q+LB<=n and SK[q:q+LB]==ctxB and SK[p+LA:q]!=mid: return True
    return False
def pass_skip(an,words,diag,G=None):
    """A WORD OR TWO THE RECITER LEFT OUT (or that no ear picked up and no sound holds).  The owner's rule: a reciter's slip is not followed - one or two words that are missing from a verse the recitation obviously goes on
    with are ADDED, so that the caption (and its translation) is the whole verse, and the result SAYS so: an['skipped'] (warning `words_skipped`: no time for them in the sound).  Three places, all with the same care
    (no word may be invented and no verse mixed up with a look-alike):
      * INSIDE a verse (or across a verse boundary): two captioned words of one surah follow each other without a pause (< pause_max) and one or two Quran words are missing between them; laid at the junction;
      * THE END of a verse: a chain that stops one or two words before its verse ends, and the next caption is the FIRST word of the next verse (the reciter went on correctly) within edge_gap s;
      * THE START of a verse: a chain that begins one or two words after its verse begins, and the caption before it is the LAST word of the verse before it.
    Always: every neighbour is part of a chain of >= min_chain words of one verse, and the words that stand next to the missing ones are not found anywhere else in the Quran with a different neighbour (skel_ambiguous: a twin
    phrase could be the other place); no other caption overlaps or stands between; the missing words are not on screen elsewhere near that time (a repeat); no basmala between; at the verse edges the pause holds no voiced
    sound that nothing explains (that is the structure fill's, or somebody else's words).  Runs after the pass that removes squeezed words (pass Z): the last word of the pipeline."""
    from quran_engine.core.qtext import VERSE_START,Q
    G=G or SKIP_GATE; out=[dict(w) for w in sorted(words,key=lambda w:w['start'])]; real=[w for w in out if WORDS[w['g']][0]>0]; add=[]; rows=[]; N=len(real)
    back=[0]*N; fwd=[0]*N          # how many words continue each word on its left / right (consecutive in the text, close in time)
    for i in range(1,N):
        if real[i]['g']==real[i-1]['g']+1 and real[i]['start']-real[i-1]['end']<=G['anchor_gap']: back[i]=back[i-1]+1
    for i in range(N-2,-1,-1):
        if real[i+1]['g']==real[i]['g']+1 and real[i+1]['start']-real[i]['end']<=G['anchor_gap']: fwd[i]=fwd[i+1]+1
    vf=an.get('vf'); units=vf.units(0.25) if vf is not None else None
    from quran_engine.core import slots as SL
    def free_sound(t0,t1):
        if units is None: return 0.0
        spans=[(w['start'],w['end']) for w in out]
        return sum(y-x for x,y in SL.islands(units,spans,t0,t1,G['pad'],0.2))
    def vend(g_): s_,ay,_=WORDS[g_][:3]; return VERSE_START[(s_,ay)]+len(Q[str(s_)]['verses'][ay-1]['words'])-1
    def onscreen(miss,t,whole=False):          # the missing words are on screen near that time: a repeat or a reordered passage.  A chain that is a WHOLE instance of its verse (it runs from the verse's first word / to its last: a verse recited twice is complete twice) is refused only when the other copy is close (< near_whole s: a repeat right next to it)
        return any(w['g'] in miss and abs(w['start']-t)<=(G['near_whole'] if whole else G['near']) for w in real)
    def from_start(i): return back[i]+1>=WORDS[real[i]['g']][2]
    def to_end(i): s_,ay,wi=WORDS[real[i]['g']][:3]; return fwd[i]+1>=len(Q[str(s_)]['verses'][ay-1]['words'])-wi+1
    def basmala_between(t0,t1): return any(WORDS[w['g']][0]<=0 and t0-0.05<=w['start']<=t1+0.05 for w in out)
    def lay(miss,s0,e1,a=None,b=None,key='skipped'):
        tot=sum(len(PB.word_letters(g_)) for g_ in miss); t=s0; new=[]
        for g_ in miss:
            d=(e1-s0)*len(PB.word_letters(g_))/tot; new.append(dict(g=g_,start=round(t,3),end=round(t+d,3),src='skip')); t+=d
        if a is not None: a['end']=min(a['end'],round(s0,3))
        if b is not None: b['start']=max(b['start'],round(e1,3))
        add.extend(new); an.setdefault(key,[]).extend((w['g'],w['start'],w['end']) for w in new)          # 'skipped': no time for them in the sound; 'inferred': their time was taken from a neighbour that the decoder stretched over them (the reciter DID say them)
    from quran_engine.core import complete as _CP
    def pace(t): return _CP._local_rate(real,t,20.0) or _CP._local_rate(real,t,60.0)          # letters per second of the recitation around t
    def stretch(w,rl): return max(0.0,(w['end']-w['start'])-(1.5*len(PB.word_letters(w['g']))/rl+0.25))          # seconds a word is held beyond what its letters need at that pace (+ a hold allowance): the sound of the missing words may lie inside it (the decoder stretched the neighbour over them)
    def need_of(miss,rl): return min(4.0,max(len(miss)*G['per_word'],sum(len(PB.word_letters(g_)) for g_ in miss)/rl))
    def L_of(i,side): return min(G['ctx_max'],(back[i] if side=='after' else fwd[i])+1)
    def need_chain(i,side):          # a chain must have min_chain words, or reach the verse's own edge when the verse has fewer on that side (the third word of a verse has two before it)
        s_,ay,wi=WORDS[real[i]['g']][:3]; n_=len(Q[str(s_)]['verses'][ay-1]['words'])
        return max(2,min(G['min_chain'],wi if side=='after' else n_-wi+1))          # (never a lone word, even where the verse ends)
    def solid(w): return (w['end']-w['start'])>=G['anchor_per_letter']*len(PB.word_letters(w['g']))          # a word squeezed into less than 0.03 s per letter is a decoder artefact: nothing is built on it
    def chain_ok(i,side): return (back[i] if side=='after' else fwd[i])+1>=need_chain(i,side) and solid(real[i])
    for i in range(N-1):
        a,b=real[i],real[i+1]
        # ---- inside a verse / across a verse boundary
        if WORDS[a['g']][0]==WORDS[b['g']][0] and b['start']>=a['start'] and 1<=b['g']-a['g']-1<=G['max_words']:
            m=b['g']-a['g']-1; miss=list(range(a['g']+1,b['g'])); gap=b['start']-a['end']
            if gap<G['pause_max'] and chain_ok(i,'after') and chain_ok(i+1,'before') and not onscreen(miss,a['end']) and not basmala_between(a['end'],b['start']) \
               and not skel_hole_ambiguous(a['g'],L_of(i,'after'),b['g'],L_of(i+1,'before')):
                c=0.5*(a['end']+b['start']); need=m*G['per_word']; key_='skipped'
                s0=max(a['start']+G['min_word'],min(a['end'],c-0.5*need)); e1=min(b['end']-G['min_word'],max(b['start'],c+0.5*need))
                rl=pace(c)
                if rl:          # the time the words need at the pace of the recitation: from the gap, then from a neighbour that is held beyond what its letters need (the decoder stretched it over the missing words), else the squeeze above
                    need_=need_of(miss,rl); g_=max(0.0,b['start']-a['end']); rem=max(0.0,need_-g_); bu=min(stretch(b,rl),rem); au=min(stretch(a,rl),rem-bu)
                    if g_+bu+au>=m*G['per_word'] and (bu>0 or au>0 or g_>=need_): s0=min(a['end'],b['start'])-au; e1=max(a['end'],b['start'])+bu; key_='inferred' if (au>0 or bu>0) else 'skipped'
                if e1-s0>=m*G['min_word']:
                    lay(miss,s0,e1,a,b,key_); rows.append((WORDS[a['g']][:3],[WORDS[g_][:3] for g_ in miss],'hole',round(s0,2),round(e1,2))); continue
        # ---- the end of a verse: the chain stops 1-2 words early and the NEXT verse begins right
        s_,ay,wi=WORDS[a['g']][:3]; last=vend(a['g'])
        if 1<=last-a['g']<=G['max_words'] and chain_ok(i,'after') and not (i+1<N and b['g']==a['g']+1):
            nv=VERSE_START.get((s_,ay+1)) if (s_,ay+1) in VERSE_START else None
            gap=b['start']-a['end']
            if nv is not None and b['g']==nv and fwd[i+1]>=1 and solid(b) and 0<=gap<=G['edge_gap'] and b['start']>=a['end']:
                miss=list(range(a['g']+1,last+1)); need=len(miss)*G['per_word']
                if not onscreen(miss,a['end'],from_start(i)) and not skel_hole_ambiguous(a['g'],L_of(i,'after'),b['g'],L_of(i+1,'before')) and free_sound(a['end'],b['start'])<G['free_max']:
                    s0=a['end'] if gap>=need+0.04 else max(a['start']+G['min_word'],a['end']-(need+0.04-gap)); e1=min(s0+need,b['start']-0.02) if gap>=need+0.04 else min(b['start'],s0+need)
                    s0=min(s0,a['end']) if gap<need+0.04 else a['end']+0.01
                    if gap>=need+0.04: e1=s0+need
                    rl=pace(a['end']); key_='skipped'
                    if rl:
                        need_=need_of(miss,rl); g_=max(0.0,b['start']-0.02-a['end']); ug=min(g_,need_); au=min(stretch(a,rl),need_-ug)
                        if ug+au>=len(miss)*G['per_word']: s0=a['end']-au+(0.01 if au==0 else 0.0); e1=s0+ug+au; key_='inferred' if au>0 else 'skipped'
                    if e1-s0>=len(miss)*G['min_word']:
                        lay(miss,s0,e1,a,None,key_); rows.append((WORDS[a['g']][:3],[WORDS[g_][:3] for g_ in miss],'end',round(s0,2),round(e1,2))); continue
        # ---- the start of a verse: the chain begins 1-2 words late and the PREVIOUS verse ended right
        s_,ay,wi=WORDS[b['g']][:3]; first=VERSE_START[(s_,ay)]
        if 1<=b['g']-first<=G['max_words'] and chain_ok(i+1,'before') and not a['g']==b['g']-1:
            pv_last=first-1; gap=b['start']-a['end']
            if ay>1 and a['g']==pv_last and WORDS[a['g']][0]==s_ and back[i]>=1 and solid(a) and 0<=gap<=G['edge_gap'] and b['start']>=a['end']:
                miss=list(range(first,b['g'])); need=len(miss)*G['per_word']
                if not onscreen(miss,b['start'],to_end(i+1)) and not skel_hole_ambiguous(a['g'],L_of(i,'after'),b['g'],L_of(i+1,'before')) and free_sound(a['end'],b['start'])<G['free_max']:
                    if gap>=need+0.04: e1=b['start']-0.01; s0=e1-need
                    else: s0=min(a['end'],b['start']); e1=min(b['end']-G['min_word'],max(b['start'],s0+need))
                    rl=pace(b['start']); key_='skipped'
                    if rl:
                        need_=need_of(miss,rl); g_=max(0.0,b['start']-(a['end']+0.02)); ug=min(g_,need_); bu=min(stretch(b,rl),need_-ug)
                        if ug+bu>=len(miss)*G['per_word']: e1=b['start']+bu-(0.01 if bu==0 else 0.0); s0=e1-ug-bu; key_='inferred' if bu>0 else 'skipped'
                    if e1-s0>=len(miss)*G['min_word']:
                        lay(miss,s0,e1,None,b,key_); rows.append((WORDS[b['g']][:3],[WORDS[g_][:3] for g_ in miss],'start',round(s0,2),round(e1,2)))
    for r in rows: diag.append(dict(p='skip',unit=(r[3],r[4]),added=[('skip-'+r[2],r[1])],removed=[],whisper=''))
    return sorted(out+add,key=lambda w:w['start'])
SW_GATE=dict(min_words=3,max_words=12,gap_s=6.0,z=5.0,cost=-2.0,near=8.0,pad=0.1,null=40)          # swallowed words (docs/ISSUES.md Round 24): measured on 54 forward gaps with truth - words really recited z 6.5 .. 13.7 at -0.7 .. +5.0 per letter; the 44 gaps the reciter really jumped z <= 1.6 at -8 and below
def pass_swallowed(an,lp,words,diag,G=None):
    """WORDS A NEIGHBOUR SWALLOWED.  On a fast recitation the decoder can prefer its filler over a few words whose letters the acoustic model got slightly wrong, and lay the word before (or after) over their sound: three to a
    dozen words are missing and there is no free time for them, so no completion pass sees room.  Between two consecutive captioned words of one surah the missing words of the text are put back when the SOUND of the two
    neighbours' whole span holds them: adding them costs at most `cost` per letter and stands `z` standard deviations above random Quran letters of the same length at the same place.  Their times (and the neighbours') come
    from the alignment of the whole run.  This pass never acts on structure alone: no evidence, no word."""
    from quran_engine.core import ctcll as CL
    G=G or SW_GATE; out=sorted(words,key=lambda w:w['start']); tok=lambda gs:[x for g in gs for x in PB.word_letters(g)]
    i=0
    while i+1<len(out):
        j=i+1          # a word a Whisper pass appended behind the stretched one has no time of its own: it is placed again with the others
        while j+1<len(out) and out[j].get('src') in WHISPER_SRC and out[j]['g']==out[j-1]['g']+1 and out[j+1]['g']>out[j]['g']: j+=1
        u,v=out[i],out[j]; redo=j-i-1; i+=1
        gu,gv=u['g'],v['g']; m=gv-gu-1
        if not (G['min_words']<=m<=G['max_words']) or WORDS[gu][0]<=0 or WORDS[gv][0]!=WORDS[gu][0] or v['start']-u['end']>G['gap_s']: continue
        miss=list(range(gu+1,gv)); mid=0.5*(u['start']+v['end'])
        near={w['g'] for w in out if abs(0.5*(w['start']+w['end'])-mid)<=G['near'] and all(w is not x for x in out[i:i+redo])}
        if all(g in near for g in miss): continue          # on screen around that time (a repeat, a reordered passage): nothing is missing
        f0=max(0,int((u['start']-G['pad'])/FR)); f1=min(len(lp),int((v['end']+G['pad'])/FR)+1); w_=lp[f0:f1]
        base=tok([gu,gv]); one=tok([gu]+miss+[gv]); nl=len(one)-len(base)
        if len(w_)<len(one) or nl<3: continue
        d1=CL.delta_ll(w_,base,one)
        if d1<G['cost']: continue
        rng=np.random.RandomState(7+nl); st=rng.randint(0,len(CL._LS)-nl-1,size=G['null'])
        ll=CL.ll_batch(w_,[base]+[tok([gu])+list(CL._LS[a:a+nl])+tok([gv]) for a in st]); d=(ll[1:]-ll[0])/nl
        z=(d1-float(d.mean()))/max(float(d.std()),0.3)
        if z<G['z']: continue
        toks,cnt=run_tokens([gu]+miss+[gv]); sc,fr=PB.spot(w_,toks)
        if len(fr)!=len(toks): continue
        tw=times_from(dict(words=[gu]+miss+[gv],cnt=cnt,frames=[f0+x for x in fr]))
        if len(tw)!=m+2: continue
        (_,_,ue),(_,vs,_)=tw[0],tw[-1]
        del out[i:i+redo]
        u['end']=max(u['start']+0.06,min(u['end'],ue))
        new=[]; t=u['end']
        for g,a,b in tw[1:-1]:
            a=max(a,t); b=max(b,a+0.06); new.append(dict(g=g,start=a,end=b,src='E')); t=b
        v['start']=min(max(v['start'],t,vs),v['end']-0.06)
        out[i:i]=new; i+=len(new)
        diag.append(dict(p='SW',unit=(round(new[0]['start'],2),round(new[-1]['end'],2)),added=[WORDS[g][:3] for g in miss],removed=[],whisper='',z=round(float(z),1),cost=round(float(d1),2)))
    return sorted(out,key=lambda w:w['start'])
def _late_fill(an,lp,k,wav,P,diag):
    """the structure fill as a hook of `_tail` (None when pass L is switched off)"""
    if not P['L']: return None
    return lambda w: pass_L(an,lp,w,diag,k,wav or f'{DATA}/audio/{k}.wav',L_STRUCT)
READERS=dict(min_len=2.0,join=0.8,max_len=28.0,words=3,letters=12,second=0.75,whisper=0.7,keep_words=4,of_reading=0.7,each=0.5)
def pass_readers(an,words,diag,k,wav,G=None):
    """RECITATION ONLY THE READERS HEAR.  The main model is deaf to some voices and recordings: voiced sound stays without a caption although other models write the verse (26d26dbf: 37:9 and 70:1 recited clearly, no
    word of them in the first model's output).  Every voiced stretch of 2 s or more that no word covers is read by the second model; where its reading is a run of 4+ Quran words and little else AND Whisper's
    reading of the same sound holds that run too, the words are added, timed by the third model.  Two readers built differently have to write the same text: found on the 729 verification recordings only what is
    really recited (Round 25b)."""
    import difflib; from quran_engine.core import ear2 as E2,analyze_video as AV,fuzzy as FZ,probe as PB,ctcdec as C
    G=G or READERS; vf=an['vf']
    if not E2.available() or not wav: return words
    cov=[(w['start']-0.3,w['end']+0.3) for w in words]
    pieces=[]
    for a,b in vf.units(0.25):
        ps=[(a,b)]
        for x,y in cov: ps=[q for u,v in ps for q in ((u,min(v,x)),(max(u,y),v)) if q[1]-q[0]>0.3]
        pieces+=ps
    stretches=[]
    for a,b in sorted(pieces):
        if stretches and a-stretches[-1][1]<G['join'] and b-stretches[-1][0]<G['max_len'] and not any(x<a and y>stretches[-1][1] for x,y in cov): stretches[-1][1]=b
        else: stretches.append([a,b])
    inv={i:c for c,i in C.VOCAB.items()}
    wl=lambda g:[int(t) for t in FZ.letters_of_text([''.join(inv[int(x)] for x in PB.word_letters(g))])]
    def share(txt,gs,least=2):
        q=[int(t) for t in FZ.letters_of_text(txt.split())]; L=[x for g in gs for x in wl(g)]
        m=sum(x.size for x in difflib.SequenceMatcher(None,L,q,autojunk=False).get_matching_blocks() if x.size>=least)
        return m,m/max(1,len(L))
    out=list(words)
    for a,b in stretches:
        if b-a<G['min_len']: continue
        a_,b_=max(0.0,a-0.3),b+0.3
        txt=E2.engine_spelling(AV.second_read(AV.read_window(wav,a_,b_,mono=True)[0],16000)); heard=txt.split()
        if len(FZ.letters_of_text(heard))<G['letters']: continue
        best=None
        for v,_ in FZ.nominate(heard,min_votes=5)[:4]:
            g0=VERSE_START[v]; n=len(Q[str(v[0])]['verses'][v[1]-1]['words'])
            for x,y,_,_ in FZ.whisper_runs_cov(heard,g0-6,g0+n+6,min_hits=5):
                gs=list(range(x,y+1)); m,sh=share(txt,gs)
                if len(gs)>=G['words'] and m>=G['letters'] and sh>=G['second'] and (best is None or m>best[0]): best=(m,gs)
        if best is None: continue
        gs=best[1]; wtxt=whisper_text(k,wav,a_,b_)
        if share(wtxt,gs)[1]<G['whisper']: continue
        for side in ('head','tail'):          # a neighbouring word of the verse most of whose letters the second reading holds too belongs to it (the beginning of a verse is what a viewer reads first: 70:1 'sa'ala')
            while True:
                g=gs[0]-1 if side=='head' else gs[-1]+1
                if not 0<=g<len(WORDS) or WORDS[g][0]!=WORDS[gs[0]][0]: break
                more=[g]+gs if side=='head' else gs+[g]
                if share(txt,more,1)[0]-share(txt,gs,1)[0]<0.6*len(wl(g)): break
                gs=more
        # RECITATION, not a sentence that quotes some of its words: the run is most of what was read (a supplication 'make the great Qur'an the spring of our hearts' explains 27 % of its reading with 15:87, true finds 73 - 100 %),
        # has four words or more, and each of its words is there (a doubled takbir matched three words of 29:45)
        q=[int(t) for t in FZ.letters_of_text(heard)]; L=[x for g in gs for x in wl(g)]; hit=[0]*len(L); any_=[0]*len(L)          # (any_: single letters too, for a short word whose middle letter the reader dropped)
        for m_ in difflib.SequenceMatcher(None,L,q,autojunk=False).get_matching_blocks():
            if m_.size>=2: hit[m_.a:m_.a+m_.size]=[1]*m_.size
            any_[m_.a:m_.a+m_.size]=[1]*m_.size
        i=0; each=[]
        for g in gs: each.append(sum(any_[i:i+len(wl(g))])/max(1,len(wl(g)))); i+=len(wl(g))
        if len(gs)<G['keep_words'] or sum(hit)<G['of_reading']*len(q) or min(each)<G['each']: continue
        ws=[dict(g=g,start=a,end=b,src='RD') for g in gs]
        _retime(an,ws,a,b)
        out+=ws
        diag.append(dict(p='readers',unit=(round(a,2),round(b,2)),added=[('readers',[WORDS[g][:3] for g in gs])],removed=[],whisper=wtxt[:60]))
    return sorted(out,key=lambda w:w['start'])
def drop_unannounced_surah(lp,words,diag):
    """A reciter does not run from one surah into the next without the basmala (every surah but the 9th opens with one).  Words a PASS added because the text goes on are removed where they follow the LAST word of the
    surah before and no basmala was heard in between: 'sami\'a llahu liman hamidah' after the last verse of al-Baqarah was captioned as 3:1-2 (Round 25b).  Words of the first decode are not touched."""
    import unicodedata; from quran_engine.core import ctcdec as C
    out=sorted(words,key=lambda w:w['start']); drop=set()
    for i,w in enumerate(out):
        s,a,n=WORDS[w['g']]
        if w.get('src','q')=='q' or s<=1 or s==9 or a!=1 or n!=1 or id(w) in drop: continue
        prev=next((v for v in reversed(out[:i]) if id(v) not in drop and WORDS[v['g']][0]>=0),None)          # the verse or basmala word before it (0 = basmala)
        if prev is None or prev['g']!=w['g']-1 or WORDS[prev['g']][0]!=s-1: continue          # only the TEXT running on: the very next word after the last word of the surah before (a montage of passages is not that)
        said=''.join(ch for x in C.greedy(lp[max(0,int(prev['start']/FR)):min(len(lp),int((w['start']+0.3)/FR))]) for ch in x['text'] if unicodedata.category(ch).startswith('L'))
        if 'بسم' in said: continue
        run=[w]
        for v in out[i+1:]:
            if v.get('src','q')=='q' or WORDS[v['g']][0]!=s or v['g']<run[-1]['g']: break
            run.append(v)
        drop.update(id(v) for v in run)
        diag.append(dict(p='surah-open',unit=(round(w['start'],2),round(run[-1]['end'],2)),added=[],removed=[WORDS[v['g']][:3] for v in run],whisper=''))
    return [w for w in out if id(w) not in drop]
def _readers_contain(k,wav,a,b,gs,min_block=3,share=0.7):
    """True when EVERY available clip reader (the second model, Whisper) writes the words gs as a stretch of its text: blocks of at least `min_block` letters in order that together cover `share` of their letters.  (`_readings_hold` counts
    any block of two letters anywhere in the reading: a ten second reading of noise that sounds like the words, 'wa-la l-amwat inna llaha yusmi' for 'wa-ttaqu llaha inna llaha', holds half the letters of five other words that way.)"""
    import difflib; from quran_engine.core import fuzzy as FZ,ctcdec as C,probe as PB,ear2 as E2,analyze_video as AV
    inv={i:c for c,i in C.VOCAB.items()}; want=[]
    for g in gs: want+=[int(x) for x in FZ.letters_of_text([''.join(inv[int(t)] for t in PB.word_letters(g))])]
    a_,b_=max(0.0,a-0.3),b+0.3
    def holds(txt):
        h=[int(x) for x in FZ.letters_of_text(txt.split())]
        return sum(m.size for m in difflib.SequenceMatcher(None,want,h,autojunk=False).get_matching_blocks() if m.size>=min_block)>=share*len(want)
    try:
        if E2.available() and not holds(E2.engine_spelling(AV.second_read(AV.read_window(wav,a_,b_,mono=True)[0],16000))): return False
        return holds(whisper_text(k,wav,a_,b_))
    except Exception: return False
FOREIGN=dict(max_words=6,reach_s=8.0,gap_s=3.0)
def pass_foreign(an,lp,words,diag,src=None,G=None):
    """A WORD OF ANOTHER SURAH IN A RECITATION OF ONE SURAH.  A recitation is, far more often than not, a passage of ONE surah (the context prior: surah_prior_verses) and a caption of another surah inside it is the
    decoder's reading of noise that sounds like the words of the surah ('wa-ttaqu llaha inna llaha ...' of 5:7 for ten seconds of 35:22 in an 18 minute noisy recording of Fatir, shown with its translation).  Of the 607
    generated and real recordings with a known truth that are one surah, every caption of another surah was wrong (the other surahs there: 97:5 inside 98:1, 35:45 at the start of 36).  A run of such words (at most
    `max_words`, a FRAGMENT of a verse - a whole verse is a passage that was recited, the Fatiha before the surah of a prayer -, stands between words of the recitation's surah or at an edge of the recording, no gap of more than `gap_s` s inside it) that no independent evidence holds (a quotation found by its letters, Whisper's own
    words, a repeat by example) and that EVERY clip reader does not write is removed: the sound is then unexplained, and the result says so.  Words of a recitation without a dominant surah are never touched."""
    G=G or FOREIGN; d=an.get('prior_surah')
    if not d: return words
    out=sorted(words,key=lambda w:w['start']); real=[w for w in out if WORDS[w['g']][0]>0]; drop=set(); i=0
    while i<len(real):
        if WORDS[real[i]['g']][0]==d: i+=1; continue
        j=i
        while j+1<len(real) and WORDS[real[j+1]['g']][0]!=d and real[j+1]['start']-real[j]['end']<=G['gap_s']: j+=1
        run=real[i:j+1]; i=j+1
        before=real[real.index(run[0])-1] if real.index(run[0])>0 else None; after=real[real.index(run[-1])+1] if real.index(run[-1])+1<len(real) else None
        if len(run)>G['max_words'] or any(w.get('src','q') in _FOREIGN_KEEP for w in run): continue
        vs={}
        for w in run: vs.setdefault(WORDS[w['g']][:2],set()).add(WORDS[w['g']][2])
        if any(len(ws)==len(Q[str(v[0])]['verses'][v[1]-1]['words']) for v,ws in vs.items()): continue          # a whole verse of another surah is a passage that was recited (the Fatiha before the surah of a prayer), not the reading of noise: only FRAGMENTS of a verse are audited
        near_b=before is not None and run[0]['start']-before['end']<=G['reach_s']; near_a=after is not None and after['start']-run[-1]['end']<=G['reach_s']
        if not (near_b or near_a): continue          # the run stands beside the recitation of the surah on at least one side (the other side may be a stretch the decoder could not read)
        if src is not None and _readers_contain(src[0],src[1],run[0]['start'],run[-1]['end'],[w['g'] for w in run]): continue          # every clip reader writes them as a stretch of its text: said (a quotation)
        drop.update(id(w) for w in run)
        diag.append(dict(p='foreign',unit=(round(run[0]['start'],2),round(run[-1]['end'],2)),added=[],removed=[WORDS[w['g']][:3] for w in run],whisper='',surah=d))
    return [w for w in out if id(w) not in drop] if drop else out
_FOREIGN_KEEP={'quote','alike','open','rep','skip','RD'}          # words whose label is the evidence (a quotation found by its letters, a repeat, the structure).  Words that Whisper added are NOT exempt: its reading of noise nominates look-alike verses ('wa-ttaqu llaha inna llaha' for 'wa-la l-amwat inna llaha'), and a quotation that is really recited is written by every clip reader, which the guard below asks
def drop_under_openers(words,diag,short=0.15,inside=0.6,long_=0.4):
    """A WORD OF A TENTH OF A SECOND CANNOT STAND INSIDE ANOTHER WORD.  A decoded word of ANOTHER verse that lasts under `short` s and lies `inside` or more within the span of a word of at least `long_` s is the decoder's reading of the
    same sound (41:2:4 'ar-rahim', 0.1 s, the echo of the basmala's last word, stood in the first tenth of a second of 44:1 'Ha-Mim' in a clean recording: a caption of another verse for 0.1 s).  The longer word is the sound's own.
    Words whose label is the evidence (quotations, repeats, the structure) are never dropped."""
    out=sorted(words,key=lambda w:w['start']); drop=set()
    for o in out:
        if WORDS[o['g']][0]<=0 or o['end']-o['start']<long_ or id(o) in drop: continue
        for w in out:
            if w is o or id(w) in drop or WORDS[w['g']][0]<=0 or WORDS[w['g']][:2]==WORDS[o['g']][:2] or w.get('src','q') in _FOREIGN_KEEP: continue
            d=w['end']-w['start']
            if d>=short or d<=0: continue
            ov=min(w['end'],o['end'])-max(w['start'],o['start'])
            if ov>=inside*d: drop.add(id(w)); diag.append(dict(p='inside-word',unit=(round(w['start'],2),round(w['end'],2)),added=[],removed=[WORDS[w['g']][:3]],whisper=''))
    # AND A LETTER OPENER THAT THE SOUND CONFIRMS OWNS ITS SOUND.  The opening of a surah that pass C / Y placed ('Ha-Mim', src C1 / open: the letters' own probe, the readers) covers the sound of its letters; a word of another verse that the
    # decode or pass B laid over the same sound ('ar-rahim' 41:2:4 for 2.4 s: pass B's 'free sound is a repeat of the word before it' after the basmala) is the same sound read as the twin word.
    for o in out:
        if o.get('src') not in ('C1','open') or WORDS[o['g']][0]<=0: continue
        for w in out:
            if w is o or id(w) in drop or WORDS[w['g']][0]<=0 or WORDS[w['g']][:2]==WORDS[o['g']][:2] or w.get('src','q') not in ('q','B','M','D'): continue
            d=w['end']-w['start']; ov=min(w['end'],o['end'])-max(w['start'],o['start'])
            if d>0 and ov>=0.6*d: drop.add(id(w)); diag.append(dict(p='inside-word',unit=(round(w['start'],2),round(w['end'],2)),added=[],removed=[WORDS[w['g']][:3]],whisper='',opener=list(WORDS[o['g']][:3])))
    return [w for w in out if id(w) not in drop] if drop else out
QW_Z=2.0          # a word of a quotation block whose own letters stand less than this many sd above random Quran text in its sound is not heard (census quotation blocks: 1 of 238 said words is below it, none of the 21 wrong ones)
QW_OVERLAP_S=0.1  # words the passes place may overlap their neighbour by a few frames (pass G's 5:109:10 starts inside 5:109:9): still the next word
QW_MIN=3          # a piece of a verse with fewer heard words than this left in a quotation block, and not a whole verse, is ordinary Arabic that shares words with the Qur'an
def pass_quoted_words(an,lp,words,diag):
    """EVERY WORD OF A QUOTATION IS HEARD (Round 29).  A quotation block (tools/quotes.py: verse text standing inside speech - a talk, a supplication) is no continuous recitation, so the passes that complete a verse by its
    structure or by a reader's whole-phrase guess have no ground there.  The taraweeh's closing prayer showed it: the imam prays 'Allahumma kun li-ikhwanina ... fi l-masjidi l-aqsa' and a reader laid 17:1:6-11 ('min
    al-masjidi l-harami ila l-masjidi l-aqsa', the Night Journey) on it - words 6-9 have z -0.3 / 0.9 / 1.5 / -0.8 in the sound, the said words 5.8 / 5.4; pass G laid 5:109:9-15 in 3 s over his own words (z <= 1 but two).
    In a block: a run of 2 or more words whose letters the sound does not spell (z < QW_Z) goes.  The rest form PIECES of text (the next word of the text within QUOTE_HOLE_S s, across the engine's chains: a prayer
    pauses inside a verse); a piece with fewer than QW_MIN heard words that is not a whole verse goes with its words - a phrase like 'al-masjid al-aqsa' in a prayer is ordinary Arabic.  A single weak word inside or at
    the edge of a piece that stays, stays (the first word of a real quotation, 7:178:1 'man', z 1.92).  Nothing outside quotation blocks is touched."""
    from quran_engine.core import quotes as QU,probe as PB
    vf=an.get('vf')
    if vf is None or lp is None: return words
    real=sorted([w for w in words if WORDS[w['g']][0]>0],key=lambda w:w['start'])
    if not real: return words
    chains=[[real[0]]]
    for w in real[1:]:
        p=chains[-1][-1]
        if w['g']==p['g']+1 and WORDS[w['g']][0]==WORDS[p['g']][0] and w['start']-p['end']<=QU.QUOTE_JOIN_S: chains[-1].append(w)
        else: chains.append([w])
    items=[dict(t0=c[0]['start'],t1=c[-1]['end'],g0=c[0]['g'],g1=c[-1]['g']) for c in chains]
    bl=QU.blocks(items,vf.units(0.25),an.get('dur',0.0),covered=[(w['start'],w['end']) for w in words])
    if not bl: return words
    gone=set(); rows=[]
    for _,_,ix in bl:
        heard={}; keep=[]
        for i in ix:
            c=chains[i]
            for w in c: heard[id(w)]=len(PB.word_letters(w['g']))<2 or float(PB.probe(lp,w['start'],w['end'],[w['g']],pad=0.05)['z'])>=QW_Z
            j=0
            while j<len(c):
                k=j
                while k<len(c) and not heard[id(c[k])]: k+=1
                if k-j>=2:
                    for w in c[j:k]: gone.add(id(w)); rows.append(('unheard',WORDS[w['g']][:3]))
                keep+= [w for w in c[j:k] if k-j<2]
                if k<len(c): keep.append(c[k])
                j=k+1
        pieces=[]
        for w in sorted(keep,key=lambda w:(w['start'],w['g'])):
            host=[pc for pc in pieces if pc[-1]['g']+1==w['g'] and WORDS[w['g']][0]==WORDS[pc[-1]['g']][0] and -QW_OVERLAP_S<=w['start']-pc[-1]['end']<=QU.QUOTE_HOLE_S]
            if host: max(host,key=lambda pc:pc[-1]['end']).append(w)          # the piece that ended last goes on (two copies of a word: the nearer one)
            else: pieces.append([w])
        for pc in pieces:
            s_,a_,w0=WORDS[pc[0]['g']]; whole=w0==1 and len(pc)==len(Q[str(s_)]['verses'][a_-1]['words']) and all(heard[id(w)] for w in pc)
            if sum(1 for w in pc if heard[id(w)])<QW_MIN and not whole:
                for w in pc: gone.add(id(w)); rows.append(('fragment',WORDS[w['g']][:3]))
    if not gone: return words
    diag.append(dict(p='QW',unit=[round(bl[0][0],2),round(bl[-1][1],2)],added=[],removed=[r[1] for r in rows],whisper='',z=0.0,why=[r[0] for r in rows]))
    return [w for w in words if id(w) not in gone]
FV_PLACES={(27,30):('basmala',0,5),(16,98):('istiadha',1,5)}          # verse -> (formula, index of the formula word that is the verse's word w0, w0): the only two places of the text whose words spell a formula
FV_WINDOW=8.0          # the formula words that lie within this many seconds after the verse's head words are the verse's
def pass_formula_in_verse(words,diag):
    """A FORMULA THAT IS THE NEXT WORDS OF THE VERSE (Round 28).  Two verses contain the words of a formula: 27:30 ends 'wa-innahu BISMI LLAHI R-RAHMANI R-RAHIM' (the basmala: its words 5-8) and 16:98 'fa-sta'idh BILLAHI MIN
    ASH-SHAYTANI R-RAJIM' (the end of the isti'adha: its words 5-8 are the formula's words 2-5).  The formula detector masks the sound as a formula and the passes that complete a verse lay the verse's own words over the same
    sound, so the captions interleave 'basmala' and 'verse' pieces (27:30 cut by 'In the name of Allah ...' captions under 1:1), and in a reverberant room the formula's words and the verse's own word 5 stand twice.  The text
    decides: when at least two of the verse's first four words are there, the formula words that lie within FV_WINDOW s after them ARE the verse's words 5-8 (formula word k = verse word 5+k, letter for letter): the formula
    words go, and a verse word that nothing holds yet is laid on its formula word's time.  A real basmala before a surah (no head of 27:30 before it) is never touched."""
    forms=[w for w in words if WORDS[w['g']][0]<=0]
    if not forms: return words
    real=[w for w in words if WORDS[w['g']][0]>0]; gone=set(); add=[]
    for (s,a),(name,i0,w0) in FV_PLACES.items():
        head=[w for w in real if WORDS[w['g']][0]==s and WORDS[w['g']][1]==a and WORDS[w['g']][2]<w0]
        if len(head)<2: continue
        last=max(head,key=lambda w:w['start']); nfw=len(FORMULA_TEXT[name])-i0; vg=VERSE_START[(s,a)]+w0-1; hit=[]          # (the START of the last head word: the detector's words may begin while that word is still stretched over their sound)
        mine=[f for f in sorted(forms,key=lambda f:f['start']) if (WORDS[f['g']][0]==0)==(name=='basmala')]
        for f in mine:
            k=WORDS[f['g']][2]-1-i0
            if not (0<=k<nfw and last['start']+0.2<=f['start']<=last['end']+FV_WINDOW): continue
            gone.add(id(f)); hit.append(f)
            if not any(w['g']==vg+k and f['start']-1.0<=w['start']<=f['end']+1.0 for w in real+add): add.append(dict(g=vg+k,start=f['start'],end=f['end'],src='FV'))
        if hit:
            for f in mine:          # a formula word before the verse's part (the isti'adha's 'a'udhu') that lies ON a head word is that word heard twice
                if WORDS[f['g']][2]-1<i0 and any(min(w['end'],f['end'])-max(w['start'],f['start'])>=0.5*(f['end']-f['start']) for w in head): gone.add(id(f))
            first=min(f['start'] for f in hit)
            for w in head:          # a head word stretched over the verse words ends where they begin
                if w['start']<first<w['end']: real.remove(w); gone.add(id(w)); n=dict(w,end=first); add.append(n); real.append(n)
        if hit: diag.append(dict(p='FV',unit=[round(hit[0]['start'],2),round(hit[-1]['end'],2)],added=[('verse words',[tuple(WORDS[vg+k][:3]) for k in range(nfw)])],removed=[(name,len(hit))],whisper='',z=0.0))
    if not gone: return words
    return sorted([w for w in words if id(w) not in gone]+add,key=lambda w:w['start'])
def _tail(an,words,diag,TR,T,lp=None,late=None,src=None):
    words=clamp_pauses(words,an['vf']); T('clamp',words)        # invariant must also hold for words added by the passes (interpolated/probed)
    if lp is not None:
        words=pass_Z(an,lp,words,diag,src=src); T('Z',words)
        from quran_engine.core import realign as _RA          # the sound's own reading of a join: which words of the verse are there, in order, when whole words may be skipped (tools/realign.py)
        words=_safe_pass('RA',lambda: _RA.pass_realign(an,lp,[dict(w) for w in words],diag,src=src,readers=(lambda a,b,gs,gone: _readings_hold(src[0],src[1],a,b,gs,gone)) if src else None),words,diag); T('RA',words)
        words=_safe_pass('foreign',lambda: pass_foreign(an,lp,[dict(w) for w in words],diag,src=src),words,diag); T('foreign',words)          # a caption of another surah inside a one-surah recitation: the decoder's reading of noise
        words=_safe_pass('SW',lambda: pass_swallowed(an,lp,[dict(w) for w in words],diag),words,diag); T('SW',words)          # first of the completion passes: words the sound holds although a neighbour was laid over them
        if late is not None: words=_safe_pass('Ls',lambda: late(words),words,diag); T('Ls',words)          # the words the text and the sound's room demand although no ear hears them: AFTER the last pass that removes words (pass Z can dissolve the chain a fill would stand on: 1:1:1 in front of a basmala word that Z then left alone) and after the twin phrases are settled
        words=_safe_pass('skip',lambda: pass_skip(an,words,diag),words,diag); T('skip',words)          # last: the words a reciter left out inside a flow are shown (and reported), no pass removes them again
        if src is not None: words=_safe_pass('readers',lambda: pass_readers(an,words,diag,src[0],src[1]),words,diag); T('readers',words)          # what only the other readers hear
        words=_safe_pass('QW',lambda: pass_quoted_words(an,lp,words,diag),words,diag); T('QW',words)          # a quotation inside speech: every word must be heard (tools/quotes.py)
        words=_safe_pass('FV',lambda: pass_formula_in_verse(words,diag),words,diag); T('FV',words)          # a formula whose words are the verse's next words (27:30:5-8, 16:98:5-8): the verse's
        words=_safe_pass('inside-word',lambda: drop_under_openers(words,diag),words,diag); T('inside-word',words)
        words=_safe_pass('surah-open',lambda: drop_unannounced_surah(an.get('lpraw',lp),words,diag),words,diag); T('surah-open',words)          # (a text rule, after every pass that adds)
    if TR is not None: an['trace']=TR
    spans=regroup(words)
    # a decoded single word that lasts <80 ms and is not part of a chain is a decoder artefact, not recitation
    # (a stub is judged by its LETTERS - less than T_STUB frac x per_letter seconds each, as in pass T - not only by an absolute 80 ms: 'alayhim' of another surah, 5 letters in 0.12 s after the pause clamp)
    def _isostub(sp):
        if len(sp['words'])!=1 or sp.get('formula'): return False
        w=sp['words'][0]; d=w['end']-w['start']; nl=len(PB.word_letters(w['g'])) if WORDS[w['g']][0]>0 else 0
        return d<ISO_MIN or (nl>=T_STUB['min_letters'] and d<T_STUB['frac']*T_STUB['per_letter']*nl)      # ISO_MIN: of the 28 isolated single words of the 101 outputs the two artefacts last 0.12 and 0.14 s, the next real one 0.36 s
    spans=[sp for sp in spans if not _isostub(sp)]
    an['spans']=convert_basmala(spans); an['diag']=diag
    return an
def finish_repair(an,k,passes=None,wav=None):
    """the last passes (see _last_passes) on the analysis that `repair(..., finish=False)` left: run once, on the final analysis of a recording"""
    pre=an.pop('_pre',None)
    if pre is None: return an
    P=dict(PASSES); P.update(passes or {}); TR=pre['TR']; lp=an['lpq'] if 'lpq' in an else np.load(f'{WORK}/ctc/{k}.npy').astype(np.float32)
    def T(name,w):
        marks.reached()
        if TR is not None: TR.append((name,sorted((x['g'],round(x['start'],2),round(x['end'],2),x.get('src','q')) for x in w)))
    words=_last_passes(an,lp,pre['words'],pre['diag'],k,wav or an.get('wav'),P,T)
    return _tail(an,words,pre['diag'],TR,T,lp=lp,late=_late_fill(an,lp,k,wav,P,pre['diag']),src=(k,wav or an.get('wav')) if (wav or an.get('wav')) else None)
def repair(an,k,passes=None,wav=None,finish=True):
    """decode words -> the repair passes -> spans.  finish=False stops before the passes that complete what the sound holds (give_back, J, L): their input is kept in an['_pre'] and `finish_repair` runs them on the FINAL
    analysis, so that they never change what the second analysis pass of analyze_full sees (the first result decides whether and where it runs)"""
    P=dict(PASSES); P.update(passes or {})
    lp=an['lpq'] if 'lpq' in an else np.load(f'{WORK}/ctc/{k}.npy').astype(np.float32)
    diag=[]; words=cap_holds(clamp_pauses(flat(an),an['vf']))
    _DECODED[k]=sorted((w['start'],w['end']) for w in words if WORDS[w['g']][0]>0)
    from quran_engine.core import twins as _TW; _TW.relabel(sorted(words,key=lambda w:w['start']))          # a verse that occurs twice is labelled by its neighbours BEFORE the passes use its context (pass C looks for the letter opening of the verse it sees: 39:1 has none, the same text as 45:2 has 'Ha-Mim'); the output stage does the same
    relabel_orphans(words)
    relabel_chains(words)
    from quran_engine.core import narrative as _NA          # the sound of a phrase can stand in several places of the text: the story of the recitation (go on from the word before, finish a verse, start it at its first word) decides which (tools/narrative.py).  It runs AFTER the passes that read the sound (below): a label the story changes at the decode stage changes what pass C expects (the opener of the verse it sees) and the passes that decide by the sound (D, B) never get to speak - (placed at the decode stage, it cost muqattaat_dev_02 its basmala and 3:1:1)
    TR=[] if os.environ.get('QURAN_TRACE') else None                      # opt-in: word list after every pass (stability analysis: where does a perturbed run first diverge?)
    def T(name,w):
        marks.reached()
        if TR is not None: TR.append((name,sorted((x['g'],round(x['start'],2),round(x['end'],2),x.get('src','q')) for x in w)))
    T('decode',words)
    if P['D']: words=pass_D(an,lp,words,diag); T('D',words)
    if P['B']: words=pass_B(dict(an,spans=regroup(words)),lp,diag); T('B',words)
    if P['W']: words=pass_W(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('W',words)
    if P['U']:
        words=pass_U(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('U',words)
        words=pass_S(an,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('S',words)
        words=pass_O(an,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('O',words)
        words=pass_R(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('R',words)
        if _os.environ.get('QURAN_PASS_G','1')=='1': words=pass_G(an,lp,words,diag,k); T('G',words)      # sung stretches by relative evidence
    words=pass_lone_fatiha(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('LF',words)          # before pass C reads the opener of the verse it sees
    if P['E']: words=pass_E(an,lp,words,diag,k=k,wav=wav or f'{DATA}/audio/{k}.wav'); T('E',words)
    if P['C']: words=pass_C(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('C',words)
    if P['A']: words=pass_A(an,words,diag); T('A',words)
    if P['U']: words=pass_K(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('K',words)     # last: only skips that no evidence-based pass could fill
    from quran_engine.core import edgecomp as _EC
    if _EC.ON: words=pass_H(an,lp,words,diag,k,wav=wav); T('H',words)      # head/tail words by relative evidence (needs no Whisper)
    if _os.environ.get('QURAN_PASS_X','1')=='1': words=pass_X(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('X',words)      # a word cut by the clip boundary
    if _os.environ.get('QURAN_PASS_Q','1')=='1': words=pass_Q(an,lp,words,diag,k,wav or f'{DATA}/audio/{k}.wav'); T('Q',words)      # an impossibly fast group that Whisper does not hear is not recitation
    words=pass_V(an,lp,words,diag); T('V',words)      # skip and return: a group that skips text and is followed by a return is re-read as the continuation
    if _os.environ.get('QURAN_PASS_F','1')=='1': words=pass_F(an,lp,words,diag); T('F',words)      # Quran or just Arabic: what is heard (open vocabulary) and the words before / after (replaces the list of supplications)
    if _os.environ.get('QURAN_PASS_M','1')=='1': words=pass_M(an,lp,words,diag); T('M',words)      # one word or two: every adjacent same-word pair needs the acoustic model's likelihood of TWO occurrences
    if _os.environ.get('QURAN_PASS_T','1')=='1': words=pass_T(an,lp,words,diag,k); T('T',words)      # stubs get their own sound
    words=pass_N(an,lp,words,diag); T('N',words)      # two words of different verses never share one sound
    words=_NA.pass_place(an,words,diag,lp=an.get('lpraw',lp)); T('NP',words)          # the words the evidence passes added (Whisper heard 44:3:4-8) are the neighbours that tell where a look-alike phrase stands
    an['_pre']=dict(words=[dict(w) for w in words],diag=diag,TR=TR)          # the input of finish_repair
    if finish: words=_last_passes(an,lp,words,diag,k,wav,P,T)
    return _tail(an,words,diag,TR,T,lp=lp if finish else None,late=_late_fill(an,lp,k,wav,P,diag) if finish else None,src=(k,wav) if wav else None)
