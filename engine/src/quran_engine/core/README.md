# The engine's core

The decoding and the repair passes that make the engine accurate, as they came from its old repository (`~/quran_exp/engine1-fork` at `6948987`), with their history.

* **Its logic is not changed in passing.** What looks odd here was tuned over 30 rounds of listening. A change of any kind goes through the caption gate ([how](../../../../docs/engine.md#how-the-engine-moves)).
* **`git blame` says why.** The files keep their old formatting, outside ruff and mypy, because reformatting would hide that history ([0092](../../../../docs/decisions.md#the-engine)). The old repository's `docs/ISSUES.md` says what was tried and rejected.
* **Nobody outside `quran_engine` imports it.** The package's own modules around it, `audio`, `translate` and `process`, are what the rest of the repository uses. They are formatted, typed and tested like all our code.
* **Say where the bundle is first**, with `quran_engine.places.use(...)`: several modules read their tables when they are imported.
