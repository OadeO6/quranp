# The processing result

*Draft.* What the engine's `process` returns, and which part callers see in [the API's result](api.md#the-result). The starting point is the engine's present format (its `docs/SCHEMA.md`), cleaned up.

## A caption

| field | meaning | callers see it |
|---|---|---|
| `kind` | `verse`, `basmala` or `istiadha` (the opening formulas, which aren't numbered verses) | yes |
| `parts` | which words of which verses: a list of `{surah, ayah, first_word, last_word}` | yes |
| `start`, `end` | seconds from the start of the file | yes |
| `arabic` | the text | yes |
| `word_times` | start and end of each word | yes |
| `ends_verse` | the caption finishes a verse | yes |
| `repeat` | the reciter went back: these words were already shown | yes |
| `quoted` | Quran quoted inside a talk or a prayer, not a recitation | yes |
| `same_text_as` | other verses with the same sound; the right one was chosen from the context | yes |
| `unsure` | the engine doubts this caption | yes |
| `doubt` | why: `weak_sound`, `short_lookalike`, `too_fast` | no |

**Why `parts` is a list:** some captions run from the end of one verse into the next (25 of 877 in a set of 101 real videos). Today that is one verse plus a separate list for the rest, which is easy to overlook. One list treats every caption the same way.

## The whole recording

| field | meaning | callers see it |
|---|---|---|
| `duration` | seconds | yes |
| `recitation_found` | is there any caption? | yes |
| `check_advised` | a person should look at this | yes |
| `warnings` | codes, for example words missing, or sound that no caption explains. Callers also get those about their own file, such as `audio_shorter_than_declared`; that one advises a check. They aren't stored with the result, because others whose file has the same sound share it | yes, as codes |
| `surahs` | what was recited, and how much of it | yes |
| `made_by` | engine version, build, processing version, mode, type of processor; later whether it was moved | version and build only |
| `timings` | seconds spent on each part | no |

## The translation

`translate` takes a result and a source, and returns one text per caption in the same order, plus the source's language and credit line and the translation version. A text can be `…` when the translator put those words into the neighbouring caption.
