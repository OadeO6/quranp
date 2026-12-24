# Releasing a new engine version

A new engine version can make captions worse without any error appearing. The steps are built around catching that, across every server and every Modal account.

## One current build

The *jobs* service has one setting: **the current build**. A place gets work only if it runs that build ([decision 0056](../decisions/0056-one-current-build.md)).

* **A job never runs on old code by accident.** Today a Modal deploy can be out of date, with only a warning to show for it.
* **Waiting jobs aren't tied to a build.** They go to whichever place runs the current one when their turn comes.
* **Switching, and switching back, is changing one setting.**

## The steps

1. **Check offline.** Old and new run over the test recordings, and no recording may get worse. This is the engine's existing method.
2. **Prepare it everywhere, beside the old one.** One command:
   * uploads the model bundle;
   * deploys the new build to every Modal account;
   * installs it on every CPU server.

   Places with the new build say `hello`, but get no work yet.
3. **Test it for real.** One short recording on a CPU server and in every Modal account, compared with the known result ([testing](testing.md)).
4. **Run it in the shadow** (optional). Some real jobs also run on the new build, nobody sees those results, and the captions are compared. It doubles the cost of those jobs, so the share is small.
5. **Switch.** The current build becomes the new one. Places with the old build finish what they are doing and get nothing more. CPU agents then restart their engine processes on the new build; GPU containers end as usual.
6. **Keep the previous build installed** for a while, so going back is just the setting again.

An account whose deploy failed simply has no places with the new build. The others carry the work, and the command says which one failed.

**Raising the minimum accepted version** of old results is a separate choice ([results-and-versions](results-and-versions.md)).

**For the first launch,** with little traffic, step 4 adds little. Steps 1 and 3 carry the weight.
