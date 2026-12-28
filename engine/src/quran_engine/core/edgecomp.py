"""Edge completion by RELATIVE EVIDENCE (head / tail words that the decode lost).
A chain = consecutive decoded words (same surah, g+1, gap <= CHAIN_GAP s).  At its head (tail) the 1..3 (1..4) preceding (following) Quran words are tested:
  window  = from the previous other word / 1.2 s before the chain (clipped to the voiced stretch of the chain edge) to the end of the 5th chain word + 0.3 s (mirror at the tail)
  dll     = (LL(ext) - LL(base)) / added letters        LL = log-likelihood summed over ALL CTC alignments (torch ctc_loss), base = the <=5 edge words, ext = base + added words
  zb, ze  = z of the base / ext letters against random Quran letter strings of the same length in the same window (ctcll.z_rel);  dz = ze - zb
  spot    = Viterbi alignment of the ext letters in the window: where the added words (and the base words) sit
A real missing edge word costs ~0 per added letter (dll >= DLL) and RAISES the relative evidence (dz >= 0); an absent word costs -3 .. -12 and lowers it.  Accepted only when the base is itself well supported
(zb >= ZB_MIN: no extension of doubtful chains), the added word is not already decoded next to the chain (no duplicates), the alignment gives every added letter >= MIN_LETTER s of voiced sound, and it
does not abut the window limit (a word squeezed against the neighbour is the gap-filler's business, not an edge word)."""
import os,numpy as np
from quran_engine.core import probe as PB,ctcll as CL
from quran_engine.core.qtext import WORDS
ON=os.environ.get('QURAN_EDGE','1')=='1'
FR=0.02
P=dict(back=2.5,fwd=2.5,chain_gap=1.5,base_words=5,max_head=3,max_tail=4,zb_min=6.0,min_letter=0.07,voiced_frac=0.7,margin=0.04,dup_span=3.0,min_base_letters=6,pad_voice=0.15,
       # ACCEPTANCE (three evidence routes, each with a MEASURED error rate; tools/edge_calib.py = synthetic benchmark: the true edge word of every chain of >= 7 words deleted (positive) vs a RANDOM word of the same
       # letter count at the same edge (decoy), 94 videos, thresholds swept on half of the videos and checked on the other half):
       #   E1  CTC alone, calibrated:        dll >= -3 and zapp >= 3                      -> recall 59 %, decoy accepted 1.7 %   (the earlier hand-set rule dll>=-1.6, zapp>=1: recall 54 %, decoy 10 %)
       #   E2  weak CTC + VERSE-BOUNDARY prior: dll >= -1.0 and dz >= 1.5 and the added words complete the chain to the verse's first (head) / last (tail) word.   The prior is measured on the 101 outputs:
       #       after a pause 66 % of captions start at the verse's word 1, 0 % at word 2, 1 % at word 3, 2 % at word 4; 59 % end at the verse's last word, 1 % one word before it.  A chain that begins at word 2 is
       #       almost never a deliberate start: its first word was lost.
       #   E3  weak CTC + Whisper:            dll >= -5 and zapp >= 1.5 and Whisper's text of the voiced stretch contains the word beyond the chain (ratio >= 0.7)  -> decoy accepted 3.0 %
       e1_dll=-3.0,e1_zapp=3.0,e2_dll=-1.0,e2_dz=1.5,e3_dll=-5.0,e3_zapp=1.5,e3_wr=0.7,
       # E4 = the independent model as a SCORER (tools/wscore.py): Whisper's teacher-forced log P(word | audio, context) must rank the word 1st among LENGTH-MATCHED random words and clear a margin / floor (thresholds: tools/edge_calib_w.py)
       e4_dll=-15.0,e4_margin=2.0,e4_floor=-12.0,e4_floor2=-16.0,e4_filler=3.0,e4_G=float(__import__('os').environ.get('QURAN_E4_G','4.0')),e4_G_hi=12.0)    # the sound under every accepted word must be voiced, long enough per letter, not squeezed, not a duplicate
