# Processing API

*Draft.* What the *requests* service offers to callers. Reasons are in [processing-interface](../design/processing-interface.md). Workers use a different interface: [worker-protocol](worker-protocol.md).

| call | does |
|---|---|
| `POST /v1/files` | register a file and get our ID for it, with a private upload link. A file that is already in our storage is registered by its place there |
| `POST /v1/requests` | ask for processing |
| `GET /v1/requests/{id}` | state, progress, times |
| `GET /v1/requests/{id}/result` | the result |
| `POST /v1/requests/{id}/sources` | add a translation source; no new processing |
| `POST /v1/requests/{id}/cancel` | stop it |
| `GET /v1/requests/{id}/events` | everything that happened |
| `GET /v1/requests` | list, by state, mode, file or date |
| `GET /v1/failed` | the failed requests: no result, with their reason, mode and time; filter by reason, mode and date ([0064](../decisions/0064-failed-jobs-kept-for-rerun.md)) |
| `POST /v1/requests/{id}/rerun` | run a failed request again, in its own mode unless the call names another (`"mode": "cpu"`). It goes through the usual states and events |
| `POST /v1/failed/rerun` | run all failed requests again, or those matching a filter (for example every `gpu_unavailable` from last night), each in its own mode unless the call names one for all |
| `GET /v1/sources` | translation sources, with language, status and credit line |
| `GET /v1/capacity` | expected wait now, for CPU and GPU |

## Registering a file

```json
{ "kind": "raw_video", "video": "v_7k2m" }
```

* `kind` is `raw_video`, `audio` or `silent_video`. The last is only stored.
* `video` is our ID of a video this file belongs to. Leave it out for the first file of a video, and we make one.
* The answer has `file`, `video` and the upload link.

## A request

```json
{
  "file": "f_93ax",
  "mode": "gpu",
  "sources": ["yusuf_ali"],
  "turn_key": "u_81f3",
  "options": { "waqf": false },
  "force": false
}
```

* Required: `mode`, and either `file` or `video`. With `video`, its separate audio is used if there is one, otherwise the raw video.
* An optional `Idempotency-Key` header lets a caller repeat a request after a lost connection without starting a second one.

## State and progress

```json
{
  "id": "r_5521", "state": "processing",
  "progress": 0.4, "doing": "listening", "seconds_left": 50,
  "mode_asked": "cpu", "mode_used": "gpu", "moved": true,
  "times": { "identify": 0.8, "queue": 38.0, "start": 7.3 }
}
```

`doing` is only there to be shown. States are in [jobs-and-events](jobs-and-events.md).

## Why a request fails

`file_not_found`, `not_audio`, `too_long`, `source_not_allowed`, `gpu_unavailable` or `cpu_unavailable` (no worker of that mode can work; try later or use the other mode, [0062](../decisions/0062-no-gpu-means-a-clear-failure.md)), `out_of_memory`, `stuck`, `internal_error`. New ones may be added.

## The result

```json
{
  "format": 1, "result": "p_40c1",
  "recitation_found": true, "check_advised": false,
  "engine": { "version": "0", "build": "…" },
  "captions": [
    { "kind": "verse", "start": 1.2, "end": 5.8,
      "parts": [ { "surah": 1, "ayah": 2, "first_word": 1, "last_word": 4 } ],
      "arabic": "…", "word_times": [[1.2, 1.9]], "ends_verse": true, "unsure": false }
  ],
  "translations": {
    "yusuf_ali": { "language": "en", "credit": "…", "text": ["…"] }
  }
}
```

* All fields of a caption are explained in [processing-result](processing-result.md).
* `text` has one entry per caption, in the same order.
* Times count from the start of the file that was processed.
* Fields may be added within `format` 1. Removing one or changing its meaning needs `format` 2.
