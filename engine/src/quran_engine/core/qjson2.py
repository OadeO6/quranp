"""v2 JSON builder: caption timing from the voice-flow layer (pause/sound-end based), repeat flags from real back-jumps.
(derived from qjson.py; schema unchanged: quran-translation-timeline/1)"""
import sys,os,re,json,numpy as np
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
from qtext import WORDS,Q,FORMULA_TEXT,VERSE_START
import sahih_split2 as SS,translation as TRN,twins as TW
import boundary_data as BD
import tail as TL
def _stext(nm,tid=None): tr=TRN.get(tid); return tr.basmala if nm=='basmala' else tr.istiadha
HOLD_MAX=0.6; HOLD_FRAC=0.5
END_PAUSE_MIN=0.12      # a dip must last this long to count as the end of the sound (caption end)
def r2(x): return round(float(x),2)
def _scan(t,op,cl):
    """(closers that have no opener before them, openers still open at the end of t), nesting counted"""
    d=0; need=0
    for ch in t:
        if ch==op: d+=1
        elif ch==cl:
            if d: d-=1
            else: need+=1
    return need,d
def _balance(t,op='[',cl=']',skip=None,quote=False):
    """a caption that starts / ends INSIDE one of the translator's bracketed insertions ('[i.e., the Qur'an]'; '(…)' in Yusuf Ali / Pickthall / Indonesian) gets the missing bracket(s) with an ellipsis, so no bracket is left dangling; nesting is
    counted ('( a (b) c' needs one closer; a text that starts inside one insertion and ends inside the next, '…hai) … kya (hargiz nahin', needs both).
    skip = (open, close) of the brackets: a quote mark added at an edge where the bracket repair already put its ellipsis ('[…text', 'text…]') reuses that ellipsis instead of stacking a second one;
    quote: a quote closed right after a full stop or question mark needs no ellipsis ('word.»', not 'word.…»': 37 of 37 read blind); after '!' (mostly a vocative: 'Ey Rabbimiz!') it keeps it, else it would look finished (18 of 26)"""
    need,d=_scan(t,op,cl)
    if not need and not d: return t
    lead='' if (skip and t.startswith(skip[0]+'…')) else '…'
    tail='' if (skip and t.endswith('…'+skip[1])) or (quote and re.search(r'[.?؟۔।]["”’»)\]]*$',t)) else '…'
    if need: t=op*need+lead+t
    if d: t=t+tail+cl*d
    return t
QUOTE_PAIRS={'abdel_haleem':[('“','”')],'french_hamidullah':[('“','”')],'spanish_garcia':[('“','”')],'russian_kuliev':[('«','»')],'turkish_ozek':[('«','»')],'persian_rwwad':[('«','»')]}          # quote marks that are never apostrophes or the ʿayn (the Bengali / English '‘ ’' are, and are not repaired); the default source has none
def _quote_ok(v,op,cl):
    d=0
    for ch in v:
        if ch==op: d+=1
        elif ch==cl:
            d-=1
            if d<0: return False
    return d==0
def _bal(t,tid=None,verses=None):
    """the translator's brackets and (verses = [(surah, ayah), ...] of the caption) quote marks, closed with the ellipsis where OUR cut opened or closed them.  A quote is repaired only where the published verse itself is balanced: a quote that
    runs on into the next verse, or a text that never closes its quotes (German Bubenheim), is shown as published."""
    tr=TRN.get(tid)
    if tr.insert!=TRN.NO_INSERT and (not verses or all(_quote_ok(tr.text(s,a),tr.open,tr.close) for s,a in verses)): t=_balance(t,tr.open,tr.close)          # a published verse that is itself unbalanced (Urdu Junagarhi 41:31: '(' never closed, a stray '﴾') is shown as published
    if verses:
        for op,cl in QUOTE_PAIRS.get(tid,()):
            if all(_quote_ok(tr.text(s,a),op,cl) for s,a in verses): t=_balance(t,op,cl,(tr.open,tr.close) if tr.insert!=TRN.NO_INSERT else None,True)
    return t
def phrase_text(ws,tid=None):
    """ws: list of seq word dicts (same type). returns (type, parts, ar, en, ayah_end); en = the text of translation `tid` (default: the primary one)"""
    g0=WORDS[ws[0]['g']]
    if g0[0]<=0:
        nm='istiadha' if g0[0]==-1 else 'basmala'
        return nm,None,' '.join(FORMULA_TEXT[nm][WORDS[w['g']][2]-1] for w in ws),_stext(nm,tid),False
    parts=[]
    for w in ws:
        s,a,i=WORDS[w['g']]
        if parts and parts[-1][0]==s and parts[-1][1]==a and parts[-1][3]+1==i: parts[-1][3]=i
        else: parts.append([s,a,i,i])
    ar=[' '.join(Q[str(s)]['verses'][a-1]['words'][i-1]['u'] for i in range(i0,i1+1)) for s,a,i0,i1 in parts]
    last=parts[-1]; nk=len(Q[str(last[0])]['verses'][last[1]-1]['words'])
    return 'verse',parts,' '.join(ar),part_text(parts,tid),last[3]==nk
def part_text(parts,tid=None):
    """the text of translation `tid` for the word ranges `parts` [[s,a,i0,i1],...] of one caption, by the monotone alignment of that source"""
    en=[]
    for s,a,i0,i1 in parts:
        e_=SS.english_for(s,a,i0,i1,tid); lo=i0
        while not e_.strip() and lo>1:          # crossing alignment (e.g. 'the former creation'): the word has no English of its own -> use the smallest range that has
            lo-=1; e_=SS.english_for(s,a,lo,i1,tid)
        hi=i1; nk_=len(Q[str(s)]['verses'][a-1]['words'])
        while not e_.strip() and hi<nk_:        # first word without own English: extend to the right instead
            hi+=1; e_=SS.english_for(s,a,i0,hi,tid)
        en.append(e_)
    return _bal(' '.join(en),tid,[(s,a) for s,a,_,_ in parts])