GHOST_S=0.06; GHOST_NEAR=0.3          # a decoded word shorter than this (3 frames) with no neighbour of the text within GHOST_NEAR seconds
def ghosts(A):
    """ids of the GHOSTS among the words A (sorted by start): a decoded word shorter than GHOST_S with no word of the text next to it in time"""
    return {id(w) for i,w in enumerate(A) if w['end']-w['start']<GHOST_S and not any(abs(v['g']-w['g'])==1 and (v['start']-w['end']<=GHOST_NEAR and w['start']-v['end']<=GHOST_NEAR) for v in A[max(0,i-2):i+3] if v is not w)}
def chains(words,gap=None):
    gap=P['chain_gap'] if gap is None else gap; C=[]; cur=[]
    for w in words:
        if cur and w['g']==cur[-1]['g']+1 and WORDS[w['g']][0]==WORDS[cur[-1]['g']][0] and WORDS[w['g']][0]>0 and w['start']-cur[-1]['end']<=gap: cur.append(w)
        else:
            if cur: C.append(cur)
            cur=[w]
    if cur: C.append(cur)
    return C
def voiced_in(units,a,b): return sum(max(0.0,min(u1,b)-max(u0,a)) for u0,u1 in units)
def evaluate(lp,units,base_w,add,side,a,b):
    """-> dict(zb,ze,dz,dll,nadd,spot=[(g,start,end)...] for added+base words, vfrac) or None"""
    f0=int(a/FR); lpw=lp[f0:int(b/FR)+1]
    if len(lpw)<10: return None
    base=PB.letters_of([w['g'] for w in base_w]); gl=add+[w['g'] for w in base_w] if side=='head' else [w['g'] for w in base_w]+add
    ext=PB.letters_of(gl); na=len(ext)-len(base)
    if len(base)<P['min_base_letters'] or na<=0 or len(ext)>int(25*(b-a))+3: return None
    zb=CL.z_rel(lpw,base); ze=CL.z_rel(lpw,ext); dll=CL.delta_ll(lpw,base,ext)
    addt=PB.letters_of(add); zapp,_,mu_n,sd_n=CL.append_z(lpw,base,addt,side)
    sc,fr=PB.spot(lpw,ext)
    if len(fr)!=len(ext): return None
    spot=[]; i=0
    for g in gl:
        c=len(PB.word_letters(g))
        if c: spot.append((g,round((f0+fr[i])*FR,3),round((f0+fr[i+c-1])*FR+0.06,3))); i+=c
    added=[s for s in spot if s[0] in add]
    vfrac=voiced_in(units,added[0][1],added[-1][2])/max(0.05,added[-1][2]-added[0][1])
    return dict(zb=float(zb),ze=float(ze),dz=float(ze-zb),dll=float(dll),zapp=float(zapp),mu_null=float(mu_n),nadd=na,spot=spot,added=added,vfrac=float(vfrac))
def edge_window(ch,side,others,units,prev_end,next_start,T):
    """the base words (<= base_words at the edge) and the analysis window [a,b] of one chain edge"""
    t0,t1=ch[0]['start'],ch[-1]['end']; M=min(len(ch),P['base_words']); base_w=ch[:M] if side=='head' else ch[-M:]
    if side=='head':
        a=max(prev_end,t0-P['back']); b=min(base_w[-1]['end']+0.3,next_start)
        us=[u for u in units if u[0]-0.05<=t0<=u[1]+0.05]
        if us: a=max(a,us[0][0]-P['pad_voice'])
    else:
        a=max(base_w[0]['start']-0.3,prev_end); b=min(t1+P['fwd'],next_start,T)
        us=[u for u in units if u[0]-0.05<=t1<=u[1]+0.05]
        if us: b=min(b,us[-1][1]+P['pad_voice'])
    return M,base_w,a,b
