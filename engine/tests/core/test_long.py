"""tests/test_long.py - long recordings: memory stays flat, values stay the same, a recording that cannot fit is refused or stopped with a message (docs/ISSUES.md Round 22).
  1. the block-wise features (analyze_video.audio_feats, periodicity, dtwmatch.features) equal the whole-file formulas of the earlier code, also with tiny blocks (every block edge is exercised): level and the log-mel frames bit for
     bit; pitch and periodicity, since Round 25 computed with a float32 FFT, to rounding (pitch within 0.05 Hz, the same voiced frames; periodicity within 1e-4)
  2. analyze_video.read_window equals slicing a read of the whole file
  3. memguard: the estimate, the refusal (clear message with the length that fits), the exit descriptions, the watchdog (a process over its ceiling reports and exits with EXIT_MEMORY)
  4. a SIXTY MINUTE recording through audio_feats under a hard address-space limit: it must finish, with a peak resident memory far below the 0.36 GB per minute of the whole-file code
     (control: the whole-file formulas of the earlier code do NOT fit under the same limit at 12 minutes, so the limit bites)
usage: python tests/test_long.py [--quick]      (--quick: 15 minutes instead of 60 in check 4; no models are loaded, no GPU, ~3 min)"""
from quran_engine.places import DATA
import sys,os,subprocess,tempfile,json,time
import numpy as np,soundfile as sf
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''),flush=True)
    if not ok: bad.append(name)
import long_reference as LR
from long_reference import SR,voiced,ref_feats,ref_logmel,ref_hf_level
# ---- 1. block-wise features == whole-file formulas
from quran_engine.core import analyze_video as AV,periodicity as PR,dtwmatch as DM
with tempfile.TemporaryDirectory() as td:
    x=voiced(40.0); w=td+'/a.wav'; sf.write(w,x,SR,subtype='FLOAT'); old=ref_feats(x); fb0,pb0=AV.FEAT_BLOCK,PR.PER_BLOCK
    voiced_=lambda f:(f>75)&(f<480)
    def same(o,n): return (np.array_equal(o['db'],n['db']) and o['f0'].shape==n['f0'].shape and np.array_equal(voiced_(o['f0']),voiced_(n['f0'])) and bool(np.all(np.abs(o['f0']-n['f0'])<=0.05))
                           and o['per'].shape==n['per'].shape and bool(np.all(np.abs(o['per']-n['per'])<=1e-4)))
    def worst(o,n): return {k:float(np.nanmax(np.abs(o[k]-n[k]))) if len(o[k]) and o[k].shape==n[k].shape else str((o[k].shape,n[k].shape)) for k in o}
    for fb,pb in ((6000,1000),(701,333),(97,53),(8,5)):
        AV.FEAT_BLOCK=fb; PR.PER_BLOCK=pb; new=AV.audio_feats('t',w)
        check('audio_feats in blocks of %d / %d frames equals the whole-file formulas (db, f0, periodicity)'%(fb,pb),same(old,new),worst(old,new))
    AV.FEAT_BLOCK,PR.PER_BLOCK=fb0,pb0
    for L in (640,1000,1601,3217): xs=voiced(L/SR,seed=L)[:L]; sf.write(w,xs,SR,subtype='FLOAT'); AV.FEAT_BLOCK=17; PR.PER_BLOCK=9; o=ref_feats(xs); nw=AV.audio_feats('t',w); AV.FEAT_BLOCK,PR.PER_BLOCK=fb0,pb0; check('audio_feats of a recording of only %d samples equals the whole-file formulas'%L,same(o,nw),worst(o,nw))
    xm=voiced(30.0,seed=5); DM.FEAT_BLOCK=700; f_new=DM.features(xm); DM.FEAT_BLOCK=6000; f_new2=DM.features(xm); f_old=ref_logmel(xm)
    worst_mel=max(float(np.abs(f-f_old).max()) for f in (f_new,f_new2)); check('dtwmatch.features in blocks of 700 and 6000 frames equals the whole-file formula, to rounding (which depends on the processor)',worst_mel<1e-6,worst_mel)
    from quran_engine.core import hf_features as HF; xh=voiced(35.0,seed=11); sf.write(w,xh,SR,subtype='FLOAT'); eh=ref_hf_level(sf.read(w,dtype='float32')[0]); hb0=HF.HF_BLOCK
    for hb in (6000,333,7): HF.HF_BLOCK=hb; check('hf_features.hf_level in blocks of %d frames equals the spectrogram of the whole recording'%hb,np.array_equal(HF.hf_level('t',w),eh))
    HF.HF_BLOCK=hb0
    # ---- 2. read_window == slicing
    st=np.stack([x[:SR*10],x[:SR*10]*0.5],1); sf.write(td+'/s.wav',st,SR,subtype='FLOAT'); sf.write(td+'/m.wav',x[:SR*10],SR,subtype='PCM_16'); okw=True; why=''
    full,_=sf.read(td+'/m.wav',dtype='float32'); fullst,_=sf.read(td+'/s.wav',dtype='float32')
    for t0,t1 in ((0,1),(-0.3,0.5),(2.0,2.0),(3.3333,7.777),(9.5,12.0),(10.5,11.0),(0.0,10.0)):
        seg,sr=AV.read_window(td+'/m.wav',t0,t1); ref=full[int(max(0,t0)*SR):int(t1*SR)]
        if sr!=SR or not np.array_equal(seg,ref): okw=False; why+=' mono(%s,%s)'%(t0,t1)
        seg2,_=AV.read_window(td+'/s.wav',t0,t1,mono=True); ref2=fullst.mean(1)[int(max(0,t0)*SR):int(t1*SR)]
        if not np.array_equal(seg2,ref2): okw=False; why+=' stereo(%s,%s)'%(t0,t1)
    check('read_window returns exactly what slicing a read of the whole file returns (mono, stereo, edges, empty, past the end)',okw,why)
