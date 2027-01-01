"""Whisper as a SCORER (teacher forcing), not a decoder.  For a short stretch of audio and a list of CANDIDATE texts it returns log P(text | audio) under the Quran Whisper model:
the candidate's tokens are fed to the decoder and the per-token probabilities are read (ctranslate2 Whisper.align -> text_token_probs; the SUM of token log-probs is invariant to the subword split).
A decoder (transcribe) is unreliable on 0.3-2 s fragments (it garbles, or hears nothing), but a SCORER can still say which of several given hypotheses the sound supports: hypothesis testing, with a null
(random Quran word strings of the same length) as the yardstick - the same relative-evidence principle as the CTC z-scores, from an INDEPENDENT model.
 score(audio, texts) -> [(sum_logp, n_tokens), ...]       rel(audio, text, nulls) -> (z, delta_to_null_mean, logp)"""
import os,sys,numpy as np
from quran_engine import marks
_TK=[None]
def _model():
    from quran_engine.core import analyze_video as AV
    return AV.whisper_model()
def _tokenizer(m):
    if _TK[0] is None:
        from faster_whisper.tokenizer import Tokenizer
        _TK[0]=Tokenizer(m.hf_tokenizer,m.model.is_multilingual,task='transcribe',language='ar')
    return _TK[0]
@marks.failures_told()
def score(audio,texts,m=None,ctx=''):
    """audio: float32 mono 16 kHz (the stretch; <= 30 s).  texts: list of strings (diacritized Arabic, Imlaei script).  ctx: text that is ALREADY in the audio (the words before the candidate): it is
    fed to the decoder first and only the tokens AFTER it are scored (the probability of the candidate given what was recited).  Returns [(sum_logp, n_tokens)] of the candidate tokens"""
    from faster_whisper.audio import pad_or_trim
    m=m or _model(); tk=_tokenizer(m)
    feats=m.feature_extractor(audio); nfr=min(feats.shape[-1],m.feature_extractor.nb_max_frames)//m.input_stride
    enc=m.encode(pad_or_trim(feats))        # (on a GPU the encoder output stays on the device: it is only copied to the host for the optional batched path)
    start=list(tk.sot_sequence)+[tk.no_timestamps]
    ct=list(tk.encode(' '+ctx.strip())) if ctx.strip() else []
    toks=[list(tk.encode(' '+t.strip())) for t in texts]
    out=[(0.0,0)]*len(texts); idx=[i for i,tt in enumerate(toks) if tt]
    B=int(os.environ.get('QURAN_WSCORE_BATCH','1'))
    for j in range(0,len(idx),B):                         # ONE decoder pass per batch of candidates (ctranslate2 Whisper.align takes a list of token sequences)
        sel=idx[j:j+B]
        import ctranslate2 as _c2
        e_=_c2.StorageView.from_array(np.repeat(np.asarray(np.array(enc.to_device(_c2.Device.cpu) if hasattr(enc,'to_device') else enc)),len(sel),axis=0)) if len(sel)>1 else enc      # the encoder output is shared: replicate it along the batch axis (batched path only, default batch is 1)
        rs=m.model.align(e_,start,[ct+toks[i] for i in sel],nfr,median_filter_width=7)
        for i,r in zip(sel,rs):
            p_=np.asarray(r.text_token_probs,dtype=np.float64)[len(ct):len(ct)+len(toks[i])]; out[i]=(float(np.log(np.clip(p_,1e-9,1.0)).sum()),len(p_))
    return out
def random_nulls(nwords,n=24,seed=7):
    """n random strings of nwords consecutive Quran words (Imlaei text) from random places: the null hypotheses"""
    from quran_engine.core import qtext
    rng=np.random.RandomState(seed); allw=[w['im'] for su in qtext.Q.values() for v in su['verses'] for w in v['words']]; out=[]
    for _ in range(n):
        i=rng.randint(0,len(allw)-nwords); out.append(' '.join(allw[i:i+nwords]))
    return out
_BYLEN={}
def length_matched_nulls(nletters,n=40,seed=7,exclude=None):
    """n random single Quran words with the SAME letter count as the candidate (the scorer prefers short common words, so a fair null must match the length: the same rule as the decoys of tools/edge_calib.py)"""
    from quran_engine.core import qtext,probe as PB
    if not _BYLEN:
        for g in range(len(qtext.WORDS)):
            if qtext.WORDS[g][0]>0: _BYLEN.setdefault(len(PB.word_letters(g)),[]).append(g)
    pool=_BYLEN.get(nletters) or _BYLEN.get(min(_BYLEN,key=lambda x:abs(x-nletters)))
    rng=np.random.RandomState(seed); out=[]
    for i in rng.choice(len(pool),size=min(n,len(pool)),replace=False):
        g=pool[int(i)]
        if g==exclude: continue
        s_,a_,i_=qtext.WORDS[g]; out.append(qtext.Q[str(s_)]['verses'][a_-1]['words'][i_-1]['im'])
    return out
def length_matched_nulls_seq(letter_counts,n=40,seed=7,exclude=()):
    """n random WORD SEQUENCES (len(letter_counts) words each, every position length-matched to the candidate word at that position): the null for a multi-word candidate"""
    cols=[length_matched_nulls(c,n,seed=seed*31+i,exclude=(exclude[i] if i<len(exclude) else None)) for i,c in enumerate(letter_counts)]
    m_=min(len(c) for c in cols); return [' '.join(c[j] for c in cols) for j in range(m_)]
def rel(audio,text,nulls,m=None,ctx=''):
    """z of the candidate's log-likelihood against the null texts' (random Quran strings of about the same length): (z, logp_cand - mean(null), logp_cand)"""
    sc=score(audio,[text]+list(nulls),m,ctx); c=sc[0][0]; nv=np.array([s[0] for s in sc[1:]]); sd=max(nv.std(),0.5)
    return float((c-nv.mean())/sd),float(c-nv.mean()),c
