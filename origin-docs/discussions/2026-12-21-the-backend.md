# 2026-12-21: the backend for the first launch

## What was asked

After the docs were rearranged, the backend was the largest part without a design. The owner said: let's have that discussion. This is engineering's proposal to start it. **The owner set most of it aside the same day**: see [focus on processing](2026-12-21-focus-on-processing.md). The ideas are kept in [later](../later.md).

## What we looked at

* **App store rules** for accounts, deletion and payments, because they decide part of what a backend must do. → [research](../research/app-stores-and-sign-in.md)
* **Changing the translation of a finished result**, measured: 6–33 ms once a language is loaded, without any speech model (F26). It can therefore be answered straight away and needs no queue.
* **Which translations may be used commercially**: two of sixteen, both English (F28).
* **What a recording costs at low traffic.** Below roughly 400 a day, the GPU costs less than renting a CPU server. → [scale-and-cost](../context/scale-and-cost.md)

## What we considered

* **When to choose CPU or GPU.** We had placed it before intake. It has to come after: the choice depends on the length, and a result we already have needs no choice.
* **What to count.** Recordings, credits or minutes? Minutes match the cost on our servers, and a one-minute minimum covers the GPU's starting cost.
* **Whether a result we already had should be free.** No: people get the same thing either way, and the price shouldn't depend on luck.
* **Guests.** They can be abused, but asking for sign-up first would work against testing the market.
* **Reports of wrong captions.** Included from the start, because real mistakes can't be collected afterwards.

## What we corrected

* The earlier design passed the engine's own file on to products. Apps stay installed for months while the engine keeps changing, so products now get a format of our own. → [0034](../decisions/0034-our-own-result-format.md)

## What came out of it

Four design pages, two draft specs and nine decisions. Of these, the public result format ([0034](../decisions/0034-our-own-result-format.md)) and the measurement of changing translations (F26) are still in use.