# ---- 3a. alignment tables are bounded: a long continuous recitation is retrieved in pieces (the rescue retrieval once asked for 24 GB on an 80 minute recording)
os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
from quran_engine.core import ctcdec as C,align_spans as A,probe as PB
from quran_engine.core.qtext import VERSE_START,WORDS
def synth_recitation(g0,nwords,per_word=0.55,gap=0.1,pause_every=12,pause=0.7):
    t=0.2; spec=[]
    for i in range(nwords):
        spec.append((t,t+per_word,g0+i)); t+=per_word+(pause if (i+1)%pause_every==0 else gap)
    n=int((t+0.5)/0.02); lp=np.full((n,len(C.VOCAB)),np.log(1e-4),np.float32); lp[:,0]=np.log(0.98)
    for a,b,g in spec:
        L=[int(x) for x in PB.word_letters(g)]
        for k,tk in enumerate(L):
            f=int((a+(b-a)*(k+0.5)/len(L))/0.02); lp[f,:]=np.log(1e-4); lp[f,tk]=np.log(0.97)
        f=int((b+0.02)/0.02); lp[f,:]=np.log(1e-4); lp[f,C.WORD_SEP]=np.log(0.97)
    return lp,spec
lpL,spec=synth_recitation(VERSE_START[(2,1)],1400)          # about 15 minutes of al-Baqarah without a break
rwL=C.greedy(lpL); big=__import__('quran_engine.core.retrieve',fromlist=['_']).decode(rwL)
check('the synthetic long recitation is long enough that one retrieved span would not fit',max(A.cells_of(lpL,rwL,x,0.25) for x in big if not x.get('formula'))>A.ALIGN_MAX_CELLS,[A.cells_of(lpL,rwL,x,0.25) for x in big][:4])
t_=time.time(); sp=A.bounded_decode(lpL,rwL,margin=0.25)
cells=[A.cells_of(lpL,rwL,x,0.25) for x in sp if not x.get('formula')]
check('bounded_decode: every span fits the bound',max(cells)<=A.ALIGN_MAX_CELLS,max(cells))
got=set()
for x in sp:
    if x.get('formula'): continue
    res,_=A.align_span(lpL,rwL,x,margin=0.25); got|={r['g'] for r in res if r}
