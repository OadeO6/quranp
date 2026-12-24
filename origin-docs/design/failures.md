# When things fail

| what happens | what we do |
|---|---|
| the file is not usable audio, or too long | refuse it before the queue, with a clear reason; no retry |
| the engine runs out of memory | try once more on a machine with more memory |
| a machine disappears, or Modal interrupts a container | start the job again from the beginning on another worker |
| a job is stuck | record where it hangs, stop it, try once more elsewhere |
| the engine has an internal error | try once more elsewhere; a second time, fail and alert |
| a server keeps failing | stop sending it work; alert |
| a Modal account runs out of credit, is blocked, or has a broken deploy | stop using it for a while; the other accounts go on; alert |
| every GPU account is unavailable for longer than the grace period | new and waiting GPU requests fail with `gpu_unavailable`; running ones carry on ([0062](../decisions/0062-no-gpu-means-a-clear-failure.md)) |
| no node is alive for longer than the grace period | the same for CPU: `cpu_unavailable` |
| any failure | the job is kept in the list of failed jobs and can be run again by hand ([0064](../decisions/0064-failed-jobs-kept-for-rerun.md)) |
| the *jobs* service is down | running jobs finish and store their results; nothing new starts; workers report when it is back |
| another of our services is down | requests that need it wait, and go on when it is back; running jobs don't notice |
| a translation can't be made | tried again by itself; the processing result is safe |
| object storage is down | jobs wait and try again; they are not marked failed |
| the caller can't be reached with an event | sent again, less and less often, for a day; asking always works |

**Retries are limited.** A recording that breaks the engine twice is set aside, so it can't take down one machine after another.

**There is one of each service, and one database server.** That is accepted for the first launch, because jobs survive a restart. It should be looked at again before the social platform.