def fill_translations(segs,tids,sentences=False):
    """sets sg['tr'][tid] and sg['en'] (= the primary source) of every segment (type, parts, tr/en already there for formulas): the one place where the text under the Arabic is chosen, used by build() and by retranslate.
    sentences (optional, default off): the whole sentence(s) of the translation under every caption (tools/sentences.py) instead of the piece cut out for exactly its words"""
    for sg in segs:
        sg['tr']={}
        for t_ in tids: sg['tr'][t_]=part_text(sg['parts'],t_) if sg['type']=='verse' else _stext(sg['type'],t_)
    if EN_BLOCKS:
        for t_ in tids: assign_english_blocks(segs,t_)
    if sentences:                               # the piece stays as the fallback of the reading-speed rule (sentences.fit_all, run once the caption times are known)
        import sentences as SN
        for sg in segs:
            sg['piece']=dict(sg['tr'])
            if sg['type']=='verse':
                for t_ in tids: sg['tr'][t_]=SN.caption(t_,sg['parts'])
    for sg in segs: sg['en']=sg['tr'][tids[0]]
EN_BLOCKS=os.environ.get('QURAN_EN_BLOCKS','1')=='1'      # 0 = the monotone alignment only (every source has one: sahih_split2.align_verse_tr)
def _cut_runs(runs,tid,default):
    """the English pieces of every pass (run) of every verse, pass by pass: {(segment, part): text}.  done: the English an identical range got in an earlier pass (a repeat reads exactly like the first time);
    other sources: the TOKEN SPAN a repeated block got the first time is imposed on later passes (sahih_split2._apply_fixed): its neighbours then take exactly the rest."""
    piece={}; done={}; spans_done={}
    for r in runs:
        s_,a_=r['key']
        try:
            if default: pcs,used,_=SS.split_blocks_hybrid(s_,a_,[(i0,i1) for _,_,i0,i1 in r['items']],tid=tid); spans=None
            else:
                fx={n:spans_done[(s_,a_,i0,i1)] for n,(_,_,i0,i1) in enumerate(r['items']) if (s_,a_,i0,i1) in spans_done}
                pcs,used,_,spans=SS.split_blocks_hybrid(s_,a_,[(i0,i1) for _,_,i0,i1 in r['items']],tid=tid,fixed=fx or None,want_spans=True)
        except Exception: continue
        if used and any(not (pc or '').strip() for pc in pcs): continue          # a pass is adopted whole or not at all: an empty piece would keep the old English of ONE caption next to its neighbours' new English (duplicated seam)
        for n,((si,pi,i0,i1),pc) in enumerate(zip(r['items'],pcs)):
            key=(s_,a_,i0,i1)
            if spans is not None and key not in spans_done: spans_done[key]=spans[n]
            if key in done: pc=done[key]; used=True
            else: done[key]=pc if used else None
            if used and pc is not None: piece[(si,pi)]=pc          # not used -> the monotone alignment stands for this part
    return piece
def _flaws(tid,run_texts):
    """the visible flaws of the captions of one verse (a list of passes, each a list of caption texts): the detectors of check_edges / check_balance - a caption with no text, with no content word,
    ending on a word that cannot end a phrase, starting with a word that attaches to the one before, and a content word shown in two captions of one pass (a duplicated seam)"""
    PF=TRN.get(tid).profile; dang=getattr(PF,'edge_dang',frozenset()); orph=getattr(PF,'orphan',frozenset()); n=0
    for texts in run_texts:
        seen={}
        for t in texts:
            t=(t or '').strip(); tk=t.split()
            if not tk: n+=1; continue                      # (a caption that shows the continuation mark '\u2026' is the DESIGNED answer for words the translator folded into a neighbour's clause: not a flaw)
            if t=='\u2026': continue
            content=[x for x in tk if re.search(r'\w',x) and not PF.is_func(x)]
            if not content: n+=2
            if len(tk)>=2:
                if not (PF.punct_end.search(tk[-1]) or re.search(r"[.?!:;,\"\u201d)\]]$",tk[-1])) and PF.core(tk[-1]) in dang: n+=1
                if PF.core(tk[0]) in orph: n+=1
            for x in {PF.core(c) for c in content if len(PF.core(c))>=3}: seen[x]=seen.get(x,0)+1
        n+=2*sum(v-1 for v in seen.values() if v>1)
    return n
def _adopt_union(segs,runs,piece,tid):
    """A VERSE RECITED IN SEVERAL PASSES (a repeat) can also be cut ONCE over the distinct blocks of all its passes, like a single pass: every Arabic block then reads the same in every pass.  (Cut pass by pass, the first pass can absorb
    the text of the words it does not show yet: Hindi 2:155 'dhanon, pranon aur phalon ki' went under 'min al-khawf wal-ju'' and the last caption was left with one token that the previous one also showed.)  The single cut
    is only ADOPTED where it shows FEWER visible flaws than the pass-by-pass reading (_flaws): the pass-by-pass reading follows the monotone alignment of the translator's order and was right in the cases where the single cut
    moved a boundary on noisy evidence (blind reading: Spanish 12:31 'sus | habladurias las invito, les | preparo un banquete y dio a cada', Urdu 14:12 'jabke asi | ne hamen...').  Anything else keeps the pass-by-pass reading."""
    byverse={}
    for r in runs: byverse.setdefault(r['key'],[]).append(r)
    for key,rs in byverse.items():
        if len(rs)<2: continue
        blocks=sorted({(i0,i1) for r in rs for _,_,i0,i1 in r['items']})
        if any(blocks[k][0]<=blocks[k-1][1] for k in range(1,len(blocks))): continue          # overlapping ranges between passes: the pass-by-pass reading stays
        try: pcs,used,_=SS.split_blocks_hybrid(key[0],key[1],blocks,tid=tid)
        except Exception: continue
        if not used or any(not (pc or '').strip() for pc in pcs): continue
        u={b:pc for b,pc in zip(blocks,pcs)}
        def old(si,pi): return segs[si]['tr'][tid] if len(segs[si]['parts'])==1 else ''
        if any(len(segs[si]['parts'])!=1 for r in rs for si,pi,_,_ in r['items']): continue         # a caption that also shows another verse: not scored here
        tp=[[piece.get((si,pi)) or old(si,pi) for si,pi,_,_ in r['items']] for r in rs]; tu=[[u[(i0,i1)] for _,_,i0,i1 in r['items']] for r in rs]
        if _flaws(tid,tu)<_flaws(tid,tp):
            for r in rs:
                for si,pi,i0,i1 in r['items']: piece[(si,pi)]=u[(i0,i1)]