want={g for _,_,g in spec}
check('bounded_decode: the pieces still cover the recitation (>= 95 %% of its words; got %.1f %%)'%(100*len(got&want)/len(want)),len(got&want)>=0.95*len(want))
short,_=synth_recitation(VERSE_START[(55,1)],60); rws=C.greedy(short)
check('bounded_decode leaves a short recording exactly as retrieve.decode gives it',A.bounded_decode(short,rws)==__import__('quran_engine.core.retrieve',fromlist=['_']).decode(rws))
try: C.forced_align(np.zeros((200000,len(C.VOCAB)),np.float32),[5]*10000); okf=False
except MemoryError as e: okf='align shorter pieces' in str(e)
check('forced_align refuses a table over its bound with a clear message instead of allocating it',okf)
# ---- 3. memguard
from quran_engine.core import memguard as MG
from quran_engine.core import ear3 as E3
_old=os.environ.get('QURAN_EAR3')
os.environ['QURAN_EAR3']='off'; off=E3.available()
if _old is None: os.environ.pop('QURAN_EAR3',None)
else: os.environ['QURAN_EAR3']=_old
check('QURAN_EAR3=off never loads the optional third ear',off is False)
os.environ['QURAN_EAR3']='on'; on=E3.available(); os.environ.pop('QURAN_EAR3',None)
check('QURAN_EAR3=on leaves the decision to the installation (files present) and the memory check',on==E3.available())
check('estimate grows with the length and starts at the models',MG.estimate_gb(60*60,0)>MG.estimate_gb(60,0)>=MG.BASE_GB)
env0=dict(os.environ)
try:
    os.environ['QURAN_MEM_LIMIT_GB']='6'; os.environ.pop('QURAN_MEM_GUARD',None)
    ok1=True
    try: MG.check(3*60)
    except MG.AudioTooLong: ok1=False
    check('a 3 minute recording fits in a stated 6 GB',ok1)
    try: MG.check(10*3600); ok2=False; msg=''
    except MG.AudioTooLong as e: ok2=True; msg=str(e)
    check('a 10 hour recording is refused BEFORE any work, with a message that names the minutes that fit and the way out',ok2 and 'minutes long' in msg and 'fits' in msg and 'Split' in msg,msg[:200])
    os.environ['QURAN_MEM_GUARD']='off'
    try: MG.check(10*3600); ok3=True
    except MG.AudioTooLong: ok3=False
    check('QURAN_MEM_GUARD=off skips the check',ok3)
finally: os.environ.clear(); os.environ.update(env0)
check('describe_exit: SIGKILL says out-of-memory killer; the engine\'s own stop says memory; 0 / other codes / signals are described',
      'out-of-memory' in MG.describe_exit(-9) and 'memory' in MG.describe_exit(MG.EXIT_MEMORY) and 'normally' in MG.describe_exit(0) and 'SIGTERM' in MG.describe_exit(-15) and '3' in MG.describe_exit(3))
