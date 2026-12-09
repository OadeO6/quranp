"""HELD TAILS: the recitation of a word (or the last word of a caption) often goes on after the acoustic model's last letter - a sustained, ornamented vowel (madd), sometimes with a short dip inside (glottal stop of a hamza,
a breath) - while no letter is emitted.  The caption (translation) must stay until that sound ends.  OLD behaviour (qjson2): caption end = start of the first dip of >= 0.12 s after the last word (voice-flow 'pause',
floor-relative) + a short hold, so a dip inside the held vowel, or a slow fade near the noise floor, ended the caption early (600904be: israa'iil held ~3 s, caption gone after 0.6 s).
RULE: the held sound is a chain of voice-flow UNITS (voiced stretches) that follows the last word:
  - the unit that contains the last word's end, and then further units that (a) start within BRIDGE of the previous one, (b) contain NO word start (the next word's attack is never a tail),
  - inside each unit the tail is the sustained stretch (>= MIN_RUN) where periodicity >= PER_MIN and level >= the caption's own speech level - REL_DB (slow fades near the noise floor / reverb are not recitation),
  - the first run must begin within START_GAP of the word end; letters emitted again by the acoustic model (> LET_MAX per s) stop the tail (new or missing word, not a held vowel).
All numbers are tuned on data (docs/PORTABILITY.md G), not on single videos.

HELD HEADS (the mirror image, same measures): a sung / sustained opening of the first word of a phrase emits no letters either, so the word's start (= first letter the acoustic model spots) comes up to ~1.5 s after the sound really begins
(a23a0f96: 'ma' sung from 17.2 s, first letter at 18.6 s; 5000a54a: the repeat of 'wal-mutasaddiqin' sounds from 21.2 s, first letter at 22.3 s).  RULE: the sound between the previous caption's END and the first word is the word's own onset when it is
inside the voiced stretch of the word, lies at least HEAD_MIN s ahead of it, shows no letters (<= HEAD_LET per s) and is as loud as the speech that follows (within REL_DB).  Never earlier than the previous caption's end (the tail rule has first claim).
Whisper confirms this independently in tools/head_validate.py."""
import os,numpy as np
ON=os.environ.get('QURAN_TAIL','1')=='1'
PER_MIN=float(os.environ.get('QURAN_TAIL_PER','0.8')); REL_DB=float(os.environ.get('QURAN_TAIL_REL','15')); BRIDGE=float(os.environ.get('QURAN_TAIL_BRIDGE','0.6'))
MIN_RUN=float(os.environ.get('QURAN_TAIL_RUN','0.25')); AFTER_DIP_RUN=float(os.environ.get('QURAN_TAIL_AFTER_DIP','1.0')); DIP=0.12; START_GAP=float(os.environ.get('QURAN_TAIL_START','0.3')); LET_MAX=float(os.environ.get('QURAN_TAIL_LET','2.5'))
def spikes(pnb,f0,f1,thr=0.5):
    x=np.asarray(pnb[f0:f1],np.float32)
    if len(x)<3: return []
    return [f0+1+int(i) for i in np.nonzero((x[1:-1]>thr)&(x[1:-1]>=x[:-2])&(x[1:-1]>x[2:]))[0]]
def runs(ok,a,b,merge=8):
    """maximal True runs of ok[a:b] as (start,end) frame pairs; breaks shorter than `merge` frames (80 ms: glitches of the pitch/level measures) are closed"""
    out=[]; i=a
    while i<b:
        if ok[i]:
            j=i
            while j<b and ok[j]: j+=1
            if out and i-out[-1][1]<=merge: out[-1]=(out[-1][0],j)
            else: out.append((i,j))
            i=j
        else: i+=1
    return out
