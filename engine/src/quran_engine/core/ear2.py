"""A second ear: the letter posteriors of a SECOND, differently built acoustic model, in the engine's own vocabulary, so that every likelihood test of the engine (probe / ctcll z) can ask both models.
Why: the engine's acoustic model (wav2vec2 large XLSR-53, 20 ms frames) is nearly deaf on some sound - a loud, reverberant, melismatic hall recitation scores z 2-3 for verses that are really there - and no front-end
change (dereverberation, denoising, window length, averaging of the variants) moved that (measured on every verse of the QAB recording 'luhaidan-haqqah').  A model with another architecture and other training data
(FastConformer 109 M, 40 ms frames, onnx int8, ~0.08 x real time) is deaf on OTHER stretches: on the same recording it scores z 6.2 / 6.4 for the two verses the engine scores 2.2 / 3.0.  The rule z = max(z_first, z_second - 1) (each is a likelihood ratio against random Quran letters of the same length in the same window) accepts 98.7 % of 393 true verses at z >= 4 against 96.7 % for the
engine alone with the same 8 false acceptances among 4 716 wrong verses of the same length (16 real recordings); the average of the two is worse (the nulls are correlated).
Model: mrmuminov/quran-fastconformer-ctc-ar (CC-BY-4.0, derived from NVIDIA FastConformer, CC-BY-4.0: credit NVIDIA and the author); files in data/models/fc-quran-ctc/ (onnx/model_int8.onnx, onnx/fb.bin, vocab.json; see
docs/SETUP).  Optional: without the files available() is False and the engine behaves exactly as with one ear.
  available()             the model files are present (and onnxruntime imports)
  logprobs(k,wav,n20)     (n20 x V engine vocabulary) log-probabilities on the engine's 20 ms grid (each 40 ms frame twice: CTC merges repeats), cached on disk by audio key k
  (the engine's tests combine the two ears as z = max(z_first, z_second - EAR2_PEN): analysis2._zx, spot_prior, repair.pass_G)"""
from quran_engine.places import DATA,WORK
from quran_engine import marks
import os,json,sys
import numpy as np
DIR=DATA+'/models/fc-quran-ctc'; CACHE=WORK+'/ear2p'
SHIFT_FRAMES=3
SR=16000; WIN_S=30.0; HOP_S=28.0; TRIM_S=1.0; FR2=0.04; FR=0.02
_S={}; _MAP=[None]
def available():
    try:
        import onnxruntime  # noqa: F401
        return all(os.path.exists(f'{DIR}/{f}') for f in ('onnx/model_int8.onnx','onnx/fb.bin','vocab.json'))
    except Exception: return False
def want_gpu():
    """the GPU path of this ear is asked for (QURAN_EAR2_DEVICE=cuda, tools/device.py) AND its float32 file is there (tools/export_ear2_fp32.py)"""
    return os.environ.get('QURAN_EAR2_DEVICE','cpu').startswith('cuda') and os.path.exists(DIR+'/onnx/model_fp32.onnx')
def variant():
    """which arithmetic the posteriors / texts of this process come from ('' = the int8 CPU model): part of every cache name"""
    return '_fp32' if _session() is not None and _S.get('gpu') else ''
def _session():
    if 's' not in _S:
        import onnxruntime as ort,torch
        o=ort.SessionOptions(); o.intra_op_num_threads=1; o.log_severity_level=3          # ONE thread per call: the arithmetic (and so the text) does not depend on the machine's cores; parallelism comes from reading windows side by side
        o.add_session_config_entry('session.x64quantprecision','1')          # exact int8 arithmetic on CPUs without VNNI (no saturation): the same posteriors on every machine (analyze_video.py, docs/ISSUES.md Round 22)
        _S['gpu']=False
        if want_gpu():
            try:
                if hasattr(ort,'preload_dlls'): ort.preload_dlls()          # the CUDA libraries that came with torch
                s=ort.InferenceSession(DIR+'/onnx/model_fp32.onnx',o,providers=['CUDAExecutionProvider','CPUExecutionProvider'])
                if 'CUDAExecutionProvider' in s.get_providers(): _S['s']=s; _S['gpu']=True
            except Exception as e: print(f'second ear: no GPU session ({type(e).__name__}: {str(e)[:120]}); using the int8 CPU model',file=sys.stderr)
        if 's' not in _S: _S['s']=ort.InferenceSession(DIR+'/onnx/model_int8.onnx',o,providers=['CPUExecutionProvider'])
        _S['fb']=torch.from_numpy(np.fromfile(DIR+'/onnx/fb.bin',dtype=np.float32).reshape(80,257))
    return _S['s']
