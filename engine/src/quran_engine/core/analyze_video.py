from quran_engine.places import DATA,WORK
from quran_engine import marks
import sys,os,json,pickle,numpy as np,soundfile as sf
# THE SAME RESULT ON EVERY MACHINE (docs/ISSUES.md Round 22): int8 arithmetic differs between CPUs with and without VNNI (the 16 GB server has it, the build machine does not: Whisper texts and the second ear differed, a QAB
# recording scored 0.888 on one and 0.922 on the other).  Whisper (CTranslate2, Intel MKL) is limited to the AVX-512 kernels without VNNI - what a machine without VNNI does anyway - and the second ear (ear2.py) uses ONNX
# Runtime's exact int8 mode; the acoustic model and the third ear are float32 and already identical.  Must be set before CTranslate2 is first loaded.
os.environ.setdefault('MKL_ENABLE_INSTRUCTIONS','AVX512')
from quran_engine.core import ctcdec as C,retrieve as R,align_spans as A
from quran_engine.core.qtext import WORDS
FEAT_BLOCK=6000          # frames (60 s) per block of audio_feats: the memory is that of ONE block, never of the recording (the whole-file frame matrices of yin and the periodicity took 0.36 GB per minute: a 60 minute file was killed by the OOM killer)
def audio_feats(k,wav=None):
    """frame features at 10 ms: RMS level (dB, 40 ms window), f0 (YIN) and periodicity (tools/periodicity.py).  Computed block by block; the values are the same as for the whole recording in one piece (tests/test_long.py)"""
    a,sr=sf.read(wav or f'{DATA}/audio/{k}.wav',dtype='float32')
    from quran_engine.core import periodicity as _PR
    hop=160
    n=(len(a)-400)//hop
    db=np.zeros(max(n,0),np.float32)
    for i0 in range(0,n,FEAT_BLOCK):
        i1=min(n,i0+FEAT_BLOCK)
        fr=np.lib.stride_tricks.sliding_window_view(a[i0*hop:(i1-1)*hop+400],400)[::hop]
        db[i0:i1]=20*np.log10(np.sqrt((fr**2).mean(1))+1e-6)
    f0=_PR.yin(a,sr,hop)[:max(n,0)]
    per=_PR.periodicity(a,sr)
    per=np.pad(per,(0,max(0,n-len(per))),constant_values=0)[:n]
    return dict(db=db,f0=f0,per=per.astype(np.float32))
def read_window(wav,t0,t1,mono=False):
    """-> (samples, sample rate): the samples int(max(0,t0)*sr) .. int(t1*sr) of a wav as float32, read by seeking (the same values as slicing a read of the whole file, but a window costs the window: a Whisper or second-ear
    call for every suspect stretch must not read a 300 MB recording again each time)"""
    with sf.SoundFile(wav) as f:
        sr=f.samplerate; a=min(int(max(0,t0)*sr),f.frames); b=max(a,min(int(t1*sr),f.frames)); f.seek(a); x=f.read(b-a,dtype='float32')
    return (x if x.ndim==1 or not mono else x.mean(1)),sr
_WH=[None]
def whisper_model():
    if _WH[0] is None:
        from faster_whisper import WhisperModel
        class Marking(WhisperModel):          # a long stretch is read in windows of 30 s, inside one call: each makes a mark
            def generate_with_fallback(self,*a,**k): r=super().generate_with_fallback(*a,**k); marks.reached(); return r
        _WH[0]=Marking(f'{DATA}/models/fw-base-quran',device=os.environ.get('QURAN_WHISPER_DEVICE','cpu'),compute_type=os.environ.get('QURAN_WHISPER_COMPUTE','int8'),cpu_threads=__import__('quran_engine.core.threads',fromlist=['_']).default_threads())     # defaults = the shipped CPU int8 setting
    return _WH[0]
