# 2026-12-23: the requests service is the main backend; uploads go straight to storage

## What the owner said

Looking at the system-design board, which showed a separate business backend as the only caller:

> "lets treat the quran service as the main backend we will split it if we need to later when we are building the full app, so the external user or front end are to communicate with the backend."

> "they can either upload audio or video either to the backend directly or send it to the object store directly but the main flow is for the front end to send the audio or video to the object store directly"

Recorded as decisions 0067 (main backend) and 0068 (two upload paths, straight to storage the main one) in [decisions](../decisions.md). "External user" is read as people using our front end, and later outside clients of the same API.

## What follows from it (engineering, decision 0069 and refinements)

When the front end calls us straight from people's phones, several things the old design left to "the caller" become ours:

| before | now | why |
|---|---|---|
| the caller had one key and saw its own requests | each app install gets a **guest identity** and token; a user sees only their own files and requests; **operator key** for us | a public API needs to know who is calling before accounts exist; accounts attach to the guest later |
| the caller sent a turn key | **the turn key is the guest identity, set by us** | a client choosing its own key could take extra turns |
| the caller was told by webhooks | **the app asks**, with `poll_after` in each answer; push notifications and webhooks for outside clients come later | a phone can't receive webhooks |
| "list failed, rerun one or all" for the one caller | **a user reruns their own; the full list and reruns of many are operator calls** under `/v1/ops/` | one user must not see or rerun everyone's requests |
| `force` for the caller | **operator only** | forcing processing costs money and needs no user |
| a file was registered with an upload link | **two upload paths**: signed links straight to storage (one link up to 100 MB, multipart above, resumable part by part), or streamed through the API up to 100 MB; a file counts only once **confirmed and checked** | big videos never pass through our server; the client never chooses where it writes |
| limits per caller against mistakes | limits **per guest and per network address**, also on uploads and new guests; the API behind a proxy that ends HTTPS and absorbs floods | the API faces the internet |

Business logic (accounts, plans, payments) will be a module of the requests service when designed, split out only if the full app needs it.

## Open for the owner

**Until plans exist, who may choose GPU?** Suggested: everyone, with a daily GPU spending limit as the safety net.

**Answered by the owner: "yes"** (decision 0070). Engineering filled in the details: the reason is `gpu_daily_limit`; the day ends at midnight UTC; running jobs finish, so a day can go over by at most the jobs running at that moment; CPU-to-GPU moves stop for the rest of the day; the limit is a pool budget in the job system, counted from the cost the GPU workers report for each call; it starts at $2 a day, a setting ([queues](../queues.md#the-daily-gpu-spending-limit)).

## To check when building

Whether Cloudflare R2's signed upload links can pin the content length, and how its multipart upload is completed; the design only needs "one place, declared size, expires", checked again when the file is confirmed.

**Checked on 2026-12-24:** yes on both counts ([storage compatibility](2026-12-24-storage-compatibility.md)).
