"""memguard: a long recording must never end as a silent kill.

The engine's memory is bounded BY CONSTRUCTION (frame features in blocks of 60 s, acoustic windows of 40 s, second-ear windows of 30 s, enhancement in chunks, Whisper / second-ear calls read their window by seeking):
what is left per minute of audio is the audio itself, the 50 Hz posteriors and the word lists (docs/ISSUES.md Round 22: measured peak memory per minute of audio).  This module is the SAFETY NET for what that
does not cover - a recording far longer than the machine is meant for, a machine with less memory than the one measured, a second process on the same machine:
  estimate_gb(seconds)         the peak memory a job of this length needs (measured: BASE_GB + PER_MIN_GB per minute + JOB_GB)
  available_gb()               what the process could still grow into: the smaller of the machine's available memory and the cgroup (container) headroom
  check(seconds)               raises AudioTooLong BEFORE any heavy work when the estimate does not fit; the message says how long a recording this machine can take
  Watchdog(on_exceed)          a thread that watches the resident memory (own process + children) and, past `ceiling` (default 90 % of the machine / cgroup limit), reports and stops the process itself with
                               exit code EXIT_MEMORY (the kernel's OOM kill is SIGKILL: no output, no message, and in a service every queued job goes with the worker)
  describe_exit(returncode)    one sentence for a supervisor that sees the worker's exit status
Environment: QURAN_EAR3=off never loads the optional third ear (tools/ear3.py), QURAN_MEM_GUARD=off disables the preflight check, QURAN_MEM_WATCHDOG=off the watchdog, QURAN_MEM_LIMIT_GB=N states the memory the engine may use (default: what the machine / cgroup offers)."""
import os,sys,time,threading,signal
EXIT_MEMORY=86
BASE_GB=3.3               # the models and the interpreter once loaded (measured with tools/runprobe.py: 10, 20, 58 and 80 minute recordings peak at 3.1 - 3.9 GB without the third ear; docs/ISSUES.md Round 22)
PER_MIN_GB=0.025          # growth per minute of audio (posteriors, features, word lists, caches)
JOB_GB=0.7                # transient peaks of a stage (an acoustic window, a Whisper call, an enhancement chunk)
EAR3_GB=2.9               # the third ear (tools/ear3.py) while loaded, with its window (measured: 58 minute recording 6.46 GB)
EAR3_MIN_LIMIT_GB=10.0    # a machine / container with less memory than this does not load the third ear at all
SAFETY=1.15               # the estimate is multiplied by this before it is compared with what is available
class AudioTooLong(RuntimeError):
    """the recording is too long for the memory this process can use"""
def _read(path):
    try:
        with open(path) as f: return f.read().strip()
    except Exception: return None
def _int(s):
    try: return int(s)
    except Exception: return None
def meminfo_kb(key):
    s=_read('/proc/meminfo') or ''
    for ln in s.splitlines():
        if ln.startswith(key+':'): return _int(ln.split()[1])
    return None
def cgroup_limits():
    """(limit bytes or None, used bytes or None) of the innermost cgroup that has a memory limit (cgroup v2; v1 as a fallback)"""
    cg=_read('/proc/self/cgroup') or ''; paths=[ln.split(':',2)[2] for ln in cg.splitlines() if ln.startswith('0::')]
    if paths:
        p=paths[0].strip('/'); best=None
        while True:
            base='/sys/fs/cgroup/'+p if p else '/sys/fs/cgroup'; lim=_read(base+'/memory.max')
            if lim and lim!='max' and _int(lim) is not None:
                cur=_int(_read(base+'/memory.current') or ''); st=_read(base+'/memory.stat') or ''; fl=0
                for ln in st.splitlines():
                    k,_,v=ln.partition(' ')
                    if k in ('inactive_file','active_file') and _int(v): fl+=_int(v)          # (page cache is reclaimable: it is not a use of the limit)
                used=None if cur is None else max(0,cur-fl)
                if best is None or _int(lim)-(used or 0)<best[0]-(best[1] or 0): best=(_int(lim),used)
            if not p: break
            p=p.rpartition('/')[0]
        if best: return best
    lim=_int(_read('/sys/fs/cgroup/memory/memory.limit_in_bytes') or '')
    if lim and lim<(1<<60): return lim,_int(_read('/sys/fs/cgroup/memory/memory.usage_in_bytes') or '')
    return None,None
def rss_bytes(pid=None):
    """resident memory of the process and of its children (ffmpeg, workers)"""
    page=os.sysconf('SC_PAGE_SIZE')
    def one(p):
        s=_read('/proc/%d/statm'%p); return int(s.split()[1])*page if s else 0
    pid=pid or os.getpid(); tot=one(pid); todo=[]
    def kids(p):
        out=[]
        try:
            for t in os.listdir('/proc/%d/task'%p): out+=[int(x) for x in (_read('/proc/%d/task/%s/children'%(p,t)) or '').split()]
        except Exception: pass
        return out
    todo=kids(pid)
    while todo:
        c=todo.pop(); tot+=one(c); todo+=kids(c)
    return tot
def limit_gb():
    """the memory the engine may use in total: QURAN_MEM_LIMIT_GB, else the smaller of the machine's memory and the cgroup limit"""
    v=os.environ.get('QURAN_MEM_LIMIT_GB')
    if v:
        try: return float(v)
        except ValueError: pass
    tot=meminfo_kb('MemTotal'); lim,_=cgroup_limits(); c=[x for x in ((tot or 0)*1024,lim) if x]
    return min(c)/1e9 if c else None
