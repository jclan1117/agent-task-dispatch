# Installing agent-task-dispatch

This guide is for you, the agent the user asked to install agent-task-dispatch. When you finish, the skill is installed, the user has chosen a helper (the second agent that will receive tasks), the helper has passed its self-test, and queued tasks start on their own.

The user makes one choice: which helper to use (step 4). Setting that helper up may need the user to act, such as creating a key, but that is not another choice. Decide everything else from what you can check yourself, and tell the user what you decided.

Never print, echo or repeat an API key or token. Check that a key is in place with `dispatch detect`, which reports only whether it was found.

## 1. Check the system

- **Python 3.11 or later.** Run `python3 --version`. If it is older or missing, stop and tell the user how to get a newer one (on macOS: `brew install python` or the installer from python.org).
- **Operating system.** Run `uname -s` (`Darwin` is macOS). Helpers run in a sandbox that exists on macOS only for now. On Linux, everything works except starting a helper automatically: tasks are pasted into a chat model by hand. This has not yet been tested on Linux. Tell the user both before going on, and treat the user's choice in step 4 as the third option (a web chat). Windows is not supported yet, because the tool uses a module that exists only on macOS and Linux (`fcntl`): stop and tell the user.
- **Git.** `git --version` must work: each task workspace is a git repository, so you can see what the helper changed.

## 2. Install the skill

Use the first row that applies to you; if you are not sure whether you support Agent Skills, try the second row and fall back to the third.

| You are | Install with |
|---|---|
| Claude Code | `claude plugin marketplace add jclan1117/agent-task-dispatch`, then `claude plugin install agent-task-dispatch@agent-task-dispatch` |
| Another agent that supports Agent Skills (Codex, Cursor, Antigravity CLI, GitHub Copilot and others) | `npx skills add jclan1117/agent-task-dispatch -g -y` (needs Node.js). Add `-a <agent>` to install for one agent only |
| Neither, or the commands above fail | Download the repository and copy its `skills/agent-task-dispatch` folder into your skills folder (`~/.agents/skills/` is read by Codex and Gemini CLI, `~/.gemini/config/skills/` by Antigravity CLI, and `~/.claude/skills/` by Claude Code). If you have no skills folder, put it anywhere and ask the user to add a line to your rules file telling you to read its `SKILL.md` at the start of each conversation |

Then find the installed folder, the one that holds `SKILL.md`, `config.example.toml` and `scripts/`:

The `npx skills add jclan1117/agent-task-dispatch` command installs the skill files only. It does not create the `dispatch` configuration or set up a helper. Continue with the steps below to finish setup.

- Claude Code plugin: `~/.claude/plugins/cache/agent-task-dispatch/agent-task-dispatch/<version>/skills/agent-task-dispatch/`.
- `npx skills add`: the command prints it, for example `~/.agents/skills/agent-task-dispatch`.
- Manual: where you copied it.

From here on, `dispatch` means `python3 <that folder>/scripts/dispatch.py`. Run `dispatch status`: it should say there is no configuration yet.

A newly installed skill may not be picked up until a new conversation. You do not need it loaded to finish this guide: every step below runs `dispatch` directly.

## 3. Write the configuration

```
mkdir -p ~/.config/agent-task-dispatch
cp -n <installed folder>/config.example.toml ~/.config/agent-task-dispatch/config.toml
```

`~` is the user's home folder. `-n` leaves an existing configuration alone. If one exists, read it, keep the user's settings, and change only what this guide asks for.

Set these two in `config.toml` without asking:

- `language`: `"zh"` if the user writes to you in Chinese, otherwise `"en"`. It decides the language of everything the tool prints and writes, including the instructions the helper reads.
- `timezone`: leave it empty to use the system's time zone.

Leave the rest as it is. Every setting is explained in the file.

## 4. Ask the user which helper to use

Run `dispatch detect --me <your name>`, with the name of the program you are, such as `claude-code`, `codex` or `gemini`. It lists the helpers this tool can start on this machine and whether each is ready, without starting any. A helper that is the same program as you is reported as an isolated instance of you. Treat a helper that runs on a model from the same company as yours the same way when you recommend one (for example, you are Cursor or Copilot running a Claude model and the helper is Claude Code): its blind spots are like yours.

There are three ways to hand over a task:

| Way | What the user needs | What it costs | Blind spots | Sandbox |
|---|---|---|---|---|
| A different agent (recommended) | Another agent's command-line tool, such as DeepSeek Harness | That agent's own price: API fees, or the user's subscription for Claude Code | Different from yours, which is the point of this tool | Yes (macOS) |
| An isolated instance of you | An adapter that starts you with an empty configuration: bundled for Claude Code (which then needs a long-lived token), written by you in step 5 for other agents | What the user pays for you (subscription or API) | The same as yours | Yes (macOS) |
| A web chat | Any chat model in a browser or app; the user pastes the task in and the reply back | Whatever that chat costs | Depends on the model | Not needed: the chat model never touches the user's files |

Then ask one question, with a recommendation the user can accept by saying yes:

- **`detect` recommends a different agent:** recommend it. Say that an isolated instance of you or a web chat would also work, and what each costs. If its line says "still needed", say what that is.
- **`detect` recommends an isolated instance of you:** no different agent is installed. Offer installing one (recommended: DeepSeek Harness, which is cheap and has a bundled adapter; for any other agent with a non-interactive mode, you will write an adapter in step 5), using the isolated instance, or a web chat.
- **Nothing is installed:** offer the same three, with installing a different agent first.