def unexplained_regions(lp,spans,min_len=2.0,merge_gap=1.0):
    nb=(lp[:,0].astype(np.float32)<np.log(0.5)); cov=np.zeros(len(nb),bool)
    for sp in spans:
        a=int(max(0,sp['words'][0]['start']-0.3)/0.02); b=int((sp['words'][-1]['end']+0.3)/0.02); cov[a:b]=True
    un=nb&~cov; reg=[];st=None;last=None
    for t in range(len(un)):
        if un[t]:
            if st is None: st=t
            last=t
        elif st is not None and (t-last)*0.02>merge_gap:
            if (last-st)*0.02>=min_len: reg.append((st*0.02,last*0.02))
            st=None
    if st is not None and (last-st)*0.02>=min_len: reg.append((st*0.02,last*0.02))
    return reg
HOMOPHONE_CAP=int(os.environ.get('QURAN_HOMOPHONE_CAP','8'))
# A Whisper reading stops after 224 tokens (CTranslate2 generates at most half of the decoder's 448 positions; it cannot be raised): about 12 s of fast recitation with its vowel marks.  The rest of the window is then NEVER
# transcribed, and a caller that takes the missing words for "not heard" deletes them (docs/ISSUES.md Round 24).  A reading that is used to DELETE goes through whisper_read: a 30 s chunk whose reading is at the
# limit is thrown away and read in pieces of about WHISPER_PIECE_S, cut at quiet places (and again, until no piece hits the limit).  A reading below the limit is returned exactly as before.
WHISPER_FULL=220          # tokens of one chunk from which its reading counts as cut off (the cut ones measured 221 - 224)
WHISPER_PIECE_S=9.0       # length aimed at when a chunk has to be re-read
WHISPER_MIN_S=3.0         # no piece is cut further below this
def _quiet_cut(x,sr,at,reach):
    """sample index of the quietest 0.1 s of x within `reach` samples of `at`"""
    h=max(1,int(0.02*sr)); lo=max(0,at-reach); hi=min(len(x),at+reach)
    e=np.array([float(np.mean(x[i:i+h]**2)) for i in range(lo,max(lo,hi-h),h)])
    if len(e)<6: return at
    e=np.convolve(e,np.ones(5)/5,mode='same')[2:-2]
    return lo+(int(np.argmin(e))+2)*h+h//2
def _in_pieces(x,sr,beam_size,depth):
    k=max(2,int(np.ceil(len(x)/sr/WHISPER_PIECE_S))); step=len(x)/k; cuts=[0]
    for i in range(1,k): cuts.append(_quiet_cut(x,sr,int(i*step),int(0.3*step)))
    cuts.append(len(x))
    return ' '.join(whisper_read(x[a:b],sr,beam_size,depth+1) for a,b in zip(cuts,cuts[1:]) if b>a)
SECOND_PIECE_S=28          # the second model reads at most this much at once; a longer window is cut at quiet places
def second_read(x,sr=16000):
    """the SECOND model's transcript (ear2.read_text: Uthmani spelling; ear2.engine_spelling converts it) of x, any length; '' for under 0.4 s"""
    from quran_engine.core import ear2 as E2
    assert sr==16000
    y=np.asarray(x,dtype=np.float32); y=y if y.ndim==1 else y.mean(1)
    if len(y)<int(0.4*sr): return ''
    cuts=[0]
    while len(y)-cuts[-1]>SECOND_PIECE_S*sr: cuts.append(_quiet_cut(y,sr,cuts[-1]+(SECOND_PIECE_S-4)*sr,4*sr))
    cuts.append(len(y))
    return ' '.join(E2.read_text(y[a:b]) for a,b in zip(cuts,cuts[1:]) if b-a>=int(0.2*sr)).strip()