def assign_english_blocks(segs,tid=None):
    """English of every verse caption from ALL the captions of one recitation pass of the verse at once (sahih_split2.split_blocks): the English follows the order of the captions, not of the words inside a caption
    (the monotone word alignment cut 18:45 'the vegetation of the earth mingles with it' at the wrong places).  A pass = consecutive parts of one verse with increasing words; a repeat (a word <= the previous one)
    or another verse starts a new pass.  A caption's English is the join of the pieces of its verse parts; anything that comes out empty keeps the old per-range English."""
    runs=[]; cur=None
    for si,sg in enumerate(segs):
        if sg['type']!='verse': cur=None; continue
        for pi,(s_,a_,i0,i1) in enumerate(sg['parts']):
            if cur is not None and cur['key']==(s_,a_) and i0>cur['last']: cur['items'].append((si,pi,i0,i1)); cur['last']=i1
            else: cur=dict(key=(s_,a_),items=[(si,pi,i0,i1)],last=i1); runs.append(cur)
    default=(tid or TRN.ids()[0])==TRN.DEFAULT       # the default source keeps its reviewed behaviour
    piece=_cut_runs(runs,tid,default)               # pass by pass (a repeated block keeps the token span it got the first time)
    if not default and os.environ.get('QURAN_EN_UNION','1')=='1': _adopt_union(segs,runs,piece,tid)
    for si,sg in enumerate(segs):
        if sg['type']!='verse': continue
        ps=[piece.get((si,pi)) for pi in range(len(sg['parts']))]
        if all(p_ is not None and p_.strip() for p_ in ps): sg['tr'][tid]=_bal(' '.join(ps),tid,[(p_[0],p_[1]) for p_ in sg['parts']])
NO_SOUND_MIN_S=2.0; NO_SOUND_S=1.0          # a recording of >= 2 s with less than 1 s of sound above the floor and no caption: nothing to recognise, and the consumer is told why (a silent file was an empty result with no word)
SOUND_MIN_S=10.0; UNEXPLAINED_WARN_S=20.0; UNEXPLAINED_WARN_FRAC=0.5; SOUND_FLOOR_DB=-50.0
def _audit_sound(an,out):
    """WHAT THE CAPTIONS DO NOT EXPLAIN.  An empty (or nearly empty) result is correct for speech, silence or music, and wrong for a recitation the engine could not recognise (a reverberant mosque, loud noise): the two look the same
    to whoever reads the JSON.  `sound_seconds` = seconds of sound above the noise floor (voice-flow units >= 0.3 s whose frames are louder than SOUND_FLOOR_DB: digital silence and a dead line do not count; noise, music and speech
    do, the engine cannot tell them from a voice by level); `unexplained_sound_seconds` = the part of it further than 0.3 s from every captioned word; `warnings` lists what a consumer should look at, each with a code and a sentence:
    no_recitation_found (sound, but not one caption), mostly_unexplained (the captions explain less than half of >= 20 s of sound)."""
    vf=an.get('vf')
    if vf is None: return dict(warnings=[])
    sound,un=vf.sound_audit([(d['words'][0][0],d['words'][-1][1]) for d in out if d.get('words')],floor_db=SOUND_FLOOR_DB); w=[]
    if not out and sound>=SOUND_MIN_S: w.append(dict(code='no_recitation_found',message=f'{sound:.0f} s of sound but no recitation was recognised: speech, noise or music, or a recitation too reverberant / noisy to recognise'))
    elif not out and an.get('dur',0.0)>=NO_SOUND_MIN_S and sound<NO_SOUND_S: w.append(dict(code='no_sound',message=f'the recording holds no sound above the noise floor ({sound:.1f} s of {an["dur"]:.0f} s): digital silence, a dead line or a muted track'))
    elif out and un>=UNEXPLAINED_WARN_S and un>=UNEXPLAINED_WARN_FRAC*sound: w.append(dict(code='mostly_unexplained',message=f'{un:.0f} s of {sound:.0f} s of sound are not captioned: speech between recitations, or recitation the engine could not recognise'))
    return dict(sound_seconds=r2(sound),unexplained_sound_seconds=r2(un),warnings=w)
LONG_UNCAPTIONED_S=8.0          # s of voiced sound in ONE stretch between two captions (or before the first / after the last) that no caption explains: a statement of fact the consumer can mark, whatever it was (speech, noise, a recitation the models could not recognise): measured on 676 gaps of the generated sets, a shorter threshold flags a quarter of all gaps
INFERRED_TOL_S=0.3
def _listed(an,out,key,code,msg):
    """the runs of words that the analysis lists under `key` ((global word, start, end)) and that are still on screen, as warnings `code` {surah, ayah, words, from_s, to_s}"""
    inf=an.get(key) or []
    if not inf: return []
    vs=[d for d in out if d.get('type')=='verse' and d.get('words')]; shown=[]          # (global word, start, end) of every word on screen
    for d in vs:
        parts=[(d['surah'],d['ayah'],d['word_range'])]+[(c['surah'],c['ayah'],c['word_range']) for c in d.get('continues',[])]; q=0
        for su,ay,(w0,w1) in parts:
            for w in range(w0,w1+1):
                if q<len(d['words']): shown.append((VERSE_START[(su,ay)]+w-1,d['words'][q][0],d['words'][q][1])); q+=1
    keep=sorted({(g,a_,b_) for g,a_,b_ in shown if any(g==g0 and abs(a_-s0)<=INFERRED_TOL_S and abs(b_-e0)<=INFERRED_TOL_S for g0,s0,e0 in inf)},key=lambda x:x[1])
    res=[]; run=[]
    for x in keep+[None]:
        if x is not None and run and x[0]==run[-1][0]+1 and x[1]-run[-1][2]<=1.5: run.append(x); continue
        if run:
            f=WORDS[run[0][0]]; l=WORDS[run[-1][0]]
            res.append(dict(code=code,message=f'{len(run)} word(s) ({f[0]}:{f[1]}:{f[2]} .. {l[0]}:{l[1]}:{l[2]}) between {run[0][1]:.1f} s and {run[-1][2]:.1f} s '+msg,
                            surah=f[0],ayah=f[1],words=[list(WORDS[g][:3]) for g,_,_ in run[:20]],from_s=r2(run[0][1]),to_s=r2(run[-1][2])))
        run=[x] if x is not None else []
    return res
