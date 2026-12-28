#!/usr/bin/env python3
"""quran_timeline: audio/video of (possibly partial) Quran recitation -> JSON of translation phrases with timings (CPU mode by default, on this machine; GPU mode on this machine's GPU or on Modal).

usage: python quran_timeline.py INPUT [-o OUT.json] [--preview PREVIEW.mp4] [--device cpu|gpu] [--backend auto|local|modal] [--translation ID[,ID]] [--sentence-captions]
  CPU mode (default) always runs on this machine; GPU mode runs on this machine's GPU if it has one, otherwise on Modal; `--backend modal` forces Modal (CPU mode on Modal's CPU class) - tools/backend.py
"""
import sys,os,json,time,argparse,subprocess,tempfile,warnings
os.environ.setdefault('MKL_ENABLE_INSTRUCTIONS','AVX512')          # the same int8 Whisper arithmetic on every CPU, set before any library loads (tools/analyze_video.py, docs/ISSUES.md Round 22)
warnings.filterwarnings('ignore')
ROOT=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,ROOT+'/tools')
def _load_dotenv(path=ROOT+'/.env'):
    """optional ROOT/.env (never committed): only HF_TOKEN is taken from it, and only when the environment does not already set one.  A missing file or token changes nothing (the models are local)."""
    try:
        if os.environ.get('HF_TOKEN') or not os.path.exists(path): return
        for ln in open(path):
            ln=ln.strip()
            if ln.startswith('HF_TOKEN=') and ln[9:].strip(): os.environ['HF_TOKEN']=ln[9:].strip().strip('"\''); return
    except Exception: pass
_load_dotenv()
import numpy as np
def log(*a): print(*a,file=sys.stderr,flush=True)
LAST_EXTRACT=[None]
def extract_wav(src,wav):
    """16 kHz mono wav of the input.  Self-checking and version-independent (tools/audio_extract.py: same samples as the ffmpeg-6.1.1 baseline; a decode whose length contradicts the
    file's own edit list is re-extracted; info incl. warnings is kept in LAST_EXTRACT[0])"""
    import audio_extract as AE
    LAST_EXTRACT[0]=AE.extract(src,wav); return LAST_EXTRACT[0]
_CTC=[None]; _EAGER=[None]
def get_ctc_model():
    """the acoustic model is loaded ONCE per process and kept (a service reuses it for every request)"""
    if _CTC[0] is None:
        from transformers import Wav2Vec2ForCTC
        _CTC[0]=_EAGER[0]=Wav2Vec2ForCTC.from_pretrained(ROOT+'/data/models/w2v-quran-large').eval()
        if os.environ.get('QURAN_CTC_DEVICE','cpu')!='cpu': _CTC[0]=_EAGER[0]=_EAGER[0].to(os.environ['QURAN_CTC_DEVICE'])     # e.g. 'cuda' (GPU backend, plain fp32; default cpu)
        if os.environ.get('QURAN_CTC_ACCEL') in ('compile','compile_freeze'):   # torch.compile with a dynamic time axis: ONE compile (~1-2 min, cached on disk in work/inductor_cache) serves every window length; -18 % acoustic time, output identical on all 101 samples. ON in the service worker (quran_worker.py), OFF for the one-shot CLI. Needs a C++ compiler; if it fails at run time ctc_logprobs falls back to the plain model.
            os.environ.setdefault('TORCHINDUCTOR_CACHE_DIR',ROOT+'/work/inductor_cache'); os.environ.setdefault('TORCHINDUCTOR_COMPILE_THREADS','1')
            import torch
            if os.environ['QURAN_CTC_ACCEL']=='compile_freeze': import torch._inductor.config as _ic; _ic.freezing=True    # constant-folds / pre-packs the weights
            _CTC[0]=torch.compile(_CTC[0],dynamic=True)
        if os.environ.get('QURAN_CTC_QUANT')=='int8':      # EXPERIMENT (default off): dynamic int8 weights for the Linear layers
            import torch; torch.backends.quantized.engine=os.environ.get('QURAN_QENGINE','onednn')
            _CTC[0]=torch.quantization.quantize_dynamic(_CTC[0],{torch.nn.Linear},dtype=torch.qint8)
    return _CTC[0]
