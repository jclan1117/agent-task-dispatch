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

agent-task-dispatch has two parts: a skill (instructions written for a coding agent to follow) and a command-line tool (called `dispatch`) that the skill uses.

Below, the agent you normally talk to is called the **main agent**, and the agent that takes on a task is called the **helper**. The main agent runs the whole process. It decides when a task is worth handing over, writes a brief (what to do, and what counts as done), and starts the helper with the command-line tool. The helper works in a folder of its own, with a time limit and, when it reports what it spends, a spending cap. What it hands back is checked by the main agent before anything goes into your project.

Eight kinds of work are worth handing over:

- writing an independent plan, to compare with the main agent's own plan;
- independently researching the external facts that a decision depends on;
- long loops of writing code and running tests;
- doing a whole batch when the plan was to check only a sample, such as checking all 300 rows instead of 20;
- recomputing key numbers with separate code;
- checking a document that others will read: having the helper, which has not seen the discussion, read it to see whether the document can be understood and followed, or go through it sentence by sentence for problems in the wording;
- starting over on a problem the main agent has tried three times without solving;
- arguing against a conclusion before it is delivered.

## Why hand work to a second agent

When an agent checks its own work, the problems it missed while writing are the ones it is likely to miss again. A second agent, especially a model from another company, approaches the problem differently and is more likely to catch them. It has also not seen your conversation with the main agent, so it has only the brief to go on, and anything the brief leaves unclear shows up quickly.

Here are three tasks from the author's own record. The helper was DeepSeek each time, and the main agent checked every finding before using it:

| Task | The main agent alone | With the helper |
|---|---|---|
| Review a change to a sync script | Wrote the change and its tests, and released it | Found 4 defects, all real. In one, an item that came back empty was treated as final and dropped, with no time left to retry it. Cost 2.29 CNY (about 0.34 USD) |
| Check the main agent's own rules file | Read it twice that day and found 3 problems | Found 13 problems, all real, including two top-priority rules that contradicted other rules in the same file. Cost 1.17 CNY (about 0.18 USD) |
| Look for holes in this tool's sandbox cleanup before release | Wrote the cleanup and its tests | Found 3 holes, all reproduced by the main agent. In one, the helper could make a folder read-only, so the cleanup stopped halfway and left links pointing outside the task folder. Cost 3.36 CNY (about 0.50 USD) |

But the handover itself can also go wrong: the task is not explained well and the helper goes off course, results are used without being checked, or the cost runs higher than expected. The skill sets out what to do at each of these points:

- **When to hand work over**: only for the eight kinds of work above, and only if a second agent would make the result better. Work that needs your private context or a live discussion with you is not handed over, and neither are small, clear tasks that take one step. The main agent makes this call, and by default it asks you before each handover (see "Cost"). When it is about to start work, and again before it delivers, it writes one line in its reply saying whether it is handing work over and why.
- **How to write the brief**: every brief covers seven points: the purpose, the known facts and their sources, what to deliver, which files the helper may change, what counts as done, what to do when unsure, and where the result goes once it is handed back. Some kinds of task add more points.
- **Two checks before the real run**: the main agent first imagines how the result is most likely to fail a month from now, then, before doing the task, has the helper read the brief and point out what is unclear.
- **How to accept the result**: the acceptance tests stay with the main agent and are never given to the helper. The brief asks the helper to mark every passage it quotes from its materials in a fixed format, and the main agent checks those passages word for word with the tool's `verify` command, to confirm they really come from the materials the helper was given. `verify` only checks where a quote comes from, not whether a conclusion is right, and it cannot find quotes that are not in that format, so those count as unchecked.
- **Keeping a record**: every task is recorded as accepted or rejected, along with what the helper found. After every ten tasks, the main agent reviews the record and adjusts which kinds of work are worth handing over.

These are instructions in the skill that the main agent follows; the tool does not enforce them. What the tool itself enforces is described below: the sandbox, the time and spending limits, the scan before each run, and delaying tasks during high-price hours.

## Security and privacy

