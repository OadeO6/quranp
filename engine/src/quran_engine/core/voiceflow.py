"""Voice-flow layer (v2): a floor-relative description of the recitation signal.

Inputs : analysis feats (db at 10 ms hop, f0 at 10 ms hop) -> no extra audio decoding needed.
Outputs: VoiceFlow object with
  level      smoothed loudness (dB) per 10 ms frame
  floor      local noise floor (dB) per frame (rolling low percentile, robust to music beds)
  ref        local reference level (rolling high percentile; what 'loud' means around here)
  depth      ref - level  (how far the sound has dropped below its surroundings)
  silent     bool mask: real pause frames (deep dip or near the floor)
  pauses     list of dict(t0,t1,dur,depth,min_db)  runs of silent frames >= MIN_PAUSE
  voiced     bool mask: sound with a stable pitch (sung/recited vowel), not silent
Query helpers (all times in seconds):
  pauses_in(t0,t1,min_dur)    pauses fully/partly inside the window
  sound_end(t,limit)          first moment after t where the sound really ends (falls to the floor region)
  last_pause_before(t)/first_pause_after(t)
  onset_after(t)              time of first sound after t (end of the pause that contains/follows t)
  hold_len(t0,t1)             length of continuous sound (no pause) from t0
Design notes (why):  v1 used a global 20th-percentile threshold and a 'peak-12 dB' tail rule. Both break on
fading holds, music beds and quiet recordings. Here everything is relative to the *local* floor and reference.
"""
import numpy as np
FR=0.01
MIN_PAUSE=0.12          # s: shortest dip we call a pause (breath / re-articulation)
DEPTH_DB=14.0           # dip below local reference that counts as 'silent'
FLOOR_MARGIN=5.0       # dB above local floor that is still silent
import os
WIDE_FRAMES=3000; WIDE_DEPTH_DB=25.0          # +-15 s reference, dB below it that is silence
ADAPTIVE=bool(int(os.environ.get('VF_ADAPTIVE','1'))); ADAPT_FRAC=0.7; ADAPT_MIN=6.0; ADAPT_MIN_DYN=7.0   # relative-depth pauses (dyn = local ref - floor)
def _roll(x,w,q):
    """the q-th percentile of the window of +-w/2 frames around every (w//10)-th frame, interpolated in between.  The windows that lie inside the recording go through ONE np.percentile call (the same values as one call
    per window, about 10 x faster); the ones cut by an end are taken one by one"""
    n=len(x); h=w//2; step=max(1,w//10); idx=np.arange(0,n,step); vals=np.empty(len(idx),np.float32)
    full=(idx-h>=0)&(idx+h+1<=n)
    if full.any(): vals[full]=np.percentile(np.lib.stride_tricks.sliding_window_view(x,2*h+1)[idx[full]-h],q,axis=1)
    for j in np.flatnonzero(~full): i=idx[j]; vals[j]=np.percentile(x[max(0,i-h):min(n,i+h+1)],q)
    return np.interp(np.arange(n),idx,vals).astype(np.float32)