def held_tail_end(an,start,last_end,limit,sound_end_now,nxt):
    """-> sound end in seconds (>= sound_end_now).  an needs vf, feats['db'], feats['per'] (and optionally pnb = 1-P(blank) per 20 ms)."""
    f=an.get('feats') or {}; per=f.get('per'); db=f.get('db'); vf=an.get('vf')
    if per is None or db is None or vf is None: return sound_end_now
    n=min(len(per),len(db)); a=int(start*100); b=int(last_end*100)
    if b<=a+3: return sound_end_now
    speech=float(np.percentile(db[a:b],75)); ok=(per[:n]>=PER_MIN)&(db[:n]>=speech-REL_DB)
    units=vf.units(0.25); lim=min(n,int(limit*100)); e=None; got=False; lf=int(last_end*100)
    for (u0,u1) in units:
        if u1<last_end-0.05: continue
        holds_next=nxt is not None and u0-0.05<=nxt<=u1+0.05
        holds_last=u0-0.05<=last_end<=u1+0.05
        if holds_next and not holds_last: break                                     # this unit holds the next word: its attack is not a tail
        if got and u0-e>BRIDGE: break                                               # too long a gap after the accepted tail
        if not got and u0>last_end+START_GAP+0.0 and u0-last_end>BRIDGE: break      # the sound does not begin soon after the word: not a continuation
        ua=max(int(u0*100),lf); ub=min(int(u1*100)+1,lim)
        if holds_next and holds_last: ub=min(ub,int((nxt-0.05)*100))               # last and next word in one unit: tail only up to the next word
        rs=[r for r in runs(ok,ua,ub) if (r[1]-r[0])>=int(MIN_RUN*100)]
        def chain(rs,prev_end,dip_first):
            """runs that follow each other within BRIDGE; a run that begins after a dip (> DIP) must itself be a sustained note (>= AFTER_DIP_RUN): short blips after a dip are other sounds"""
            acc=[]
            for r in rs:
                dip=r[0]*0.01-(acc[-1][1]*0.01 if acc else prev_end)
                if dip>BRIDGE: break
                if dip>DIP and (acc or dip_first) and (r[1]-r[0])*0.01<AFTER_DIP_RUN: break
                acc.append(r)
            return acc
        if not got:
            k0=[i for i,r in enumerate(rs) if r[0]*0.01-last_end<=BRIDGE]            # the first sustained run must begin within BRIDGE of the word end
            if not k0: continue
            acc=chain(rs[k0[0]:],last_end,not holds_last)
            if not acc: continue
        else:
            rs=[r for r in rs if r[0]*0.01-max(u0,e)<=BRIDGE]
            acc=chain(rs,e,True)
            if not acc: break
        ue=acc[-1][1]*0.01
        if got and ue<=e+0.02: break
        e=ue if e is None else max(e,ue); got=True
        if holds_next: break
    if e is None: return sound_end_now
    pnb=an.get('pnb')
    if pnb is not None:                                   # letters again inside the candidate tail -> a new word (or a missing one): stop at the third letter
        fa=int(last_end/0.02); fb=int(e/0.02)+1; sp=spikes(pnb,fa,fb); dur=max(e-last_end,0.2)
        if len(sp)/dur>LET_MAX and len(sp)>4: e=min(e,sp[2]*0.02)
    return max(sound_end_now,e)

def heard_letters(lp):
    """[(letter, t0, t1)] the main model writes, in time order"""
    import ctcdec as C,fuzzy as FZ
    return [(int(l),a*0.02,b*0.02) for w in C.greedy(lp) for ch,a,b in w['chars'] for l in FZ.letters_of_text([ch])]
def word_edges(seq,letters,dur,db=None):
    """A word is not over while the model still writes the REST of it, and has begun when it writes its first letters: where 2 or more letters heard between a word and its neighbour are exactly the tail (or the head) of
    the word, its end (start) moves to them.  Against the human word times of the reference recordings: 55 changes closer, 1 equal, none farther (267 ends, 56 starts on the 729; 600904be: 'wa-mimman' cut at its hummed mm,
    the caption left 0.7 s early).  Changes the dicts of `seq` (time-ordered words) in place."""
    import ctcdec as C,fuzzy as FZ,probe as PB
    from qtext import WORDS
    inv={i:c for c,i in C.VOCAB.items()}; i0=0; n=len(letters)
    starts=[t for _,t,_ in letters]
    import bisect
    def silent(w,t0,t1):          # a silence of 0.15 s between the word and the letters: they belong to something else (a stray in the tail of the verse before, half a second of silence ahead of the word)
        if db is None or t1-t0<0.15: return False
        x=np.asarray(db[int(w['start']*100):max(int(w['start']*100)+1,int(w['end']*100))]); q=np.asarray(db[int(t0*100):int(t1*100)])<float(np.percentile(x,75))-25.0
        return any(q[i:i+15].all() for i in range(len(q)-14))
    for i,w in enumerate(seq):
        if WORDS[w['g']][0]<=0: continue
        L=[int(x) for x in FZ.letters_of_text([''.join(inv[int(t)] for t in PB.word_letters(w['g']))])]
        nxt=seq[i+1]['start'] if i+1<len(seq) else dur; prv=seq[i-1]['end'] if i else 0.0
        if nxt-w['end']>=0.2:
            got=letters[bisect.bisect_left(starts,w['end']+0.02):bisect.bisect_left(starts,nxt-0.02)]
            if 2<=len(got)<len(L) and [l for l,_,_ in got]==L[-len(got):] and not silent(w,w['end'],got[-1][1]): w['end']=max(w['end'],round(min(got[-1][2]+0.06,nxt-0.02),3))
        if w['start']-prv>=0.2:
            got=letters[bisect.bisect_left(starts,prv+0.02):bisect.bisect_left(starts,w['start']-0.02)]
            if 2<=len(got)<len(L) and [l for l,_,_ in got]==L[:len(got)] and not silent(w,got[0][1],w['start']): w['start']=min(w['start'],round(max(got[0][1]-0.02,prv+0.02),3))
