"""tests/test_speed_paths.py - the faster paths of Round 25 give what the paths they replace gave (docs/ISSUES.md Round 25).
  1. ctcll.ll_batch (numba, CPU) == torch's ctc_loss with zero_infinity: random windows, repeated letters, empty and impossible sequences; null_stats from its cache == computed afresh
  2. who reads what: the units are read by the SECOND model (Whisper only without its files or when it fails), pass_Q's complete reading too, every other window stays Whisper's; cache entries of the
     earlier code ('fc:' keys) are reused
  3. the second model's whole-file windows read side by side == one after the other (needs its files; skipped without them)
usage: python tests/test_speed_paths.py      (1 and 2 load no model)"""
import sys,os,tempfile
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import numpy as np,soundfile as sf,torch
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''),flush=True)
    if not ok: bad.append(name)
import ctcll as CL
# ---- 1. likelihoods
def torch_ll(lpw,seqs):
    T=lpw.shape[0]; N=len(seqs); L=max(1,max(len(s) for s in seqs)); tg=torch.zeros(N,L,dtype=torch.long); tl=torch.zeros(N,dtype=torch.long)
    for i,s in enumerate(seqs): tg[i,:len(s)]=torch.from_numpy(np.asarray(s,np.int64)); tl[i]=len(s)
    lt=torch.from_numpy(np.ascontiguousarray(lpw,np.float32))[:,None,:].expand(T,N,lpw.shape[1]).contiguous()
    return (-torch.nn.functional.ctc_loss(lt,tg,torch.full((N,),T,dtype=torch.long),tl,blank=0,reduction='none',zero_infinity=True)).numpy()
rng=np.random.RandomState(25); worst=0.0
for i in range(300):
    T=int(rng.randint(1,400)); V=40; x=torch.from_numpy(rng.randn(T,V).astype(np.float32)*rng.uniform(0.5,12)); x[:,0]+=float(rng.uniform(0,8)); lpw=torch.log_softmax(x,-1).numpy()
    seqs=[rng.randint(1,V,size=int(rng.randint(1,min(T,60)+1))) for _ in range(int(rng.randint(1,8)))]
    if i%3==0: seqs[0]=np.repeat(seqs[0],2)          # the same letter twice needs a blank between
    if i%5==0: seqs.append(rng.randint(1,V,size=T+2))          # cannot be aligned: more letters than frames
    a=CL.ll_batch(lpw,seqs); b=torch_ll(lpw,seqs); worst=max(worst,float((np.abs(a-b)/np.maximum(1.0,np.abs(b))).max()))
check('ll_batch equals torch ctc_loss (zero_infinity) on 300 random windows with repeats and impossible sequences (relative difference < 1e-4)',worst<1e-4,worst)
check('no frames / no sequences give zeros',np.array_equal(CL.ll_batch(np.zeros((0,40),np.float32),[[1,2]]),np.zeros(1)) and len(CL.ll_batch(lpw,[]))==0)
n=7; first=CL.null_stats(lpw,n); again=CL.null_stats(lpw.copy(),n)
st=np.random.RandomState(7+n).randint(0,len(CL._LS)-n-1,size=40); nl=CL.ll_batch(lpw,[CL._LS[s:s+n] for s in st])/n
check('null_stats from its cache equals the value computed afresh, and another window gets its own',first==again==(float(nl.mean()),float(nl.std())) and CL.null_stats(lpw[::-1].copy(),n)!=first)
# ---- 2. who reads what
import repair as RP,analyze_video as AV,ear2 as E2
class _W:
    calls=[]
    def transcribe(self,x,**k):
        _W.calls.append(len(x)); S=type('S',(),{'text':'whisper','tokens':[1],'seek':0}); return [S()],None