class VoiceFlow:
    def __init__(self,db,f0,min_pause=MIN_PAUSE,depth_db=DEPTH_DB):
        db=np.asarray(db,np.float32); n=len(db)
        k=5; level=np.convolve(np.pad(db,(k//2,k//2),mode='edge'),np.ones(k)/k,mode='valid').astype(np.float32)
        self.n=n; self.level=level; self.f0=np.asarray(f0,np.float32)[:n]
        self.floor=_roll(level,1000,5)     # +-5 s
        self.ref=_roll(level,300,90)       # +-1.5 s
        self.depth=self.ref-level
        # a frame is silent when it dips deeply below its surroundings, or sits near the floor while the floor is clearly below ref
        dyn=self.ref-self.floor
        if ADAPTIVE:
            # dips are measured against this recording's own loudness range: compressed/loud recordings have shallow pauses
            thr=np.clip(ADAPT_FRAC*dyn,ADAPT_MIN,depth_db)
            near_floor=(level<self.floor+np.where(dyn>12,FLOOR_MARGIN,0.25*dyn))&(dyn>8)
            self.silent=((self.depth>=thr)&(dyn>=ADAPT_MIN_DYN))|near_floor
        else:
            near_floor=(level<self.floor+FLOOR_MARGIN)&(dyn>12)
            self.silent=((self.depth>=depth_db)&(dyn>10))|near_floor
        # A LONG SILENCE has no 'local reference': in the middle of a pause of three seconds or more the 90th percentile of +-1.5 s is the pause's own level, nothing dips below it and the middle of the pause was a 'sound unit'
        # (pause_section_5 of the Round 27 set: 4.6 s at -63 dB, speech at -30 dB; the structure fill laid four words over the unit it found there).  The reference of +-15 s still holds the speech around the pause:
        # a stretch more than WIDE_DEPTH_DB below it is silent, whatever the narrow window says (a recording whose own range is smaller than that has no such stretch)
        refw=_roll(level,WIDE_FRAMES,90)
        self.silent|=((refw-level)>=WIDE_DEPTH_DB)&((refw-self.floor)>=WIDE_DEPTH_DB)
        # close tiny voiced blips (<40 ms) inside silence and tiny silent blips (<60 ms) inside sound
        self.silent=self._clean(self.silent,blip_voiced=4,blip_silent=6)
        self.pauses=self._runs(self.silent,min_pause)
        v=(self.f0>75)&(self.f0<480)&~self.silent
        self.voiced=v
    @staticmethod
    def _clean(m,blip_voiced,blip_silent):
        m=m.copy(); n=len(m); i=0
        runs=[]
        while i<n:
            j=i
            while j<n and m[j]==m[i]: j+=1
            runs.append((i,j,bool(m[i]))); i=j
        for a,b,val in runs:
            if val is False and b-a<=blip_voiced and a>0 and b<n: m[a:b]=True      # short sound blip inside pause -> pause
        for a,b,val in runs:
            if val is True and b-a<blip_silent and a>0 and b<n: m[a:b]=False       # very short dip inside sound -> not a pause
        return m
    def _runs(self,m,min_pause):
        out=[]; n=len(m); i=0
        while i<n:
            if m[i]:
                j=i
                while j<n and m[j]: j+=1
                if (j-i)*FR>=min_pause:
                    out.append(dict(t0=i*FR,t1=j*FR,dur=(j-i)*FR,depth=float(self.depth[i:j].max()),min_db=float(self.level[i:j].min())))
                i=j
            else: i+=1
        return out
    # ---- queries
    def pauses_in(self,t0,t1,min_dur=0.0):
        return [p for p in self.pauses if p['t1']>t0 and p['t0']<t1 and p['dur']>=min_dur]
    def pause_at(self,t):
        for p in self.pauses:
            if p['t0']<=t<=p['t1']: return p
        return None
    def first_pause_after(self,t,min_dur=0.0):
        for p in self.pauses:
            if p['t0']>=t and p['dur']>=min_dur: return p
        return None
    def pause_from(self,t,min_dur=0.0):
        """first pause that has not ended before t: either one already under way at t (the word's estimated end can lie inside it) or the next one"""
        for p in self.pauses:
            if p['t1']>t and p['dur']>=min_dur: return p
        return None
    def last_pause_before(self,t,min_dur=0.0):
        r=None
        for p in self.pauses:
            if p['t1']<=t and p['dur']>=min_dur: r=p
        return r
    def sound_end(self,t,limit=None,min_dur=0.12):
        """end of the sound that is sounding at time t: start of the next pause of >=min_dur (or 'limit')"""
        p=self.first_pause_after(t,min_dur)
        e=p['t0'] if p else self.n*FR
        return min(e,limit) if limit is not None else e
    def onset_after(self,t):
        """first moment of sound at or after t (leaves any pause containing t)"""
        p=self.pause_at(t)
        return p['t1'] if p else t
    def hold_len(self,t0):
        p=self.first_pause_after(t0)
        return (p['t0'] if p else self.n*FR)-t0
    def units(self,min_gap=0.2):
        """sound units separated by pauses >= min_gap -> list of (t0,t1)"""
        us=[]; cur=0.0
        for p in self.pauses:
            if p['dur']>=min_gap:
                if p['t0']-cur>0.15: us.append((cur,p['t0']))
                cur=p['t1']
        if self.n*FR-cur>0.15: us.append((cur,self.n*FR))
        return us
    def sound_audit(self,intervals,margin=0.3,floor_db=-50.0,min_unit=0.3):
        """(sound seconds, seconds of it NOT explained): sound = the voice-flow units >= min_unit s whose frames are louder than floor_db (digital silence and a dead line are no sound; noise, music and speech are: a level
        cannot tell them from a voice); explained = within `margin` s of one of `intervals` (the words that were captioned).  One definition for the JSON summary (qjson2) and for the enhancement fallback (analysis2)."""
        act,cov=self._sound_masks(intervals,margin,floor_db,min_unit)
        return float(act.sum())*FR,float((act&~cov).sum())*FR
    def unexplained(self,intervals,margin=0.3,floor_db=-50.0,min_unit=0.3):
        """the frames sound_audit counts as unexplained (bool, one per voice-flow frame, FR s)"""
        act,cov=self._sound_masks(intervals,margin,floor_db,min_unit); return act&~cov
    def _sound_masks(self,intervals,margin,floor_db,min_unit):
        n=self.n; act=np.zeros(n,bool)
        for a,b in self.units(0.25):
            if b-a>=min_unit: act[int(a/FR):min(n,int(b/FR)+1)]=True
        act&=np.asarray(self.level)>=floor_db; cov=np.zeros(n,bool)
        for a,b in intervals: cov[max(0,int((a-margin)/FR)):min(n,int((b+margin)/FR)+1)]=True
        return act,cov
    # ---- prosodic descriptors used by the break model
    def pitch_med(self,t0,t1):
        a=int(max(0,t0)/FR); b=int(max(a+1,t1/FR)); x=self.f0[a:b]; x=x[(x>75)&(x<480)]
        return float(np.median(x)) if len(x)>=3 else float('nan')
    def level_med(self,t0,t1):
        a=int(max(0,t0)/FR); b=int(max(a+1,t1/FR)); return float(np.median(self.level[a:b]))
E=None
