"""v2 production pipeline: audio/video -> JSON (CPU).  analyze_full -> voice-flow aware segmentation -> qjson2."""
from quran_engine.places import DATA
from quran_engine import marks
import sys,os,time,tempfile,warnings; warnings.filterwarnings('ignore')
from quran_engine.core import device; device.configure()          # QURAN_DEVICE=cpu|gpu, before any model or pass module reads its settings
import numpy as np
def log(*a): print(*a,file=sys.stderr,flush=True)
def _alongside(kid,wav,inf):
    """on a GPU the CPU's audio features, the second ear's posteriors and its readings of the sound units do not have to wait for the acoustic model: none needs it.  -> a function that returns the features when they are ready (None on a CPU, where
    they would only compete with the acoustic model for the same cores).  A failure here is not an error: the analysis computes what is missing itself."""
    if os.environ.get('QURAN_CTC_DEVICE','cpu')=='cpu': return None
    import threading,math; from quran_engine.core import analyze_video as AV
    out={}
    def feats():
        try: out['feats']=AV.audio_feats(kid,wav)
        except Exception as e: log(f'audio features alongside the acoustic model failed ({type(e).__name__}: {str(e)[:100]})')
    def ear2():
        try:
            from quran_engine.core import ear2 as E2
            if E2.available(): E2.logprobs(kid,wav,int(math.ceil(inf.frames/inf.samplerate/0.02)))          # (cached on disk by audio key: the analysis finds it there)
        except Exception as e: log(f'second ear alongside the acoustic model failed ({type(e).__name__}: {str(e)[:100]})')
    over=threading.Event(); ts=[marks.helper(f,over) for f in (feats,ear2)]
    def ahead():          # the second model reads every sound unit on the idle CPU cores: the passes then find the readings ready (repair.unit_text takes them from repair._PREFETCH; the same texts as read on demand)
        try:
            ts[0].join(); ts[1].join(); marks.alive(); f=out.get('feats')          # after the second ear's own pass over the recording: that one is needed first
            from quran_engine.core import ear2 as E2
            if f is None or not E2.available(): return
            from concurrent.futures import ThreadPoolExecutor
            from quran_engine.core import voiceflow as VFM,repair as RP
            def read(a,b):
                seg,sr=AV.read_window(wav,a-0.3,b+0.3,mono=True); return AV.second_read(seg,sr)
            ex=ThreadPoolExecutor(E2._workers())
            RP._PREFETCH.clear(); RP._PREFETCH[kid]={f'fc:{u0:.2f}-{u1:.2f}':ex.submit(read,u0,u1) for u0,u1 in VFM.VoiceFlow(f['db'],f['f0']).units(0.25) if u1-u0<RP.FC_UNIT_S}
            ex.shutdown(wait=False)
        except Exception as e: log(f'reading the sound units ahead failed ({type(e).__name__}: {str(e)[:100]})')
    ts.append(marks.helper(ahead,over))
    def wait():
        for t in ts: t.join()
        return out.get('feats')
    def end(): over.set(); wait()          # (the recording was stopped: nobody works on it any more when its files are deleted)
    wait.end=end; return wait
def run_wav(wav,name='audio',model_path=None,lam=1.0,bias=1.0,second_pass=True,lp=None,verbose=True,stages=None,translations=None,sentence_captions=False):
    from quran_engine.core import analysis2 as A2,boundary_data as BD,seg2,qjson2 as QJ
    from quran_engine.core import quran_timeline as QT
    import hashlib,soundfile as sf
    from quran_engine.core import translation as TRN; TRN.ids(translations)          # the copyright policy is checked BEFORE the analysis (TranslationNotAllowed)
    from quran_engine.core import memguard as MG; inf=sf.info(wav); MG.check(inf.frames/inf.samplerate)          # a recording that does not fit in memory is refused HERE with a message, not killed halfway by the kernel (tools/memguard.py)
    t0=time.time()
    kid=hashlib.sha1(sf.read(wav,dtype='float32')[0]).hexdigest()[:32]     # cache key = audio content (never the file name); the array is hashed in place (the bytes are those of .tobytes(), without a second copy of the recording)
    side=_alongside(kid,wav,inf) if lp is None else None
    marks.begins('listening')
    try:
        if lp is None: lp=QT.ctc_logprobs(wav)
        feats=side() if side else None
    except BaseException:
        if side: side.end()
        raise
    marks.begins('repairing')
    t1=time.time(); an=A2.analyze_full(kid,lp,wav,feats=feats,second_pass=second_pass); t2=time.time()
    marks.begins('placing_captions')
    seq=BD.seq_of(an); mp=model_path or DATA+'/break_model_v2.pkl'
    p=seg2.predict2(an,seq,mp) if len(seq) else np.zeros(0); ph=seg2.segment2(an,seq,p,lam=lam,bias=bias) if len(seq) else []
    J=QJ.build(kid,an,ph,video_name=name,translations=translations,sentences=sentence_captions); t3=time.time()
    an.pop('lpc',None)
    if stages is not None: stages.update(acoustic=t1-t0,analysis=t2-t1,segmentation_json=t3-t2,audio_seconds=an['dur'])
    if verbose: log(f"acoustic {t1-t0:.1f}s | decode+repair {t2-t1:.1f}s | segmentation+json {t3-t2:.1f}s | audio {an['dur']:.1f}s | recitation {J['summary']['recitation_percent']}%")
    return J,an
def run(src,stages=None,name=None,**kw):
    """audio/video -> the captions as a dict (schema quran-translation-timeline/1).  `stages` (dict) receives the seconds of every step: extract, acoustic, analysis, segmentation_json (+ audio_seconds)"""
    from quran_engine.core import quran_timeline as QT
    st=stages if stages is not None else {}
    name=name or os.path.basename(src)
    with tempfile.TemporaryDirectory() as td:
        wav=td+'/a.wav'; t=time.time(); ex=QT.extract_wav(src,wav)
        st['extract']=time.time()-t; st['extract_warn']=float(len(ex.get('warnings',[]))); st['extract_skip_s']=float(ex.get('skip_s',0.0))
        J,an=run_wav(wav,name,stages=st,**kw)
        from quran_engine.core import audio_extract as AE; J['summary']['warnings']=J['summary'].get('warnings',[])+AE.json_warnings(ex,an['dur'])          # a file that decodes to less than it declares, or is under a second long, says so IN the JSON
    return J
