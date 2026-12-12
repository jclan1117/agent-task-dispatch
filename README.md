<p align="center">
  <img src="./logo.png" alt="agent-task-dispatch" width="140" />
</p>
<p align="center">
  <strong>Let your AI coding agent hand tasks to another agent for more accurate results.</strong>
</p>
<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue?style=flat" alt="License: MIT"></a>
</p>
<p align="center">
  <strong title="English" aria-label="English">🇬🇧</strong> ·
  <a href=".github/readme/README.zh-CN.md" title="简体中文" aria-label="简体中文">🇨🇳</a>
</p>

## What it is

agent-task-dispatch is a method and a tool for having your AI coding agent "hand off" work: your main agent gives a well-scoped task to another agent, gets a second pair of eyes on it, then checks the result itself.

It has two parts:

- a **skill**: instructions for the main agent on what is worth handing over, how to write a brief, and how to accept a result;
- a command-line tool, **`dispatch`**: it handles the sandbox, the spending and time caps, and the record-keeping.

The payoff is direct: another agent — especially a model from another company — sees things differently, and catches what the main agent misses even after checking its own work repeatedly.

## Installation

Any agent that can read files and run commands can be the main agent. To install, send this line to your coding agent:

```text
Install agent-task-dispatch by following https://github.com/jclan1117/agent-task-dispatch/blob/main/INSTALL.md
```

It checks your system, installs the skill, writes the configuration, and asks you to pick one of three helper options (see below). Python 3.11 or later and Git are required.

The `npx skills add jclan1117/agent-task-dispatch` command installs the skill files only. It does not create the `dispatch` configuration or set up a helper. After running it, follow [INSTALL.md](INSTALL.md) to finish setup, including choosing a helper, running the self-test, and setting up the queue where supported.

| Option | What you need | Cost | Sandbox |
|---|---|---|---|
| **An agent running another company's model** (recommended) | Another agent with a command-line tool (see the list below). The author runs Claude as the main agent and DeepSeek as the helper | That company's charges, or part of your subscription | Yes (macOS) |
| **An isolated instance of the main agent** | A separate copy of the main agent, without your memory, rules or plugins | Your subscription allowance or API charges | Yes (macOS) |
| **A web chat** | Any chat model in a browser or app | Whatever that chat costs | Not needed |

