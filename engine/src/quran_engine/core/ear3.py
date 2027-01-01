"""A THIRD ear for the hardest stretches: the phoneme model `uabbas79/quran-phoneme-w2v-bert` (w2v-BERT 2.0, 606 M parameters, MIT, trained with reverberated audio), consulted only where the engine's two ears
(wav2vec2 and the FastConformer, ear2.py) cannot decide a candidate that the text structure already makes likely (tools/repair.pass_L: the words between two recited words of one verse).
Why: the engine's test is a likelihood ratio of the candidate's letters against random Quran letter strings in the same window (z).  On the units that the first two ears score z 0.2 - 2.6 (reverberant hall + loudspeaker +
noise, RT60 2 s) this model scores z 3 - 9 for the TRUE words (measured on 32 words the engine had lost: z >= 2 for 28 of them, the other two ears together for 21); in isolation it separates true from wrong verses best of all models
tried (99.4 % of 1 148 units, no false one: docs/MODEL_SWAP.md).  As a replacement or union of the second ear it lost words on real recordings (round 19b/c: sung held tails read as the next verse), so it is NOT used in the
decode or in the verse nomination; it only confirms and places words whose text is already fixed by their neighbours.
It costs about one second of CPU per second of audio ASKED FOR (a stretch of a few seconds, only for the candidates that fail the first two ears) and 2.4 GB of memory when loaded.
Files (NOT in the repository, like the other models): data/models/w2vbert-quran/{config.json,model.safetensors,vocab.json} from https://huggingface.co/uabbas79/quran-phoneme-w2v-bert (MIT; credit the author and
facebook/w2v-bert-2.0; the training data listed on its card should be checked before a commercial use).  Optional: without the files available() is False and the engine behaves as before.
  available()                        files present and transformers importable
  logprobs(k,wav,t0,t1)              (n x V) log-probabilities in the engine's vocabulary on its 20 ms grid for the audio stretch t0..t1 (seconds; cut to the audio), and the stretch's start in seconds: (lp,a0).  Cached on disk by audio key."""
from quran_engine.places import DATA,WORK
from quran_engine import marks
import os,json,math
import numpy as np
DIR=DATA+'/models/w2vbert-quran'; CACHE=WORK+'/ear3'
SR=16000; FR=0.02; FR3=0.04; WIN_S=30.0; HOP_S=28.0; TRIM_S=1.0
_S={}
def available():
    if os.environ.get('QURAN_EAR3','').lower() in ('off','0','no'): return False          # a deployment without the optional third ear (docs/PORTABILITY.md M): the JSON of a noisy recording may then miss words that only this ear hears
    try:
        import transformers  # noqa: F401
        return all(os.path.exists(f'{DIR}/{f}') for f in ('config.json','model.safetensors','vocab.json'))
    except Exception: return False
def _distinct_positions(module,query,key):
    """the library's relative-key position term (transformers _apply_relative_key_position_encoding) without its frames x frames x 64 table in every layer: the distances are clipped to -left..right, so the product with
    each of the DISTINCT position vectors is computed once and looked up.  The same numbers (checked: identical output), 1.3 - 1.5 x faster on the CPU, a fraction of the memory (Round 25)"""
    import torch
    ql,kl=query.shape[2],key.shape[2]; L=module.left_max_position_embeddings
    per=torch.matmul(query,module.distance_embedding.weight.to(query.dtype).t())
    idx=torch.clamp(torch.arange(kl,device=query.device)[None,:]-torch.arange(ql,device=query.device)[:,None],-L,module.right_max_position_embeddings)+L
    return query,torch.gather(per,3,idx.expand(query.shape[0],query.shape[1],ql,kl))*module.scaling
def _faster_positions():
    try:
        import transformers.models.wav2vec2_bert.modeling_wav2vec2_bert as M
        if hasattr(M,'_apply_relative_key_position_encoding'): M._apply_relative_key_position_encoding=_distinct_positions
    except Exception: pass          # another transformers version: its own code runs
