"""v2 production pipeline: audio/video -> JSON (CPU).  analyze_full -> voice-flow aware segmentation -> qjson2."""
import sys,os,json,time,tempfile,subprocess,warnings; warnings.filterwarnings('ignore')
ROOT='/home/ubuntu/quran_exp/engine1-fork'; sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import numpy as np
def log(*a): print(*a,file=sys.stderr,flush=True)
def run_wav(wav,name='audio',model_path=None,lam=1.0,bias=1.0,second_pass=True,lp=None,verbose=True,stages=None,translations=None,sentence_captions=False):
    import analysis2 as A2,boundary_data as BD,seg2,qjson2 as QJ
    import quran_timeline as QT
    import hashlib,soundfile as sf
    import translation as TRN; TRN.ids(translations)          # the copyright policy is checked BEFORE the analysis (TranslationNotAllowed)
    import memguard as MG; inf=sf.info(wav); MG.check(inf.frames/inf.samplerate)          # a recording that does not fit in memory is refused HERE with a message, not killed halfway by the kernel (tools/memguard.py)
    t0=time.time()
    kid=hashlib.sha1(sf.read(wav,dtype='float32')[0]).hexdigest()[:32]     # cache key = audio content (never the file name); the array is hashed in place (the bytes are those of .tobytes(), without a second copy of the recording)
    if lp is None: lp=QT.ctc_logprobs(wav)
    t1=time.time(); an=A2.analyze_full(kid,lp,wav,second_pass=second_pass); t2=time.time()
    seq=BD.seq_of(an); mp=model_path or ROOT+'/data/break_model_v2.pkl'
    p=seg2.predict2(an,seq,mp) if len(seq) else np.zeros(0); ph=seg2.segment2(an,seq,p,lam=lam,bias=bias) if len(seq) else []
    J=QJ.build(kid,an,ph,video_name=name,translations=translations,sentences=sentence_captions); t3=time.time()
    if stages is not None: stages.update(acoustic=t1-t0,analysis=t2-t1,segmentation_json=t3-t2,audio_seconds=an['dur'])
    if verbose: log(f"acoustic {t1-t0:.1f}s | decode+repair {t2-t1:.1f}s | segmentation+json {t3-t2:.1f}s | audio {an['dur']:.1f}s | recitation {J['summary']['recitation_percent']}%")
    return J,an
WRITTEN=[None]; PREVIEW_ERROR=[None]          # the result file of the current job once it is on disk; why its preview failed
def run(src,out_json=None,preview=None,stages=None,**kw):
    """audio/video -> JSON (+ optional video with the captions burned in).  `stages` (dict) receives the seconds of every step:
    extract, acoustic, analysis, segmentation_json, json_write, embed (+ audio_seconds, embed_video_seconds)."""
    import quran_timeline as QT
    st=stages if stages is not None else {}
    WRITTEN[0]=None; PREVIEW_ERROR[0]=None
    name=os.path.basename(src)
    with tempfile.TemporaryDirectory() as td:
        wav=td+'/a.wav'; t=time.time(); ex=QT.extract_wav(src,wav); st['extract']=time.time()-t; st['extract_warn']=float(len(ex['warnings'])); st['extract_skip_s']=float(ex['skip_s'])
        J,an=run_wav(wav,name,stages=st,**kw)
        import audio_extract as AE; J['summary']['warnings']=J['summary'].get('warnings',[])+AE.json_warnings(ex,an['dur'])          # a file that decodes to less than it declares, or is under a second long, says so IN the JSON
    t=time.time()
    if out_json: json.dump(J,open(out_json,'w'),ensure_ascii=False,indent=1); WRITTEN[0]=out_json          # the result is on disk: nothing after this may replace it (a preview that fails is only a failed preview)
    st['json_write']=time.time()-t
    if preview:
        try:
            import render_preview as RP; t=time.time(); RP.render(src,out_json,preview,translation=','.join(__import__('translation').ids(kw.get('translations'))) if kw.get('translations') else None); st['embed']=time.time()-t
            try: st['embed_video_seconds']=float(subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0','file:'+src],capture_output=True,text=True).stdout.strip().rstrip(','))
            except Exception: pass
        except Exception as e:
            log('preview failed (the captions are written): %s: %s'%(type(e).__name__,str(e)[:300])); st['preview_failed']=1.0; PREVIEW_ERROR[0]='%s: %s'%(type(e).__name__,str(e)[:300])
    return J
