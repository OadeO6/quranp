"""QURAN QUOTED INSIDE SPEECH (Rounds 28-29).  The owner's decision (2026-12-10): verses that are strictly Quranic quotations inside a talk or a supplication (a taraweeh prayer) stay captioned, but the consumer can tell them
from a recitation and hide them.  One definition, used twice: qjson2 marks the captions of such a block `quoted: true`; repair.pass_quoted_words checks that every word of such a block is HEARD (a supplication is no
continuous recitation: the passes that complete a verse by its structure must not add words there).

A BLOCK is a stretch of verse text (items no more than QUOTE_JOIN_S apart with hardly any unexplained sound between them, or up to QUOTE_HOLE_S apart when the text goes on) with at least QUOTE_SPEECH_S s of voiced sound
that nothing explains within QUOTE_FLANK_S s on BOTH sides: it stands inside speech.  It is a quotation by its SHAPE: ONE chain of text-consecutive verses of at most QUOTE_MAX_S s that does not open a surah, or several
chains (the text jumps to another surah or back between them) of at most QUOTE_BLOCK_S s in all.  A long continuous recitation, a recitation that opens a surah (the Fatiha of every rak'ah between two takbirs), a block with
speech on one side only (a recitation that ends with a prayer), a block whose text goes on from the caption before it AND into the caption after it (a recitation
with holes) are never quotations.  One side is not enough: a phantom word before a real quotation (34:4:8 before 34:5 in quote_hold_01) would make it 'go on'.  Context and the order of the text decide, not words: no list of supplications."""
from quran_engine.core.qtext import WORDS
QUOTE_MAX_S=45.0          # ONE chain of verses between speech is a quotation only when it is this short; a longer one is a recitation
QUOTE_BLOCK_S=180.0       # several chains strung together (a prayer that quotes 2:201, 3:192-194, 2:286 ...) between speech: a quotation block up to this long
QUOTE_JOIN_S=1.5          # items this close, with less than QUOTE_JOIN_FREE_S of unexplained voiced sound between them, are one block
QUOTE_JOIN_FREE_S=0.8
QUOTE_HOLE_S=6.0          # a hole of up to this long INSIDE a chain (the next item goes on in the text) does not split a block: the engine folded a repeat or missed words, the prayer / recitation goes on
QUOTE_FLANK_S=12.0        # the sound looked at on each side of a block
QUOTE_SPEECH_S=6.0        # voiced seconds that nothing explains within QUOTE_FLANK_S on EACH side: the block stands inside speech.  Generous on purpose: marking a RECITATION next to a hole the engine could not fill
#                           is worse than a quotation left unmarked, so a hole of a few seconds is not speech
def text_jump(a,b):
    """does item b NOT follow item a in the text?  A recitation goes on (the next verse, or a few verses further when the reciter skips); a prayer that quotes jumps to another surah or back"""
    (s0,a0,_),(s1,a1,_)=WORDS[a['g1']],WORDS[b['g0']]
    return s1!=s0 or a1<a0
QUOTE_ON_VERSES=2         # the item before a block ends at most this many verses before the block starts (same surah), and the item after starts at most this many verses after it ends: the text runs through
def goes_on(a,b):
    """does item b go on from item a in the text (same surah, the same verse or at most QUOTE_ON_VERSES verses later)?  A noisy recitation of 41:30-32 whose 41:30 end and first 41:32 the engine missed left 41:31 between
    two stretches of unexplained voice - the shape of a quotation; the captions on either side say it is the recitation going on"""
    (s0,a0,_),(s1,a1,_)=WORDS[a['g1']],WORDS[b['g0']]
    return s0==s1 and 0<=a1-a0<=QUOTE_ON_VERSES
def opens_surah(it):
    """the item opens a surah: it starts in verse 1 (at any word: the ears may miss the first words - the Fatiha of a rak'ah heard from 'ar-rahim' on) and goes on into verse 2 or further, or it starts at 1:2
    (the Fatiha with a silent basmala).  A piece of verse 1 alone is no opening (17:1:6-11 'al-masjid al-haram ... al-aqsa' inside a prayer)"""
    s,a,w=WORDS[it['g0']]; s1,a1,_=WORDS[it['g1']]
    return (a==1 and s1==s and a1>=2) or (s==1 and a==2)
def blocks(items,units,dur,covered=None):
    """items: time-ordered dicts with t0, t1, g0, g1 (first / last Quran word).  units: voiced (start, end) spans; covered: the spans that something explains (default: the items).  -> [(t0, t1, [item indexes])] of the
    blocks that are quotations"""
    if not items: return []
    caps=sorted(covered if covered is not None else [(it['t0'],it['t1']) for it in items])
    def free(t0,t1):          # voiced seconds in [t0,t1] that nothing covers
        v=0.0
        for a,b in units:
            a2,b2=max(a,t0),min(b,t1)
            if b2>a2: v+=max(0.0,(b2-a2)-sum(max(0.0,min(b2,y)-max(a2,x)) for x,y in caps))
        return v
    bl=[[0]]
    for i in range(1,len(items)):
        p=items[bl[-1][-1]]; it=items[i]; t0,t1=p['t1'],it['t0']
        if (t1-t0<=QUOTE_JOIN_S and free(t0,t1)<QUOTE_JOIN_FREE_S) or (t1-t0<=QUOTE_HOLE_S and not text_jump(p,it)): bl[-1].append(i)
        else: bl.append([i])
    out=[]
    for ix in bl:
        a,b=items[ix[0]]['t0'],items[ix[-1]]['t1']
        if b-a>QUOTE_BLOCK_S: continue
        jumps=sum(1 for x,y in zip(ix,ix[1:]) if text_jump(items[x],items[y]))
        if jumps==0 and (b-a>QUOTE_MAX_S or opens_surah(items[ix[0]])): continue          # one chain: a long one, or one that opens a surah, is a recitation
        if ix[0]>0 and ix[-1]+1<len(items) and goes_on(items[ix[0]-1],items[ix[0]]) and goes_on(items[ix[-1]],items[ix[-1]+1]): continue          # the text runs THROUGH it (on both sides): a recitation with holes the engine could not fill
        before=free(max(0.0,a-QUOTE_FLANK_S),a); after=free(b,min(dur,b+QUOTE_FLANK_S)) if dur else free(b,b+QUOTE_FLANK_S)
        if before>=QUOTE_SPEECH_S and after>=QUOTE_SPEECH_S: out.append((a,b,ix))
    return out
