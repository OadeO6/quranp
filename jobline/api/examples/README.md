# Example messages

`valid/` holds messages both sides must read and write back unchanged; `invalid/` holds messages both sides must refuse. `invalid-for-the-server/` holds messages the server refuses although the Python models would let them through; the Python libraries never write them. The Go server's tests and the Python libraries' tests read the same files, so the two can't come to understand a message differently.

A file is named after its schema and its case: `client/NewJob.minimal.json` is a `NewJob` of `client.yaml`.
