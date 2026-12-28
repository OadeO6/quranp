"""tests/test_ear3_device.py - the third ear follows the GPU switch of the main acoustic model and never makes the engine fail on a machine without CUDA (docs/PORTABILITY.md N).
  1. no switch -> 'cpu' (the default path of every CPU deployment is unchanged)
  2. QURAN_CTC_DEVICE=cuda on a machine WITHOUT CUDA -> 'cpu' (the optional accelerator falls back, it does not raise)
  3. QURAN_EAR3_DEVICE wins over QURAN_CTC_DEVICE ('cpu' keeps the third ear on the CPU of a GPU container)
  4. with CUDA present the switch is taken as given
usage: python tests/test_ear3_device.py      (no model is loaded)"""
import sys,os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,ROOT+'/tools'); sys.path.insert(0,ROOT)
import ear3,torch
bad=[]
def check(name,ok,info=''):
    print(('PASS ' if ok else 'FAIL ')+name+(('  '+str(info)) if info and not ok else ''),flush=True)
    if not ok: bad.append(name)
def dev(**env):
    for k in ('QURAN_EAR3_DEVICE','QURAN_CTC_DEVICE'): os.environ.pop(k,None)
    os.environ.update(env); return ear3._device()
real=torch.cuda.is_available
try:
    torch.cuda.is_available=lambda:False
    check('no switch: cpu',dev()=='cpu',dev())
    check('cuda requested without CUDA: falls back to cpu',dev(QURAN_CTC_DEVICE='cuda')=='cpu',dev(QURAN_CTC_DEVICE='cuda'))
    check('QURAN_EAR3_DEVICE=cpu wins over QURAN_CTC_DEVICE=cuda',dev(QURAN_CTC_DEVICE='cuda',QURAN_EAR3_DEVICE='cpu')=='cpu')
    torch.cuda.is_available=lambda:True
    check('cuda present: QURAN_CTC_DEVICE=cuda is taken',dev(QURAN_CTC_DEVICE='cuda')=='cuda',dev(QURAN_CTC_DEVICE='cuda'))
    check('cuda present: QURAN_EAR3_DEVICE=cpu keeps the third ear on the CPU',dev(QURAN_CTC_DEVICE='cuda',QURAN_EAR3_DEVICE='cpu')=='cpu')
    check('cuda present, no switch: cpu',dev()=='cpu')
finally:
    torch.cuda.is_available=real
    for k in ('QURAN_EAR3_DEVICE','QURAN_CTC_DEVICE'): os.environ.pop(k,None)
print('\n%d checks failed: %s'%(len(bad),bad) if bad else '\nall checks passed'); sys.exit(1 if bad else 0)
