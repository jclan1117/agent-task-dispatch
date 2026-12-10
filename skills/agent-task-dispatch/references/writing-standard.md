# Writing standard

This standard covers what you and the helper write for the user: reports, plans, reviews, documents and replies. It does not cover fiction, diaries, scripts or marketing copy.

Each task workspace gets a copy of this file, so the helper writes to the same standard and checks written work against it. To use your own standard instead, set `file` under `[writing_standard]` in the configuration to its path; set `heading` too if the standard is one section of a longer file.

## Before writing

Decide who the reader is, what they should know after reading, and what they should be able to do. For a plan or a document for outsiders, put this in the opening lines.

A plan also says what it will not do: things that could reasonably have been goals but were decided against. "Don't break anything" is not one of them; it is a goal stated backwards.

## What to write, and how much

How much space a point gets depends on three things: whether the reader will base a decision on it, how easy it is to misread, and how complex the evidence is. It does not depend on how often it came up in discussion, or on how much material the writer has.

Write only what still holds, and is still useful, once the conversation that produced it is over.

## Order

Follow the order of the questions in the reader's head, usually: what is it, what does it mean for me, what do I do. Put the principle and the general case first; put details, exceptions and conditions after them, one level down. Do not follow the order in which things were discussed.

Cover each subject in one place. Put anything several subjects share, such as a measuring method, in a place of its own. Give items of the same kind the same heading level and the same depth.

## Wording

- Plain words, one point per sentence. Every clause adds something new. Stop when the point is made; do not repeat it in other words for emphasis.
- Use the word that means exactly what you mean. Write criteria and checks so the reader can tell whether they were met. "Make it clear" or "do it well" cannot be checked; say what must be clear and what "well" means.
- If a term could mean several things, say what it means the first time it appears, then use only that term.
- Name the person or thing you mean. Do not write "the author", "this point" or "the table above" and leave the reader to guess.
- Do not copy the user's casual phrasing into rules or plans; write what it means. When quoting the user as evidence, mark it as a quote.
- No slogans, balanced antitheses or aphorisms. No jargon or empty packaging words. No scare quotes to make an idea sound deep. No invented codes in place of saying what you mean.

## Revising

- **Answer first, edit later.** While the user is still discussing a document, answer their questions in the conversation. Edit the document once the discussion has settled and the user agrees.
- **Rewrite; do not pile on.** Before changing a section, write one or two sentences saying what the section is now for. Then write the whole section again from that, using the old sentences only as material. When a new statement replaces an old one, change the original text; do not add "Update: …". Record the history in the project's log, not in the document.
- **After a mistake, fix the rule, not just the case.** Write what the rule should achieve, not a ban aimed at this one mistake. Then ask: would someone who never made this mistake find the rule reasonable?

## After writing

- **Read the whole document again from the top.** Check for errors, outdated statements, repetition, contradictions, gaps, a confused order, anything a reader who missed the discussion would not follow, and sentences that break the Wording rules above or show a tendency from the table below. Check the last item sentence by sentence. The aim is to confirm the whole document still holds after the change, not only the part you changed. Fix what you find before you hand it over.
- **Cold read.** For a plan or a document for outsiders, before anyone acts on it and before you deliver it, have someone who was not in the discussion read it. Give them only the document. Ask them to say, in their own words: what the document is meant to achieve and why; what is decided and what is not; what they would do next; what is guesswork; where someone might misunderstand it. Do not ask yes-or-no questions such as "Is this clear?": a reader can say yes and still do the wrong thing. Compare their answers with what you meant; every mismatch is something to fix. For instructions, have them follow the steps.
- **Wording review.** A cold read shows whether readers understood; it does not show whether the sentences are well written, and a writer checking their own wording tends to skim. So for a document for outsiders, before you deliver it, have someone other than the writer read it sentence by sentence as a native reader of its language would, against the Wording rules and the table below, and list every sentence that reads badly, sounds translated, sounds machine-written or uses an imprecise word, each with the original sentence and a suggested rewrite. It does not replace your own sentence-by-sentence check; do that first. If the document exists in several languages, review each language separately.

## Known tendencies in AI writing

Check your draft against this table.

| Tendency | What to do instead |
|---|---|
| Padding to a count or a symmetry: three points everywhere, every section the same length | Write as much as there is |
| Invented sources; numbers worked out in your head | Check sources yourself; compute numbers with code |
| Overstating: one study presented as settled fact | Say who was studied and how many |
| The decisions the user must make are scattered through the text, and their number or wording changes from place to place | Put them in one numbered list; leave out anything that does not need the user's agreement |
| Writing the current state of something (a project's progress, a figure) as if it will never change | Give the date it was true, or link to where the current state is kept |
| A concept the reader does not know appears out of nowhere; steps in the reasoning are skipped | Before writing, lay out the chain of reasoning from the reader's background, and introduce each concept where the chain needs it, with a line on where it comes from |
| Presenting a skeleton or placeholder as finished | Say in the status that it is a placeholder, and what is missing |
| Translationese: following another language's sentence structure line by line, most common when a document has a version in another language | Rewrite for readers of this language instead of translating sentence by sentence; then have the wording reviewed |
