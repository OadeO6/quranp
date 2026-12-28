"""Thread count for the CPU models: one thread per PHYSICAL core (measured: hyper-threads add nothing and slow PyTorch/CTranslate2 down by 10-15 %).
Override with the environment variable QURAN_THREADS."""
import os
def physical_cores():
    try:
        cores=set(); phys=cor=None
        for line in open('/proc/cpuinfo'):
            if line.startswith('physical id'): phys=line.split(':')[1].strip()
            elif line.startswith('core id'): cor=line.split(':')[1].strip(); cores.add((phys,cor))
        if cores: return len(cores)
    except Exception: pass
    return max(1,(os.cpu_count() or 2)//2)
def default_threads():
    v=os.environ.get('QURAN_THREADS')
    if v and v.isdigit() and int(v)>0: return int(v)
    return physical_cores()