saved=(E2.available,E2.read_text,AV.whisper_model,RP._CROOT)
with tempfile.TemporaryDirectory() as td:
    wav=td+'/a.wav'; sf.write(wav,(rng.randn(16000*40)*0.01).astype(np.float32),16000)
    heard=[]
    FULL=' '.join(['بسم الله الرحمن الرحيم الحمد لله رب العالمين']*3)          # a reading dense enough for any unit here
    SEC=E2.engine_spelling(FULL)
    E2.available=lambda: True; E2.read_text=lambda seg: heard.append(len(seg)) or FULL; AV.whisper_model=lambda: _W(); RP._CROOT=td+'/c'
    def fresh(): RP._UCACHE.clear(); RP._WCACHE.clear(); RP._PREFETCH.clear(); del heard[:]; del _W.calls[:]
    fresh(); t=RP.unit_text('k1',wav,1.0,3.0)
    check('a unit is read by the second model, not by Whisper',t==SEC and len(heard)==1 and not _W.calls,(t,heard,_W.calls))
    fresh(); t=RP.unit_text('k1',wav,1.0,3.0)
    check('... and its reading is cached (no second call)',t==SEC and not heard and not _W.calls)
    fresh(); t=RP.unit_text('k2',wav,2.0,34.0)
    check('a unit longer than the second model reads at once is read in pieces',t.split()==SEC.split()*len(heard) and len(heard)>=2 and max(heard)<=28*16000,(t,heard))
    fresh(); t=RP.whisper_text('k3',wav,1.0,9.0)
    check('a plain window (the passes that add over unexplained sound, the decision of pass_Q) is Whisper\'s',t=='whisper' and len(_W.calls)==1 and not heard,(t,heard,_W.calls))
    t=RP.whisper_text('k3',wav,1.0,9.0,full=True)
    check('the complete reading of the same window (pass_Q\'s rescue) is the second model\'s, kept apart from the plain one',t==SEC and RP.whisper_text('k3',wav,1.0,9.0)=='whisper' and len(_W.calls)==1,(t,_W.calls))
    from concurrent.futures import ThreadPoolExecutor
    fresh(); ex=ThreadPoolExecutor(1); RP._PREFETCH['k4']={'fc:5.00-7.00':ex.submit(lambda:FULL.replace('بسم','تلك'))}; t=RP.unit_text('k4',wav,5.0,7.0); ex.shutdown()
    check('a reading made ahead is taken as it is',t==E2.engine_spelling(FULL.replace('بسم','تلك')) and not heard and not _W.calls,(t,heard))
    fresh(); RP._NO_FC[0]=True; t=RP.unit_text('k10',wav,1.0,3.0); RP._NO_FC[0]=False
    check('pass R\'s unit reading is Whisper\'s',t=='whisper' and not heard and len(_W.calls)==1,(t,heard,_W.calls))
    E2.read_text=lambda seg: heard.append(len(seg)) or 'آم كشفنا'; fresh(); t=RP.unit_text('k7',wav,1.0,7.0)
    check('a reading with too few letters for its length (words dropped) goes to Whisper',t=='whisper' and len(heard)==1 and len(_W.calls)==1,(t,heard,_W.calls))
    E2.read_text=lambda seg: heard.append(len(seg)) or FULL
    from qtext import VERSE_START
    RP._DECODED['k8']=[(2.0,2.4,VERSE_START[(68,1)]+1)]; fresh(); t=RP.unit_text('k8',wav,1.0,3.0)
    check('a unit at a letter opening (68:1, nun) is Whisper\'s',t=='whisper' and not heard and len(_W.calls)==1,(t,heard,_W.calls))
    RP._DECODED['k9']=[(2.0,2.4,VERSE_START[(68,5)])]; fresh(); t=RP.unit_text('k9',wav,1.0,3.0)
    check('... and not a unit at another verse of that surah',t==SEC and not _W.calls,(t,_W.calls)); RP._DECODED.clear()
    fresh(); t=RP.unit_text('k11',wav,30.0,39.9)
    check('a long unit that the end of the recording cuts is Whisper\'s (it writes a half heard last word)',t=='whisper' and not heard and len(_W.calls)==1,(t,heard,_W.calls))
    fresh(); t=RP.unit_text('k12',wav,37.0,39.9); t2=RP.unit_text('k12',wav,10.0,20.0)
    t3=RP.unit_text('k12',wav,0.0,9.0)
    check('... a short one there, a long one in the middle and one at the start are the second model\'s',t==SEC and t2==SEC and t3==SEC and not _W.calls,(t,t2,t3,_W.calls))
    E2.available=lambda: False; fresh(); t=RP.unit_text('k5',wav,1.0,3.0); t2=RP.whisper_text('k5',wav,1.0,9.0,full=True)
    check('without the second model Whisper reads units and complete windows',t=='whisper' and t2=='whisper' and not heard and len(_W.calls)==2,(t,t2,_W.calls))
    E2.available=lambda: True
    def boom(seg): raise RuntimeError('out of memory')
    E2.read_text=boom; fresh(); t=RP.unit_text('k6',wav,1.0,3.0); t2=RP.whisper_text('k6',wav,1.0,9.0,full=True)
    check('a failure of the second model costs nothing: Whisper reads',t=='whisper' and t2=='whisper',(t,t2))
E2.available,E2.read_text,AV.whisper_model,RP._CROOT=saved; RP._UCACHE.clear(); RP._WCACHE.clear(); RP._PREFETCH.clear()
# ---- 3. windows side by side
if E2.available():
    with tempfile.TemporaryDirectory() as td:
        wav=td+'/b.wav'; t=np.arange(16000*75)/16000.0; sf.write(wav,(0.2*np.sin(2*np.pi*180*t)*(np.sin(2*np.pi*0.7*t)>0)+rng.randn(len(t))*0.01).astype(np.float32),16000)
        old=os.environ.get('QURAN_EAR2_PARALLEL')
        os.environ['QURAN_EAR2_PARALLEL']='1'; a=E2._raw(wav); os.environ['QURAN_EAR2_PARALLEL']='4'; b=E2._raw(wav)
        if old is None: del os.environ['QURAN_EAR2_PARALLEL']
        else: os.environ['QURAN_EAR2_PARALLEL']=old
        check('the second model\'s windows read side by side give the posteriors of one after the other',np.array_equal(a,b),float(np.abs(a-b).max()))
