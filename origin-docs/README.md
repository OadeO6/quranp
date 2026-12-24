# Documentation map

> **Origin docs, kept as they were on 2026-12-23.** The main source of truth is now [`../docs/`](../docs/README.md). This folder is still a source of truth for the full record: the reasons and rejected options of each decision, the research with its sources, and the discussions. Where the two disagree, `docs/` wins. This folder is no longer edited ([note](../docs/notes/2026-12-23-new-docs.md)).

This folder holds what we currently think, why we think it, and what we have ruled out so far. **Nothing here is a fixed specification.** It is our current take, and anyone working on the project, person or agent, is expected to challenge it when they see a better way.

New here? Read [overview.md](overview.md), then [open-questions.md](open-questions.md). Go deeper only where you need to.

## What lives where

| place | holds | how it changes |
|---|---|---|
| [overview.md](overview.md) | **summary** of the whole system on one page | rewritten when the design changes |
| `context/` | [product and scope](context/product-and-scope.md), [requirements](context/requirements.md), [facts](context/facts.md), [scale and cost](context/scale-and-cost.md), [the social platform in mind](context/social-platform-in-mind.md) | facts change when something is measured again |
| [design/](design/README.md) | how each part works, one topic per file | edited in place; always describes the current take |
| [specs/](specs/) | exact details others will code against: the [API](specs/processing-api.md), [calls between services](specs/service-contracts.md), [worker protocol](specs/worker-protocol.md), [result](specs/processing-result.md), [states and events](specs/jobs-and-events.md), [data](specs/data.md), [settings](specs/settings.md), [engine settings](specs/engine-settings.md) | edited in place; drafts until something is built on them |
| [decisions/](decisions/README.md) | one file per decision: the reason, the options, what would change our mind | a changed decision gets a new file; the old one stays and points to it |
| [discussions/](discussions/README.md) | what was said, considered and corrected, by date | added to, not rewritten |
| [research/](research/) | what we looked up, with sources | dated; checked again when it matters |
| [diagrams/](diagrams/) | pictures of the design, copied from the live board | the text pages win |
| [open-questions.md](open-questions.md) | what is undecided, and what must be measured | items leave when they are answered |
| [risks.md](risks.md) | what could hurt us | reviewed as the design moves |
| [building-order.md](building-order.md) | in which order it could be built | changes with the design |
| [later.md](later.md) | what will come but isn't designed now, and **choices to revisit** | ideas are added; they move out when their time comes |
| [glossary.md](glossary.md) | the words we use | |

## Rules that keep this usable

1. **Every detail has one home.** Other files link to it. Numbers live in [context/facts.md](context/facts.md), settings in [specs/settings.md](specs/settings.md), reasons in `decisions/`.
2. **Summaries are marked as summaries.** `overview.md` and the README files repeat details from elsewhere on purpose. If a summary disagrees with the detailed file, the detailed file is right and the summary needs fixing.
3. **Small topics share a file; a topic gets its own file when it can be argued about on its own.** Split a file when it covers two such topics.
4. **Say how sure we are.** Mark numbers as measured, published, or estimated. Decisions carry a confidence level.
5. **Keep what we rejected, and why.** Otherwise someone will spend a week trying it again.

## How to challenge something

You need an argument or a number, not permission.

1. Add it to "Challenges" in [open-questions.md](open-questions.md), naming the file or decision you disagree with.
2. If it can be measured cheaply, say how.
3. When it is settled:
   * write a new decision file and mark the old one `replaced by`;
   * update the design file, then any summary that mentions it;
   * add a line to the discussion of that day.

Decisions made by **engineering** can be changed by whoever is doing the engineering, with a written reason. Decisions made by the **owner** can be challenged just as freely, but only the owner changes them.

Two warning signs that a decision should be reopened: we keep adding workarounds to protect it, or the "would change our mind" line in its file has come true.

Why the docs are arranged this way: [research/documentation-structure.md](research/documentation-structure.md) and [decision 0015](decisions/0015-living-docs.md).
