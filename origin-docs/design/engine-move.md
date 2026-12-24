# Moving the engine without losing accuracy

"Don't copy the poor design" and "don't lose the accuracy" pull in opposite directions. The poor design is mostly in the **shell**: settings, global state, files, machine choice. The value is in the **core**: the Quran-aware decoding and about 30 repair passes, tuned over 30 rounds of testing. We rebuild the shell and carry the core over carefully.

## Three steps

| step | what changes | when it is accepted |
|---|---|---|
| 1. **Move** | the modules that really run go into a proper package; same logic | captions identical |
| 2. **Rebuild the shell** | settings, state, results, progress, stopping, and the two calls `process` and `translate` | captions identical |
| 3. **Improve** | speed and tidier internals, one change at a time | identical, or shown to be no worse by the engine's own review method |

"Identical" is checked by running the old and new code over the same recordings on the same machine: the engine's existing test sets and the 101 real videos. The method is in the engine's `docs/VERIFY.md`.

**One change at a time matters.** If steps 1 and 2 happen together and a caption changes, we can't tell which one did it.

## What moves along with it

* The checking tools, since engine work continues in this repository ([decision 0003](../decisions/0003-new-repository.md)). The recordings themselves stay outside git.
* The history of what was tried and rejected. It lives in the engine's `docs/ISSUES.md` and should stay easy to find, or old experiments will be repeated.

## Things to watch

* Step 2 is the hard one. All 133 environment variables are sorted, as a first pass, in [engine-settings](../specs/engine-settings.md).
* While the move is going on, fixes made in the old engine must be carried across. A short freeze of the old engine would be simpler.

Decision: [0026](../decisions/0026-move-engine-in-steps.md).
