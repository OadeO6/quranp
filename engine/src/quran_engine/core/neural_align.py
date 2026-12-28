"""NEURAL WORD ALIGNMENT as a second, independent reading of every translation token (round 13).  The EM lexicon (tools/sahih_split2.py build) learns from 6 236 verse pairs: where a translator paraphrases, reorders (head-final languages
put the verb last) or uses a rare word, it has little to go on.  A multilingual encoder (SimAlign, Jalili Sabet et al. 2020: the contextual embeddings of one layer of XLM-R / mBERT / LaBSE, cosine between the Arabic words and the translation's
tokens) needs no training on this book and no word-by-word glosses; it is used the way tools/pivot.py is: an affinity matrix tokens x Arabic words, added to the lexicon's.  Nothing is generated or translated: the encoder only compares the
words of two published texts; it is run OFFLINE (here) and what the engine reads at run time is a small file per source, data/align/<id>.npz (no model, no torch in the product).
  build:   python tools/neural_align.py build <id> [--model xlm-roberta-base] [--layer 8] [--limit N] [--out PATH]      cosine matrices for all 6 236 verses  (~ minutes on 4 cores)
  use:     tools/sahih_split2.py `_affinity` adds   NEURAL_W * log((p + 0.02) / (0.02 + 1/n))   with p = sqrt(softmax_over_words * softmax_over_tokens)(cos / TAU), clipped like the pivot channel
env: QURAN_NEURAL=0/1/all (default 1: sources without word glosses, when the file exists), QURAN_NEURAL_W, QURAN_NEURAL_TAU"""
import os,sys,json,unicodedata,functools,math
import numpy as np
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
MODEL=os.environ.get('QURAN_NEURAL_MODEL','xlm-roberta-base'); LAYER=int(os.environ.get('QURAN_NEURAL_LAYER','8'))
ONLY=os.environ.get('QURAN_NEURAL_ONLY')=='1'          # ONLY: the experiment that replaces the lexicon by this channel (how good is it alone?)
W=float(os.environ.get('QURAN_NEURAL_W','1.0')); TAU=float(os.environ.get('QURAN_NEURAL_TAU','0.07')); CLIP=(-1.5,3.0)
def path(tid,model=None,layer=None):
    m=(model or MODEL).split('/')[-1]; return f'{ROOT}/data/align/{tid}__{m}_L{layer if layer is not None else LAYER}.npz'
def arabic_plain(u):
    """the letters of a Quran word without the vowel and recitation marks (the encoders know ordinary Arabic spelling): wasla alef -> alef, marks and tatweel dropped"""
    u=u.replace('ٱ','ا').replace('ـ','')
    return ''.join(c for c in unicodedata.normalize('NFC',u) if unicodedata.category(c)[0] in 'L' or c=="'")
# ---- encoding (offline) -------------------------------------------------------------------------------------------------------------
_M={}
def _model(name):
    if name not in _M:
        import torch; from transformers import AutoTokenizer,AutoModel
        torch.set_num_threads(int(os.environ.get('QURAN_THREADS','4'))); tok=AutoTokenizer.from_pretrained(name); mod=AutoModel.from_pretrained(name,output_hidden_states=True).eval(); _M[name]=(tok,mod)
    return _M[name]
MAXLEN=510          # subwords of one sequence without the two specials (XLM-R / mBERT: 512 positions)
def _windows(pieces,maxlen=MAXLEN):
    """word index ranges [lo,hi) whose subwords fit one sequence; a sentence longer than that (2:282 in Persian) is read in windows that overlap by half, and each word takes its vector from the window in which it is most central"""
    n=len(pieces); size=[len(p) for p in pieces]
    if sum(size)<=maxlen: return [(0,n)]
    out=[]; lo=0
    while True:
        hi=lo; tot=0
        while hi<n and (tot+size[hi]<=maxlen or hi==lo): tot+=size[hi]; hi+=1
        out.append((lo,hi))
        if hi>=n: return out
        half=0; nx=hi
        while nx>lo+1 and half+size[nx-1]<=maxlen//2: nx-=1; half+=size[nx]
        lo=nx
