import sys
S='backend/extract-worker/src/quranp_extract_worker/'
faults={
 'none':[],
 # with -P gone the check for folders above the job would stop it too, so both go
 'no-P':[(S+'make.py','"-P", "-m"','"-m"'),(S+'shutting_in.py','if folder.resolve().is_relative_to(place.resolve()):','if False:')],
 'no-ancestor':[(S+'shutting_in.py','if folder.resolve().is_relative_to(place.resolve()):','if False:')],
 'no-seccomp':[(S+'shutting_in.py','    _refuse_calls()\n\n','    pass\n\n')],
 'no-setsid':[(S+'shutting_in.py','(41, 53, 112, 109, 425)','(41, 53, 425)')],
 'all-the-time':[(S+'handler.py','within=left','within=self._longest'),('libraries/worker-kit/src/quranp_worker_kit/storage.py','self._patience if within is None else min(within, self._patience)','self._patience')],
}
for p,a,b in faults[sys.argv[1]]:
    t=open(p).read(); assert t.count(a)==1,(p,a); open(p,'w').write(t.replace(a,b))