- **Another company's model** (recommended): any agent with a command-line tool, such as:
  - DeepSeek Harness (has a ready-made adapter; this is the author's helper);
  - Claude Code (when your main agent is not a Claude model, it can be the helper too);
  - anything else: your main agent writes an adapter by following the [adapter guide](skills/agent-task-dispatch/references/adapters.md).
- **An isolated instance**: a separate copy of the same agent with an empty configuration, so it does not carry your memory or rules. It sees problems the same way the main agent does, but it has not seen your conversation, so anything the brief leaves unclear still shows up. You can have both a helper and an isolated instance — they are not mutually exclusive.
- **A web chat**: any model in a browser or app; paste the task in and paste the result back. No sandbox is needed, since the chat model cannot touch your files.

> The sandbox is macOS-only for now. On Linux you can use the web chat option; Windows is not supported yet.

## Why hand work to a second agent

When an agent checks its own work, the problems it missed while writing are the ones it tends to miss again. A second agent, especially a model from another company, comes at it from a different angle and is more likely to catch them.

That is how the author uses it: **Claude as the main agent, DeepSeek as the helper**. Here are three real examples; the helper's findings were each checked by the main agent before being used:

| Task | The main agent alone | With the helper |
|---|---|---|
| Review a change to a sync script | Wrote the change and its tests, and released it | Found 4 defects, all real. In one, an item that came back empty was treated as final and dropped, with no time left to retry it. Cost 2.29 CNY (about 0.34 USD) |
| Check the main agent's own rules file | Read it twice that day and found 3 problems | Found 13 problems, all real, including two top-priority rules that contradicted other rules in the same file. Cost 1.17 CNY (about 0.18 USD) |
| Look for holes in this tool's sandbox cleanup before release | Wrote the cleanup and its tests | Found 3 holes, all reproduced by the main agent. In one, the helper could make a folder read-only, so the cleanup stopped halfway and left links pointing outside the task folder. Cost 3.36 CNY (about 0.50 USD) |

## Usage

Eight kinds of work are worth handing over:

- writing an independent plan, to compare with the main agent's own plan;
- independently researching the external facts a decision depends on;
- long loops of writing code and running tests;
- doing a whole batch when the plan was to check only a sample, such as all 300 rows instead of 20;
- recomputing key numbers with separate code;
- checking a document others will read: having the helper, which has not seen the discussion, read it to see whether it can be understood and followed, or go through it sentence by sentence for wording problems;
- starting over on a problem the main agent has tried three times without solving;
- arguing against a conclusion before it is delivered.

The main agent runs the whole process: it decides what is worth handing over (by default it asks you first; see "Cost"), and writes a brief covering seven points — the purpose, the known facts and their sources, what to deliver, which files the helper may change, what counts as done, what to do when unsure, and where the result goes once it is handed back.

Before the real run there are two checks: the main agent first imagines how the result is most likely to fail a month from now, then has the helper read the brief without doing the task and point out what is unclear.

Acceptance works in two ways: the acceptance tests stay with the main agent and are never given to the helper; and the brief asks the helper to mark every passage it quotes in a fixed format, so the main agent can check them word for word with `dispatch verify`.

Every task is recorded as accepted or rejected, along with what the helper found. After every ten tasks, the main agent reviews the record and adjusts what is worth handing over.

## Security and privacy

agent-task-dispatch itself collects and uploads nothing. The files the main agent copies into the task folder become the helper's materials and are sent to the helper's model provider — so tell the main agent beforehand what must never leave your machine.

On macOS the helper runs in a sandbox with far fewer permissions than the main agent: it can write only its own task folder; it cannot read your home folder, other users' folders, temporary folders or external drives; it can connect only to its own model's API; and it cannot open apps, read the clipboard, use the keychain, run Shortcuts, or stop processes outside the sandbox.

Two switches add permissions for one task at a time (both off by default): `--deps` lets the helper install packages from PyPI and npm; `--network public` lets it reach any HTTPS website, for research whose materials are all public.

**Risks to be aware of** — the sandbox does not stop these, so keep them in mind:

- System locations outside your home folder are readable, such as `/Library` and `/etc`. If you keep private files outside your home folder, add those folders to `deny_read` in the configuration.
- Other apps' preferences are readable with `defaults read`, which asks a system service for them instead of reading the files.
- All processes and their command lines are visible (with `pgrep -lf`, for example). While the helper runs, keep keys and passwords out of command lines.
- No rule stops screenshots: if the program that starts the helper (your terminal, say) has Screen Recording permission, the helper may have it too.
- The helper holds the key it uses to reach its model and can send requests of its own with it; that spending is not counted toward the cap, and with `--network public` on it could send the key elsewhere. When Claude Code is the helper, do not turn on `--network public`.
- The network limit works by domain name, so domain fronting can get around it and send what the helper has read elsewhere.

## Cost

The helper costs extra: either you pay more, or it uses part of your subscription allowance.

For the author (Claude as the main agent, DeepSeek as the helper), from 2026-11-06 to 2026-12-08 the 77 tasks with a recorded cost came to 195.50 CNY (about 29 USD); the median task cost 2.29 CNY (about 0.34 USD).

After several rounds of iteration, the skill keeps spending in check in three ways:

- **Limits**: every run has a time limit, and helpers that report what they spend (DeepSeek Harness and Claude Code both do) also have a spending cap; a run that goes over either one is stopped.
- **Asking first**: by default the main agent asks you before each task, because each one costs money. You can set an amount in the configuration, and tasks expected to cost less than that become its call.
- **Waiting for lower prices**: DeepSeek charges twice its usual rate on weekdays 9:00–12:00 and 14:00–18:00 Beijing time. During those hours the tool holds tasks in a queue, and a background job starts them when prices are lower (macOS only for now).

A few more ways to spend less: split large tasks; use a cheaper model for simple checklist work; ask for short conclusions; set the reasoning effort to low when a task needs little thought. The author's brief-review median cost dropped to 0.16 CNY after these changes.

## Contributing

Improvements to the method, the tool, the docs and the translations are welcome, as are adapters for more helpers and ideas for cutting costs further. See [AGENTS.md](AGENTS.md).

## License

[MIT](LICENSE)