def embed(batch_words,name=None,layer=None,layers=None):
    """batch_words: [[word, ...], ...] -> [array (n_words x dim)] : the mean of the layer's vectors of each word's subwords (each word is tokenised alone, as SimAlign does).  layers=[..] -> {layer: [array ...]} from ONE forward pass"""
    import torch
    name=name or MODEL; want=list(layers) if layers else [LAYER if layer is None else layer]; tok,mod=_model(name); ids=[];maps=[];owner=[]
    for k,words in enumerate(batch_words):
        pieces=[(tok(w,add_special_tokens=False)['input_ids'] or [tok.unk_token_id])[:MAXLEN] for w in words]
        for lo,hi in _windows(pieces):
            seq=[tok.cls_token_id]; m=[-1]
            for i in range(lo,hi): seq+=pieces[i]; m+=[i]*len(pieces[i])
            seq.append(tok.sep_token_id); m.append(-1); ids.append(seq); maps.append(m); owner.append((k,lo,hi))
    L=max(len(s) for s in ids); X=torch.full((len(ids),L),tok.pad_token_id); A=torch.zeros((len(ids),L),dtype=torch.long)
    for k,s in enumerate(ids): X[k,:len(s)]=torch.tensor(s); A[k,:len(s)]=1
    with torch.inference_mode(): HS=mod(input_ids=X,attention_mask=A).hidden_states
    res={}
    for ly in want:
        out=[None]*len(batch_words); best=[{} for _ in batch_words]
        for q,(k,lo,hi) in enumerate(owner):
            h=HS[ly][q,:len(maps[q])].numpy(); m=np.array(maps[q])
            if out[k] is None: out[k]=np.zeros((len(batch_words[k]),h.shape[1]),dtype=np.float32)
            for i in range(lo,hi):
                central=min(i-lo,hi-1-i) if (lo>0 or hi<len(batch_words[k])) else 0
                if central>=best[k].get(i,-1): out[k][i]=h[m==i].mean(axis=0); best[k][i]=central
        res[ly]=out
    return res if layers else res[want[0]]
