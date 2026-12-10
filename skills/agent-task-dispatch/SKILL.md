---
name: agent-task-dispatch
description: Hand a well-scoped task to a second agent (a different one, or an isolated instance of yourself), run it in a sandbox, then check the result before it lands. Use when a second, independent attempt would make the result better - an independent plan, fact-checking a decision, a long build-and-test loop, a full batch instead of a sample, recomputing numbers, a cold read or wording review of a document, being stuck after three tries, or a critical review before you deliver.
license: MIT
---

# Agent task dispatch

This skill is for you, the agent the user is talking to. It tells you when to hand part of the work to a second agent (the helper), how to write the task so the helper can do it well, and how to check what comes back. The `dispatch` tool in `scripts/` builds the helper's workspace, runs the helper in a sandbox under a time limit (and a spending cap, when the helper reports its cost), and keeps a ledger.

You stay in charge. You define the problem, hold the full context, judge the result and write it into the user's files. The helper never works in the user's project and shares no state with you: it gets a folder with the materials you chose, does the task, and leaves its output there. Nothing it produces reaches the user's files until you have checked it.

In the commands below, `dispatch` means `python3 <this skill's folder>/scripts/dispatch.py`.

## Before the first task

Run `dispatch status`. If it says there is no configuration, follow the install guide it links to (`INSTALL.md` in the repository, https://github.com/jclan1117/agent-task-dispatch/blob/main/INSTALL.md) before dispatching anything. `status` lists every task not yet accepted or rejected. Those marked `done` (the run finished), `stopped` (the run ended early: cap, time limit or an error) or `interrupted` (the process died) are waiting for you: review them first (see "Checking the result").

## When to dispatch

Dispatch when the helper would make the result more accurate, more complete, or less work than doing it yourself. Cost alone is not a reason to skip it, and a task being small is not a reason to send it.

Eight moments call for this judgment. Each has an id, used when you record the task:

| Id | Moment | What the helper does |
|---|---|---|
| `plan` | Working out an approach | Writes its own plan; you merge the two |
| `facts` | A decision rests on outside facts | Researches them independently |
| `build` | Code with clear edges, or a long test loop | Writes or runs it |
| `batch` | You were going to check only a sample | Does the whole batch |
| `numbers` | A conclusion rests on numbers | Recomputes them with its own code |
| `docs` | A document others will read or follow | Reads it cold, follows it step by step, or reviews the wording sentence by sentence |
| `stuck` | Three tries at the same problem failed | Investigates from scratch |
| `final` | Before you deliver an important conclusion or design | Argues against it |

Check at two fixed points: when you have settled on an approach and are about to start, and before you deliver a conclusion, ship code or commit. At both points, write one line in your reply: "Dispatch: yes / no, because …". Write it even when the answer is no. Plain questions and small single steps need no such line.

Do not dispatch work that needs the user's private context or the whole project, work that needs a live discussion with the user, or a small, clear task you can do in one step.

### Asking the user first

The setting `ask_before_dispatch` in the configuration says whether to ask before each task. It is on by default, because every task spends the user's money. The user can turn it off and set `dispatch_without_asking_below` to an amount; for a task you expect to cost less than that, dispatch on your own when you judge it worth it, and tell the user in one line what you sent and why. This amount is a threshold for asking; the spending cap of a single run is set separately with `--cap`.

Always ask first, whatever the setting, for:
- tasks whose result you will use to change the user's own rules or the structure of their project;
- tasks whose result you will use to act on outside systems in bulk;
- a task you expect to cost more than `dispatch_without_asking_below`.

Give one piece of work at most two rounds with the helper. A round is one brief, run to the end (resuming with `--continue` stays in the same round), followed by your review. If the result has not converged after the second round, stop and tell the user.

## What the helper may see

Each task gets a workspace: `<workspace_root>/<task>/`. You decide what goes in it.

- Never use the user's project or notes folder as the workspace. The helper would read the project's own agent rules and everything else in it.
- Copy in only what the task needs. Leave out anything the user would not want sent to a model provider's servers, even when the helper is an isolated instance of yourself: journals, health, family details, finances, job applications, credentials. Search terms count too. When unsure, ask the user.
- `dispatch check <task>` scans the workspace for the values in the configured secret files, common key formats (`sk-` keys from OpenAI, Anthropic and DeepSeek; GitHub, AWS, Google and Slack tokens; `Bearer` tokens; private-key blocks) and the words in the user's sensitive-words file (English words regardless of case). It also refuses archives, whose contents it cannot read (recognized by their first bytes too, so Word and Excel files count), folders it cannot open, and links that lead out of the workspace, except those the helper made in its latest run (such as a virtual environment's link to its Python). It reads files as they are stored, so it does not see text inside PDFs or images. The scan is only a safety net. Choosing the files is your job.
- Put code the helper should change at the top of the workspace, not in the materials folder, and copy it without its `.git` folder: `check` refuses a git repository inside the workspace, because the tool runs git outside the sandbox.
- On macOS the helper runs in a sandbox: it writes only inside its workspace, reads nothing else in the user's home folder apart from the folders holding the programs it runs, and reaches only its own model's API. Two switches open more, and each stays on for the task it is turned on for: `--deps` lets it download packages from PyPI and npm, and `--network public` lets it reach any website over HTTPS (research tasks only, and only when everything in the workspace is public). Give them with `new`, `run` or `queue`. Turn one on only when the task needs it, and ask the user first even when `ask_before_dispatch` is off, in the same question as the task itself. The configuration's `always_deps` and `always_public` turn one on for every task; set them only when the user says so.
- The helper does not write to the user's project and does not touch git or other outside systems.
- Keep your acceptance tests to yourself. Do not put them in the workspace. Check each test's expectation against real data before relying on it.