def _model():
    if 'm' not in _S:
        import torch; from quran_engine.core import threads as TH
        from transformers import Wav2Vec2BertForCTC
        torch.set_num_threads(TH.default_threads()); _faster_positions()
        _S['m']=Wav2Vec2BertForCTC.from_pretrained(DIR).eval(); _S['vocab']=json.load(open(DIR+'/vocab.json'))['phonemes']
        dev=_device()
        marks.reached()          # (on a CPU it is loaded in the middle of a recording, which takes seconds)
        if dev!='cpu': _S['m']=_S['m'].to(dev)          # the GPU backend (QURAN_CTC_DEVICE=cuda, tools/modal_engine.py): plain fp32 like the main acoustic model; the default is the CPU
    return _S['m']
def _device():
    """where the model runs: QURAN_EAR3_DEVICE, else the main acoustic model's QURAN_CTC_DEVICE, else 'cpu'.  A CUDA request on a machine without CUDA falls back to the CPU (the optional accelerator never makes the engine fail)"""
    d=os.environ.get('QURAN_EAR3_DEVICE') or os.environ.get('QURAN_CTC_DEVICE') or 'cpu'
    if d!='cpu':
        try:
            import torch
            if d.startswith('cuda') and not torch.cuda.is_available(): return 'cpu'
        except Exception: return 'cpu'
    return d