def _workers():
    """windows read at once on a CPU: two per thread of the engine (tools/threads.py: one thread per physical core; a container reports its HOST's CPU count, so that is not asked), QURAN_EAR2_PARALLEL overrides, at most 8 (each holds its own activations, about 0.2 GB)"""
    v=os.environ.get('QURAN_EAR2_PARALLEL')
    from quran_engine.core import threads as TH
    return max(1,int(v)) if v and v.isdigit() else min(8,2*TH.default_threads())
def _feats(x):
    """NeMo AudioToMelSpectrogramPreprocessor of the model's config: preemphasis 0.97, 25 ms Hann / 10 ms hop / 512 FFT, 80 mel bins (fb.bin), log(x + 2^-24), per-feature normalisation"""
    import torch
    x=torch.from_numpy(np.ascontiguousarray(x,dtype=np.float32)); x=torch.cat([x[:1],x[1:]-0.97*x[:-1]])
    S=torch.stft(x,512,160,400,torch.hann_window(400,periodic=False),center=True,pad_mode='constant',return_complex=True)
    mel=torch.log(_S['fb']@S.abs().pow(2)+2.0**-24); return ((mel-mel.mean(1,keepdim=True))/(mel.std(1,keepdim=True)+1e-5)).numpy()
def _vocab_map():
    """engine vocabulary id -> the model's id (same character; 'آ' = 'ا' + madda; the word separator = the space; blank = blank); -1 = absent"""
    if _MAP[0] is None:
        from quran_engine.core import ctcdec as C
        V=json.load(open(DIR+'/vocab.json')); c2i={c:i for i,c in enumerate(V)}; blank=len(V); m=np.full(len(C.VOCAB),-1,np.int64)
        for ch,i in C.VOCAB.items():
            if i==C.BLANK: m[i]=blank
            elif ch=='|': m[i]=c2i[' ']
            elif len(ch)==1: m[i]=c2i.get('ا' if ch=='آ' else ch,-1)
        _MAP[0]=m
    return _MAP[0]
def _raw(wav):
    import soundfile as sf
    sess=_session(); x,sr=sf.read(wav,dtype='float32'); x=x if x.ndim==1 else x.mean(1); assert sr==SR
    n=len(x); win=int(WIN_S*SR); starts=list(range(0,max(1,n-4*SR),int(HOP_S*SR))) if n>win else [0]; parts=[]
    if n>win and starts[-1]+win<n: starts.append(n-win)          # the last window must reach the end of the audio (else its last 2 s stay blank)
    def one(a,s_):
        f=_feats(x[a:a+win])[None].astype(np.float32); return (a/SR,s_.run(None,{'features':f,'lengths':np.array([f.shape[2]],np.int64)})[0][0])
    par=min(_workers(),len(starts))
    if par>1 and not _S.get('gpu'):          # several windows at once, one thread each: the same posteriors (checked window by window), about 1.7 x faster on 2 physical cores
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(par) as ex:
            try:
                for part in ex.map(lambda a:one(a,sess),starts): parts.append(part); marks.reached()
            except BaseException: ex.shutdown(cancel_futures=True); raise          # (stopped at a mark: the windows nobody began are not read any more)
    else:
        for a in starts: parts.append(one(a,sess)); marks.reached()
    total=int(np.ceil(n/SR/FR2)); V=parts[0][1].shape[1]; full=np.full((total,V),-30.0,np.float32); full[:,V-1]=0.0
    for j,(t,lp) in enumerate(parts):
        f0=int(round(t/FR2)); f1=f0+len(lp); lo=f0 if j==0 else f0+int(TRIM_S/FR2); hi=f1 if j==len(parts)-1 else f1-int(TRIM_S/FR2); lo=max(lo,0); hi=min(hi,total)
        if hi>lo: full[lo:hi]=lp[lo-f0:hi-f0][:hi-lo]
    return full