@marks.failures_told()
def whisper_read(x,sr=16000,beam_size=1,_depth=0,plain=None):
    """the text of the audio x (any length), complete: see WHISPER_FULL.  plain: a list that receives the one plain reading of x (what a caller without this function gets), at no extra cost"""
    segs=list(whisper_model().transcribe(x,language='ar',beam_size=beam_size,condition_on_previous_text=False)[0])
    if plain is not None: plain.append(' '.join(s.text for s in segs))
    per={}
    for s in segs: per[s.seek]=per.get(s.seek,0)+len(s.tokens)
    if _depth>=3 or len(x)<2*WHISPER_MIN_S*sr or max(per.values(),default=0)<WHISPER_FULL: return ' '.join(s.text for s in segs)
    seeks=sorted(per); out=[]; y=np.asarray(x,dtype=np.float32)
    for i,sk in enumerate(seeks):
        if per[sk]<WHISPER_FULL: out+=[s.text for s in segs if s.seek==sk]; continue
        a=int(sk*sr//100); b=int(seeks[i+1]*sr//100) if i+1<len(seeks) else len(y)          # (a segment's seek counts 10 ms feature frames)
        out.append(_in_pieces(y[a:b],sr,beam_size,_depth) if b-a>=2*WHISPER_MIN_S*sr else ' '.join(s.text for s in segs if s.seek==sk))
    return ' '.join(out)
@marks.failures_told()
def whisper_verses(k,regions,wav=None):
    import soundfile as sf; from quran_engine.core import qpass as QP
    from quran_engine.core import repair as _RP
    wav=wav or f'{DATA}/audio/{k}.wav'; m=whisper_model(); out=[]
    fn=f'{_RP._CROOT}/whisper_verses{_RP._WSFX}/{k}.json'                      # cached like the other Whisper texts (device / precision keyed): a replay or a repeat run hears the SAME text
    cache=json.load(open(fn)) if os.path.exists(fn) else {}; dirty=False
    for t0,t1 in regions:
        key=f"{t0:.2f}-{t1:.2f}"
        if key not in cache:
            seg,sr=read_window(wav,t0-0.5,t1+0.5)
            segs,info=m.transcribe(seg,language='ar',beam_size=1,condition_on_previous_text=False)
            cache[key]=' '.join(s.text for s in segs); dirty=True
        out+=verses_from_words(cache[key].split())
    if dirty: os.makedirs(os.path.dirname(fn),exist_ok=True); json.dump(cache,open(fn,'w'),ensure_ascii=False)
    return sorted(set(out))
def verses_from_words(words):
    """candidate verses for a Whisper reading: vote-nominated verses + the verses at the ends of the retrieved runs + HOMOPHONE verses: Whisper (or one device's garbling of it) often hears only a phrase that
    many verses share ('khalaqa l-insana min ...' 16:4 / 55:14 / 96:2 / 21:37 / 32:7); every verse that contains the heard word sequence becomes a candidate and the acoustic decode (CTC) chooses."""
    from quran_engine.core import qpass as QP,retrieve as _R,repair as _RP
    out=[]
    if len(words)>=3:
        out+=QP.candidate_verses(words,nb=0,min_votes=3,cap=3)
        for sp in _R.decode(words,formulas=False):
            if sp['qw1']-sp['qw0']>=2 and WORDS[sp['qw0']][0]>0:
                out.append(WORDS[sp['qw0']][:2]); out.append(WORDS[sp['qw1']][:2])
                for g in range(sp['qw0'],min(sp['qw0']+3,sp['qw1']-1)):         # every 3-word window of the run: other verses with the same words
                    for oc in _RP.word_ngram_occurrences([g,g+1,g+2])[:HOMOPHONE_CAP]: out.append(WORDS[oc][:2])
    return out
def analyze(k,force=False,engine='constrained',second_pass=True):
    out=f'{WORK}/analysis/{k}.pkl'
    if os.path.exists(out) and not force: return pickle.load(open(out,'rb'))
    lp=np.load(f'{WORK}/ctc/{k}.npy').astype(np.float32)
    res=analyze_core(lp,None,k,engine,second_pass)
    pickle.dump(res,open(out,'wb')); return res
def analyze_core(lp,wav,k,engine='constrained',second_pass=True):
    lp=lp.astype(np.float32)
    rw=C.greedy(lp)
    spans=[]
    fspans=[]
    lpq=lp
    # formulae (isti'adha/basmala): fuzzy-detect on the recognized letters, black out their frames for the Quran decoder
    RS,rmap=R.rec_stream(rw)
    for name,a,b,ratio in R.detect_formulas(RS,rmap):
        rw0,rw1=int(rmap[a]),int(rmap[b-1]); f0=max(0,rw[rw0]['f0']-10); f1=min(len(lp),rw[rw1]['f1']+10)
        if lpq is lp: lpq=lp.copy()
        lpq[f0:f1]=-30.0; lpq[f0:f1,0]=0.0
        g0=R.FORM_IDS[name][0]; n=R.FORM_IDS[name][1]
        spn=dict(rw0=rw0,rw1=rw1,qw0=g0,qw1=g0+n-1,frac=ratio)
        res,sc=A.align_span(lp,rw,spn,margin=0.25)
        ws=[dict(g=r['g'],id=WORDS[r['g']],start=r['start'],end=r['end']) for r in res if r]
        if ws: fspans.append(dict(qw0=g0,qw1=g0+n-1,frac=ratio,score=sc,words=ws,rt0=ws[0]['start'],rt1=ws[-1]['end']))
    if engine=='constrained':
        from quran_engine.core import qpass as QP
        S,nv,vs=QP.run(lpq,rw); sp=QP.clean(S)
        sp=QP.extend_edges(sp,lpq)
        if second_pass:
            first=[dict(words=[dict(start=ws[0][1],end=ws[-1][2])]) for ws in sp]
            reg=unexplained_regions(lpq,first)
            if reg:
                extra=whisper_verses(k,reg,wav)
                have=set(vs)
                if extra and not set(extra)<=have:
                    S2,nv2,vs2=QP.run(lpq,rw,extra=extra); sp=QP.extend_edges(QP.clean(S2),lpq)
        for ws in sp:
            words=[dict(g=g,id=WORDS[g],start=a,end=b) for g,a,b in ws]
            spans.append(dict(qw0=ws[0][0],qw1=ws[-1][0],frac=1.0,score=0.0,words=words,rt0=ws[0][1],rt1=ws[-1][2]))
    if not spans and not fspans:
        sp=A.bounded_decode(lp,rw)
        for s in sp:
            if A.cells_of(lp,rw,s)>A.ALIGN_MAX_CELLS: continue
            res,sc=A.align_span(lp,rw,s)
            ws=[dict(g=r['g'],id=WORDS[r['g']],start=r['start'],end=r['end']) for r in res if r]
            spans.append(dict(qw0=s['qw0'],qw1=s['qw1'],frac=s['frac'],score=sc,words=ws,rt0=rw[s['rw0']]['f0']*0.02,rt1=rw[s['rw1']]['f1']*0.02))
    spans=sorted(fspans+spans,key=lambda x:x['words'][0]['start'])
    # basmala that is really a verse: Al-Fatiha 1:1 (followed by 1:2) or inside An-Naml 27:30 (preceded by '...wa innahu')
    from quran_engine.core.qtext import VERSE_START
    for i,sp in enumerate(spans):
        if WORDS[sp['words'][0]['g']][0]!=0: continue
        nxt=spans[i+1] if i+1<len(spans) else None; prv=spans[i-1] if i>0 else None
        base=None
        if nxt and WORDS[nxt['words'][0]['g']][:3]==(1,2,1) and nxt['words'][0]['start']-sp['words'][-1]['end']<4.0: base=VERSE_START[(1,1)]
        elif prv and prv['words'][-1]['g']==VERSE_START[(27,30)]+3 and sp['words'][0]['start']-prv['words'][-1]['end']<1.5: base=VERSE_START[(27,30)]+4
        if base is not None:
            for j,w in enumerate(sp['words']): w['g']=base+j; w['id']=WORDS[base+j]
            sp['qw0']=base; sp['qw1']=base+len(sp['words'])-1
    res=dict(k=k,dur=len(lp)*0.02,rwords=[(w['text'],w['f0']*0.02,w['f1']*0.02) for w in rw],spans=spans,feats=audio_feats(k,wav))
    return res