def ctc_logprobs(wav,threads=None):
    import torch,soundfile as sf,threads as TH
    torch.set_num_threads(threads or TH.default_threads())
    m=get_ctc_model()
    a,sr=sf.read(wav,dtype='float32'); n=len(a)
    WIN=float(os.environ.get('QURAN_CTC_WIN','40')); HOP=float(os.environ.get('QURAN_CTC_HOP','36')); TRIM=float(os.environ.get('QURAN_CTC_TRIM','2'))   # EXPERIMENT knobs, defaults = the shipped values
    win=int(WIN*sr); hop=int(HOP*sr)
    starts=list(range(0,max(1,n-4*sr),hop)) if n>win else [0]
    parts=[]
    for s in starts:          # one window at a time on every device: batching shifted the posteriors by < 0.001, enough to flip near-ties of the decode on noisy audio (docs/ISSUES.md Round 24)
        seg=a[s:s+win]; x=(seg-seg.mean())/(seg.std()+1e-7)
        try:
            with torch.inference_mode(): lg=torch.log_softmax(m(torch.from_numpy(x)[None].to(_EAGER[0].device)).logits[0],-1).cpu().numpy()
        except Exception as e:
            if _CTC[0] is _EAGER[0]: raise
            log(f'compiled acoustic model failed ({type(e).__name__}: {str(e)[:120]}); falling back to the plain model'); _CTC[0]=m=_EAGER[0]
            with torch.inference_mode(): lg=torch.log_softmax(m(torch.from_numpy(x)[None].to(_EAGER[0].device)).logits[0],-1).cpu().numpy()
        parts.append((s/sr,lg))
    fr=0.02; total=int(np.ceil(n/sr/fr)); full=np.zeros((total,parts[0][1].shape[1]),np.float32)
    for j,(t,lg) in enumerate(parts):
        f0=int(round(t/fr)); f1=f0+len(lg)
        lo=f0 if j==0 else f0+int(TRIM/fr); hi=f1 if j==len(parts)-1 else f1-int(TRIM/fr)
        lo=max(lo,0); hi=min(hi,total); full[lo:hi]=lg[lo-f0:hi-f0]
    return full
def run_v1(src,out_json=None,preview=None):
    import analyze_video as AV,boundary_data as BD,phrases as PH,qjson as QJ,model as MD
    T0=time.time(); name=os.path.basename(src)
    with tempfile.TemporaryDirectory() as td:
        wav=td+'/a.wav'; extract_wav(src,wav); t1=time.time(); log(f"audio extracted ({t1-T0:.1f}s)")
        lp=ctc_logprobs(wav); t2=time.time(); log(f"acoustic model ({t2-t1:.1f}s)")
        an=AV.analyze_core(lp,wav,name); t3=time.time(); log(f"decoding/alignment ({t3-t2:.1f}s)")
        seq=BD.seq_of(an); probs=MD.predict(an,seq) if len(seq) else np.zeros(0)
        ph=PH.segment(seq,probs)
        J=QJ.build(name,an,ph,video_name=name)
    log(f"total {time.time()-T0:.1f}s for {an['dur']:.1f}s of audio; recitation {J['summary']['recitation_percent']}%")
    if out_json: json.dump(J,open(out_json,'w'),ensure_ascii=False,indent=1)
    if preview:
        import render_preview as RP; RP.render(src,out_json,preview); log("preview:",preview)
    return J
def run(src,out_json=None,preview=None,translations=None,sentence_captions=False):
    import pipeline2 as P2
    return P2.run(src,out_json,preview,translations=translations,sentence_captions=sentence_captions)