_VL=[]
def _vocab_list():
    if not _VL: _VL.append(json.load(open(DIR+'/vocab.json')))
    return _VL[0]
import re as _re
_K_YA=_re.compile('(\u0650\u0651?|\u0651\u0650)\u0649')
_DAG_END=_re.compile('\u0649([\u064b-\u065f]*)\u0670[\u064b-\u065f]*$'); _DAG_MID=_re.compile('\u0649([\u064b-\u065f]*)\u0670(?=[^\u064b-\u065f])')
def engine_spelling(text):
    """the second model writes the Uthmani rasm; the engine's passes compare LETTERS with the Quran letter stream, which follows the simple (imla'i) spelling that Whisper writes.  Rules (measured on the 77 429 Quran words: words whose letters equal the stream's 82.5 % -> 95.9 %): wasla alef -> alef; tatweel and the small waw / ya marks dropped; alef maqsura after a kasra -> ya ('fi', 'bihi'); alef maqsura + dagger alef (+ marks) at the end of a word -> alef maqsura, inside a word -> alef; waw + dagger alef and a lone dagger alef -> alef; then hamza-alef -> alef madda (after the dagger rules, so that the result is a fixed point).  Idempotent (the unit cache keeps the model's text with only the wasla rule applied)."""
    out=[]
    for w in text.split():
        w=w.replace('\u0671','\u0627').replace('\u0640','')
        w=_re.sub('[\u06e5\u06e6]','',w)
        w=_K_YA.sub(lambda m:m.group(0)[:-1]+'\u064a',w)
        w=_DAG_END.sub(lambda m:'\u0649'+m.group(1),w); w=_DAG_MID.sub(lambda m:'\u0627'+m.group(1),w)
        w=w.replace('\u0648\u0670','\u0627').replace('\u0670','\u0627')
        w=w.replace('\u0621\u064e\u0627','\u0622')
        out.append(w)
    return ' '.join(out)
@marks.failures_told()
def read_text(seg):
    """the second model's own transcript (greedy CTC, Uthmani spelling with the wasla alef written as alef) of ONE short audio stretch (<= 30 s, 16 kHz float32): it reads the short units that Whisper would otherwise be asked about (repair.unit_text)"""
    sess=_session(); f=_feats(np.asarray(seg,np.float32))[None].astype(np.float32)
    raw=sess.run(None,{'features':f,'lengths':np.array([f.shape[2]],np.int64)})[0][0]; marks.reached(); V=_vocab_list(); blank=len(V); out=[]; prev=-1
    for i in raw.argmax(1):
        if i!=prev and i!=blank: out.append(V[i])
        prev=i
    return ' '.join(''.join(out).replace('\u0671','\u0627').split())
@marks.failures_told()
def logprobs(k,wav,n20):
    """engine-vocabulary log-probabilities on the 20 ms grid, n20 frames; cached by audio key"""
    f=f'{CACHE}/{k}{variant()}.npy'
    if os.path.exists(f):
        try:
            a=np.load(f).astype(np.float32)
            if len(a)==n20: return a
        except Exception: pass
    raw=_raw(wav); m=_vocab_map(); lp=np.full((len(raw),len(m)),-30.0,np.float32)
    for i,j in enumerate(m):
        if j>=0: lp[:,i]=raw[:,j]
    lp=np.repeat(lp,2,axis=0)
    lp=np.concatenate([lp[SHIFT_FRAMES:],np.repeat(lp[-1:],SHIFT_FRAMES,axis=0)])          # the model's letters come out SHIFT_FRAMES (20 ms) later than the engine's: word starts spotted on it were +0.06 s (median, 58 words) / +0.10 s (21 words) late
    if len(lp)<n20: lp=np.concatenate([lp,np.repeat(lp[-1:],n20-len(lp),axis=0)])
    lp=lp[:n20].astype(np.float16)          # what the cache holds is what every run uses (a first run and a replay are identical)
    try: os.makedirs(CACHE,exist_ok=True); tmp=f'{f}.{os.getpid()}.tmp.npy'; np.save(tmp,lp); os.replace(tmp,f)
    except Exception: pass
    return lp.astype(np.float32)
