# Tests across the systems

The real programs, each as a process of its own: the backend, Jobline and pretend workers, with a real Postgres and a real SeaweedFS. What one system promises by itself is tested beside its code; here is what they promise together.

| file | shows |
|---|---|
| `test_whole_path.py` | a file from its registration to its confirmation, an echo from the call to its answer, and that one request is one trace |
| `test_outages.py` | `/readyz` names what is away, and everything recovers |
| `test_killing.py` | every program is killed at random, and still everything that was accepted is done, once |

Run them with `just check-together`. They need Docker and Go.