The tool itself collects and uploads nothing. The files the main agent copies into the task folder are the helper's materials, and they are sent to the helper's model provider. The main agent decides what to copy, so tell it beforehand what must never leave your machine. Before each run, the tool also scans the task folder for keys, for words you have listed as private, and for symbolic links that lead outside the folder (apart from those the helper itself made in its previous run, such as a Python virtual environment's link to Python), and does not start the helper if it finds any. It cannot see inside compressed files, so it refuses any compressed file it finds (Word and Excel files are compressed too); it also cannot see text inside PDFs or images.

The helper gets far fewer permissions than the main agent. This is not because one model is more trustworthy than the other, but because their situations differ: the main agent works in front of you, and its commands go through its own permission checks; the helper runs unattended, every command it runs is approved automatically, and whatever it reads is sent to its provider. It only takes on a small, well-defined task, so by default it gets only what that task needs, and anything more is turned on for one task at a time with the two switches below.

On macOS, the helper runs in the system's built-in sandbox:

- **Writing**: only inside its own task folder, and even there it cannot change the brief, the materials, the task record or the folder's Git history.
- **Reading**: it cannot read your home folder, other users' folders, temporary folders or external drives. In your home folder it can read only its task folder and the folders that hold programs: those on your `PATH` and the library folders next to them, the helper's own install, and any you add to `read_allow` in the configuration.
- **Network**: it can connect only to its own model's API.
- **Other**: it cannot open apps, control other programs, read the clipboard, use the keychain, run Shortcuts, change app preferences or stop processes outside the sandbox.
- When a run ends, any process it left running is stopped.

Two switches give the helper more access. Each one applies only to the task it is turned on for, unless you set it in the configuration to apply to every task. Both are off by default, and the skill tells the main agent to ask you before turning one on; the tool itself does not enforce this:

- `--deps` lets the helper download packages from PyPI and npm.
- `--network public` lets it reach any website over HTTPS. Use it only for research tasks whose materials are all public.

What the sandbox does not stop:

- The helper can read system locations outside your home folder, such as `/Library` and `/etc`. If you keep private files outside your home folder, add those folders to `deny_read` in the configuration.
- It can read other apps' preferences with `defaults read`, which asks a system service for them instead of reading the files, so the block on your home folder does not apply.
- It can list the processes on your Mac with their command lines (with `pgrep -lf`, for example); none of the sandbox rules we tried stopped this. While it runs, keep keys and passwords out of command lines.
- No rule stops screenshots. macOS lets a program capture the screen only with Screen Recording permission; if the app that starts the helper (your terminal, say) has that permission, the helper may have it too. This has not been tested.
- The helper holds the API key or token it uses to reach its model. It can send requests of its own with it, and what those cost is not counted toward the spending cap; with `--network public` on, it could also send the key to another website. When Claude Code is the helper, this is a long-lived token tied to your subscription, so do not turn on `--network public` for it.
- The network limit works by domain name, so a technique called domain fronting can get around it and send what the helper has read to another server. This has not been tested.

## Cost

The helper costs money on top of what you pay for the main agent, or uses up part of your subscription allowance. The more tasks you hand over, the more you spend; this tool will not save you money.

What you spend depends on which helper you use and what you hand over. As one example, the project's author uses DeepSeek as the helper:

- from 2026-11-06 to 2026-12-08, the 77 tasks with a recorded cost came to 195.50 CNY (about 29 USD);
- the median task cost 2.29 CNY (about 0.34 USD), the cheapest 0.21 CNY (about 0.03 USD) and the most expensive 7.16 CNY (about 1.08 USD);
- these figures leave out the main agent's subscription, and use a rate of 6.66 CNY per USD.

The skill and the tool keep spending in check in three ways:

- **Limits**: every run of the helper has a time limit, and helpers that report what they spend (DeepSeek Harness and Claude Code both do) also have a spending cap. A run that goes over either one is stopped. Money the helper spends by calling its model's API directly, outside its own program, is not counted; see "Security and privacy".
- **Asking first**: by default, the skill has the main agent ask you before each task, because each one costs money. You can turn this off in the configuration file and set an amount in the currency your default helper charges; tasks the main agent expects to cost less than that are then its call. For tasks whose result will be used to change your rules or your project's structure, or to act on outside systems in bulk, the main agent always asks you first.
- **Waiting for lower prices**: some helpers price by time of day; DeepSeek, for example, charges twice its usual rate on weekdays from 9:00 to 12:00 and from 14:00 to 18:00 Beijing time. During those hours the tool will not start a task right away unless the main agent gives a reason why it is urgent; tasks that can wait go into a queue, and a background job set up during installation starts them when prices are lower (this job exists only on macOS for now).

After every command, the tool updates a Markdown board file (by default `~/agent-task-dispatch/board.md`) that lists which tasks are running, queued or waiting to be accepted, and how much has been spent this week.

You can also save money yourself: split large tasks into smaller ones; use a cheaper model for simple checklist work; ask the helper for short conclusions, and set the reasoning effort to low when a task needs little thought. The project's author did this when having the helper review briefs. The helper was first asked to write the whole review in one go instead of revising its draft, and to keep its conclusions short; later its reasoning effort was set to low. The median cost of reviewing one brief was 0.33 CNY at first, 0.27 CNY after the first change, and 0.16 CNY after the second.

## Installation

Any agent that can read files and run commands can be the main agent (so far only Claude Code has been tried):

- **Claude Code**: `/plugin install agent-task-dispatch --marketplace jclan1117/agent-task-dispatch` (one step, Claude Code 2.1.275 or later), or install as a plugin;
- **Codex, Cursor, GitHub Copilot, Antigravity CLI** and other agents that support the [Agent Skills](https://agentskills.io) format: install with `npx skills add`, which needs Node.js;
- **any other agent**: copy the repository's `skills/agent-task-dispatch` folder into its skills folder; if it has none, add a line to its rules file telling it to read the `SKILL.md` in that folder at the start of each conversation.

Python 3.11 or later is required (the tool uses only its standard library, so there is nothing else to install), and so is Git (each task folder is a Git repository, so you can see what the helper changed). The sandbox exists only for macOS so far, so starting a helper automatically works only on macOS. On Linux, the only option is a web chat: you paste the task in and paste the reply back by hand, and the tool still scans the task folder, writes the file for you to paste, checks quotes and keeps the record. This mode has not yet been tested on Linux. Windows is not supported yet, because the tool uses features that exist only on macOS and Linux. Sandboxes and support for other systems are welcome; see [AGENTS.md](AGENTS.md).

To install, send this line to your coding agent:

```text
Install agent-task-dispatch by following https://github.com/jclan1117/agent-task-dispatch/blob/main/INSTALL.md
```

It checks your system, installs the skill, writes the configuration file, finds the helpers available on your machine, and asks you to choose one of the three options below. An "adapter" in the table is a small Python file that tells the tool how to start a particular agent and how to read what it has spent.

| Option | What you need | Cost | Viewpoint | Sandbox |
|---|---|---|---|---|
| **An agent running another company's model** (recommended) | That agent's command-line tool. DeepSeek Harness (a command-line agent that runs on DeepSeek's models; your main agent walks you through installing it) has a ready-made adapter. If your main agent does not run on a Claude model, Claude Code can be the helper too, with a ready-made adapter. For any other agent, your main agent writes one by following [the adapter guide](skills/agent-task-dispatch/references/adapters.md) | That company's charges: API fees, or your subscription allowance for Claude Code | Different from the main agent's viewpoint, which is the reason for handing work over | Yes (macOS) |
| **An isolated instance of the main agent** | An adapter that starts a separate copy of the main agent with an empty configuration, without your memory, rules or plugins. Claude Code has a ready-made adapter, which uses your subscription through a long-lived token from `claude setup-token`; any other main agent writes its own by following [the adapter guide](skills/agent-task-dispatch/references/adapters.md) | Your subscription allowance or API charges | The same as the main agent's | Yes (macOS) |
| **A web chat** | Any chat model in a browser or app. You paste the task in and paste the reply back | Whatever that chat costs | Depends on the model | Not needed: the chat model cannot touch your files, but whatever you paste in goes to its provider |

Use an isolated instance only when no agent running another company's model is available; it is not the default. It sees problems the same way the main agent does, but it has not seen your conversation with the main agent, so anything the brief leaves unclear still shows up. It is also not the same as starting a new conversation in your agent's app, which still carries your project's memory and rules.

After you choose, you may need an API key for the helper; the main agent shows you how to save it to a file without pasting it into the chat. DeepSeek is prepaid, so top up your account first. With either of the first two options, the main agent also runs a self-test that really starts the helper on a very small task; in the project author's test with DeepSeek it cost 0.0095 CNY. After the self-test, it sets up a background job that checks the queue every 10 minutes and starts queued tasks when prices are lower; `dispatch schedule remove` removes it. During installation, your agent sets the tool's output to English or Chinese in the configuration, depending on the language you use with it; to switch later, change `language` there.

## Contributing

Improvements to the method, the tool, the docs and the translations are welcome, as are adapters for more helpers and ideas for cutting costs further. See [AGENTS.md](AGENTS.md).

## License

[MIT](LICENSE)
