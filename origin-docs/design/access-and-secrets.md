# Access and secrets

This is about programs, not people. Accounts and sign-in belong to the business logic ([later](../later.md)).

| who | proves itself with | may |
|---|---|---|
| a **caller** (our business backend, the command-line tool) | its own key | use *requests*, and see only its own requests |
| a **CPU agent** or a **GPU worker** | its own key | use the workers' side of *jobs* |
| a **Modal container** | nothing: it never contacts our services | – |
| **our services** among themselves | a private network, and a key per service | call each other |

* **One key each.** Losing one means withdrawing that one, and nobody else notices.
* **Keys are stored as hashes** on our side, so reading our database doesn't reveal them.
* **Files are never public.** Whoever needs one gets a link to that single file, which stops working after an hour. A link for a long upload lasts longer.
* **A Modal account's own token** exists only in the GPU worker of that account. *Jobs* never sees it.
* **Secrets are not in the repository**, and not in a container image. They are given to a service when it starts.
* **Workers learn nothing about people.** They get a job number and a link to the audio.

## Limits against mistakes

A caller stuck in a loop could fill the queues. So each caller has a limit on requests per minute and on jobs waiting at once, generous enough that normal use never reaches it. This protects the system; it is not a business limit.