def _unit(v): return v/np.maximum(np.linalg.norm(v,axis=1,keepdims=True),1e-9)
def build(tid,model=None,layer=None,limit=None,out=None,batch=24,layers=None):
    """cosine matrices (tokens x Arabic words) of every verse of a source -> npz  {'s:a': float16 array}; layers=[..] writes one file per layer from the same forward passes"""
    import translation as TRN,time
    from qtext import Q
    from sahih_split import etoks
    model=model or MODEL; want=list(layers) if layers else [LAYER if layer is None else layer]; tr=TRN.get(tid); keys=tr.verse_keys()[:limit]; res={ly:{} for ly in want}; t0=time.time()
    keys=sorted(keys,key=lambda k:len(tr.text(*k).split())+len(Q[str(k[0])]['verses'][k[1]-1]['words']))          # similar lengths in one batch: no padding to the longest verse
    for b in range(0,len(keys),batch):
        ks=keys[b:b+batch]
        ar=[[arabic_plain(w['u']) or 'ا' for w in Q[str(s)]['verses'][a-1]['words']] for s,a in ks]
        tg=[[t for t in etoks(tr.text(s,a))] for s,a in ks]
        ea=embed(ar,model,layers=want); et=embed(tg,model,layers=want)
        for ly in want:
            for (s,a),x,y in zip(ks,ea[ly],et[ly]): res[ly][f'{s}:{a}']=(_unit(y)@_unit(x).T).astype(np.float16)
        if (b//batch)%10==0: print(f'  {tid}: {b+len(ks)}/{len(keys)}  {time.time()-t0:.0f}s',file=sys.stderr,flush=True)
    outs=[]
    for ly in want:
        p=(out if (out and len(want)==1) else path(tid,model,ly)); os.makedirs(os.path.dirname(p),exist_ok=True); np.savez_compressed(p,**res[ly]); outs.append(p); print('wrote',p,len(res[ly]),'verses',file=sys.stderr)
    return outs
# ---- use (run time: numpy only) ---------------------------------------------------------------------------------------------------
@functools.lru_cache(maxsize=None)
def _load(tid):
    p=path(tid)
    return np.load(p) if os.path.exists(p) else None          # an open NpzFile: a verse's matrix is read when it is asked for
@functools.lru_cache(maxsize=None)
def has_glosses(tid):
    """is the lexicon of this source supervised by word-by-word glosses (English corpus glosses, data/glosses/<lang>.json)? checked on two long verses"""
    import translation as TRN
    from qtext import Q
    PF=TRN.get(tid).profile
    return any(any(x for x in (PF.glosses(s,a,len(Q[str(s)]['verses'][a-1]['words'])) or [])) for s,a in ((2,255),(18,1)))
def valid(tid):
    """the neural file of this source exists and holds, for EVERY verse, a matrix of the shape (tokens, Arabic words) of the current text"""
    from qtext import Q
    from sahih_split import etoks
    import translation as TRN
    if not os.path.exists(path(tid)): return False
    z=np.load(path(tid)); tr=TRN.get(tid)
    return all(f'{s}:{a}' in z.files and z[f'{s}:{a}'].shape==(len(etoks(tr.text(s,a))),len(Q[str(s)]['verses'][a-1]['words'])) for s,a in tr.verse_keys())
def available(tid):
    """the channel is read for the sources whose lexicon has NO word-gloss supervision (it learns from the verse text alone: there a second reading adds evidence; with glosses it did not help against the editors' gold).  Never for the
    default source (its alignment defines the break model's features and the pivot spans: it never changes).  Experiments: QURAN_NEURAL=all reads it for every non-default source, QURAN_NEURAL_DEFAULT=1 also for the default one, QURAN_NEURAL=0 never."""
    import translation as TRN
    t=tid or TRN.DEFAULT; mode=os.environ.get('QURAN_NEURAL','1')
    if mode=='0' or not os.path.exists(path(t)): return False
    if t==TRN.DEFAULT: return os.environ.get('QURAN_NEURAL_DEFAULT')=='1'
    return mode=='all' or not has_glosses(t)
def transform(sim,tau=None):
    """(M x n) cosine -> affinity like the pivot channel: p = sqrt(softmax over the Arabic words x softmax over the tokens), log((p+0.02)/(0.02+1/n)), clipped"""
    tau=TAU if tau is None else tau; sim=sim.astype(np.float64); M,n=sim.shape
    e=np.exp((sim-sim.max())/tau); pr=e/e.sum(axis=1,keepdims=True); pc=e/e.sum(axis=0,keepdims=True)
    p=np.sqrt(pr*pc); return np.clip(np.log((p+0.02)/(0.02+1.0/n)),*CLIP)
_WARNED=set()
def affinity(s,a,tid,M,n):
    """(M x n) neural affinity of the M tokens of verse (s,a) of source tid to its n Arabic words, or None (channel off / no file / shape mismatch)"""
    if not available(tid): return None
    d=_load(tid or 'sahih_international'); k_=f'{s}:{a}'; sim=d[k_] if d is not None and k_ in d.files else None
    if sim is None or sim.shape!=(M,n):
        if tid not in _WARNED: _WARNED.add(tid); print(f"neural_align: the alignment file of '{tid}' does not match its text (verse {s}:{a}): channel skipped there; python tools/check_data.py {tid}",file=sys.stderr)
        return None
    return transform(sim)
def group_affinity(verses,tokens,model=None,layer=None):
    """OFFLINE (needs the model): the neural affinity (M x total words) of the `tokens` of ONE sentence that a source gives for several consecutive verses (a verse bridge, tools/bridges.py) against the concatenated Arabic words of the verses;
    the softmax of `transform` runs over the words of ALL the verses, which is what decides the verse boundary"""
    from qtext import Q
    ar=[[arabic_plain(w['u']) or 'ا' for w in Q[str(s)]['verses'][a-1]['words']] for s,a in verses]
    ea=embed(ar,model,layer); et=embed([list(tokens)],model,layer)[0]
    sim=np.concatenate([_unit(et)@_unit(x).T for x in ea],axis=1)
    return transform(sim)
if __name__=='__main__':
    a=sys.argv[1:]
    if a and a[0]=='build':
        def opt(k,dflt=None): return a[a.index(k)+1] if k in a else dflt
        build(a[1],opt('--model'),int(opt('--layer',LAYER)),int(opt('--limit')) if opt('--limit') else None,opt('--out'),layers=[int(x) for x in opt('--layers').split(',')] if opt('--layers') else None)
    else: print(__doc__)