QUOTE_MAX_S=45.0          # ONE chain of verses (consecutive in the text) between speech is a quotation only when it is this short; a longer one is a recitation
QUOTE_BLOCK_S=180.0       # several chains strung together (a prayer that quotes 2:201, 3:192-194, 2:286 ...) between speech: a quotation block up to this long
QUOTE_JOIN_S=1.5          # captions this close, with less than QUOTE_JOIN_FREE_S of uncaptioned voiced sound between them, are one block
QUOTE_JOIN_FREE_S=0.8
QUOTE_HOLE_S=6.0          # a hole of up to this long INSIDE a chain (the next caption goes on in the text: the same verse or the next one) does not split a block: the engine folded a repeat or missed a few words, the prayer / recitation goes on
QUOTE_FLANK_S=12.0        # the sound looked at on each side of a block
QUOTE_SPEECH_S=6.0        # voiced seconds that no caption explains within QUOTE_FLANK_S on EACH side of the block: it stands inside speech (a talk, a supplication, a takbir).  Generous on purpose: a flag that wrongly marks a RECITATION
#                           (next to a hole the engine could not fill) is worse than a quotation left unmarked, so a hole of a few seconds is not speech
INFERRED_SRC=frozenset({'L','skip','rep','open','Y','P','K','V','FV','RD'})          # words the STRUCTURE put there (a hole of a verse, a skipped word, a repeat copied by its sound, a surah's opening, ...), not a listener
CONF_RULE=dict(z=2.0,short=0.8,alike=1,rate=10.0)          # CALIBRATED (Round 28, docs/ISSUES.md): on held-out recordings it marks 64 % of the wrong captions and 1.1 % of the right ones (101 real videos: 1.1 % marked)
#   z     : the caption's letters stand less than this many sd above random Quran text of the same length in its sound
#   short : a caption shorter than this (s) whose words stand, letter for letter, at `alike` or more other places of the text (the decoder's look-alike stubs)
#   rate  : letters per second above this: faster than any recitation
def _caption_evidence(an,out,segs):
    """per verse caption: what the engine's own evidence says about it.  z = how far the caption's letters stand above random Quran text of the same length in its sound (probe.probe, the first ear);
    inferred = share of words that the structure put there; iso = seconds to the nearest other caption; rate = letters per second; alike = other places of the text with the same letters"""
    lp=an.get('lpc')
    if lp is None: return []
    import probe as PB,narrative as NA
    lp=np.asarray(lp,dtype=np.float32); L,idx,_,_=NA._tables(); rows=[]
    for n,(d,sg) in enumerate(zip(out,segs)):
        if d.get('type')!='verse': continue
        ws=[w for w in sg['ws'] if WORDS[w['g']][0]>0]
        if not ws: continue
        gs=[w['g'] for w in ws]; t0,t1=ws[0]['start'],ws[-1]['end']
        z=float(PB.probe(lp,t0,t1,gs,pad=0.1)['z'])
        nl=len(PB.letters_of(gs))
        prev=out[n-1]['end'] if n>0 else None; nxt=out[n+1]['start'] if n+1<len(out) else None
        iso=min([x for x in ((d['start']-prev) if prev is not None else None,(nxt-d['end']) if nxt is not None else None) if x is not None],default=99.0)
        lets=[L.get(g) for g in gs]; alike=0
        if all(x is not None for x in lets):
            for q in idx.get(lets[0],()):
                if q!=gs[0] and q+len(gs)<=len(WORDS) and all(L.get(q+j)==lets[j] for j in range(len(gs))): alike+=1
        rows.append(dict(i=n,z=round(z,2),n=len(gs),letters=nl,inferred=round(sum(1 for w in ws if w.get('src','q') in INFERRED_SRC)/len(ws),2),
                         iso=round(iso,2),rate=round(nl/max(0.2,t1-t0),2),alike=min(alike,9),dur=round(t1-t0,2)))
    return rows
def _confidence(an,out,segs):
    """`confidence: "low"` + `doubt` [codes] on the verse captions whose own evidence is weak (Round 28): weak_sound, short_lookalike, too_fast (CONF_RULE).  The consumer may hide or mark them.  Absent = no doubt.
    A letter opener ('Ya Sin', 'Alif Lam Mim') is pronounced as letter NAMES, so its written letters are not what the sound spells: it is never weak_sound / too_fast (pass C verifies the openers).  Returns the evidence rows"""
    rows=_caption_evidence(an,out,segs)
    import repair as RP
    for r in rows:
        sg=segs[r['i']]; opener=any(w['g'] in RP.LETTER_WORDS for w in sg['ws']); why=[]
        if r['z']<CONF_RULE['z'] and not opener: why.append('weak_sound')
        if r['dur']<CONF_RULE['short'] and r['alike']>=CONF_RULE['alike']: why.append('short_lookalike')
        if r['rate']>CONF_RULE['rate'] and not opener: why.append('too_fast')
        if why: out[r['i']]['confidence']='low'; out[r['i']]['doubt']=why
    return rows
REVIEW_CODES=frozenset({'no_recitation_found','mostly_unexplained','sound_not_captioned','words_missing','verse_open_start','verse_open_end','words_inferred','audio_shorter_than_declared','third_ear_skipped_low_memory'})          # the warnings that say a caption may be missing or wrong (informational ones - quoted_in_speech, stereo_out_of_phase, no_sound, words_skipped - do not ask for a review)
def _text_jump(a,b):
    """does caption b NOT follow caption a in the text of the Qur'an?  A recitation goes on (the next verse, or a few verses further when the reciter skips); a prayer that quotes jumps to another surah or back"""
    (s0,a0,_),(s1,a1,_)=WORDS[a['words_g'][-1]],WORDS[b['words_g'][0]]
    return s1!=s0 or a1<a0