def verse_boundary(add,side):
    """do the added words complete the chain to the first (head) / last (tail) word of their verse?"""
    if side=='head': return WORDS[add[0]][2]==1
    g=add[-1]; return g+1>=len(WORDS) or (WORDS[g+1][0],WORDS[g+1][1])!=(WORDS[g][0],WORDS[g][1])
def whisper_ratio(utext,chain_edge_words,add,side):
    """how much of the added words' letters Whisper's text of the voiced stretch contains BEYOND the chain words next to the edge (the measure of pass R); None when Whisper's text cannot be located on the chain"""
    import difflib; from quran_engine.core import fuzzy as FZ
    q=[int(t) for t in FZ.letters_of_text(utext.split())]
    if len(q)<6: return None
    cl=[int(t) for w in chain_edge_words for t in PB.word_letters(w['g'])]; wl=[int(t) for g in add for t in PB.word_letters(g)]
    m=difflib.SequenceMatcher(None,cl,q,autojunk=False).find_longest_match(0,len(cl),0,len(q))
    if m.size<4: return None
    left=q[:max(0,m.b-m.a)] if side=='head' else q[m.b+m.size+(len(cl)-(m.a+m.size)):]
    if len(left)<2: return 0.0
    mm=sum(b.size for b in difflib.SequenceMatcher(None,wl,left,autojunk=False).get_matching_blocks()); return mm/max(1,min(len(wl),len(left)+1))