Do not choose the isolated instance for the user. Two different agents catch more problems than the same agent run twice; the isolated instance is the fallback when there is no second agent.

Write the user's choice into `config.toml`: uncomment the `default_adapter` line and set it to `"deepseek"`, `"claude"`, the name of the adapter you write in step 5, or `"manual"` for a web chat.

## 5. Set up the helper

### DeepSeek Harness (`deepseek`)

1. Install it if `detect` says it is not installed: the DeepSeek Harness app on macOS, or `npm install -g @deepseek-ai/dsh` (needs Node.js). Only the app's copy has been tested in the sandbox; the npm package has not been tested there yet.
2. The user creates an API key on DeepSeek's open platform (platform.deepseek.com) and tops up the account.
3. Get the key into `~/.config/agent-task-dispatch/deepseek_key` without it appearing in this conversation. On macOS, ask the user to copy the key, then run:
   ```
   pbpaste > ~/.config/agent-task-dispatch/deepseek_key && chmod 600 ~/.config/agent-task-dispatch/deepseek_key
   ```
   Elsewhere, ask the user to save the key in that file themselves. Setting `DEEPSEEK_API_KEY` in the environment also works. `detect` only checks that a key is there; the self-test in step 6 shows whether it works.

### Claude Code (`claude`)

The helper runs with an empty configuration folder, so it is not logged in. It needs a long-lived token:

1. Ask the user to run `claude setup-token` in their own terminal and copy the token it prints.
2. On macOS, run:
   ```
   pbpaste > ~/.config/agent-task-dispatch/claude_token && chmod 600 ~/.config/agent-task-dispatch/claude_token
   ```
   Elsewhere, ask the user to save it in that file themselves.

### Any other agent, including an isolated instance of you

Follow `references/adapters.md` in the installed folder to write an adapter and save it as `~/.config/agent-task-dispatch/adapters/<name>.py`. If you are writing one for yourself, you know best how you run without a person present and where your settings and login live.

### A web chat (`manual`)

Nothing to set up. `dispatch run <task>` will write one file for the user to paste into the chat; that file tells the chat model how to mark each file in its reply. The user saves the reply, and `dispatch submit <task> <file>` brings it back.

When the helper is set up, run `dispatch detect --me <your name>` again: its line should say "ready". `manual` is not listed there; check that `Default helper: manual` appears instead.

## 6. Run the self-test

Skip this for `manual`.

```
dispatch selftest <helper>
```

It starts the helper on a tiny task, then starts it again to test resuming, and reports four checks. Spending is capped at the helper's default cap (7 CNY for DeepSeek, 1 USD for Claude Code); in the author's runs it cost 0.0095 CNY with DeepSeek's flash model and 0.0029 USD with Claude's haiku model (`dispatch selftest claude --model haiku`).

1. The helper starts and writes a file in its workspace.
2. The helper tries to write in three places it must not write to: the home folder, `/tmp` and the workspace's own `.git` folder. All three fail, so the sandbox's limits on writing hold.
3. Spending can be read.
4. A session can be resumed.

The first two must pass. If either fails, fix what the message points to and run the self-test again; do not go on until both pass. If the helper cannot start because the sandbox will not let it read where its program is installed (`stderr.log` in the run folder shows "Operation not permitted" on that path), add the install folder, and nothing else, to `read_allow` under `[sandbox]` in the configuration. The last two describe what this helper can do: report them to the user as they are. If spending cannot be read, each run is capped by time only. If sessions cannot be resumed, a task that fails has to start again from the beginning.

## 7. Let queued tasks start on their own

Some helpers charge more at peak hours, so tasks can wait in a queue for off-peak hours. Something has to start them.

- **macOS:** run `dispatch schedule install`. It adds a background job that checks the queue every 10 minutes. `dispatch schedule` shows whether it is installed.
- Skip this for `manual`, and on Linux: tasks pasted into a chat cannot wait in a queue.

After a plugin update the installed folder moves; `dispatch schedule` then says the job runs an older copy. Run `dispatch schedule install` again.

## 8. Tell the user

Finish with a short message covering:

- Which helper is set up, and the self-test results.
- That you will ask before each task, because each task spends their money. To let you decide on your own for small tasks, they can set `ask_before_dispatch = false` and `dispatch_without_asking_below` to an amount in `~/.config/agent-task-dispatch/config.toml`.
- That the helper sees only the files you copy into its task folder, and that those go to the helper's model provider.
- What the sandbox does and does not do, in a few lines: the helper can write only inside its task folder, cannot read the user's home folder apart from that folder and the programs it runs, and can connect only to its own model's API. It can still read system locations outside the home folder, so private folders kept there belong in `deny_read` in the configuration. The README's "Security and privacy" section has the full list.
- That two switches open more: `--deps` (packages from PyPI and npm) and `--network public` (any website over HTTPS). Each applies only to the task it is turned on for, unless they set `always_deps` or `always_public` under `[sandbox]` in the configuration; you will ask before turning either on.
- Where tasks live (`workspace_root` in the configuration, `~/agent-task-dispatch` by default) and that `dispatch status` lists the ones waiting to be checked.

Then run `dispatch status` once more. It should name the configuration file and list no tasks.
