# Writing the brief

Read this before writing a `TASK.md` for the helper. When to dispatch, what the helper may see, which model to use and the two checks before the real run are in `SKILL.md`. This file covers only the brief itself.

The helper knows nothing you have not written down. It has not seen your conversation, the user's project or the reasons behind the task. Write the brief for a capable stranger.

## The seven sections

`dispatch new` creates a `TASK.md` with these seven sections. Fill in every one.

1. **Purpose**: what the result is for, who will use it, and what decision it feeds into.
2. **Known facts, with sources**. If you removed or changed private content in the materials, list what you changed here: which files and passages. Then the helper will not report the gaps as findings.
3. **Deliverable**: the file name and what goes in it.
4. **Scope**: what the helper may read and change, and what it must not touch.
5. **Done when**: how you will judge the result, written before the run.
6. **When unsure**: say it is unsure and why. Do not guess.
7. **After it leaves the workspace**: where the result goes next, and the worst thing that could happen there.

## What to add for each kind of task

The kinds below are about the work the helper does, not the moments in `SKILL.md`; one task can be of several kinds.

| Kind of task | Add to the brief |
|---|---|
| Independent plan | Give the problem, the constraints and the facts, not your own plan, so the two plans are really independent |
| Code | Who calls it; time and spending limits; what happens when an outside service fails, when a run is cut off halfway, and when the input is much larger than expected |
| Research | What sources count; how recent they must be; quote the source for every claim; if nothing is found, say where it looked |
| Investigating after you are stuck | Give the symptoms, the exact commands and their output, and what you tried; leave out your theory of the cause |
| Critical review | Give only the data, the conclusion and the code, not your reasoning; say what to attack |
| A conclusion that rests on numbers | Recompute the key numbers with its own code, and hand in the code and the intermediate results |
| Batch work | Try a sample first; reconcile the totals; say which content may be changed |
| Long output | Write it in parts, saving each part as it is finished |
| Cold read | Give only the document. Ask open questions: what it sets out to do and why, what is decided and what is not, what the reader would do next, where someone might misunderstand it. For instructions, ask the helper to follow the steps |
| Blind review | Two stages. First give only the source and have the helper list what it must cover, then freeze that list. Only then give the work under review. To mark an item as covered, the helper must quote the sentence that covers it. A one-stage blind review reports everything as covered |

## Findings you can check

Reviews, blind reviews and cold reads produce a list of findings. Ask for a quote from the source for each finding, so you can run `dispatch verify` on it. `verify` recognizes two forms, so name one of them in the brief:

- a table column headed `Quote`;
- a line that starts with `Source (<file name>):`.

Anything else, such as a bullet that reads `- README.md: "…"`, is not checked at all.

Ask for short, continuous quotes: no ellipses joining two fragments, and no `|` inside a table cell. Quotation marks around a quote are fine. A finding about something missing has nothing to quote: ask for `(gap) anchor: <a nearby sentence>` in the `Quote` cell, and `verify` checks the anchor.

## Keeping costs down

Most of the cost of a task comes from two places: the output, including the model's reasoning, and the context that the helper sends again at every step. A research task that runs for a hundred steps or more, with the context grown to hundreds of thousands of tokens, costs the most.

- **Split big tasks.** If a task covers a dozen questions or will take a hundred steps or more, split it by question into several tasks. Each has a smaller context and is easier to check.
- **Short reports; save web pages before searching them.** The workspace rules that `dispatch new` writes already tell the helper to keep each item to a few sentences, not to repeat the materials, and to save a web page to `scratch/` before searching it. Repeat this in the brief only if this task is an exception.
- **Reasoning effort.** Set it with `new --effort` or `run --effort`. The values each helper accepts, and its default, are in `references/adapters.md`. Brief reviews use low effort by default: in one test, low effort found almost the same problems in a brief as high effort, at less than half the cost.

## Preparing materials

For a review or a blind review, give the helper exactly what the work under review was based on. Do not trim or edit it, or the helper will judge something different from what was actually used.

The helper cannot change anything in the materials folder. Code it should change goes at the top of the workspace, copied without its `.git` folder: `dispatch check` refuses a git repository anywhere in the workspace, because the tool runs git outside the sandbox. If the code needs packages installed, create or run the task with `--deps`.