def _audit_quotations(an,out):
    """QURAN QUOTED INSIDE SPEECH (Round 28; the owner's decision on the taraweeh supplications: verses that are strictly Quranic quotations stay captioned, but the consumer can tell them from a recitation and hide them).
    A BLOCK of verse captions (captions no more than QUOTE_JOIN_S apart with hardly any uncaptioned sound between them) that has at least QUOTE_SPEECH_S s of voiced sound that no caption explains within QUOTE_FLANK_S s on BOTH sides
    stands inside speech.  It is marked when it is a quotation by its SHAPE: either ONE chain of text-consecutive verses of at most QUOTE_MAX_S s, or several chains (the text jumps to another surah or back between them) of at most
    QUOTE_BLOCK_S s in all.  A long continuous recitation between two talks is a recitation and is never marked.  The segments get `quoted: true` and one summary warning `quoted_in_speech` lists the blocks.  Nothing is added, removed
    or moved; a block with speech on one side only (a recitation that ends with a prayer) is not marked.  The test is about the context and the order of the text, not about words: no list of supplications."""
    vf=an.get('vf')
    if vf is None: return []
    verse=sorted([d for d in out if d.get('type')=='verse' and d.get('words')],key=lambda d:d['words'][0][0])
    if not verse: return []
    units=vf.units(0.25); caps=sorted((d['words'][0][0],d['words'][-1][1]) for d in out if d.get('words')); dur=an.get('dur',0.0)
    def free(t0,t1):          # voiced seconds in [t0,t1] that no caption covers
        v=0.0
        for a,b in units:
            a2,b2=max(a,t0),min(b,t1)
            if b2>a2: v+=max(0.0,(b2-a2)-sum(max(0.0,min(b2,y)-max(a2,x)) for x,y in caps))
        return v
    for d in verse:
        g0=VERSE_START[(d['surah'],d['ayah'])]+d['word_range'][0]-1; g1=VERSE_START[(d['surah'],d['ayah'])]+d['word_range'][1]-1
        if d.get('continues'):
            last=d['continues'][-1] if isinstance(d['continues'],list) and d['continues'] and isinstance(d['continues'][-1],dict) else None
            if last: g1=VERSE_START[(last['surah'],last['ayah'])]+last['word_range'][1]-1
        d['words_g']=(g0,g1)
    blocks=[[verse[0]]]
    for d in verse[1:]:
        t0,t1=blocks[-1][-1]['words'][-1][1],d['words'][0][0]
        if (t1-t0<=QUOTE_JOIN_S and free(t0,t1)<QUOTE_JOIN_FREE_S) or (t1-t0<=QUOTE_HOLE_S and not _text_jump(blocks[-1][-1],d)): blocks[-1].append(d)
        else: blocks.append([d])
    rows=[]
    for bl in blocks:
        a,b=bl[0]['words'][0][0],bl[-1]['words'][-1][1]
        if b-a>QUOTE_BLOCK_S: continue
        jumps=sum(1 for x,y in zip(bl,bl[1:]) if _text_jump(x,y))
        if b-a>QUOTE_MAX_S and jumps==0: continue          # one long chain: a recitation
        before=free(max(0.0,a-QUOTE_FLANK_S),a); after=free(b,min(dur,b+QUOTE_FLANK_S)) if dur else free(b,b+QUOTE_FLANK_S)
        if before>=QUOTE_SPEECH_S and after>=QUOTE_SPEECH_S: rows.append((a,b,bl))
    for d in verse: d.pop('words_g',None)
    if not rows: return []
    for _,_,bl in rows:
        for d in bl: d['quoted']=True
    n=sum(len(bl) for _,_,bl in rows)
    return [dict(code='quoted_in_speech',message=f'{n} caption(s) in {len(rows)} block(s) are Quran quoted inside speech or a supplication (voiced sound that no caption explains lies on both sides): they carry `quoted: true`, a consumer that shows continuous recitation only may hide them',
        ranges=[[r2(a),r2(b)] for a,b,_ in rows])]
def _audit_inferred(an,out):
    """WORDS THAT NO ACOUSTIC MODEL HEARD.  Pass L puts back a word that the text and the sound's room demand (a hole between two captioned words of one verse, the rest of a verse that stops, the start of a verse that opens late)
    even when the ears say nothing there (a cough, a pop, reverb): the structure is the evidence.  Each run of such words that is still on screen is a warning `words_inferred` {surah, ayah, words, from_s, to_s}: the words are
    very probably recited, but nothing in the sound confirms them letter by letter, so a consumer may show them differently or ask for a check."""
    return _listed(an,out,'inferred','words_inferred','are placed by the structure of the verse: the sound there has room for them but no acoustic model hears them')
def _audit_skipped(an,out):
    """WORDS THE RECITER LEFT OUT.  A word or two missing between two words that follow each other without a pause inside a flowing recitation: the reciter slipped; the words are shown so that the verse (and its translation)
    is whole (pass_skip), and each run is a warning `words_skipped` {surah, ayah, words, from_s, to_s}: there is NO sound for them."""
    return _listed(an,out,'skipped','words_skipped','are not in the sound: the reciter went on without them (no time between the neighbours); they are shown so that the verse is whole')