## Writing the task

`dispatch new <task>` creates the workspace with a `TASK.md` template. Fill it in following `references/brief-writing.md`; read that file before writing your first brief in a conversation. It covers the seven required sections, what to add for each kind of task, how to make findings checkable, and how to keep costs down.

Choose the model with `--model`. Use the cheaper model for checklist work, where the helper compares items one by one, and for brief reviews. Use the stronger model for reasoning, independent research, and writing or reviewing code. `references/adapters.md` lists each helper's models.

Pass `--from` with a short name for this conversation, so the board shows which conversation reviews the result.

Set the helper's reasoning effort with `--effort` if it has one. The values and defaults for each helper are in `references/adapters.md`; when unsure, leave the default.

### Two checks before the real run

1. Imagine that, a month from now, the output has caused a problem. What is the most likely problem, and who would notice? Fix the brief for it.
2. Run `dispatch run <task> --brief-review`. The helper only criticizes the brief and does not do the task. Fix what it finds, then do the real run.

## Running

- `dispatch run <task>` runs now. Use it when you need the result in this conversation. If your agent can run commands in the background, do so; you will be told when it ends.
- `dispatch queue <task>` waits for off-peak hours. Some helpers charge more at peak hours (DeepSeek doubles its price on weekdays from 9:00 to 12:00 and from 14:00 to 18:00 Beijing time). At peak, `run` refuses a real run unless you add `--urgent "why"`; give the reason in your reply too. Brief reviews and `--continue` are never held back. `queue` needs a scheduler that calls `dispatch run-due`; `dispatch schedule` shows whether one is installed (`INSTALL.md` sets it up). Without one, use `run`.
- If a run fails, times out or hits its cap, resume it with `dispatch run <task> --continue "what to finish"` instead of starting over.
- When a run ends, `run` and `status` show what the sandbox refused, on lines starting with 🚧. Refused sites come from the tool's proxy. It lets through only HTTPS on port 443, so plain-HTTP requests and other ports are listed on their own line: no switch opens them. Refused files are read from the helper's own output, which the helper could fake, so check a path before acting on it. Links to places the helper cannot read have already been removed. The helper chooses which sites to try, so a refused site shows what it wanted, not what the task needs. If the task really needs a refused site, ask the user whether to turn on the matching switch, then resume with `--continue` and the switch. If the helper wanted a refused file, decide about it as you did when choosing the materials, not because the helper asked.
- `dispatch run <task> --manual` starts no helper. It writes one file the user pastes into any chat model; the user saves the reply and you bring it in with `dispatch submit <task> <file>`. There is no sandbox in this mode because the chat model never touches the user's files. When the user has no helper agent at all, the configuration sets `default_adapter = "manual"`; then plain `run` does this, and `queue` is refused.