def _mel_banks():
    """Kaldi mel filterbank: 80 bins over 20 Hz .. Nyquist, 512-point FFT (written out here: torchaudio is not an engine dependency; checked against torchaudio.compliance.kaldi.fbank)"""
    if 'mb' not in _S:
        import torch
        mel=lambda f: 1127.0*torch.log(1.0+f/700.0)
        nb,nfft,low,high=80,512,20.0,SR/2.0; fb=SR/nfft; ml,mh=float(mel(torch.tensor(low))),float(mel(torch.tensor(high))); d=(mh-ml)/(nb+1)
        b=torch.arange(nb).unsqueeze(1); left=ml+b*d; center=ml+(b+1.0)*d; right=ml+(b+2.0)*d
        m=mel(fb*torch.arange(nfft//2)).unsqueeze(0)
        bins=torch.clamp(torch.minimum((m-left)/(center-left),(right-m)/(right-center)),min=0.0)
        _S['mb']=torch.nn.functional.pad(bins,(0,1))
    return _S['mb']
def features(x):
    """the model card's features: Kaldi fbank (80 bins, 25 ms / 10 ms, povey window, pre-emphasis 0.97, no dither, int16 scale), per-bin mean / variance normalisation (variance floored at its median), two frames stacked"""
    import torch
    w=torch.as_tensor(np.ascontiguousarray(x,dtype=np.float32))*32768.0; n=len(w)
    if n<400: return None
    m=1+(n-400)//160; st=torch.as_strided(w,(m,400),(160,1))
    st=st-st.mean(1,keepdim=True); off=torch.nn.functional.pad(st.unsqueeze(0),(1,0),mode='replicate').squeeze(0); st=st-0.97*off[:,:-1]
    st=st*torch.hann_window(400,periodic=False).pow(0.85); st=torch.nn.functional.pad(st,(0,112))
    pw=torch.fft.rfft(st).abs().pow(2); f=torch.log(torch.clamp(pw@_mel_banks().T,min=1.1920928955078125e-07))
    var=f.var(0,keepdim=True,unbiased=True); var=var.clamp(min=float(var.median())); f=(f-f.mean(0,keepdim=True))/torch.sqrt(var+1e-7)
    T=len(f); T+=T%2; feats=torch.ones(1,T,80); mask=torch.zeros(1,T,dtype=torch.long); feats[0,:len(f)]=f; mask[0,:len(f)]=1
    return feats.reshape(1,T//2,160),mask[:,1::2]
_EQ={'ء':'ءأإؤئٲ','أ':'أا','إ':'إا','آ':'آا','ٱ':'ٱا','ا':'ا','ى':'ىيا','ي':'يئى','ئ':'ئيء','ؤ':'ؤوء','و':'وؤ','ه':'هة','ة':'ةهت','ت':'تة'}
def _to_engine(lp):
    """(T, 43 phonemes) log-probs -> (2T, engine vocabulary): every engine LETTER gets the log-sum of the phoneme tokens that count as it, blank = blank + the short-vowel marks (the engine never scores marks), 40 ms frames twice onto the 20 ms grid"""
    import torch; from quran_engine.core import ctcdec as C
    v=_S['vocab']; EV=C.VOCAB; out=torch.full((lp.shape[0],len(EV)),-30.0); lse=torch.logsumexp
    out[:,0]=lse(lp[:,[0]+[i for c,i in v.items() if c in 'َُِـڇؙ۪ۜ']],-1)
    extra={'و':'ۥ','ي':'ۦ','م':'۾','ن':'ں'}
    for ch,i in EV.items():
        if len(ch)!=1 or ch in '-|': continue
        if not ('ء'<=ch<='ي' or ch in 'ٱ'): continue
        tg=[v[c] for c in _EQ.get(ch,ch) if c in v]+([v[c] for c in extra.get(ch,'') if c in v])
        if tg: out[:,i]=lse(lp[:,tg],-1)
    return out.repeat_interleave(2,0).numpy().astype(np.float32)
def _read(x):
    """posteriors of a stretch of audio (any length: 30 s windows, 28 s hop, 1 s trimmed at the seams)"""
    import torch
    m=_model(); n=len(x); w=int(WIN_S*SR); starts=list(range(0,max(1,n-4*SR),int(HOP_S*SR))) if n>w else [0]
    if n>w and starts[-1]+w<n: starts.append(n-w)
    parts=[]
    for s in starts:
        f=features(x[s:s+w])
        if f is None: parts.append((s/SR,None)); continue
        dev=_device()
        with torch.inference_mode(): lg=m(input_features=f[0].to(dev),attention_mask=f[1].to(dev)).logits
        parts.append((s/SR,torch.log_softmax(lg[0].float(),-1).cpu().numpy())); marks.reached()
    total=int(math.ceil(n/SR/FR3)); V=next(p for _,p in parts if p is not None).shape[1]; full=np.full((total,V),np.nan,np.float32)
    for j,(t,lp) in enumerate(parts):
        if lp is None: continue
        f0=int(round(t/FR3)); f1=f0+len(lp); lo=f0 if j==0 else f0+int(TRIM_S/FR3); hi=f1 if j==len(parts)-1 else f1-int(TRIM_S/FR3); lo=max(lo,0); hi=min(hi,total)
        if hi>lo: full[lo:hi]=lp[lo-f0:hi-f0][:hi-lo]
    full=np.where(np.isnan(full),np.float32(math.log(1.0/V)),full)
    return _to_engine(torch.from_numpy(full))
def _tag():
    """identity of the model files (size of the weights): the cache never serves posteriors of another model"""
    if 'tag' not in _S:
        try: _S['tag']=str(os.path.getsize(DIR+'/model.safetensors')//1000000)
        except Exception: _S['tag']='x'
    return _S['tag']
def release():
    """give the 2.4 GB of the model back (a persistent worker keeps its memory otherwise): the next stretch asked for loads it again"""
    _S.pop('m',None)
    import gc; gc.collect()
    try:
        import torch
        if torch.cuda.is_available(): torch.cuda.empty_cache()
    except Exception: pass
@marks.failures_told()
def logprobs(k,wav,t0,t1):
    """(lp, a0): the engine-vocabulary posteriors of the stretch [t0-MARGIN, t1+MARGIN] (cut to the audio) and the time a0 (s) of its first 20 ms frame; cached under work/ear3 by audio key, stretch and model.  A first run
    and a replay give identical numbers (the array is rounded to float16 before it is returned, as ear2 does); an unwritable or corrupt cache costs the recomputation, never the result"""
    import soundfile as sf
    MARGIN=1.0; a0=max(0.0,round(t0-MARGIN,1)); a1=round(t1+MARGIN,1); f=f'{CACHE}/{k}_{_tag()}_{a0:.1f}_{a1:.1f}.npy'
    try:
        if os.path.exists(f): return np.load(f).astype(np.float32),a0
    except Exception: pass
    from quran_engine.core import analyze_video as AV
    seg,sr=AV.read_window(wav,a0,a1,mono=True); assert sr==SR          # (the window, not a read of the whole recording for every window)
    if len(seg)<int(0.5*SR): return None,a0
    lp=_read(seg).astype(np.float16)
    try:
        os.makedirs(CACHE,exist_ok=True); tmp=f'{f}.{os.getpid()}.tmp.npy'; np.save(tmp,lp); os.replace(tmp,f)
    except Exception: pass
    return lp.astype(np.float32),a0
