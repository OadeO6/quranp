import json, logging, sys
import torch
logging.basicConfig(level=logging.WARNING)
for name in ("torch._functorch._aot_autograd.autograd_cache", "torch._inductor.codecache"):
    logging.getLogger(name).setLevel(logging.INFO)
sys.path.insert(0, "/tests"); import compiling_in_the_image as c
keys = []
import torch._functorch._aot_autograd.autograd_cache as A
real = A.autograd_cache_key
def key(*a, **k):
    got = real(*a, **k); keys.append(got); return got
A.autograd_cache_key = key
try: c.main()
except SystemExit as e: print("EXIT", e)
print("COUNTERS", {k: dict(v) for k, v in torch._dynamo.utils.counters.items() if k in ("aot_autograd", "inductor")})
for k, lines in keys: print("KEY", k); open(f"/scratch/key-{sys.argv[1]}.txt", "w").write("\n".join(lines))