NO_ROOM_S=0.4          # s: two captions closer than this leave no time for a reciter to have skipped words (see _audit_continuity)
OPEN_NEAR_S=30.0       # s: words that the captions show within this time around a gap or an open edge are not missing (a step back, a reordered passage): measured, false alarms 22 -> 10 on the hold-out, none of the covered losses lost
def _audit_continuity(an,out):
    """WHAT THE CAPTIONS SKIP INSIDE A RECITATION.  A reciter does not leave words out of a verse, so two captions that follow each other in time and in the text of one surah with Quran words missing between them mean that
    the engine lost the words (pass L puts back every word the sound holds; what is left here is what it could not place) or that the reciter really jumped.  Each such place is a warning `words_missing` with the surah, ayah
    and word numbers, the stretch between the two captions and `voiced_s`, the seconds of voiced sound inside it (>= 0.3 s per missing word: the words were probably recited; less: probably skipped), so that a consumer shows or
    checks the verse instead of trusting a caption list with a silent hole (the translation of the missing words is not shown by any caption)."""
    vf=an.get('vf'); res=[]
    vs=[d for d in out if d.get('type')=='verse' and d.get('words')]
    def span(d):
        parts=[(d['surah'],d['ayah'],d['word_range'])]+[(c['surah'],c['ayah'],c['word_range']) for c in d.get('continues',[])]
        return VERSE_START[(parts[0][0],parts[0][1])]+parts[0][2][0]-1, VERSE_START[(parts[-1][0],parts[-1][1])]+parts[-1][2][1]-1
    shown_all=[]          # (global word, time) of every word any caption shows
    for d in vs:
        g0_,g1_=span(d)
        for q,w_ in enumerate(d['words'][:g1_-g0_+1]): shown_all.append((g0_+q,w_[0]))
    for x,y in zip(vs,vs[1:]):
        gx=span(x)[1]; gy=span(y)[0]
        if not 2<=gy-gx<=41 or WORDS[gx][0]!=WORDS[gy][0] or y['words'][0][0]<x['words'][0][0]: continue
        t0=x['words'][-1][1]; t1=y['words'][0][0]; miss=list(range(gx+1,gy)); voiced=0.0
        if vf is not None and t1>t0+0.25: voiced=sum(max(0.0,min(b,t1)-max(a,t0+0.25)) for a,b in vf.units(0.25))          # (the first quarter second after the last word is its own held tail)
        if voiced<0.3*len(miss) and set(miss)<={g_ for g_,tt in shown_all if min(t0,t1)-OPEN_NEAR_S<=tt<=max(t0,t1)+OPEN_NEAR_S}: continue          # every one of them is on screen around that time (a reordered or repeated passage) and no sound of their own lies in the gap: nothing is missing (a repeat in which words WERE lost has the sound, and is reported)
        first=WORDS[miss[0]]; last=WORDS[miss[-1]]
        res.append(dict(code='words_missing',message=f'{len(miss)} word(s) of the text ({first[0]}:{first[1]}:{first[2]} .. {last[0]}:{last[1]}:{last[2]}) are not captioned between {t0:.1f} s and {t1:.1f} s; {voiced:.1f} s of voiced sound lies there',
                        surah=first[0],ayah=first[1],missing=[list(WORDS[g][:3]) for g in miss[:20]],from_s=r2(min(t0,t1)),to_s=r2(max(t0,t1)),voiced_s=r2(voiced),probably_recited=bool(voiced>=0.3*len(miss) or t1-t0<NO_ROOM_S)))          # captions that run into each other leave no room for a skip: the reciter cannot have jumped over words without a breath, so they were recited and lost (measured: 73 of 81 warnings labelled right, 63 before)
    # OPEN EDGES.  A verse that is captioned from its word k > 1 (or up to a word before its last) with voiced sound right in front of (behind) the caption, which no caption explains, lost its first (last) words or the
    # reciter began (stopped) there: the consumer is told, with the words that are missing and the seconds of unexplained voiced sound next to the edge (>= 0.25 s per missing word: probably recited)
    if vf is not None:
        units=vf.units(0.25); allspans=[(d['start'],d['end']) for d in out if d.get('words')]
        import slots as SL
        def free_sound(a,b): return sum(y-x for x,y in SL.islands(units,allspans,a,b,pad=0.0,min_len=0.0))          # the voiced sound of [a,b] that no caption covers
        gsets=[set(range(span(d_)[0],span(d_)[1]+1)) for d_ in vs]          # the words each caption shows
        def captioned_near(miss,t,i=None):          # a reciter who steps back inside a long verse leaves a caption that opens (or closes) inside it: the other words are on screen around that time, nothing is missing
            have={g for g,tt in shown_all if abs(tt-t)<=OPEN_NEAR_S}
            if all(g in have for g in miss): return True
            if i is None: return False
            # (a long verse of 54 words takes more than OPEN_NEAR_S: the captions that follow each other through the SAME verse, with no other verse between them, show it all - Round 26, longverse2_04 48:29)
            verse=set(range(VERSE_START[(WORDS[miss[0]][0],WORDS[miss[0]][1])],VERSE_START[(WORDS[miss[0]][0],WORDS[miss[0]][1])]+len(Q[str(WORDS[miss[0]][0])]['verses'][WORDS[miss[0]][1]-1]['words'])))
            have=set(gsets[i])
            for step in (-1,1):
                k=i+step
                while 0<=k<len(vs) and gsets[k]&verse: have|=gsets[k]; k+=step
            return all(g in have for g in miss)
        for i,d in enumerate(vs):
            g0,g1=span(d); s0,a0,w0=WORDS[g0]; s1,a1,w1=WORDS[g1]; prev=vs[i-1] if i>0 else None; nxt=vs[i+1] if i+1<len(vs) else None
            if w0>1:          # opens inside its verse
                cont=prev is not None and span(prev)[1]==g0-1 and prev['words'][-1][1]<=d['words'][0][0]+0.05          # the previous caption ends with the previous word of the text: the verse goes on
                if not cont:
                    t1=d['words'][0][0]; t0=max(prev['words'][-1][1] if prev is not None else 0.0,t1-1.5); v=free_sound(t0,t1)
                    first_g=VERSE_START[(s0,a0)]; miss=list(range(first_g,g0))
                    if v>=0.25 and not captioned_near(miss,t1,i): res.append(dict(code='verse_open_start',message=f'{s0}:{a0} starts at word {w0}: its first {len(miss)} word(s) are not captioned and {v:.1f} s of voiced sound lies before it',surah=s0,ayah=a0,missing=[list(WORDS[g][:3]) for g in miss[:20]],from_s=r2(t0),to_s=r2(t1),voiced_s=r2(v),probably_recited=bool(v>=0.25*len(miss))))
            last_w=len(Q[str(s1)]['verses'][a1-1]['words'])
            if w1<last_w and not (d.get('continues')):          # stops inside its verse
                cont=nxt is not None and span(nxt)[0]==g1+1 and nxt['words'][0][0]>=d['words'][-1][1]-0.05
                if not cont:
                    t0=d['words'][-1][1]; t1=min(nxt['words'][0][0] if nxt is not None else t0+1.5,t0+1.5); v=free_sound(t0+0.25,t1) if t1>t0+0.25 else 0.0
                    miss=list(range(g1+1,VERSE_START[(s1,a1)]+last_w))
                    if v>=0.25 and not captioned_near(miss,t0,i): res.append(dict(code='verse_open_end',message=f'{s1}:{a1} stops at word {w1} of {last_w}: its last {len(miss)} word(s) are not captioned and {v:.1f} s of voiced sound lies after it',surah=s1,ayah=a1,missing=[list(WORDS[g][:3]) for g in miss[:20]],from_s=r2(t0),to_s=r2(t1),voiced_s=r2(v),probably_recited=bool(v>=0.25*len(miss))))
    # LONG STRETCHES OF SOUND NO CAPTION EXPLAINS.  Whatever the cause, the consumer is told where a stretch of >= LONG_UNCAPTIONED_S s of voiced sound lies outside every caption (docs/SCHEMA.md `sound_not_captioned`):
    # it never claims that words are missing (the reciter may have stopped to speak), it says that the captions are silent over sound.
    if vf is not None:
        units=vf.units(0.25); caps=sorted((d['words'][0][0],d['words'][-1][1]) for d in out if d.get('words')); dur_=an.get('dur',0.0)
        edges=[(0.0,caps[0][0],'before the first caption')] if caps else []
        edges+=[(a[1],b[0],'between two captions') for a,b in zip(caps,caps[1:])]
        if caps and dur_>caps[-1][1]: edges.append((caps[-1][1],dur_,'after the last caption'))
        for t0,t1,where in edges:
            if t1-t0<LONG_UNCAPTIONED_S: continue
            v=sum(max(0.0,min(b,t1)-max(a,t0+0.25)) for a,b in units)
            if v>=LONG_UNCAPTIONED_S: res.append(dict(code='sound_not_captioned',message=f'{v:.0f} s of voiced sound {where} ({t0:.1f} s - {t1:.1f} s) are not captioned: speech between recitations, or recitation the engine could not recognise',from_s=r2(t0),to_s=r2(t1),voiced_s=r2(v)))
    return res