NB_GAP_S=3.0
NB_GAP_VERSE_S=6.0          # the words that open the next verse and are decoded right where the next verse begins are THAT verse's: a reverberant tail of 3.1 s between the verses made them 'new' words (23:63:1-2 added twice, 1.6 s before the real ones)
def candidates(lp,words,units,dry=False,utext=None,escore=None):
    """words: decoded words (dicts g,start,end,src), real words only. Returns the list of evaluated candidates (best k per chain edge), each with 'ok' and the reason when rejected."""
    A=sorted(words,key=lambda w:w['start']); out=[]; T=len(lp)*FR      # A: all words (formula words limit the window too)
    # A GHOST (a decoder spike of one or two frames, 1:1:2 at 160.38-160.40 s in the middle of the hole between a basmala and 100:2) is no neighbour: it ends no chain's window - the room for the missing words is the room between
    # the real words (pass T removes the ghost later; until then it cut the hole short and the head words of 100:2, 'wal-'adiyat dabha', had no room: the basmala's tail 1:2:1-3 took the sound)
    gh=ghosts(A); A=[w for w in A if id(w) not in gh]
    W=[w for w in A if WORDS[w['g']][0]>0]; C=chains(W)
    for ch in C:
        t0,t1=ch[0]['start'],ch[-1]['end']; ids={id(w) for w in ch}
        others=[w for w in A if id(w) not in ids]
        prev_end=max([w['end'] for w in others if w['end']<=t0+0.05]+[0.0]); next_start=min([w['start'] for w in others if w['start']>=t1-0.05]+[T])
        for side in ('head','tail'):
            M,base_w,a,b=edge_window(ch,side,others,units,prev_end,next_start,T)
            if b-a<0.5: continue
            g0,g1=base_w[0]['g'],base_w[-1]['g']; best=None; fail=None
            for kk in range(1,(P['max_head'] if side=='head' else P['max_tail'])+1):
                add=[g0-j for j in range(kk,0,-1)] if side=='head' else [g1+j for j in range(1,kk+1)]
                if any(x<0 or x>=len(WORDS) or WORDS[x][0]!=WORDS[g0][0] for x in add): break
                r=evaluate(lp,units,base_w,add,side,a,b)
                if r is None: break
                # duplicate guard: the added word already decoded on REAL sound (its middle lies in a voiced stretch) in the SAME voiced stretch as the chain edge is the same occurrence
                # (a held vowel after a short onset: the letters are at the onset, the rest is a hold); a stub inside a pause carries no sound and is replaced by pass H, and a repeat after a pause
                # (another voiced stretch) is a different occurrence
                edge_t=t0 if side=='head' else t1
                ue=[u for u in units if u[0]-0.05<=edge_t<=u[1]+0.05]
                dup=any(w['g'] in add and any(u[0]<=(w['start']+w['end'])/2<=u[1] for u in ue) for w in others if abs(((w['start']+w['end'])/2)-edge_t)<8.0)
                # the word that is decoded RIGHT AFTER the chain's tail (or right before its head) is the word this extension would add: nothing is missing, the occurrence is there (only a gap, a pause, lies between)
                nb=[w for w in others if w['start']>=t1-0.05][:1] if side=='tail' else [w for w in others if w['end']<=t0+0.05][-1:]
                if nb and nb[0]['g'] in add and abs((nb[0]['start'] if side=='tail' else nb[0]['end'])-edge_t)<=(NB_GAP_VERSE_S if any(WORDS[x][2]==1 for x in add) else NB_GAP_S): dup=True       # only a word that follows the chain CLOSELY is its continuation: the same word 6 s earlier is the recitation this chain restarts (a repeat after a long pause)
                sp0,sp1=r['added'][0][1],r['added'][-1][2]; dur=sp1-sp0
                abut=(sp1>b-P['margin']) if side=='tail' else (sp0<a+P['margin'] and a>0.0)
                why=[]
                if r['zb']<P['zb_min']: why.append('weak-base')
                if dup: why.append('dup')
                if dur<P['min_letter']*r['nadd']: why.append('short')
                if r['vfrac']<P['voiced_frac']: why.append('unvoiced')
                if abut: why.append('abut')
                route=None
                abut_only=(why==['abut'])           # E4 judges the AUDIO with a scorer, not an alignment: the word of a tail simply ends where the voiced stretch ends, so 'abut' is no veto for it (the other sound gates stay)
                if not why or abut_only:
                    if abut_only: pass
                    elif r['dll']>=P['e1_dll'] and r['zapp']>=P['e1_zapp']: route='E1'
                    if (not abut_only) and route is None and verse_boundary(add,side) and r['dll']>=P['e2_dll'] and r['dz']>=P['e2_dz']: route='E2'
                    elif (not abut_only) and route is None and utext is not None and r['dll']>=P['e3_dll'] and r['zapp']>=P['e3_zapp']:
                        ue2=[u for u in units if u[0]-0.05<=edge_t<=u[1]+0.05]; ut=utext(ue2[0][0],ue2[0][1]) if ue2 else None
                        wr=whisper_ratio(ut,(base_w[:3] if side=='head' else base_w[-3:]),add,side) if ut else None
                        r['wr']=wr
                        if wr is not None and wr>=P['e3_wr']: route='E3'
                    if route is None and escore is not None and r['dll']>=P['e4_dll'] and kk<=2:        # E4 for one or two missing words (calibrated for K=1 and K=2 by tools/edge_calib_w.py)
                        es=escore(side,base_w,add,a,b)
                        if es is not None:
                            r['e4']=es
                            if es['rank']==1 and (es['margin']>=P['e4_margin'] or (es.get('G') is not None and es['G']>=P['e4_G_hi'])) and es['logp']>=(P['e4_floor'] if len(add)==1 else P['e4_floor2']) and es['logp']-es['filler']>=P['e4_filler'] and es.get('G') is not None and es['G']>=P['e4_G']: route='E4'
                    if route is None and not abut_only: why.append('evidence')
                    if route=='E4' and abut_only: why=[]
                tier=route or ''
                row=dict(tier=tier,side=side,k=kk,add=add,base=[w['g'] for w in base_w],win=(round(a,2),round(b,2)),chain=(round(t0,2),round(t1,2)),ok=not why,why=why,**{k_:(round(v,2) if isinstance(v,float) else v) for k_,v in r.items() if k_ not in ('spot','added')},spot=r['spot'],added=r['added'])
                if not why: best=row
                elif best is not None: break          # stop at the first failing longer extension
                else: fail=fail or row
                if dry: out.append(row)
            if not dry:
                if best is not None: out.append(best)
    return out
