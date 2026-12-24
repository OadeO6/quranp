# 2026-12-24: storage compatibility check, R2 and SeaweedFS

The owner gave access to R2 credentials (`~/.env.r2`, never copied anywhere) to create a bucket and check compatibility, "avoid using the bucket for too many testing", and to make sure the local stand-in can be replaced by R2 with a simple config. Nothing of the product was built: one throwaway script, run three times.

## How

One script, using only the five settings the backend will have: `S3_ENDPOINT`, `S3_REGION`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET`. The same script ran against each store; **only those five values changed**. It used boto3 to make the signed links, as the backend will, and plain HTTP to upload, as a phone will. It removed its own test objects at the end. About 20 requests on R2.

## Results

| check | R2 | SeaweedFS 4.59, authentication on | SeaweedFS, no authentication |
|---|---|---|---|
| create the bucket through the S3 API | pass | pass | pass |
| signed upload with the declared type | pass | pass | pass |
| the same link with another type is refused (403) | pass | pass | **accepted** |
| `content-length` is a signed header of the link | pass | pass | pass |
| a bigger body than the signed size is refused (403) | pass | pass | **accepted** |
| the signed size uploads | pass | pass | pass |
| multipart: each part through its own signed link, ETag returned | pass | pass | pass |
| a part bigger than its signed size is refused (403) | pass | pass | **accepted** |
| multipart completed by us; HEAD shows the total size and the type | pass | pass | pass |
| HEAD after a single upload shows size and type | pass | pass | type wrong (the refused upload had overwritten it) |
| signed read link (1 hour) | pass | pass | pass |
| 14 checks | **14/14** | **14/14** | 10/14 |

## What it settles

* **A signed upload link pins the file's size on R2.** The size is signed as `Content-Length`, and a bigger body is refused, for a single upload and for each part of a multipart upload. The type is pinned the same way. This was the open check in the upload design ([requests](../requests.md#uploads)); checking the size again at confirmation stays, as a second line.
* **Multipart works with one signed link per part**, completed by our backend with the parts' ETags.
* **R2 and SeaweedFS are swapped by five settings.** R2 takes region `auto`; both work with path-style addressing.
* **SeaweedFS must run with S3 authentication on.** Without it, it accepts uploads R2 refuses, so local tests would pass for things that fail in production. The local setup ships an S3 identities file with development keys.
* **A phone must send exactly the declared `Content-Type` and `Content-Length`** with its upload; the API's answer will say which headers to send.

## Left behind

* The R2 bucket **`quranp-dev`**, empty, kept for development and the occasional real-storage test.
* Nothing else: both SeaweedFS containers were removed; the script stays in the session's scratch folder, outside the repository.
