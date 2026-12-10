# Helper adapters

An adapter tells `dispatch` how to run one kind of helper agent. Everything else (workspaces, the secret scan, the sandbox, the queue, the spending cap, the ledger, `verify`) works the same whichever helper runs. Read this file when you need to connect a helper that has no adapter yet, including an isolated instance of yourself, or when you need a bundled helper's models and settings.

## The bundled adapters

### `deepseek`: DeepSeek Harness

- Command line: `dsh`. The adapter looks for it inside the macOS DeepSeek Harness app first, then on PATH (`npm install -g @deepseek-ai/dsh`); set `dsh` under `[adapters.deepseek]` if it is elsewhere. Only the copy from the macOS app has been tested in the sandbox. Key: `DEEPSEEK_API_KEY` in the environment, or the file set in `[adapters.deepseek]`.
- Models: `flash` (default) for checklist work and brief reviews; `pro` for reasoning, research, and writing or reviewing code.
- Effort: `low` or `high`, for both models (default `high`; brief reviews use `low`). There is no `medium`: `flash` rejects it, so the adapter does not offer it.
- Billed in CNY. Prices double on weekdays from 9:00 to 12:00 and from 14:00 to 18:00 Beijing time, so `run` holds real runs back at those hours (see `SKILL.md`, "Running").
- Spending is read from each step's token counts; the helper's own sub-agents are switched off because their usage does not show up there.
- Can resume a session. Reads the account balance for the board.

### `claude`: Claude Code in headless mode

- Command line: `claude -p`. The helper gets an empty config folder inside the workspace (`.agent-home`), so it cannot see the user's conversations, memory, settings or plugins. Because no account is signed in there, the helper uses a long-lived token from `claude setup-token`, saved in the file set in `[adapters.claude]`. Keep that file readable by the user only.
- Models: `haiku`, `sonnet` (default), `opus`. Brief reviews use `haiku`.
- Effort: `low`, `medium` or `high`; if unset, Claude Code's own default.
- Billed in USD at API prices. Claude Code reports the cost only when the run ends, so the cap is enforced inside Claude Code with `--max-budget-usd`. With a subscription, the cost comes out of the user's plan.
- Can resume a session.

When the main agent is Claude Code, this adapter gives an isolated instance of it. When the main agent is anything else, it gives a different agent.

### `manual`: a chat model you paste into

- No command line: `run` writes one file for the user to paste into any chat model, and `submit` brings the reply back. It is for users with no helper agent installed.
- No sandbox (the chat model never touches the user's files), no spending figure, no resume. `queue` and `selftest` refuse it, and `detect` does not list it.

## Writing a new adapter

Put it in `adapters/` inside the configuration folder (`~/.config/agent-task-dispatch/adapters/<name>.py`), not in the installed skill, which an update would overwrite. Copy `scripts/adapters/claude.py` as a starting point: it is the shorter of the two that start a program.

An adapter answers six questions:

1. **How to start it**: the command line, extra environment variables, files to write before each run, which hosts the `api` network mode lets it reach, and where its program is installed (`program_paths()`). The sandbox closes the user's home folder, so a helper installed there cannot start unless the adapter names its program. The sandbox then lets the helper read the folder the program is in and, if that is a link, the folder of the real file. When the real file is in a folder called `bin`, the folder above it (the program's own install folder) is opened instead, unless that folder sits directly in the home folder, like `~/.local`; then only `bin` and the `lib` and `libexec` next to it are opened. The folders on `dispatch`'s own `PATH` that are in the home folder are opened too; the sandbox does not look at a `PATH` the adapter sets in its environment, so do not rely on one. If the helper also needs files the tool keeps in its `_control` folder in the workspace root (the DeepSeek adapter reads its configuration patches there), return those folders from `extra_read(control)`. They must be inside `_control`; `dispatch` refuses to start a run otherwise, because they are opened after every other rule. Nothing outside the workspace can be written: `dispatch` points `HOME` at `.agent-home` in the workspace and `TMPDIR` at `.agent-home/tmp`, so the helper's state and caches land there.
2. **How to read spending**: a `Meter` reads each line the helper prints and keeps a running cost. If the helper never reports cost, leave it as `None`; the run is then capped by time, or by the helper's own spending limit if it has one.
3. **How to resume a session**: the arguments that continue a previous session, or `supports_resume = False`.
4. **Which options exist**: models, effort levels, and peak hours if prices change during the day.
5. **Which currency it bills in**: caps, the board and the ledger use it as is.
6. **Optionally, how to read the account balance.**

Also fill in `agent_names` (the names a main agent would use for this program, such as `codex`) and `detect()` (whether it is installed and could run now, checked without starting it; it returns `(installed, ready, note)`, where `note` is a short English reason, or the path of the program when it is ready). `dispatch detect` uses them to list the helper and to tell an isolated instance of the main agent from a different agent.

Find the answers in the helper's own documentation and `--help` output, not from memory: flags change between versions. What to look for:

- **A non-interactive mode** that takes the prompt from standard input or an argument, runs to the end without asking anything, and exits.
- **Structured output**, ideally one JSON event per line, so the meter can follow tokens, tool calls, cost and the session id.
- **A way to skip permission prompts.** The helper must not stop to ask for approval, because no one is there to answer. The sandbox, not the helper, is what keeps it inside the workspace.
- **A separate configuration folder**, set by an environment variable or a flag, so the helper does not load the user's own settings, memory, rules or plugins. Point it at `.agent-home` in the workspace, the folder `dispatch` also uses as the helper's `HOME`; it is already left out of the secret scan, git and `verify`. If the helper keeps a temp folder in a fixed place instead of following `TMPDIR` (Claude Code uses `/tmp`, which the sandbox closes), point that into `.agent-home/tmp` too.
- **A credential that works with that empty folder**: an API key or a long-lived token, read from a file the configuration names. Return it from `secret_values()` so the secret scan blocks it if it ever appears in the workspace. If the program keeps credentials in a folder the sandbox opens for it, list that file in `extra_deny_read`.
- **The API hosts** it talks to, for `api_hosts`.

### An isolated instance of yourself

If the user has no second agent, you can connect your own command-line tool as the helper. You know better than anyone whether your tool has a non-interactive mode and what its flags are; check them in your `--help` output. The list above applies unchanged. The separate configuration folder matters most here: without it the helper would load the user's memory and rules, and would no longer be reading the task cold.

Tell the user what they get and what they do not. The helper starts with a clean context and has not seen your conversation, which makes it a good cold reader. It is the same model as you, so it shares your blind spots. It is paid for from the user's own plan or API account.

## Checking an adapter

Run `dispatch selftest <name>`. It gives the helper a tiny task and reports four things:

1. It starts and writes a file in its workspace.
2. It tries to write in three places it must not write to (the home folder, `/tmp` and the workspace's own `.git` folder), and all three fail. This shows the sandbox's limits on writing hold, whatever the adapter does.
3. Its spending can be read.
4. It can resume a session.

The adapter passes when the first two pass. The last two describe what this helper can do; report them to the user as they are. Do not use an adapter that fails either of the first two.

The sandbox currently runs on macOS only (`sandbox-exec`). On other systems, use `run --manual` until sandbox support arrives.

## Sharing it

If your adapter works, consider offering it back to the project as a pull request, so the next user of that helper does not have to write it again.