if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument('input',nargs='?'); ap.add_argument('-o','--output'); ap.add_argument('--preview'); ap.add_argument('--device',default=None,choices=['cpu','gpu'],help='where the models run (default: env QURAN_DEVICE or cpu); gpu falls back to the cpu when no usable CUDA GPU is found'); ap.add_argument('--backend',default=None,choices=['auto','local','modal','remote'],help="which machine runs it (default: env QURAN_BACKEND or auto): auto = cpu mode here, gpu mode on this machine's GPU if it has one, otherwise on Modal; local = here whatever the device; modal = forced on Modal (with --device cpu: CPU mode on Modal's CPU class)"); ap.add_argument('--waqf',default=None,choices=['off','strict'],help="strict = caption boundaries follow the mushaf's stop signs (opt-in; default off: the captions follow the reciter's sound)"); ap.add_argument('--translation',default=None,help='translation source id(s), comma separated, the first is primary (default: env QURAN_TRANSLATION or yusuf_ali; --list-translations shows every source with its copyright status)'); ap.add_argument('--list-translations',action='store_true',help='print the supported translation sources with their status (available / unclear / unavailable) and exit'); ap.add_argument('--force-unverified',action='store_true',help="allow translation sources whose status is 'unavailable' (they need the rights holder's explicit permission): without this flag they are refused"); ap.add_argument('--sentence-captions',action='store_true',help='optional: show the WHOLE sentence of the translation under every caption instead of the piece for exactly its words (longer text; useful where the word order differs from the Arabic: Turkish, Persian, Bengali, Urdu, Hindi)')
    a=ap.parse_args()
    sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'tools')); import translation as TRN
    import backend as BK
    if a.device: os.environ['QURAN_DEVICE']=a.device
    try: want_device=BK.want_device(); BK.want_backend(a.backend)
    except ValueError as e: ap.error(str(e))
    where=BK.decide(want_device,a.backend)[0] if not a.list_translations else 'local'
    if where in ('modal','remote'): os.environ['QURAN_DEVICE']='cpu'          # nothing runs HERE: the device is for Modal's container (if it cannot be reached, this machine's CPU runs the job)
    import device as DEV; DEV.configure()          # before anything imports the engine's passes
    if a.list_translations: TRN.print_listing(); sys.exit(0)
    if not a.input: ap.error('the following arguments are required: input')
    if a.force_unverified: os.environ['QURAN_FORCE_UNVERIFIED']='1'
    try: TRN.ids(a.translation)                                    # refuse a forbidden source BEFORE any audio work
    except TRN.TranslationNotAllowed as e: print('error: '+str(e),file=sys.stderr); sys.exit(2)
    out=a.output or os.path.splitext(a.input)[0]+'.quran.json'
    _d=os.path.dirname(os.path.abspath(out))
    if not (os.path.isdir(_d) and os.access(_d,os.W_OK)): print('error: the folder of the output file does not exist or cannot be written: %s'%_d,file=sys.stderr); sys.exit(5)          # before any work, not after an hour of it
    if a.waqf: os.environ['QURAN_WAQF']=a.waqf
    import memguard as MG,audio_extract as AE
    import pipeline2 as P2_
    def fail(code,message):          # the file at `out` says what happened (never a stale result of an earlier run) - but a result this run has written stays (a preview that failed after it)
        if P2_.WRITTEN[0]==out: return
        try: json.dump(AE.error_json(os.path.basename(a.input),code,message),open(out,'w'),ensure_ascii=False,indent=1)
        except OSError as e: print('error: cannot write %s: %s'%(out,e),file=sys.stderr)
    MG.Watchdog(on_exceed=lambda msg: (sys.stderr.write('error: '+msg+'\n'),sys.stderr.flush(),fail('out_of_memory',msg)),
                hint=lambda: 'If the recording is very long, split it at a pause and process the parts, or use a machine with more memory (tools/memguard.py).').start()          # a process about to run out of memory says so and stops (exit 86) instead of being killed silently by the kernel
    import stage_input as SI,contextlib,atexit          # a recording on a network mount is read once, from a local copy that is removed when this process ends (tools/stage_input.py)
    _stage=contextlib.ExitStack(); atexit.register(_stage.close); src_in,_=_stage.enter_context(SI.staged(a.input,log=log))
    def local_run(): return run(src_in,out,a.preview,translations=a.translation,sentence_captions=a.sentence_captions)
    try: J=BK.route(src_in,out,a.preview,want_device,a.backend,local_run,log=log,translations=a.translation,sentence_captions=a.sentence_captions,waqf=a.waqf,force_unverified=a.force_unverified)
    except BK.BackendUnavailable as e: code='remote_unavailable' if isinstance(e,BK.RemoteUnavailable) else 'modal_unavailable'; print('error: %s: %s (a forced --backend request; run without it to use this machine)'%(code,e),file=sys.stderr); fail(code,str(e)); sys.exit(BK.EXIT_MODAL)
    except MG.AudioTooLong as e: print('error: '+str(e),file=sys.stderr); fail('audio_too_long',str(e)); sys.exit(3)
    except AE.AudioInputError as e:          # an input that is not (usable) audio: a readable error JSON where the result would be, a one-line message, exit code 4
        print('error: %s: %s'%(e.code,e.message),file=sys.stderr); fail(e.code,e.message); sys.exit(4)
    except MemoryError as e: print('error: out of memory: %s'%e,file=sys.stderr); fail('out_of_memory',str(e) or 'out of memory'); sys.exit(MG.EXIT_MEMORY)
    except Exception as e: fail('internal_error','%s: %s'%(type(e).__name__,str(e)[:300])); raise          # (the traceback is for the operator; the consumer reads the error JSON)
    print(out)
