# Tests across the systems

The real programs, each as a process of its own: the backend, Jobline, the extract worker and pretend workers, with a real Postgres and a real SeaweedFS. Only the engine isn't real: its captions and texts are made up (`stand_ins.py`), because its models aren't in the repository. Its result says which tone it heard, so that a test notices captions of another recording. What one system promises by itself is tested beside its code; here is what they promise together.

| file | shows |
|---|---|
| `test_whole_path.py` | a file from its registration to its confirmation, a recording from its upload to its captions, the same with the `quranp` command, what is refused, an echo from the call to its answer, and that one request is one trace |
| `test_modes.py` | a GPU request fails alone without a GPU, and with one takes the CPU job that waits for the same sound along |
| `test_outages.py` | `/readyz` names what is away, and everything recovers; and an extract worker that storage refuses leaves without failing a job |
| `test_killing.py` | the backend, Jobline and the workers for `echo` jobs are killed at random, and still everything that was accepted is done, once |
| `test_killing_requests.py` | the same for requests, with the extract worker and the one that stands in for the CPU agent killed in the middle of a job: no request is lost, each sound is processed once, and no recording stays behind |
| `test_killing_processing.py` | the real CPU agent, with engines that only pretend (`pretend_agent.py`): agents and engines are killed in the middle of jobs, and still every job has one result; and an agent whose engine can't be started leaves without failing a job |

Run them with `just check-together`. They need Docker and Go.
