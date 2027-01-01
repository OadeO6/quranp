"""tests/core/test_marks.py - the decode runs beside the thread that makes the marks: it finds the same with and without a listener, it says how far it is, and it ends at once when it is stopped."""
import time
import numpy as np
from quran_engine import marks
from quran_engine.core import qdecode2 as Q2,qdecode4 as Q4,ctcdec as C
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''),flush=True)
    if not ok: bad.append(name)
class Stop(BaseException): pass
class Listener:
    def __init__(self,stop_at=None): self.heard=0; self.stop_at=stop_at
    def begins(self,part): pass
    def within(self,begin,end): pass
    def reached(self,done,total): pass
    def failed(self,error): pass
    def alive(self):
        self.heard+=1
        if self.heard==self.stop_at: raise Stop
rng=np.random.RandomState(0); T=30000          # ten minutes that no model ever heard
lp=np.log(rng.dirichlet(np.full(len(C.VOCAB),0.05),T)+1e-9).astype(np.float32)
sub=Q2.Sub([(2,a) for a in range(1,287)]); pause=rng.rand(T)<0.02
Q4.decode(sub,lp[:200],pause=pause[:200])          # (compiled before the clock runs)
t=time.time(); alone=Q4.decode(sub,lp,pause=pause); took=time.time()-t
quiet=Listener()
with marks.heard_by(quiet): heard=Q4.decode(sub,lp,pause=pause)
check('the decode finds the same with and without a listener',np.array_equal(alone,heard) and len(alone)==T)
check('it says that it gets on while it runs',took<3*marks._LOOK or quiet.heard>=1,(took,quiet.heard))
marks._LOOK=0.01; stopping=Listener(stop_at=2); t=time.time()
try:
    with marks.heard_by(stopping): Q4.decode(sub,lp,pause=pause)
    stopped=False
except Stop: stopped=True
check('a stop ends it long before its end',stopped and time.time()-t<max(0.5,took/2),(stopped,time.time()-t,took))
print('decode of ten minutes: %.1f s'%took)
if bad: raise SystemExit('FAILED: '+', '.join(bad))