code="""
import sys,os,json; from pathlib import Path; from quran_engine import places; places.use(data=Path(%r))
from quran_engine.core import memguard as MG; import numpy as np
def rep(msg): sys.stdout.write(json.dumps(dict(event='error',fatal=True,error=msg))+'\\n'); sys.stdout.flush()
MG.Watchdog(on_exceed=rep,ceiling_gb=0.6,interval=0.05).start()
import time; a=[]
for i in range(40): a.append(np.ones(25_000_000,np.uint8)); time.sleep(0.05)        # 1 GB in 25 MB steps
print('NOT STOPPED'); sys.exit(0)
"""%DATA
r=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=120)
check('the watchdog stops a process over its ceiling with a reported reason and EXIT_MEMORY (instead of a silent kill later)',r.returncode==MG.EXIT_MEMORY and 'out of memory' in r.stdout and 'NOT STOPPED' not in r.stdout,(r.returncode,r.stdout[:200],r.stderr[-200:]))
# ---- 4. a long recording under a hard address-space limit
QUICK='--quick' in sys.argv; MIN=15 if QUICK else 60
def write_long(path,minutes):
    base=voiced(60.0,seed=9)
    with sf.SoundFile(path,'w',samplerate=SR,channels=1,subtype='PCM_16') as f:
        for i in range(minutes): f.write(base*(0.6+0.4*((i*7)%5)/4))
run_code="""
import sys,resource,json,time; from pathlib import Path; from quran_engine import places; places.use(data=Path(%r))
cap=int(float(sys.argv[2])*1e9)
resource.setrlimit(resource.RLIMIT_AS,(cap,cap))
from quran_engine.core import analyze_video as AV; import numpy as np
t=time.time(); f=AV.audio_feats('t',sys.argv[1]); print(json.dumps(dict(frames=len(f['db']),peak_gb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1e6,seconds=time.time()-t,finite=bool(np.isfinite(f['db']).all()))))
"""%DATA
old_code="""
import sys,resource,json; sys.path.insert(0,%r)
cap=int(float(sys.argv[2])*1e9); resource.setrlimit(resource.RLIMIT_AS,(cap,cap))
import numpy as np,soundfile as sf,long_reference as R
a,sr=sf.read(sys.argv[1],dtype='float32'); R.ref_feats(a); print('FITTED')
"""%os.path.dirname(os.path.abspath(__file__))
with tempfile.TemporaryDirectory() as td:
    wl=td+'/long.wav'; t=time.time(); write_long(wl,MIN); print('(%d minute test recording written in %.0f s, %.0f MB)'%(MIN,time.time()-t,os.path.getsize(wl)/1e6),flush=True)
    # the cap: what the interpreter + numpy + librosa + numba need in address space (measured below with a short file), plus room for ONE block and the recording itself
    sf.write(td+'/short.wav',voiced(20.0),SR); r0=subprocess.run([sys.executable,'-c',run_code,td+'/short.wav','64'],capture_output=True,text=True,timeout=300)
    check('audio_feats runs on a short file (no cap)',r0.returncode==0,r0.stderr[-300:])
    cap=3.5+MIN*0.0045*2          # GB of address space: ~3.5 GB for the libraries + twice the float32 recording
    r=subprocess.run([sys.executable,'-c',run_code,wl,'%.2f'%cap],capture_output=True,text=True,timeout=3000)
    try: res=json.loads(r.stdout.strip().splitlines()[-1])
    except Exception: res=None
    check('a %d minute recording runs through audio_feats under a %.1f GB address-space limit'%(MIN,cap),r.returncode==0 and res is not None and res['frames']>MIN*60*100-300 and res['finite'],(r.returncode,r.stderr[-400:]))
    if res: check('its peak resident memory is %.2f GB (the whole-file code needed ~0.36 GB per minute = %.0f GB)'%(res['peak_gb'],0.36*MIN),res['peak_gb']<1.5+MIN*0.004,res)
    # control: the whole-file formulas of the earlier code do not fit under the same limit at 12 minutes
    w12=td+'/w12.wav'; write_long(w12,12)
    rc=subprocess.run([sys.executable,'-c',old_code,w12,'3.5'],capture_output=True,text=True,timeout=1200)
    check('control: the whole-file formulas of the earlier code do NOT fit in 3.5 GB on 12 minutes (the limit bites)',rc.returncode!=0 and 'FITTED' not in rc.stdout and ('MemoryError' in rc.stderr or 'memory' in rc.stderr.lower()),(rc.returncode,rc.stdout[-100:],rc.stderr[-300:]))
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
