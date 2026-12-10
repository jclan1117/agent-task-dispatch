# Working on agent-task-dispatch

This file is for anyone changing this repository, whether a person or an agent. To install and use the tool, follow `INSTALL.md` instead.

Every part is open to improvement: the method in `SKILL.md`, the tool, the adapters, the docs and translations. For a change to the method, describe in the issue or pull request what happened in real tasks that made you want it.

## What is where

| Path | What it is |
|---|---|
| `skills/agent-task-dispatch/SKILL.md` | The method, written for the main agent: when to dispatch, how to brief, how to check the result |
| `skills/agent-task-dispatch/references/` | Read by the main agent when needed: `brief-writing.md`, `writing-standard.md`, `adapters.md`, `packs.md` |
| `skills/agent-task-dispatch/scripts/dispatch.py` | The tool: workspaces, secret scan, sandbox, queue, cap, ledger, board |
| `skills/agent-task-dispatch/scripts/adapters/` | One file per helper; `__init__.py` defines the interface |
| `skills/agent-task-dispatch/scripts/allow_proxy.py` | The proxy that limits which hosts the helper can reach |
| `skills/agent-task-dispatch/config.example.toml` | Every setting with its default; installation copies it to `~/.config/agent-task-dispatch/config.toml` |
| `tests/` | Unit tests |
| `INSTALL.md` | Installation steps, written for the user's main agent |
| `README.md`, `.github/readme/` | The README in English and in other languages |
| `.claude-plugin/` | Plugin and marketplace manifests for Claude Code |

Everything the user installs lives in `skills/agent-task-dispatch/`: `npx skills add` and manual installs copy only that folder.

## Code

- Python 3.11 or later, standard library only. Users install by copying a folder; there is no install step that could fetch packages.
- Code, comments and docs are in English.
- Nothing personal: no real paths, names, account details or keys in code, tests or docs. Fixtures use `/Users/me`. Keys are read from files the configuration names. Never print a key; a test that needs a key-shaped string builds it by concatenation, so no source file contains one.
- Anything the tool prints or writes for people or the helper is an English string wrapped in `tr()`. Its Chinese goes in the `ZH` table at the top of `dispatch.py`. Chinese characters may appear in `scripts/` only in `ZH`, `MOMENTS` and `READ_ZH`. If you cannot write the Chinese, leave the entry out and say so in the pull request; a test will point to the missing entry.
- Chinese output (`language = "zh"`) must not change unless the change is the point. The tests check that output against the Chinese text.
- An adapter's `detect()` returns `(installed, ready, note)`. When `note` explains what is missing, write it as `(English template, values)` so it can be translated, and add the template to `ZH` in `dispatch.py`; adapters keep no Chinese of their own.

## Tests

```
python3 -B -m unittest discover -s tests -t .
```

All tests must pass. `-B` keeps compiled files out of the tree.

Tests never touch the real home folder. `tests/__init__.py` points the configuration at a file that does not exist, and `DispatchTestCase` in `tests/helpers.py` moves every path into a temporary folder. Base new tests on it, and mock anything that would start a helper, the proxy or `launchctl`. A test that mocks `subprocess.Popen` around `run_agent` must also mock `_sandboxed_here`, which lists processes with `ps`.

`tests/test_static_cjk.py` reads the source instead of running it: it checks that Chinese stays in the three tables, and that every `tr()` string in `dispatch.py` and every `detect()` template in the bundled adapters has a Chinese entry.

## The sandbox and adapters

Below, `dispatch` means `python3 skills/agent-task-dispatch/scripts/dispatch.py`. `dispatch selftest` starts the real helper, so it needs that helper's key or token and spends a little (0.0095 CNY with DeepSeek's flash model and 0.0029 USD with Claude's haiku model in the author's runs).

- The sandbox profile (`fence_rules`) starts from `(allow default)` and takes things away. A later rule wins over an earlier one, so order matters. Limits have probes in `tests/test_sandbox.py` that run real `sandbox-exec` and fail if the rules behind them are removed. Three gaps: `hid-control` has no probe; the listening probe fails only when both `network-bind` and `network-inbound` are removed, since either one alone stops listening; and the probes for the `xcrun` cache, the user's open terminals and Shortcuts are skipped on a Mac that lacks what they test. When you add a rule, add a probe and check that deleting the rule makes the probe fail.
- If you change the sandbox rules (`fence_rules`, `DENY_READ`), the proxy or an adapter's `prepare()`, run `dispatch selftest <adapter>` on macOS for each adapter affected and paste the four results into the pull request. The first two (it starts; writing outside the workspace fails) must pass.
- A new bundled adapter: write it as `references/adapters.md` describes, but put the file in `skills/agent-task-dispatch/scripts/adapters/` (that guide tells users to keep their own adapters in their configuration folder). Add the name to `ADAPTERS` in `scripts/adapters/__init__.py`, fill in `agent_names` and `detect()`, add tests to `tests/test_adapters.py`, add a section under "The bundled adapters" in `references/adapters.md`, and say which version of the helper you tested.
- The sandbox exists for macOS only (`sandbox-exec`). A Linux sandbox (bubblewrap) would be welcome; it needs to pass the same self-test.

## Docs

- Follow the writing standard in `references/writing-standard.md`.
- `SKILL.md` is read by many different agents. Do not rely on features of one agent, such as background notifications or reminders.
- A README in another language goes in `.github/readme/README.<language code>.md`. Add a link to it in the language line at the top of every README.