MIN_WORD_S=0.12; SHORT_WORD_S=0.3          # a word under MIN_WORD_S seconds on screen is given up to SHORT_WORD_S (enough to be seen; not stretched over a pause)
def visible_words(ww,end):
    """ww = [[start,end],...] of a caption's words (changed in place), `end` the caption's: a word too short to be seen (a 20 ms 'ra\'a' before a long madd: highlighted for one video frame, then nothing) is given time
    from what follows it; where there is none the word before gives it"""
    for i in range(len(ww)):
        nxt=ww[i+1][0] if i+1<len(ww) else end
        if ww[i][1]-ww[i][0]<MIN_WORD_S and nxt>ww[i][1]: ww[i][1]=min(nxt,ww[i][0]+SHORT_WORD_S)
        if ww[i][1]-ww[i][0]<MIN_WORD_S and i>0:
            a=max(ww[i-1][0]+MIN_WORD_S,ww[i][1]-MIN_WORD_S)
            if a<ww[i][0]: ww[i][0]=a; ww[i-1][1]=min(ww[i-1][1],a)
def build(k,an,ranges,duration=None,video_name=None,translations=None,sentences=False):
    """translations: ids of the sources to show (a list or a comma string; default env QURAN_TRANSLATION / Sahih International); the first is the PRIMARY one: its text is `en` of every segment, the others
    (and the primary) are in `tr` {id: text} when more than one is asked for.  The segmentation never depends on them."""
    tids=TRN.ids(translations); seq=BD.seq_of(an); dur=an['dur'] if duration is None else duration
    if an.get('letters'): TL.word_edges(seq,an['letters'],dur,(an.get('feats') or {}).get('db'))          # (copies of the analysis' words: only the times shown change, not what is captioned or where captions break)
    segs=[]; seen={}
    for n,(i,j) in enumerate(ranges):
        ws=seq[i:j+1]; typ,parts,ar,en,aend=phrase_text(ws,tids[0])
        segs.append(dict(i=i,j=j,type=typ,parts=parts,ar=ar,en=en,ayah_end=aend,ws=ws))
    fill_translations(segs,tids,sentences)
    # display times (v2): start = first word onset; end = end of the sound after the last word (floor-relative pauses from the
    # voice-flow layer, so slowly fading holds are not cut early), plus the fitted hold convention
    vf=an.get('vf')
    for n,sg in enumerate(segs):
        ws=sg['ws']; start=ws[0]['start']; last=ws[-1]; nxt=seq[sg['j']+1]['start'] if sg['j']+1<len(seq) else None
        p=vf.pause_from(last['end']-0.05,END_PAUSE_MIN) if vf is not None else None
        if nxt is not None:
            if p is not None and p['t0']<nxt-0.02: sound_end=max(p['t0'],last['start']+0.1); room=nxt-p['t0']
            else: sound_end=nxt-0.05; room=0.0
        else:
            sound_end=max(p['t0'],last['start']+0.1) if p is not None else last['end']+0.3; room=(p['dur'] if p is not None else 0.5)
        if not (p is not None and p['t0']<last['end']): sound_end=max(sound_end,last['end']+0.05)   # a word estimated to end inside a pause really ends at the pause
        hold=min(HOLD_MAX,HOLD_FRAC*room) if room>0 else 0.0
        end_old=min(sound_end+(min(HOLD_MAX,HOLD_FRAC*room) if room>0 else 0.0),(nxt-0.03) if nxt is not None else 1e9)
        if TL.ON:                                                  # held tail: the sound may go on after the last letter (see tools/tail.py)
            lim=(nxt-0.05) if nxt is not None else dur
            e=TL.held_tail_end(an,start,last['end'],lim,sound_end,nxt)
            if e>sound_end+0.05:
                sound_end=e; p2=vf.pause_from(e-0.05,END_PAUSE_MIN) if vf is not None else None; room=(p2['dur'] if p2 is not None else 0.5) if nxt is None else max(0.0,nxt-e)
                if p2 is not None and nxt is not None: room=min(room,p2['dur'])
                sg['tail_end']=e
        hold=min(HOLD_MAX,HOLD_FRAC*room) if room>0 else 0.0
        end=sound_end+hold
        if nxt is not None: end=min(end,nxt-0.03)
        if TL.ON and 'tail_end' in sg: end=max(end,end_old)                   # a held tail can only make the caption LONGER
        if TL.ON:          # a much louder sound after the last word hides the end of the recitation
            e2=TL.end_before_louder(an,start,last['end'],(nxt-0.05) if nxt is not None else dur)
            if e2 is not None: end=max(end,e2)
        end=TL.cap_tail(an,last['end'],end)          # never minutes past the last word (a stretch the engine cannot explain stays uncaptioned)
        sg['start']=start; sg['end']=min(dur,max(end,last['end']+0.1))
    if TL.HEAD:                            # held head: a sung / sustained opening of the first word precedes its first letter (tools/tail.py); never earlier than the previous caption's end
        for n,sg in enumerate(segs):
            floor=(segs[n-1]['end']+0.05) if n>0 else 0.0
            a0=TL.held_head_start(an,sg['start'],floor)
            if a0<sg['start']-0.1: sg['head_start']=sg['start']; sg['start']=a0; sg['ws'][0]['start']=a0
    for n in range(1,len(segs)):          # no overlap
        if segs[n]['start']<segs[n-1]['end']: segs[n-1]['end']=max(segs[n-1]['start']+0.1,segs[n]['start'])
    if sentences:
        import sentences as SN; SN.fit_all(segs,tids)          # a sentence that would be read too fast is split into its clauses (or shows the piece)
    out=[]; surah_secs={}; tot=0.0; covered_ranges=[]
    for n,sg in enumerate(segs,1):
        d=dict(id=n,type=sg['type'])
        if sg['type']=='verse':
            p=sg['parts']; d.update(surah=p[0][0],ayah=p[0][1],word_range=[p[0][2],p[0][3]])
            if len(p)>1: d['continues']=[dict(surah=s,ayah=a,word_range=[a0,a1]) for s,a,a0,a1 in p[1:]]
            g0=VERSE_START[(p[0][0],p[0][1])]+p[0][2]-1; rep=sum(1 for (a_,b_) in covered_ranges if a_<=g0<=b_)
            if rep: d['repeat']=rep
            covered_ranges.append((g0,VERSE_START[(p[-1][0],p[-1][1])]+p[-1][3]-1))
        d.update(start=r2(sg['start']),end=r2(sg['end']),ar=sg['ar'],en=sg['en'])
        if sg.get('hold'): d['hold']=r2(sg['hold'])          # sentence captions only: the text may stay this long after `end` (never into the next caption)
        if len(tids)>1: d['tr']={t_:sg['tr'][t_] for t_ in tids}
        if sg['type']=='verse':
            d['ayah_end']=bool(sg['ayah_end'])
            tw=TW.TWINS.get((p[0][0],p[0][1]))
            if tw: d['identical_verses']=[[s_,a_] for s_,a_ in sorted(tw)]          # the same Arabic text occurs in these verses too: the audio cannot tell them apart, the label was chosen by context (twins.py, the dominant surah)
        ww=[[float(w['start']),float(w['end'])] for w in sg['ws']]
        for i_ in range(1,len(ww)):                    # word times must be non-overlapping and increasing
            if ww[i_][0]<ww[i_-1][1]: ww[i_-1][1]=max(ww[i_-1][0],ww[i_][0])
        visible_words(ww,sg['end'])
        d['words']=[[r2(a_),r2(b_)] for a_,b_ in ww]
        out.append(d)
        dd=sg['end']-sg['start']; tot+=dd
        if sg['type']=='verse':
            for s,a,a0,a1 in sg['parts']:
                surah_secs.setdefault(s,dict(secs=0.0,ayahs=set(),segs=0))
                surah_secs[s]['segs']+=1; surah_secs[s]['ayahs'].add(a)
            # split display time across parts proportional to word counts
            nw=sum(a1-a0+1 for s,a,a0,a1 in sg['parts'])
            for s,a,a0,a1 in sg['parts']: surah_secs[s]['secs']+=dd*(a1-a0+1)/nw
    # per-verse coverage
    cov={}
    for sg in segs:
        if sg['type']!='verse': continue
        for s,a,a0,a1 in sg['parts']:
            cov.setdefault((s,a),set()).update(range(a0,a1+1))
    verses=[dict(surah=s,ayah=a,words_recited=len(w),words_total=len(Q[str(s)]['verses'][a-1]['words']),complete=len(w)==len(Q[str(s)]['verses'][a-1]['words'])) for (s,a),w in sorted(cov.items(),key=lambda x:min(seg['i'] for seg in segs if seg['type']=='verse' and any((p[0],p[1])==x[0] for p in seg['parts'])))]
    surahs=[]
    for s,d_ in sorted(surah_secs.items(),key=lambda x:min(sg['i'] for sg in segs if sg['type']=='verse' and any(p[0]==x[0] for p in sg['parts']))):
        ay=sorted(d_['ayahs'])
        surahs.append(dict(surah=s,name_en=Q[str(s)]['name_en'],name_ar=Q[str(s)]['name_ar'],ayahs=[ay[0],ay[-1]],segments=d_['segs'],seconds=r2(d_['secs']),
            percent_of_video=r2(100*d_['secs']/dur) if dur else 0,percent_of_recitation=r2(100*d_['secs']/tot) if tot else 0))
    summary=dict(duration=r2(dur),recitation_seconds=r2(tot),recitation_percent=r2(100*tot/dur) if dur else 0,
        segments=len(out),surahs=surahs,verses=verses,repeated_segments=sum(1 for d in out if d.get('repeat')),
        has_basmala=any(d['type']=='basmala' for d in out),has_istiadha=any(d['type']=='istiadha' for d in out))
    summary.update(_audit_sound(an,out)); summary['warnings']=summary.get('warnings',[])+_audit_continuity(an,out)+_audit_inferred(an,out)+_audit_skipped(an,out)+_audit_quotations(an,out)
    an['conf_rows']=_confidence(an,out,segs)
    if an.get('ear3_skipped'): summary['warnings'].append(dict(code='third_ear_skipped_low_memory',message='the optional third acoustic model was not loaded for lack of free memory: on a noisy recording a few words may be missing that a run with more memory would show'))
    rs=sorted({w['code'] for w in summary['warnings'] if w['code'] in REVIEW_CODES}|({'low_confidence'} if any(d.get('confidence')=='low' for d in out) else set()))
    summary['review_needed']=bool(rs); summary['review_reasons']=rs          # (Round 28) one look tells a consumer whether a person should check this result before it is published
    J=dict(schema='quran-translation-timeline/1',input=dict(file=video_name or k,duration=r2(dur)),translation=TRN.get(tids[0]).meta(),summary=summary,segments=out)
    if len(tids)>1: J['translations']=[TRN.get(t_).meta() for t_ in tids]
    if sentences: J['translation_mode']='sentence'          # absent = one piece per caption (the default)
    return J