LOUDER_DB=10.0; LOUD_RUN=0.2; LOUD_REACH=2.0
def end_before_louder(an,start,last_end,limit):
    """A pause is measured against the loudest sound around it, so a MUCH louder sound that follows (an outro jingle, a clap, an announcement) turns the reciter's last held note into 'silence' and the caption leaves early
    (Round 25b: eight of the 101 videos end in the same jingle; two lost 0.4 s of their last note).  -> where the sound really ends when that louder sound is taken out of the picture (never past its start), else None."""
    import voiceflow as VFM
    f=an.get('feats') or {}; db=f.get('db'); f0=f.get('f0')
    if db is None or f0 is None or last_end-start<0.2: return None
    db=np.asarray(db,np.float32); a=int(last_end*100); b=int(min(last_end+LOUD_REACH,limit)*100)
    if b-a<int(LOUD_RUN*100): return None
    speech=float(np.percentile(db[int(start*100):a+1],75)); loud=db[a:b]>speech+LOUDER_DB
    first=next((i for i in range(len(loud)-int(LOUD_RUN*100)) if loud[i:i+int(LOUD_RUN*100)].all()),None)
    if first is None: return None
    t_in=(a+first)*0.01; q=db.copy(); q[a+first:int(min(t_in+3.0,limit)*100)]=float(np.percentile(db,5))
    p=VFM.VoiceFlow(q,f0).pause_from(last_end-0.05,0.12)
    e=p['t0'] if p is not None else t_in
    quiet=db[a:a+first]<speech-REL_DB          # a held note is about as loud as the speech: a fade into silence is not one
    gone=next((i for i in range(max(0,len(quiet)-15)) if quiet[i:i+15].all()),None)
    if gone is not None: e=min(e,(a+gone)*0.01)
    return min(max(e,last_end),t_in-0.02)
HEAD=os.environ.get('QURAN_HEAD','1')=='1'
HEAD_MIN=float(os.environ.get('QURAN_HEAD_MIN','0.2')); HEAD_MAX=float(os.environ.get('QURAN_HEAD_MAX','3.0')); HEAD_LET=float(os.environ.get('QURAN_HEAD_LET','2.5')); HEAD_FRAC=float(os.environ.get('QURAN_HEAD_FRAC','0.7'))
def held_head_start(an,w0,floor):
    """-> onset (s) of the sound that precedes the first word of a caption (>= floor = end of the previous caption); w0 itself when there is none."""
    f=an.get('feats') or {}; db=f.get('db'); vf=an.get('vf')
    if db is None or vf is None: return w0
    us=[u for u in vf.units(0.25) if u[0]-0.05<=w0<=u[1]+0.05]
    if not us: return w0
    u0,u1=us[0]; a0=max(u0,floor); lead=w0-a0
    if lead<HEAD_MIN or lead>HEAD_MAX: return w0
    fa=int(a0*100); fb=int(w0*100)
    if fb-fa<int(HEAD_MIN*100) or fb>len(db): return w0
    seg=db[int(w0*100):int(min(u1,w0+1.5)*100)]
    if len(seg)<10: return w0
    speech=float(np.percentile(seg,75)); loud=float(np.mean(db[fa:fb]>=speech-REL_DB))
    if loud<HEAD_FRAC: return w0
    pnb=an.get('pnb')
    if pnb is not None:
        sp=spikes(pnb,int(a0/0.02),int(w0/0.02)+1)
        if len(sp)/max(lead,0.2)>HEAD_LET: return w0                       # letters emitted: a missing word / mis-timed word, not a held onset (pass H / G decide those)
    return a0