else: print('SKIP the second model\'s files are not installed')
# the word spotter (probe.spot and its random-string baseline) against the recursion written out in Python
import probe as PB
def ref_spot(w,toks):
    T=len(w); n=len(toks); NEG=np.float32(-1e9)
    if n==0 or T<n: return -99.0,[]
    dp=np.full((n+1,T+1),NEG,np.float32); bk=np.zeros((n+1,T+1),bool); dp[0,:]=0.0
    for j in range(1,n+1):
        for t in range(1,T+1):
            mt=np.float32(dp[j-1,t-1]+w[t-1,toks[j-1]]) if dp[j-1,t-1]>NEG/2 else NEG
            if mt>=dp[j,t-1]: dp[j,t]=mt; bk[j,t]=True
            else: dp[j,t]=dp[j,t-1]
    j=n; t=T; fr=[]
    while j>0 and t>0:
        if bk[j,t]: fr.append(t-1); j-=1
        t-=1
    return float(dp[n,T])/n,fr[::-1]
rng=np.random.RandomState(11); same=True
for T,n,hole in ((40,6,False),(25,25,False),(8,12,False),(60,9,True),(90,1,False)):
    w=np.log(rng.dirichlet(np.ones(56)*0.1,size=T)+1e-12).astype(np.float32)
    toks=PB.LETTER_STREAM[500:500+n]
    if hole: w[:,toks[2]]=-np.inf          # a symbol the model rules out everywhere
    a=ref_spot(w,toks); b=PB.spot(w,toks); same&=a[0]==b[0] and list(b[1])==a[1]
    ref=[ref_spot(w,PB.LETTER_STREAM[s0:s0+n])[0] for s0 in PB._NSTART[:12]]
    with np.errstate(invalid='ignore'):
        m1=(float(np.mean(ref)),float(np.std(ref))); m2=PB.null_stats(w,n,12)
    same&=all(x==y or (x!=x and y!=y) for x,y in zip(m1,m2))
check('the compiled word spotter and its random-string baseline equal the written-out recursion',same)
# the third model's position term: the same numbers as the library's own function
import ear3 as E3
try:
    import types,transformers.models.wav2vec2_bert.modeling_wav2vec2_bert as MB
    lib=MB._apply_relative_key_position_encoding
    if lib is E3._distinct_positions: print('SKIP the library function was already replaced')
    else:
        torch.manual_seed(0); emb=torch.nn.Embedding(64+8+1,64); mod=types.SimpleNamespace(left_max_position_embeddings=64,right_max_position_embeddings=8,distance_embedding=emb,scaling=64**-0.5)
        q=torch.randn(1,4,150,64)
        with torch.inference_mode(): a=lib(mod,q,q)[1]; b=E3._distinct_positions(mod,q,q)[1]
        check('the third model\'s position term equals the library\'s',a.shape==b.shape and float((a-b).abs().max())<1e-6,float((a-b).abs().max()))
except (ImportError,AttributeError) as e: print('SKIP the library has no such function:',e)
# the third model is asked only for sound the first ear barely hears
import analysis2 as A2,ctcdec as CD
def spikes(per_s,dur=4.0):
    lp=np.full((int(dur/0.02),len(CD.VOCAB)),np.log(1e-4),np.float32); lp[:,CD.BLANK]=np.log(0.99); lt=[CD.VOCAB[c] for c in 'بتجدرسقلمن']
    for i in range(int(per_s*dur)):
        f=int((i+0.5)/per_s/0.02); lp[f,:]=np.log(1e-4); lp[f,lt[i%len(lt)]]=np.log(0.97)
    return lp
asked=[]
E3.available=lambda: True; E3.logprobs=lambda k,wav,t0,t1: (asked.append((t0,t1)),(None,t0))[1]; E3._S['m']=object()
A2._ear3('kq','w',spikes(6.0))(0.0,4.0); loud=list(asked)
A2._ear3('kq','w',spikes(1.5))(0.0,4.0)
check('a stretch the first ear follows (6 letters/s) is not sent to the third model; a barely heard one (1.5) is',not loud and asked==[(0.0,4.0)],(round(A2.heard_rate(spikes(6.0),0,4),1),round(A2.heard_rate(spikes(1.5),0,4),1),loud,asked))
# the second acoustic pass over an enhanced copy is not made for sound the first ear follows
import voiceflow as VFM
db=np.full(int(8.0/VFM.FR),-20.0,np.float32); f0=np.full(len(db),150.0,np.float32); vf8=VFM.VoiceFlow(db,f0)
two=np.concatenate([spikes(6.0),spikes(1.0)])          # 4 s heard at 6 letters/s, then 4 s at 1
r_all=A2.unexplained_rate(two,vf8,[]); r_late=A2.unexplained_rate(two,vf8,[(0.0,3.7)]); r_early=A2.unexplained_rate(two,vf8,[(4.3,8.0)])
check('the heard rate is taken over the unexplained sound only',3.0<r_all<4.0 and r_late<1.5 and r_early>5.0,(round(r_all,2),round(r_late,2),round(r_early,2)))
print('all checks passed' if not bad else 'FAILED: '+', '.join(bad)); sys.exit(1 if bad else 0)