def available_gb():
    """memory this process could still grow into: machine MemAvailable, cgroup headroom, and the stated limit minus what the process uses"""
    c=[]; ma=meminfo_kb('MemAvailable')
    if ma is not None: c.append(ma*1024)
    lim,used=cgroup_limits()
    if lim and used is not None: c.append(lim-used)
    v=os.environ.get('QURAN_MEM_LIMIT_GB')
    if v:
        try: c.append(float(v)*1e9-rss_bytes())
        except ValueError: pass
    return max(0.0,min(c))/1e9 if c else None
def third_ear_room():
    """may the third ear be loaded NOW: the machine / container is large enough (EAR3_MIN_LIMIT_GB) and its memory is free at this moment.  The third ear is OPTIONAL: it never counts in the refusal of a recording; when it
    is left out for lack of memory the JSON says so (warning third_ear_skipped_low_memory)"""
    lim=limit_gb()
    if lim is not None and lim<EAR3_MIN_LIMIT_GB: return False
    av=available_gb()
    return av is None or av>=EAR3_GB
def estimate_gb(seconds,loaded=None):
    """peak memory of a job of `seconds` of audio without the optional third ear.  `loaded`: bytes this process already holds (the models of a service worker); the models count once"""
    now=(rss_bytes() if loaded is None else loaded)/1e9
    return max(BASE_GB,now)+PER_MIN_GB*seconds/60.0+JOB_GB
def max_minutes(avail_gb=None,now_gb=None):
    """the longest recording (minutes) that fits: what the check allows on this machine"""
    avail=available_gb() if avail_gb is None else avail_gb; now=rss_bytes()/1e9 if now_gb is None else now_gb
    if avail is None: return None
    room=(now+avail)/SAFETY-max(BASE_GB,now)-JOB_GB
    return max(0.0,room/PER_MIN_GB)
def check(seconds,what='the recording'):
    """raise AudioTooLong when a job of this length does not fit in the memory this process can use (checked before any heavy work).  Returns the estimate in GB."""
    est=estimate_gb(seconds)
    if os.environ.get('QURAN_MEM_GUARD','').lower() in ('off','0','no'): return est
    avail=available_gb()
    if avail is None: return est
    have=avail+rss_bytes()/1e9
    if est*SAFETY>have:
        mm=max_minutes(avail); fits=('on this machine a recording of up to about %.0f minutes fits. Split the audio at a pause and process the parts, or run it where more memory is available'%mm if mm>=1
                                      else 'not even a short recording fits here: the engine needs at least %.1f GB; run it where more memory is available'%(estimate_gb(60)*SAFETY))
        raise AudioTooLong('%s is %.1f minutes long: processing it needs about %.1f GB of memory and this process can use %.1f GB (available %.1f GB + already in use %.1f GB); %s (QURAN_MEM_LIMIT_GB states the memory the engine may use; QURAN_MEM_GUARD=off skips this check).'
                           %(what,seconds/60.0,est*SAFETY,have,avail,rss_bytes()/1e9,fits))
    return est
def describe_exit(rc):
    """a sentence for a supervisor that sees how the worker process ended (rc as subprocess gives it: negative = killed by that signal)"""
    if rc is None: return 'the process is still running'
    if rc==0: return 'the process exited normally'
    if rc==EXIT_MEMORY: return 'the engine stopped itself because it was about to run out of memory (see its last error message)'
    if rc<0:
        try: nm=signal.Signals(-rc).name
        except Exception: nm='signal %d'%-rc
        if -rc==signal.SIGKILL: return 'killed by SIGKILL - on Linux almost always the kernel\'s out-of-memory killer (check `dmesg | grep -i oom`; the recording is probably too long for this machine\'s memory)'
        return 'killed by '+nm
    return 'exit status %d'%rc
class Watchdog:
    """watches the resident memory; past the ceiling it calls on_exceed(message) (which should report) and then ends the process with EXIT_MEMORY - a clear, immediate death instead of the kernel's silent SIGKILL a moment later"""
    def __init__(self,on_exceed=None,ceiling_gb=None,interval=0.2,fraction=0.9,hint=None):
        lim=limit_gb(); self.ceiling=(ceiling_gb if ceiling_gb is not None else (lim*fraction if lim else None)); self.dt=interval; self.on_exceed=on_exceed; self.hint=hint; self.stop=False; self.th=threading.Thread(target=self._loop,daemon=True,name='memguard')
        self.peak=0.0
    def start(self):
        if self.ceiling and os.environ.get('QURAN_MEM_WATCHDOG','').lower() not in ('off','0','no'): self.th.start()
        return self
    def _loop(self):
        while not self.stop:
            r=rss_bytes()/1e9; self.peak=max(self.peak,r)
            if r>self.ceiling:
                msg='out of memory: the process uses %.1f GB, over the %.1f GB it may use (%.0f%% of the %.1f GB of this machine / container); stopping instead of being killed by the kernel.'%(r,self.ceiling,100*self.ceiling/(limit_gb() or self.ceiling),limit_gb() or 0)+(' '+self.hint() if self.hint else '')
                try:
                    if self.on_exceed: self.on_exceed(msg)
                    else: sys.stderr.write('error: '+msg+'\n'); sys.stderr.flush()
                finally: os._exit(EXIT_MEMORY)
            time.sleep(self.dt)
