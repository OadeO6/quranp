import sys
B='backend/requests/src/quranp_backend/'; F=B+'requests/following.py'; S=B+'requests/service.py'; D=B+'requests/reading.py'; R=B+'requests/result.py'
faults={
 'none':[],
 'let-go':[(F,'job.state is not JobState.DONE and row.id','job.state not in {JobState.DONE, JobState.FAILED} and row.id')],
 'since':[(F,'since = row.running_since or tx.now','since = tx.now')],
 'one-round':[(F,'        while rows := [row for row in await self._open_in(waiting) if row.id not in seen]:\n','        for rows in [await self._open_in(waiting)]:\n')],
 'no-end-when-away':[(F,'if in_trouble == _ENOUGH_TROUBLE:','if False:')],
 'next':[(S,'if len(found) > at_most else None','if len(found) >= at_most else None')],
 'words':[(D,'except NoSuchWordsError as error:','except ZeroDivisionError as error:')],
 'zero':[(D,'if "\\\\u0000" in plain:','if False:')],
 'depth':[(D,'_NONSENSE = (ValueError, RecursionError)','_NONSENSE = (ValueError,)')],
 'rerun-one':[(S,'            choose_from(known, row.sources, allow_unverified=row.allow_unverified)\n            again','            again')],
 'rerun-many':[(S,' if _may_rerun(row, known)','')],
 'cut-off':[(R,' or CUT_OFF in of_the_file','')],
 'nested':[(R,'_only(PartOfVerse, part)','part')],
 'twice-in-the-record':[(F,'if not news or any(','if True or any(')],
}
if sys.argv[1]=='list': print('none since twice-in-the-record'); sys.exit()
for p,a,b in faults[sys.argv[1]]:
    t=open(p).read(); assert t.count(a)>=1,(p,a); open(p,'w').write(t.replace(a,b))
