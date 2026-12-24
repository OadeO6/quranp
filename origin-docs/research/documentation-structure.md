# Research: how to arrange these docs

*Looked up 2026-12-21, through web searches and the front page of Diátaxis; not a deep study. Used for [decision 0015](../decisions/0015-living-docs.md).*

**The question.** How do we record discussions, considerations, facts, specifications and decisions so that people find what they need and still feel free to change it?

| source | what it says | what we took |
|---|---|---|
| [MADR](https://adr.github.io/madr), decision records in Markdown | one file per decision, with its status, the options considered and the consequences | one file per decision, with the options we turned down |
| [arc42](https://arc42.org/overview), a template for architecture documents | twelve sections, including constraints, building blocks, decisions, risks and a glossary, to be adapted to the project | separate places for context, parts, risks and a glossary. Not the twelve sections: [a book on arc42](https://leanpub.com/arc42inpractice/read) itself warns that people treat it as a form to fill in |
| [Diátaxis](https://diataxis.fr/) | tutorials, how-to guides, reference and explanation serve different needs | exact details (`specs/`, `facts.md`) are kept apart from explanations (`design/`). Guides will come when there is something to run |
| [a comparison of decision records, RFCs and design documents](https://docmost.com/blog/adr-vs-rfc-vs-design-doc/) and similar articles | discuss first, record the outcome separately, link instead of repeating. Small documents have a better chance of staying current than large ones | `discussions/` → `decisions/` → `design/`, joined by links |

**What we added ourselves**

* *Would change our mind* and *how sure* in every decision. Most templates record why something was decided, but not when to reopen it. That matters most to us.
* A place to disagree: "Challenges" in [open-questions.md](../open-questions.md).
* Numbers with IDs in one file, because the same measurements support many decisions.

**Where we differ from the usual advice.** Accepted decision files are normally never edited. We allow small clarifications; a changed decision gets a new file.
