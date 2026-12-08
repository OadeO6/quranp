"""ONE switch for where the engine runs: environment QURAN_DEVICE = cpu (default) | gpu, or `quran_timeline.py --device gpu`.  configure() turns it into the settings of each model; each of them can still be set by itself.
  gpu: the acoustic model and the third ear on CUDA (QURAN_CTC_DEVICE), Whisper on CUDA in float32 (float16 gave other texts on an A10G than on a T4 and lost 34 words of a hard recording on one of them; float32 gave the same result on both, and the same as the CPU's float32) (QURAN_WHISPER_DEVICE / _COMPUTE), the second ear STAYS the int8 model on the CPU (its float32 GPU variant, QURAN_EAR2_DEVICE=cuda, changed the words of 3 of 729 recordings for the worse and saves little: it runs beside the acoustic model), the CTC likelihoods of the passes on CUDA (QURAN_LL_DEVICE, tools/ctcll.py)
  A GPU request on a machine without a usable CUDA GPU runs on the CPU, with a message: the switch never makes a run fail.
It must run before tools/repair.py is imported (the Whisper cache folders are named after the settings): pipeline2.py, quran_timeline.py and quran_worker.py call it first."""
import os,sys
GPU_SETTINGS=(('QURAN_CTC_DEVICE','cuda'),('QURAN_WHISPER_DEVICE','cuda'),('QURAN_WHISPER_COMPUTE','float32'),('QURAN_CTC_ACCEL','off'),('QURAN_LL_DEVICE','cuda'))
_SAID=[False]
def cuda_ok():
    """a CUDA GPU that both torch and CTranslate2 (Whisper) can use"""
    try:
        import torch,ctranslate2
        return bool(torch.cuda.is_available()) and ctranslate2.get_cuda_device_count()>0
    except Exception: return False
def configure():
    """-> 'gpu' or 'cpu': what the engine will run on.  Idempotent."""
    if os.environ.get('QURAN_DEVICE','cpu').strip().lower() not in ('gpu','cuda'): return 'cpu'
    if not cuda_ok():
        if not _SAID[0]: print('QURAN_DEVICE=gpu but no usable CUDA GPU was found: running on the CPU',file=sys.stderr,flush=True); _SAID[0]=True
        os.environ['QURAN_DEVICE']='cpu'; return 'cpu'
    for k,v in GPU_SETTINGS: os.environ.setdefault(k,v)
    full_precision()
    return 'gpu'
def full_precision():
    """float32 stays float32 on every GPU: Ampere cards (A10G, A100, L4 is Ada) run float32 convolutions and matrix products as TF32 (10 bit mantissa) by default, Turing (T4) does not - the same model then gave other posteriors
    on the two cards, and on a noisy recording another caption (docs/ISSUES.md Round 24)"""
    try:
        import torch
        torch.backends.cudnn.allow_tf32=False; torch.backends.cuda.matmul.allow_tf32=False
    except Exception: pass
