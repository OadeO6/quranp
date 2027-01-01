# Processing API

*Draft until something is built on it.* What *requests*, our main backend, offers to the front end and other callers. Why it works this way: [requests](../requests.md). Workers use another interface: [worker-protocol](worker-protocol.md).

* **HTTPS only.** Every call carries `Authorization: Bearer <token>`: a guest token, or an operator key ([requests](../requests.md#who-is-calling)).
* Every call carries a `traceparent` header (the front end may leave it out; we start one).
* Any `POST` may carry an `Idempotency-Key` header, so a client can repeat it after a lost connection without anything happening twice ([below](#asking-twice)).

## Calls

**Built so far:** the calls marked ●. Their exact form is [`contracts/api/openapi.json`](../../contracts/api/openapi.json), which the backend produces.

| call | who | does |
|---|---|---|
| ● `POST /v1/guests` | anyone; later limited per network address | a new guest identity and its token, once per app install |
| ● `POST /v1/files` | user | register a file; get our ID for it and its upload link(s) |
| `PUT /v1/files/{id}/content` | user | upload through the API instead, up to 100 MB, streamed to storage |
| ● `POST /v1/files/{id}/complete` | user | confirm a direct upload (with the parts' tags for a multipart upload) |
| ● `GET /v1/files/{id}` | user | the file's state: `registered` or `uploaded` |
| `POST /v1/requests` | user | ask for processing |
| `GET /v1/requests/{id}` | user | state, progress, times, and when to ask next |
| `GET /v1/requests/{id}/result` | user | the result |
| `POST /v1/requests/{id}/sources` | user | add a translation source; no new processing |
| `POST /v1/requests/{id}/cancel` | user | stop it |
| `GET /v1/requests` | user | their own requests, by state (for example `failed`), mode, file or date |
| `POST /v1/requests/{id}/rerun` | user | run their own failed request again, in its own mode unless the call names another (`{"mode": "cpu"}`) |
| `GET /v1/sources` | user | translation sources, with language, status and credit line |
| `GET /v1/capacity` | user | expected wait now, for CPU and GPU, and whether the GPU is closed for the day by the spending limit, until when |
| `GET /v1/ops/requests`, `GET /v1/ops/requests/{id}/events` | operator | anyone's requests, and everything that happened to one |
| `GET /v1/ops/failed` | operator | all failed requests: reason, mode and time; filter by reason, mode and date |
| `POST /v1/ops/failed/rerun` | operator | rerun all failed requests, or those matching a filter (for example every `gpu_unavailable` since last night), each in its own mode unless the call names one for all |
| ● `POST /v1/ops/echo`, `GET /v1/ops/echo/{id}` | operator | send an echo through the whole job system and look what came back: the smoke test after every deployment |
| `POST /v1/ops/files` | operator | register a file already in our storage, by its place |
| ● `/healthz`, `/readyz` | anyone | alive (`/healthz`), and able to work (`/readyz`: 200 or 503); an operator also learns what each check found |

A user only ever sees their own files and requests. Asking for someone else's answers "not found".

## Asking twice

A client that sends an `Idempotency-Key` can repeat a call whose answer it never got. For 24 hours ([settings](settings.md)):

* **The same key, call and body** get the first answer again, status and all. Nothing is done a second time, even when both calls arrive at the same instant.
* **The same key with another body or on another call** is refused with `422 idempotency_key_reused`: it is a mistake in the client. "The same body" means the same bytes.
* **Only an answer that changed something is kept.** After an error the same key can be tried again.
* **After 24 hours** a key is forgotten, and the call counts as new. An upload link lives just as long, so a repeated answer never holds a dead link.

**The key** is a random string the client makes for each thing it wants done, 22 to 200 letters, digits, `-` or `_` (a UUID will do; 128 random bits are better). Anything else is refused with `400 idempotency_key_invalid`. **Keys belong to the caller:** two callers using the same key never meet. `POST /v1/guests` has no caller yet, so there the key alone decides who gets the answer, the new token; that is why it must be random and kept as secret as a token.

**How it is kept** ([data](data.md#the-requests-database)):

* The answer is saved **in the same transaction as the change it reports**, so a crash leaves both or neither.
* We store only a hash of the key, and the answer encrypted with a key derived from it. So nobody can read a guest's token from the database, and tokens still exist there only as hashes ([who is calling](../requests.md#who-is-calling)).

## Registering and uploading a file

```json
POST /v1/files
{ "kind": "raw_video", "video": "v_7k2m", "size": 48211337, "content_type": "video/mp4" }
```

* `kind` is `raw_video`, `audio` or `silent_video`. The last is only stored.
* `video` is our ID of the video this file belongs to. Leave it out for a video's first file, and we make one.
* `size` is required and checked: the upload links cover only that size, and a file over the limit is refused here.

The answer, for a file up to 100 MB:

```json
{ "file": "f_93ax", "video": "v_7k2m", "state": "registered",
  "size": 48211337, "content_type": "video/mp4",
  "upload": { "method": "PUT", "url": "https://…signed…", "expires_at": "…",
              "headers": { "Content-Type": "video/mp4", "Content-Length": "48211337" } } }
```

The upload must carry exactly these `headers`; storage refuses another size or type.

For a larger file `upload` holds one signed link per part, with the bytes that belong to it:

```json
"upload": { "method": "PUT", "expires_at": "…", "parts": [
    { "number": 1, "first_byte": 0, "size": 16000000, "url": "https://…signed…",
      "headers": { "Content-Length": "16000000" } }, … ] }
```

The client uploads the parts, in parallel or not. **A part that fails is sent again with the same link**, on its own. Storage answers each with an `ETag` header, and the client confirms the file with all of them:

```json
POST /v1/files/f_93ax/complete
{ "parts": [ { "number": 1, "etag": "…" }, { "number": 2, "etag": "…" } ] }
```

Each part is named exactly once. If storage has no part with one of these tags, the answer is `409 parts_differ` and the upload stays open: send what is missing and confirm again. For a single upload, `complete` has no body. Either way, *files* checks the object and answers with the file in state `uploaded`. Confirming twice is harmless.

A video has at most one confirmed file of each kind ([0086](../decisions.md#the-three-systems)). The video groups the files of one recording for the app; processing always works on one file ([0088](../decisions.md#the-three-systems)).

## Errors

Every error is an [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) problem: `{"type": "about:blank", "title": …, "status": …, "code": …, "detail": …}`. A client decides by `code`; the texts are for people and may change. New codes may be added: treat an unknown one by its HTTP status.

| status | code | means |
|---|---|---|
| 400 | `invalid` | what was asked for makes no sense, for example an audio file with a video's type |
| 400 | `idempotency_key_invalid` | [asking twice](#asking-twice) |
| 401 | `unauthorized` | no token, or one we don't know |
| 403 | `forbidden` | a guest on a call for operators |
| 404 | `not_found` | there is no such thing, or it is somebody else's; the answer doesn't say which |
| 409 | `file_not_uploaded` | the file isn't in storage |
| 409 | `file_differs` | storage has another size or type than was announced |
| 409 | `parts_differ` | storage doesn't have the parts that were named; the upload can go on |
| 409 | `video_has_this_kind` | the video already has a confirmed file of this kind |
| 413 | `file_too_large`, `too_large` | over the largest file; or a message over 1 MiB |
| 422 | `invalid` | the message isn't as it should be; `fields` names what is wrong |
| 422 | `idempotency_key_reused` | [asking twice](#asking-twice) |
| 500 | `internal_error` | a fault of ours |
| 503 | `unavailable` | something we need is away; try again after `Retry-After` seconds |

## A request

```json
{
  "file": "f_93ax",
  "mode": "gpu",
  "sources": ["yusuf_ali"],
  "options": { "waqf": false }
}
```

* Required: `mode` and `file`: **one source file**, `uploaded`, of the kind `raw_video` (we extract its audio) or `audio` (we bring it to our working form). A `silent_video` can't be processed. A request never names a video and lets us choose ([0088](../decisions.md#the-three-systems)).
* The file must be `uploaded`; otherwise the call is refused with `409 file_not_uploaded`, and no request is made.
* `sources` defaults to the default source. A source marked "unavailable" needs `"allow_unverified": true`.
* There is no turn key in the call: it is the caller's guest identity, set by us.
* `"force": true` (process again even if a result exists) is for operators only.

## State and progress

```json
{
  "id": "r_5521", "state": "processing",
  "progress": 0.4, "doing": "listening", "seconds_left": 50, "poll_after": 2,
  "mode_asked": "cpu", "mode_used": "gpu", "moved": true,
  "times": { "identify": 0.8, "queue": 38.0, "start": 7.3 }
}
```

`doing` is only there to be shown. `poll_after` says in how many seconds to ask again. States are in [events](events.md).

## Why a request fails

| reason | means |
|---|---|
| `file_not_found` | the file isn't in storage any more |
| `not_audio` | the file can't be read as audio |
| `too_long` | over the longest recording accepted |
| `source_not_allowed` | a source marked "unavailable" without `allow_unverified` |
| `gpu_unavailable`, `cpu_unavailable` | no worker of that mode could work for longer than the grace period. Rerun later, or in the other mode |
| `gpu_daily_limit` | the day's GPU spending limit is used up. Rerun after midnight UTC, or in CPU mode |
| `out_of_memory` | it failed on a machine with more memory too |
| `stuck` | it hung twice |
| `internal_error` | the engine failed twice |

New reasons may be added; a client treats an unknown one as a failure. Refusals at the door (bad token, `file_not_uploaded`, over a limit) are ordinary HTTP errors, not failed requests.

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

* Every field is explained in [result](result.md).
* `text` has one entry per caption, in the same order.
* Times count from the start of the file that was processed.
* Fields may be added within `format` 1. Removing one or changing its meaning needs `format` 2.

## Being told instead of asking (later)

* **Push notification** to the app when a request is done or failed: a `push` background job, once the app registers a device token with its guest identity.
* **Webhooks** for outside clients with a server: CloudEvents 1.0, signed, at each change of state, repeated less and less often for a day until received; each has an ID, so a repeat can be ignored.
* Whatever arrives, the answer to `GET /v1/requests/{id}` is what counts.