### Somebody has to pick it up

A queued task tells no one when it finishes. After queueing, if your agent can wait in the background or schedule a reminder, use it to come back when the task should be done. Whether or not you can, start every conversation with `dispatch status` and review whatever has finished.

## Checking the result

Read the whole output and check every item before you record anything.

- For reviews, cold reads and other item-by-item findings, the brief asks the helper to quote the source for each finding. Run `dispatch verify <task>` to check that each quote really appears in the materials as they were when the run started (with no materials folder, the whole workspace as it was before the helper's first run); files the helper changed or added are listed and not searched. A report that is a link is not read. A finding whose quote is not there is not evidence, and neither is one whose quote is not in the format the brief asked for, because `verify` cannot find it.
- Judge each finding: adopt it, or say why not.
- Tell the user in one line what the helper did and what it changed. Write this line even when it changed nothing.
- Record the task:
  - `dispatch accept <task> --moment <id> --output "…" --quality "…" --checks "…"`: what it produced, whether it made the result better and how, and what you did to check it.
  - `dispatch reject <task> --reason "…"` if the output is unusable.
- Put anything the user has to decide in one numbered list.
- Then write the result into the user's files yourself.

Every ten recorded tasks, read the ledger back. For each moment, ask whether dispatching paid off, and change when you dispatch accordingly. Some agents can also start sub-agents of their own: copies running inside your session, with your permissions and your model. If you use them for cold reads, check whether `docs` and `final` tasks have dropped since; a sub-agent shares your blind spots, so ask whether some of those reads should have gone to the helper.

## Writing

Anything you or the helper write for the user follows `references/writing-standard.md`. Each workspace gets a copy automatically.

## Commands

| Command | What it does |
|---|---|
| `dispatch new <task> [--adapter A] [--model M] [--effort E] [--network api\|public] [--deps] [--cap N] [--timeout S] [--from NAME]` | Create a workspace with a brief template |
| `dispatch check <task>` | Scan the workspace for secrets and sensitive words |
| `dispatch run <task> [--brief-review] [--continue NOTE] [--urgent WHY] [--effort E] [--deps] [--network api\|public] [--manual]` | Run the helper now; a switch given here stays on for the task |
| `dispatch queue <task> [--brief-review] [--deps] [--network api\|public] [--from NAME]` | Run it off-peak |
| `dispatch submit <task> <file>` | Bring in a reply pasted back from a chat model |
| `dispatch status` | List tasks not yet accepted or rejected |
| `dispatch run-due` | Start the oldest queued task if it is off-peak; for a scheduler, not for you |
| `dispatch pack <task> <rule>` | Copy a project folder into the workspace's materials, leaving out and redacting what a rule says; see `references/packs.md` |
| `dispatch verify <task> [report]` | Check that quoted source text exists in the materials as they were when the run started |
| `dispatch accept <task> --moment ID [--moment-note …] --output … --quality … --checks …` | Record an accepted task |
| `dispatch reject <task> --reason …` | Record a rejected task |
| `dispatch schedule [status\|install\|remove]` | Show, install or remove the job that calls `run-due` every 10 minutes (launchd; macOS only, like the sandbox) |
| `dispatch detect --me <your name>` | List the helpers on this machine and whether each is ready, without starting any |
| `dispatch selftest <adapter>` | Check that a helper starts, cannot write outside its workspace, reports usage and can resume |
