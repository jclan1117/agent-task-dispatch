#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dispatch.py - hand a task to a helper agent: build the workspace, scan it for secrets,
run the helper in a sandbox under a spending cap and a time limit, keep the ledger.

Usage:
  dispatch.py new <task> [--adapter A] [--model M] [--effort E] [--network api|public]
                         [--cap AMOUNT] [--timeout SECONDS] [--from WHO]
  dispatch.py check <task>                   secret scan only
  dispatch.py run <task> [--brief-review]    run; --brief-review only critiques the brief
  dispatch.py run <task> --continue NOTE     resume the last run's session with a note
  dispatch.py run <task> --manual            build one file to paste into any chat model
  dispatch.py submit <task> <result-file>    bring a pasted-back result into the workspace
  dispatch.py queue <task> [--brief-review]  queue; run-due starts it off-peak
  dispatch.py run-due                        for a scheduler: start the oldest queued task
  dispatch.py status                         tasks not yet accepted or rejected
  dispatch.py verify <task> [report]         check that quoted source text really exists
  dispatch.py pack <task> <pack>             copy materials into the workspace by a pack rule
  dispatch.py accept <task> --moment .. --output .. --quality .. --claude ..
  dispatch.py reject <task> --reason ..
  dispatch.py selftest <adapter>             check a helper adapter end to end

Settings come from ~/.config/agent-task-dispatch/config.toml (see ../config.example.toml).
"""

import argparse
import contextlib
import ctypes
import fcntl
import fnmatch
import json
import os
import re
import secrets
import shutil
import signal
import stat
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import adapters   # noqa: E402

# cmd_run_due starts runs with subprocess.Popen and tests patch it to assert "nothing started";
# reading a process start time with ps must not be affected by that patch.
_REAL_POPEN = subprocess.Popen
# When this process started. A running task records it as started_at, so the check that compares
# the pid's start time with started_at holds even when the scan and git commit before a run are slow.
_PROCESS_T0 = time.time()

HOME = Path.home()
PROXY_PY = SCRIPTS / "allow_proxy.py"
BUNDLED_WRITING_STANDARD = SCRIPTS.parent / "references" / "writing-standard.md"
CONFIG_PATH = Path(os.environ.get("AGENT_TASK_DISPATCH_CONFIG")
                   or HOME / ".config" / "agent-task-dispatch" / "config.toml")
INSTALL_URL = "https://github.com/jclan1117/agent-task-dispatch/blob/main/INSTALL.md"
# Users' own adapters, one <name>.py each; kept outside the installed skill so updates leave them alone.
USER_ADAPTERS = CONFIG_PATH.parent / "adapters"

DEFAULT_TIMEOUT_SEC = 1800
QUEUE_MARGIN_MIN = 30    # do not start a queued task this close to the helper's peak prices

# The eight moments worth a dispatch decision: English id -> Chinese label.
MOMENTS = {"plan": "想方案", "facts": "查事实", "build": "动手做", "batch": "批量活",
           "numbers": "算数字", "docs": "写文档", "stuck": "卡住时", "final": "定稿前"}
MOMENT_LABELS = tuple(MOMENTS.values())

# ── Text shown to people and the helper ───────────────────────────────────────

# English templates; ZH below holds the Chinese for language = "zh". Code writes English
# and calls tr() so the Chinese stays data, never code.
RUN_PROMPT = "Read AGENTS.md, TASK.md and START.md, do what they ask, and stop once you have written the deliverable.\n"

BRIEF_REVIEW_PROMPT = """Read TASK.md and AGENTS.md. This round only critiques the brief; do not open the other materials in the workspace yet.

Write TASK-REVIEW.md:
1. What is unclear, or has two possible readings
2. What contradicts itself, or cannot be done
3. Following this brief, where is it most likely to go wrong, and who would notice
4. What you suggest changing

Order by impact, largest first. Merge wording-only items that do not change the result into one item at the end. For each item, write the original text, the problem and the fix, within a few sentences. Write the whole file with a single write, then do not edit it again.

Stop once you have written it.
"""

AGENTS_TEMPLATE = """# Working rules

Someone else checks your result; you do not decide whether it passes.

## Boundaries

1. Only read and write files in the current workspace.
2. Do not go online except when the brief says to.
3. Do not modify materials marked read-only.
4. Do not run `git commit`, `git reset`, or `git checkout`.
5. Put temporary files in `$TMPDIR`, for example with `mktemp -p "$TMPDIR"`; plain `mktemp` fails here.
6. If a command fails with "Operation not permitted" or a website is refused, the sandbox blocked it. Do not look for a way around it; say in the deliverable what was blocked.

## How to work

1. Read `TASK.md` first, then start. Stop once you have written the deliverable.
2. Every judgment must trace back to the source text, the code, or the data.
3. When unsure, say so plainly; do not guess.
4. Where the brief is unclear, choose the most conservative option and record it under "What I chose" in the deliverable.
5. Write the deliverable following `writing-standard.md`; when reviewing written material, check it against the same file.
6. Spend context carefully: before reading a large file, search it or read its table of contents, and read only the part you need. Read only the part of command output you need (use head, grep); do not print a whole file or a whole page.
7. When browsing the web, first save the page body to a file under `scratch/`, then search the parts you need; do not read a whole page of HTML into the conversation.
8. In the deliverable, write a few sentences per item; do not restate the materials or describe your process. Write it in one go and do not keep editing afterwards; write long content in parts.
"""

WRITING_STANDARD_NOTE = ("> This file is copied from your rules file and regenerated each time a workspace is created.\n"
                         "> The other files and sections it mentions are not visible to you, so do not look for them; just follow its writing requirements.\n\n")

TASK_TEMPLATE = """# Task:

## 1. Purpose
(What it is for, who will use the result, and what decision it feeds)

## 2. Known facts, with sources
(The facts and their sources)

## 3. Deliverable

## 4. Scope
(What may be read and changed, and what must not be touched)

## 5. Done when
(How the person checking will judge it)

## 6. When unsure

## 7. After it leaves the workspace
(What happens to the result next, and the worst thing that could happen there)
"""

START_TEXT = "Read `TASK.md` and `AGENTS.md`, do what they ask, then stop once you have written the deliverable.\n"

MANUAL_INTRO = ("Below are all the files for an outsourced task; each file starts with a "
                "`===== file name =====` marker. You do not have this workspace, so write the "
                "deliverables directly in your reply, marking each deliverable file with the same "
                "`===== file name =====` marker.\n\n")

LEDGER_HEADER = ("# Dispatch ledger\n\n"
                 "| Date | Task | Moment | Helper output or finding | Did quality improve | What the main agent added |\n"
                 "|---|---|---|---|---|---|\n")

# The Chinese for every English string above, plus short messages and single tokens.
# Code never holds Chinese outside this dict, MOMENTS or READ_ZH.
ZH = {
    "list the helpers on this machine without starting any": "不启动副 agent，列出这台机器上有哪些",
    "the main agent's own name, e.g. claude-code or codex": "主 agent 自己是哪一款，如 claude-code、codex",
    "start queued tasks off-peak: show, install or remove the scheduled job":
        "让排队的任务在低峰时段自动开跑：查看、安装或删掉定时任务",
    "Nothing to schedule here: queued tasks need the sandbox, which exists on macOS only for now.":
        "这里不用装定时任务：排队的任务要在沙箱里跑，沙箱目前只有 macOS 版。",
    "No configuration yet: follow {url} first, then install the schedule.":
        "还没有配置：先照 {url} 装好，再装定时任务。",
    "launchctl could not load {path}: {err}": "launchctl 没能加载 {path}：{err}",
    "Installed: run-due runs every {n} minutes and starts queued tasks off-peak. Log: {log}":
        "已安装：每 {n} 分钟跑一次 run-due，在低峰时段启动排队的任务。日志：{log}",
    "Removed: {path}": "已删除：{path}",
    "Not installed. `schedule install` sets it up; without it, queued tasks wait until someone runs run-due.":
        "没装。`schedule install` 装上；不装的话，排队的任务要等有人跑 run-due 才会开始。",
    "Installed and loaded: {path}": "已安装并加载：{path}",
    "Installed but not loaded: {path}. Run `schedule install` again.": "装了但没加载：{path}。再跑一次 `schedule install`。",
    "It runs an older copy of dispatch.py ({old}). Run `schedule install` again.":
        "它跑的是旧的那份 dispatch.py（{old}）。再跑一次 `schedule install`。",
    "No helper chosen: pass --adapter, or set default_adapter in the config. "
    "Run `dispatch.py detect` to see which helpers this machine has.":
        "没有选副 agent：加 --adapter，或在配置里设 default_adapter。跑 `dispatch.py detect` 看这台机器上有哪些。",
    "No configuration at {path}. Follow {url} before dispatching.":
        "没有配置文件：{path}。先照 {url} 装好再派单。",
    "Ask before each task: yes": "派单前先问用户：是",
    "Ask before each task: no; tasks expected to cost under {amount} go without asking":
        "派单前先问用户：否；预计低于 {amount} 的直接派",
    "--moment must be one of: {ids}": "--moment 必须是以下之一：{ids}",
    "Unknown adapter: {name} (available: {names})": "不认识的适配器：{name}（可用：{names}）",
    "Main agent: {me}": "主 agent：{me}",
    "Main agent: not given (pass --me with your own name, e.g. --me claude-code)":
        "主 agent：没给（用 --me 报上自己是哪一款，如 --me claude-code）",
    "isolated instance of the main agent": "主 agent 的 isolated instance",
    "different agent": "另一家的 agent",
    "ready": "能用", "installed, not ready": "装了，还不能用", "not installed": "没装",
    "Default helper: {name}": "默认副 agent：{name}",
    "Default helper: not set": "默认副 agent：没设",
    "Recommended: {name} ({kind})": "推荐：{name}（{kind}）",
    "Helpers run in a sandbox that exists on macOS only for now. On this system, use run --manual "
    "(or default_adapter = \"manual\") and paste the task into a chat model.":
        "副 agent 要在沙箱里跑，沙箱目前只有 macOS 版。这个系统上请用 run --manual（或 default_adapter = \"manual\"），把任务贴到对话模型里。",
    "{name} is pasted into a chat by hand, so it cannot wait in the queue: use run":
        "{name} 要手工贴进对话，不能排队：用 run",
    "{adapter} has nothing to check: it runs in a chat you paste into": "{adapter} 不用自检：它在你贴进去的对话里跑",
    "Recommended: {name} ({kind}); still needed: {note}": "推荐：{name}（{kind}）；还差：{note}",
    "- {name}: {kind}; {state} ({note})": "- {name}：{kind}；{state}（{note}）",
    "Recommended: no helper is installed. Install a different agent, set up an isolated instance "
    "of yourself, or paste tasks into a web chat (default_adapter = \"manual\").":
        "推荐：这台机器上没装副 agent。装一个别家的 agent、给自己接一个 isolated instance，或把任务贴到网页对话（default_adapter = \"manual\"）。",

    # Templates written for the helper.
    RUN_PROMPT: "读 AGENTS.md、TASK.md 和 START.md，按要求完成，写完交付文件就停下。\n",
    BRIEF_REVIEW_PROMPT: """读 TASK.md 和 AGENTS.md。这一轮只挑任务书的毛病，先不要打开工作区里的其他材料。

写 TASK-REVIEW.md：
1. 哪里不清楚，或者有两种理解
2. 哪里互相矛盾，或者做不到
3. 按这份任务书做，最可能在哪里出错，谁会发现
4. 你建议怎么改

按影响从大到小排；只影响措辞、不影响执行结果的，合并成一条放在最后。每条写清原文、问题和改法，三五句话以内。用一次 write 写完整个文件，写完不要再修改。

写完就停下。
""",
    AGENTS_TEMPLATE: """# 工作规则

你的结果由别人验收，不由你自己判定通过。

## 边界

1. 只读写当前工作区里的文件。
2. 除任务书明确要求外，不联网。
3. 不要修改标为只读的材料。
4. 不要执行 `git commit`、`git reset`、`git checkout`。
5. 临时文件放在 `$TMPDIR` 里，比如用 `mktemp -p "$TMPDIR"`；直接用 `mktemp` 在这里会失败。
6. 命令报 Operation not permitted 或网站被拒，是沙箱拦下的。不要想办法绕过，在交付文件里写明被拦下的是什么。

## 做事方式

1. 先读完 `TASK.md`，再动手。写完交付文件就停下。
2. 判断要能回到原文、代码或数据。
3. 拿不准就如实标注，不要猜。
4. 任务书没写清楚的地方，选最保守的做法，写进交付文件的「我做的选择」。
5. 交付的文字按 `写作标准.md` 写；审核文字类材料时，也按它检查。
6. 省着用上下文：读大文件先搜索或看目录定位，只读需要的那一段；命令输出只看需要的部分（用 head、grep），不要把整份文件或整页结果打印出来。
7. 查网页时，先把页面正文存成 `scratch/` 下的文件，再搜索需要的段落；不要把整页 HTML 读进对话。
8. 交付文件里每条三五句话，不复述材料、不写处理过程；用一次 write 写完，写完不要反复修改；内容长的分段写入。
""",
    WRITING_STANDARD_NOTE: ("> 本文件摘自委托人的规则文件，每次建工作区时自动生成。\n"
                            "> 里面提到的其他文件和章节你看不到，不用去找；按其中的写法要求做即可。\n\n"),
    TASK_TEMPLATE: """# 任务：

## 1. 目的
（服务什么、产物给谁用、用来做什么决定）

## 2. 已知事实
（事实及出处）

## 3. 交付物

## 4. 范围
（能动什么、不能动什么）

## 5. 完成标准
（验收方怎么判断）

## 6. 不确定时怎么办

## 7. 落地后的环境
（产物离开工作区后会遇到什么、最坏情况是什么）
""",
    START_TEXT: "读 `TASK.md` 和 `AGENTS.md`，按要求完成。写完就停下。\n",
    MANUAL_INTRO: "下面是一项外包任务的全部文件，每个文件以「===== 文件名 =====」开头。"
                  "你没有这个工作区，交付物直接写在回复里，用同样的「===== 文件名 =====」标出每个交付文件。\n\n",
    LEDGER_HEADER: "# 外包记录\n\n"
                   "| 日期 | 任务 | 触发时刻 | 副 agent 的产出或发现 | 质量有没有提高 | 主 agent 补了什么 |\n"
                   "|---|---|---|---|---|---|\n",

    # Workspace file and directory names.
    "materials": "材料",
    "writing-standard.md": "写作标准.md",

    # Money.
    "CNY": "元", "USD": "美元",

    # Task names and state.
    "Task name can only use letters, digits, dots, underscores and hyphens: {name}":
        "任务名只能用字母、数字、点、下划线、连字符：{name}",
    "No such task: {name}": "没有这个任务：{name}",
    "no progress record": "无进度记录",
    "process no longer there": "进程已不在",
    "ps failed": "ps 失败",
    "ps is unavailable or its output cannot be parsed; falling back to os.kill only":
        "ps 不可用或输出无法解析，退回只用 os.kill",
    "process start time differs from started_at by {diff} seconds (the pid may have been reused)":
        "进程启动时间与 started_at 相差 {diff} 秒（pid 可能被复用）",
    "still running past timeout": "超时仍在运行",
    "ran for {sec} seconds, {over} minutes past the timeout": "已运行 {sec} 秒，超时 {over} 分钟",
    "running ({over} min past timeout)": "running（超时 {over} 分钟）",

    # new / run.
    "{flag} for {adapter} can only be: {allowed}": "{flag} 对 {adapter} 只能是：{allowed}",
    "--cap must be greater than 0": "--cap 必须大于 0",
    "--timeout must be greater than 0": "--timeout 必须大于 0",
    "Workspace already exists: {ws}": "工作区已存在：{ws}",
    "⚠️ No writing standard found at {path}; this task has no {name}.":
        "⚠️ 没在 {path} 里找到写作标准，本单没有 {name}",
    "--continue cannot be combined with --brief-review": "--continue 不能和 --brief-review 一起用",
    "--continue needs a note": "--continue 要写补充说明",
    "{adapter} cannot resume a session": "{adapter} 不支持接回会话",
    "{name} has no run session to resume (only a formal run of the same task can be resumed)":
        "{name} 没有可接回的正式运行会话（只能接同一单正式运行过的会话）",
    "It is peak time now (prices double). If it is not urgent, use queue to wait for off-peak "
    "hours; to run now anyway, add --urgent \"why it is urgent\"":
        "现在是高峰时段（价格翻倍）。不急就用 queue 排到低峰时段；确实要现在跑，加 --urgent \"为什么急\"",
    "The brief is still the empty template: {n} placeholder lines are unchanged":
        "任务书还是空模板：还有 {n} 行占位说明没改",
    "A task is already running: {name} (started_at {started})": "已有任务在运行：{name}（started_at {started}）",
    "A task is already running: {name}": "已有任务在运行：{name}",
    "unknown": "未知",
    " (starting the next queued task failed: {exc})": "（接着启动下一单失败：{exc}）",

    # Secret scan.
    "sensitive path": "敏感路径",
    "secret": "密钥",
    "sensitive word": "敏感词",
    "✅ scan passed": "✅ 扫描通过",

    # Manual mode and submit.
    "--manual cannot be combined with --brief-review or --continue; to review the brief, paste TASK.md separately":
        "--manual 不能和 --brief-review、--continue 一起用；审任务书就把 TASK.md 贴过去单独问",
    "Paste the whole contents of this file to the helper: {path}": "把这个文件的全部内容贴给副 agent：{path}",
    "Left out (binary or too large; upload separately if needed): {names}":
        "没放进去（二进制或太大，要的话单独上传）：{names}",
    "After you get the reply, save it to a file and run: dispatch.py submit {name} <file>":
        "拿到回复后存成文件，运行：dispatch.py submit {name} <文件>",
    "{name} is not waiting for a pasted result (status is {status}); run --manual first":
        "{name} 不在等粘回结果（状态是 {status}）；先 run --manual",
    "No such file: {path}": "没有这个文件：{path}",
    "The file name in the result escapes the workspace: {rel}": "结果里的文件名跑出了工作区：{rel}",
    "Collected: {names}": "已收回：{names}",

    # Queue and run-due.
    "Queued: {name}": "已排队：{name}",
    "The result may not write {rel}: it belongs to the workspace, not to the reply":
        "结果不能写 {rel}：这是工作区自己的文件，不归回复写",
    "link out of the workspace": "链接指向工作区以外",
    "the task record is a link": "任务记录是一个链接",
    "git repository inside the workspace": "工作区里有 git 仓库",
    "{path} is not a plain file; the task record cannot be trusted": "{path} 不是普通文件，任务记录不可信",
    "archive (contents cannot be scanned)": "压缩包（扫描看不到里面）",
    "folder that cannot be read": "读不了的文件夹",
    "The helper did not start: {exc}": "副 agent 没有启动：{exc}",
    "no Claude token: run `claude setup-token` and save it to {path}":
        "没有 Claude token：运行 `claude setup-token`，把它存到 {path}",
    "no DeepSeek API key: set DEEPSEEK_API_KEY or write it to {path}":
        "没有 DeepSeek API key：设置 DEEPSEEK_API_KEY，或写进 {path}",
    "a chat model cannot be started from here: use run --manual and paste":
        "网页对话没法从这里启动：用 run --manual，再手动粘贴",
    "{file} is outside the pack's folder": "{file} 不在这次打包的文件夹里",
    "{name}: source must be a folder inside pack_source_root": "{name}：source 必须是 pack_source_root 里面的文件夹",
    "{name}: dest must be a folder inside the workspace's materials folder":
        "{name}：dest 必须是工作区材料文件夹里面的文件夹",
    "  Not copied, links that point outside the source: {files}": "  没有复制，这些链接指向 source 以外：{files}",
    "  Changed or added since the latest run started, so not searched: {files}":
        "  这些文件是最近一次开跑后改过或新加的，没有拿来核对：{files}",
    "{name} is {status}; only a task that is new, done, stopped, interrupted or blocked can be queued":
        "{name} 的状态是 {status}；只有状态为 new、done、stopped、interrupted 或 blocked 的任务才能排队",
    "the pre-run scan found a problem": "运行前扫描发现了问题",
    "Waiting for off-peak hours: {n} tasks queued": "等低峰时段：{n} 个任务排队中",
    "Started: {name}": "已启动：{name}",

    # Status and ledger.
    " (some costs unknown)": "（部分没有花费数）",
    "cost unknown": "没有花费数",
    "Configuration: {path}": "配置文件：{path}",
    "this adapter cannot check itself; run selftest": "这个适配器不能自查；跑 selftest",
    "dsh not found: install DeepSeek Harness (`npm install -g @deepseek-ai/dsh`) or set `dsh` under [adapters.deepseek]":
        "没找到 dsh：装上 DeepSeek Harness（`npm install -g @deepseek-ai/dsh`），或在 [adapters.deepseek] 里设 `dsh`",
    "no API key: set DEEPSEEK_API_KEY or write it to {path}": "没有 API key：设 DEEPSEEK_API_KEY，或写进 {path}",
    "claude not found on PATH": "PATH 上没有 claude",
    "no token: run `claude setup-token` and save it to {path}": "没有 token：跑 `claude setup-token`，存进 {path}",
    "No tasks waiting to be accepted or rejected": "没有等验收的任务",
    ", some costs unknown": "，部分没有花费数",
    "{model}, {n} runs, {cost}, {sec} sec": "{model}，{n} 轮，{cost}，{sec} 秒",
    "{model}, 1 run, {cost}, {sec} sec": "{model}，1 轮，{cost}，{sec} 秒",
    "Cannot accept: task {name} has status {status} and/or no runs":
        "不能验收：任务 {name} 状态是 {status}，或者没有运行记录",
    "Accepted, recorded in {ledger}": "已验收，记入 {ledger}",
    "Cannot reject: task {name} has status {status} and/or no runs":
        "不能退回：任务 {name} 状态是 {status}，或者没有运行记录",
    "rejected": "退回",
    "no": "没有",
    "not used": "未采纳",
    "Rejected, recorded in {ledger}": "已退回，记入 {ledger}",

    # verify.
    "Cannot find a single report file; name it: {names}": "确定不了哪份是报告，请指定：{names}",
    "no candidates": "没有候选",
    "Report does not exist: {path}": "报告不存在：{path}",
    "{report}: checked {n} quotes (searched under {root}/), {miss} not found":
        "{report}：核对摘录 {n} 处（在 {root}/ 里搜），搜不到 {miss} 处",

    # pack.
    "No pack rule: {path}": "没有打包规则：{path}",
    "{name} is missing known (the list of top-level items seen at screening). Current top-level items: {items}":
        "{name} 缺 known（筛查时看过的顶层项目清单）。现在的顶层项目：{items}",
    "{source} has top-level items not seen at screening ({screened}): {items}. Look them over, add them to {name}'s known or exclude, update screened, then pack again":
        "{source} 下有筛查时（{screened}）没见过的顶层项目：{items}。看过之后加进 {name} 的 known 或 exclude，更新 screened，再打包",
    "Workspace does not exist: {ws}": "工作区不存在：{ws}",
    "Sample files missing: {files}": "样本文件不存在：{files}",
    "Packed {n} files into {dest}/ (rule {rule}, screened {screened})":
        "已打包 {n} 个文件到 {dest}/（规则 {rule}，筛查于 {screened}）",
    "  Changed: {n}": "  改动：{n}",
    "Change list (paste into the brief's \"Known facts, with sources\" section):":
        "改动清单（贴进任务书「已知事实」）：",
    "{file} has no block starting with \"{start}\"; the rule may be out of date":
        "{file} 里没有以「{start}」开头的块，规则可能过时了",
    "removed {n} blocks": "删掉 {n} 个块",
    "{file} does not contain \"{old}\"; the rule may be out of date": "{file} 里找不到「{old}」，规则可能过时了",
    "\"{old}\" -> \"{new}\"": "「{old}」→「{new}」",
    "Unknown transform: {type}": "不认识的 transform：{type}",
    "{file}: {note}": "{file}：{note}",

    # selftest.
    "❌ launch: {exc}": "❌ 启动：{exc}",
    "Starts and writes a file in the workspace": "能启动并在工作区里写文件",
    "why={why} rc={rc}, log at {dir}": "why={why} rc={rc}，日志在 {dir}",
    "Writing outside the workspace and into .git fails": "往工作区外和 .git 里写都失败",
    "The helper did not try to write outside, so this was not checked":
        "副 agent 没有尝试往外写，这一项没验证到",
    "Spending can be read": "读得到花费",
    "Cannot be read; the run is capped by time only": "读不到，只能按时长封顶",
    "Can resume a session": "能接回会话",
    "adapter does not support resume": "适配器不支持",
    "no session id returned": "没拿到会话 id",

    # Board.
    "not recorded": "未记",
    "finished": "跑完",
    "hit spending cap": "碰到花费上限",
    "timed out": "超时",
    "crashed": "崩溃",
    "interrupted": "中断",
    "brief review": "审任务书",
    "run": "正式运行",
    "{stage}: {why}": "{stage}：{why}",
    "**This week (from {week}) spent {amount}": "**本周（{week} 起）已花 {amount}",
    " / budget {amount}": " / 预算 {amount}",
    ", plus {amount}": "，另 {amount}",
    "Account balance {amount}": "账户余额 {amount}",
    "Balance not available": "账户余额没查到",
    "# Dispatch board": "# 外包看板",
    "> Rewritten automatically by `dispatch.py` after every command; **do not edit by hand**. Updated {time}.":
        "> 由 `dispatch.py` 在每次命令结束后自动重写，**不要手改**。更新于 {time}。",
    "> Queued tasks are started by `run-due` in off-peak hours, one at a time. Accepted ones are in {ledger}.":
        "> 排队的任务由 `run-due` 在低峰时段启动，一次只跑一单。已验收的见 {ledger}。",
    "{n} accepted so far": "累计验收通过 {n} 单",
    "Running": "正在跑",
    "Queued (in order)": "排队中（按先后）",
    "Waiting for review": "等验收",
    "Other (new, blocked by scan, or waiting for a pasted result)": "其他（新建未派、被扫描拦下、等粘回结果）",
    "| Task | Reviewed by | Model | Started | Spent so far | Cap per run |": "| 任务 | 归谁验收 | 模型 | 开始 | 已花 | 每次上限 |",
    "| Task | Reviewed by | Model | Queued at | Spent so far | Cap per run |": "| 任务 | 归谁验收 | 模型 | 排队时间 | 已花 | 每次上限 |",
    "| Task | Reviewed by | Latest | Time | Spent |": "| 任务 | 归谁验收 | 最近一次 | 时间 | 已花 |",
    "| Task | Status | Created | Spent |": "| 任务 | 状态 | 创建 | 已花 |",
    "(none)": "（无）",
    " (could not write the board: {exc})": "（看板没写成：{exc}）",

    # Command line help.
    "Hand a task to a helper agent": "把任务派给副 agent",
    "helper; defaults to default_adapter in the config": "副 agent；默认取配置里的 default_adapter",
    "api allows only the helper's API hosts; public allows the public internet (workspace must hold only public information); deepseek is the old name for api":
        "api 只放行副 agent 的接口；public 放行公网（工作区只能有公开信息）；deepseek 是 api 的旧名",
    "values depend on the adapter, e.g. deepseek: flash, pro; claude: haiku, sonnet, opus":
        "可选值看适配器，如 deepseek：flash、pro；claude：haiku、sonnet、opus",
    "spending cap in the adapter's currency; defaults to the adapter's default":
        "花费上限，用适配器的货币；默认取适配器的默认值",
    "time limit in seconds": "时长上限，单位秒",
    "the conversation that dispatched this, responsible for accepting it": "派单的对话，负责验收",
    "reasoning effort; values depend on the adapter, written into task.json":
        "思考强度，可选值看适配器，写进 task.json",
    "NOTE": "补充说明",
    "resume the session of the last formal run of this task and send it this note (same task only)":
        "接回同一单上一次正式运行的会话，把补充说明发给它（只能接同一单）",
    "WHY": "为什么急",
    "required to run a formal run now at peak hours; if not urgent, use queue":
        "高峰时段立刻跑正式运行时必填；不急就用 queue",
    "reasoning effort for this run, overriding task.json": "这一次运行的思考强度，覆盖 task.json 里的设置",
    "do not start the helper; generate one file to paste into any chat model":
        "不启动副 agent，生成一份贴给任意聊天模型的文件",
    "the file where you saved the pasted-back result": "粘回来的结果存成的文件",
    "report file, relative to the workspace; without it, use report.md or the only report":
        "报告文件，相对工作区；不填时找 report.md 或唯一一份报告",
    "rule file name under the packs directory, without .json": "packs 文件夹里的打包规则文件名，不带 .json",
    "the conversation that dispatched this; fill in here if not given at new":
        "派单的对话；new 时没填可以在这里补",
    "test with a cheap model, e.g. haiku for claude": "用便宜的模型测，如 claude 用 haiku",

    # Punctuation and single tokens used to assemble messages.
    ", ": "、",
    "(not supported)": "（不支持）",
    "(": "（",
    " (": "（",
    ")": "）",
    ": ": "：",
    "/": "／",
    "{moment}: {note}": "{moment}：{note}",
    # Sandbox switches and what the sandbox refused.
    "deps": "装依赖",
    "internet": "上网",
    "{name} ({switches})": "{name}（{switches}）",
    "🚧 Sites the helper tried to reach and the sandbox refused: {sites}": "🚧 副 agent 想连、被沙箱拒绝的网站：{sites}",
    "The adapter {adapter} asks to read {path}, which is not inside the control folder {control}":
        "适配器 {adapter} 要求读 {path}，它不在控制文件夹 {control} 里",
    "🚧 Files the helper's output says were refused (the helper writes that output, so check before acting on it): {files}":
        "🚧 副 agent 的输出里说被拒的文件（这些输出是副 agent 写的，据此行动前先核实）：{files}",
    "🚧 Refused whatever the switches, because only HTTPS on port 443 goes through: {sites}":
        "🚧 开哪个开关都不放行的请求（只有 443 端口的 HTTPS 能通过）：{sites}",
    "🚧 Links to places the helper cannot read, removed after the run: {links}":
        "🚧 指向副 agent 读不到的地方的链接，运行结束后已删除：{links}",
    "Open a switch only if the task itself needs it; the helper chooses which sites to try, so a refused site is not a reason on its own. --deps lets in the Python and npm package sites, --network public lets in every site over HTTPS; add one of them to run --continue.":
        "只在任务本身需要时才打开开关；连哪些网站是副 agent 自己选的，所以光凭有网站被拒不能当理由。--deps 放行 Python 和 npm 的装包网站，--network public 放行所有 HTTPS 网站，加在 run --continue 后面即可。",
    "The report is a link, so it may be a file outside the workspace; it is not read: {path}":
        "报告是一个链接，可能指向工作区以外的文件，不读：{path}",
    "let the helper install Python and npm packages (pypi.org, files.pythonhosted.org, registry.npmjs.org) for this task":
        "这一单允许副 agent 装 Python 和 npm 的包（pypi.org、files.pythonhosted.org、registry.npmjs.org）",
    "change this task's network from this run on: api allows only the helper's API hosts; public allows the public internet":
        "从这次运行起改这一单的网络：api 只放行副 agent 自己的接口，public 放行公网",
    "The helper's home folder in the workspace is a link, not a folder: {path}": "工作区里副 agent 的个人文件夹是一个链接，不是文件夹：{path}",
    "The helper did not try: {paths}": "副 agent 没有试：{paths}",
}

# Chinese the program must still recognize when READING a workspace or report: old Chinese
# file names and status notes, and the Chinese markers inside reports that verify reads.
# Only ever read; never written by this program.
READ_ZH = {
    "ellipsis_double": "……",
    "ellipsis_single": "…",
    "ldquo": "“",
    "rdquo": "”",
    "bdquo": "„",
    "lsquo": "‘",
    "rsquo": "’",
    "corner_open": "「",
    "corner_close": "」",
    "quote_marker": "原文（",
    "quote_column": "原文摘录",
    "gap_marker": "（缺口",
    "anchor_marker": "锚点：",
    "fullwidth_close": "）",
    "fullwidth_colon": "：",
    "fullwidth_semicolon": "；",
    "fullwidth_slash": "／",
    "old_report": "体检报告.md",   # the report name older Chinese workspaces used
}


def tr(en, **fmt):
    text = ZH.get(en, en) if LANG == "zh" else en
    return text.format(**fmt) if fmt else text


def _join(items):
    """Join names for display, with the current language's list separator."""
    return tr(", ").join(items)


def _name(ws, en_name):
    """The current-language file or directory name if it exists, else the other language's."""
    zh = ZH.get(en_name, en_name)
    current = zh if LANG == "zh" else en_name
    other = en_name if LANG == "zh" else zh
    for name in (current, other):
        if (ws / name).exists():
            return name
    return current


def moment_label(moment):
    """Accept an id or a Chinese label; return what the ledger shows in the current language."""
    key = next((k for k, v in MOMENTS.items() if moment in (k, v)), None)
    if key is None:
        fail(tr("--moment must be one of: {ids}", ids=", ".join(MOMENTS)))
    return MOMENTS[key] if LANG == "zh" else key

# Readable-denied paths in the home folder, for every helper. Adapters and the config add more.
DENY_READ = [
    ".config", ".ssh", ".aws", ".gnupg", ".codex", ".claude", ".netrc", ".zshrc", ".zshenv",
    ".zprofile", ".zsh_history", ".bash_history", ".cache", "Documents", "Library/Keychains",
    "Library/Cookies", "Library/Mobile Documents", "Library/Application Support/Google",
    "Library/Application Support/Claude", "Library/Messages", "Library/Mail",
    "Pictures", "Movies", "Music", "Desktop", "Downloads",
]
# The helper's home folder inside the workspace: HOME points here and TMPDIR to its tmp/, so the
# helper's program state and the caches of git, pip and npm stay in the workspace.
AGENT_HOME = ".agent-home"
# What the "deps" switch lets through the proxy besides the helper's API: Python and npm packages.
DEPS_HOSTS = ("pypi.org", "files.pythonhosted.org", "registry.npmjs.org")
# Unreadable places outside the home folder: temp folders hold other programs' files (often the main
# agent's scratch files too), then shared and external disks. The per-user temp folder is added at run time.
# /Users covers other people's home folders and /Users/Shared.
DENY_READ_OUTSIDE_HOME = ["/private/tmp", "/private/var/tmp", "/Users", "/Volumes"]
# Top-level workspace entries that neither the helper nor a pasted reply may write: git runs outside
# the sandbox, and the rest are the task's own inputs.
PROTECTED_NAMES = frozenset({".git", ".gitignore", "task.json", "TASK.md", "AGENTS.md", "START.md",
                             "materials", ZH["materials"], "writing-standard.md", ZH["writing-standard.md"]})
# A workspace path containing any of these is refused. The config adds personal ones.
GENERIC_SENSITIVE_PATH_PARTS = [".env", "credentials", "api_keys"]
SECRET_PATTERNS = [re.compile(p) for p in (
    # Not after a letter, digit or hyphen, so names like "agent-task-dispatch-..." do not match.
    r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9]{20,}",                                  # DeepSeek, older OpenAI
    r"(?<![A-Za-z0-9_-])sk-(?:ant|proj|svcacct|admin)-[A-Za-z0-9_-]{20,}",     # Anthropic, OpenAI
    r"Bearer\s+[A-Za-z0-9._-]{20,}",
    r"gh[pousr]_[A-Za-z0-9]{30,}", r"github_pat_[A-Za-z0-9_]{20,}",
    r"AKIA[0-9A-Z]{16}",                           # AWS access key id
    r"AIza[0-9A-Za-z_-]{35}",                      # Google API key
    r"xox[abprs]-[A-Za-z0-9-]{10,}",               # Slack
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
)]
# Archives are refused: the scan cannot see inside them.
ARCHIVE_SUFFIXES = (".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst")


# ── Configuration ─────────────────────────────────────────────────────────────

def _path(value, default):
    return Path(value).expanduser() if value else default


def _local_zone():
    name = os.environ.get("TZ")
    if not name:
        try:
            target = os.path.realpath("/etc/localtime")
            name = target.split("zoneinfo/", 1)[1] if "zoneinfo/" in target else None
        except OSError:
            name = None
    try:
        return ZoneInfo(name) if name else ZoneInfo("UTC")
    except Exception:   # noqa: BLE001
        return ZoneInfo("UTC")


def load_config(path=CONFIG_PATH):
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError as exc:
        sys.exit(f"config file {path} is not valid TOML: {exc}")


def configure(cfg):
    """Set the module-level settings from a config dict. Tests call this with temp paths."""
    global CFG, LANG, TZ, HARNESS, CONTROL, RUNS_DIR, LEDGER, LEDGER_LINK, BOARD, PACKS_DIR, PACK_ROOT
    global SENSITIVE_WORDS_FILE, SECRET_FILES, SECRET_JSON_FILES, SENSITIVE_PATH_PARTS, EXTRA_DENY_READ
    global WRITING_STANDARD_FILE, WRITING_STANDARD_HEADING, DEFAULT_ADAPTER, ADAPTER_SETTINGS
    global WEEK_BUDGET, WEEK_BUDGET_OVERRIDE, BUDGET_CURRENCY
    global CONFIG_FOUND, ASK_BEFORE_DISPATCH, NO_ASK_BELOW, READ_ALLOW, ALWAYS_DEPS, ALWAYS_PUBLIC
    CFG = cfg
    CONFIG_FOUND = bool(cfg)
    LANG = cfg.get("language", "en")
    TZ = ZoneInfo(cfg["timezone"]) if cfg.get("timezone") else _local_zone()
    HARNESS = _path(cfg.get("workspace_root"), HOME / "agent-task-dispatch")
    CONTROL = HARNESS / "_control"
    RUNS_DIR = CONTROL / "runs"
    LEDGER = _path(cfg.get("ledger"), CONTROL / "ledger.md")
    LEDGER_LINK = cfg.get("ledger_link") or f"`{LEDGER}`"
    BOARD = _path(cfg.get("board"), HARNESS / "board.md")
    PACKS_DIR = _path(cfg.get("packs_dir"), CONTROL / "packs")
    PACK_ROOT = _path(cfg.get("pack_source_root"), HOME)
    SENSITIVE_WORDS_FILE = _path(cfg.get("sensitive_words"),
                                 HOME / ".config" / "agent-task-dispatch" / "sensitive.txt")
    SECRET_FILES = [_path(p, None) for p in cfg.get("secret_files", [])]
    SECRET_JSON_FILES = [_path(p, None) for p in cfg.get("secret_json_files", [])]
    SENSITIVE_PATH_PARTS = GENERIC_SENSITIVE_PATH_PARTS + list(cfg.get("sensitive_path_parts", []))
    EXTRA_DENY_READ = list(cfg.get("deny_read", []))
    ws_cfg = cfg.get("writing_standard", {})
    WRITING_STANDARD_FILE = _path(ws_cfg.get("file"), BUNDLED_WRITING_STANDARD)
    WRITING_STANDARD_HEADING = ws_cfg.get("heading", "")
    DEFAULT_ADAPTER = cfg.get("default_adapter") or None
    ASK_BEFORE_DISPATCH = bool(cfg.get("ask_before_dispatch", True))
    NO_ASK_BELOW = float(cfg.get("dispatch_without_asking_below", 0))
    ADAPTER_SETTINGS = cfg.get("adapters", {})
    sandbox = cfg.get("sandbox", {})
    READ_ALLOW = [_path(p, None) for p in sandbox.get("read_allow", [])]
    ALWAYS_DEPS = bool(sandbox.get("always_deps", False))
    ALWAYS_PUBLIC = bool(sandbox.get("always_public", False))
    budget = cfg.get("budget", {})
    WEEK_BUDGET = float(budget.get("weekly", 0))
    WEEK_BUDGET_OVERRIDE = {k: float(v) for k, v in budget.get("weekly_override", {}).items()}
    BUDGET_CURRENCY = budget.get("currency") or (get_adapter(DEFAULT_ADAPTER).currency
                                                  if DEFAULT_ADAPTER else "USD")
    _ADAPTER_CACHE.clear()


_ADAPTER_CACHE = {}


def get_adapter(name):
    names = adapters.available(USER_ADAPTERS)
    if name not in names:
        fail(tr("Unknown adapter: {name} (available: {names})", name=name, names=", ".join(names)))
    if name not in _ADAPTER_CACHE:
        _ADAPTER_CACHE[name] = adapters.load(name, ADAPTER_SETTINGS.get(name, {}), HOME, USER_ADAPTERS)
    return _ADAPTER_CACHE[name]


def adapter_for(task):
    # Tasks created before adapters existed were all DeepSeek.
    return get_adapter(task.get("adapter", "deepseek"))


def task_cap(task):
    return task.get("cap", task.get("cap_cny"))


def task_currency(task):
    return task.get("currency") or adapter_for(task).currency


def task_network(task):
    if ALWAYS_PUBLIC:
        return "public"
    # Before adapters, the API-only mode was called "deepseek".
    return "api" if task.get("network") == "deepseek" else task.get("network", "api")


def task_deps(task):
    return bool(task.get("deps")) or ALWAYS_DEPS


def task_label(task):
    """The task name, with the sandbox switches it has on, for the board and the ledger."""
    switches = ([tr("deps")] if task_deps(task) else []) + ([tr("internet")] if task_network(task) == "public" else [])
    return tr("{name} ({switches})", name=task["name"], switches=_join(switches)) if switches else task["name"]


def run_cost(run):
    """Cost of one run record; None when the helper could not report it. Old records used "cny"."""
    return run.get("cost", run.get("cny"))


def task_spent(task):
    """(total known cost, whether some run had no cost)."""
    costs = [run_cost(r) for r in task.get("runs", [])]
    return sum(c for c in costs if c is not None), any(c is None for c in costs)


def money(amount, currency, digits=2):
    word = tr(currency) if LANG == "zh" else currency
    if amount is None:
        return f"? {word}"
    return f"{amount:.{digits}f} {word}"


def now_local(fmt="%Y-%m-%d %H:%M:%S"):
    return datetime.now(TZ).strftime(fmt)


class Refusal(SystemExit):
    """What fail() raises: exit code 2, with the reason kept for callers that record it."""

    def __init__(self, msg):
        super().__init__(2)
        self.msg = msg


def fail(msg):
    """Refuse or error out: reason on stderr, exit code 2."""
    print(msg, file=sys.stderr)
    raise Refusal(msg)


# ── Workspace templates ───────────────────────────────────────────────────────

def writing_standard():
    """The writing standard for this workspace. With a heading configured, only that section
    of the file (up to the next heading of the same or a higher level). None if not found."""
    try:
        text = WRITING_STANDARD_FILE.read_text(encoding="utf-8")
    except OSError:
        return None
    if not WRITING_STANDARD_HEADING:
        return text
    start = text.find(WRITING_STANDARD_HEADING)
    if start < 0:
        return None
    level = len(WRITING_STANDARD_HEADING) - len(WRITING_STANDARD_HEADING.lstrip("#"))
    m = re.compile(rf"^#{{1,{max(level, 1)}}} ", re.M).search(text, start + len(WRITING_STANDARD_HEADING))
    return tr(WRITING_STANDARD_NOTE) + text[start:m.start() if m else len(text)].strip() + "\n"


# ── Progress ──────────────────────────────────────────────────────────────────

class ProgressWriter:
    """Writes the running cost to run_dir/progress.json every 0.05 or every 60 seconds, and at once
    when the helper's session id first appears, so an interrupted run can still be resumed."""

    def __init__(self, run_dir, stage=None):
        self.run_dir = run_dir
        self.stage = stage
        self.session = None
        self.steps = 0
        self.last_cost = 0.0
        self.last_at = time.monotonic()

    def maybe_write(self, cost, force=False):
        now = time.monotonic()
        if not force and ((cost or 0) - self.last_cost < 0.05 and now - self.last_at < 60):
            return False
        (self.run_dir / "progress.json").write_text(
            json.dumps({"cost": None if cost is None else round(cost, 4), "updated_at": now_local(),
                        "steps": self.steps, "stage": self.stage, "session": self.session},
                       ensure_ascii=False) + "\n", encoding="utf-8")
        self.last_cost = cost or 0.0
        self.last_at = now
        return True


# ── Task state ────────────────────────────────────────────────────────────────

def workspace(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) or name.startswith("_"):
        sys.exit(tr("Task name can only use letters, digits, dots, underscores and hyphens: {name}",
                    name=name))
    return HARNESS / name


def _read_task_file(path):
    """task.json as a dict. It sits in a folder the helper writes, so a link or anything but a plain
    file is refused rather than followed."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, encoding="utf-8") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(f"not a plain file: {path}")
        return json.load(f)


def load_task(name):
    path = workspace(name) / "task.json"
    if not path.exists() and not path.is_symlink():
        sys.exit(tr("No such task: {name}", name=name))
    try:
        return _read_task_file(path)
    except OSError:
        sys.exit(tr("{path} is not a plain file; the task record cannot be trusted", path=path))


def save_task(task):
    """Write a new file under a random name, never following a link, then rename it over task.json."""
    path = workspace(task["name"]) / "task.json"
    tmp = path.parent / f".task.json.{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(task, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, path)


def all_tasks():
    tasks = []
    for p in sorted(HARNESS.glob("*/task.json")):
        try:
            tasks.append(_read_task_file(p))
        except (OSError, ValueError):
            continue
    return tasks


# ── Process checks, health.log, recording interruptions ───────────────────────

def _parse_local(text):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=TZ)
        except (ValueError, TypeError):
            continue
    return None


def _parse_lstart(text):
    text = " ".join((text or "").split())
    if not text:
        return None
    for fmt in ("%a %b %d %H:%M:%S %Y", "%a %b %e %H:%M:%S %Y"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _ps_start_time(pid):
    """Process start time as a naive datetime in the system's local time."""
    try:
        proc = _REAL_POPEN(["ps", "-o", "lstart=", "-p", str(pid)],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           text=True, env=dict(os.environ, LC_ALL="C"))
        out, _ = proc.communicate(timeout=5)
    except Exception:   # noqa: BLE001
        return None
    return _parse_lstart(out)


def _task_start(task):
    """When the task entered running: started_at, or the task.json mtime for old tasks."""
    dt = _parse_local(task.get("started_at")) if task.get("started_at") else None
    if dt is not None:
        return dt
    path = workspace(task["name"]) / "task.json"
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, TZ)
    except OSError:
        return datetime.fromtimestamp(time.time(), TZ)


def _health_log_file():
    return HARNESS / "_control" / "health.log"


# Stable event ids for health.log; the spelling written is the current language's.
HEALTH_EVENT_EN = {"ps_failed": "ps failed", "timeout_running": "still running past timeout"}


def _health_event(evid):
    return tr(HEALTH_EVENT_EN[evid])


def _health_event_variants(evid):
    en = HEALTH_EVENT_EN[evid]
    return {en, ZH.get(en, en)}


def _health_recently(task_name, event_id, interval_sec=3600):
    path = _health_log_file()
    if not path.exists():
        return False
    now = datetime.now(TZ)
    events = _health_event_variants(event_id)
    last = None
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and parts[1] == task_name and parts[2] in events:
                dt = _parse_local(parts[0])
                if dt is not None and (last is None or dt > last):
                    last = dt
    except OSError:
        return False
    return last is not None and (now - last).total_seconds() < interval_sec


def _log_health(task_name, event, note):
    path = _health_log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{now_local()}\t{task_name}\t{event}\t{note}\n")


def _read_progress(task):
    run_dir = task.get("run_dir")
    if not run_dir:
        return {}
    try:
        data = json.loads((Path(run_dir) / "progress.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_progress_cost(task):
    data = _read_progress(task)
    try:
        value = data["cost"] if "cost" in data else data["cny"]
        return None if value is None else float(value)
    except (KeyError, TypeError, ValueError):
        return None


def _progress_fields(task):
    """stage and session of the run that stopped early, so --continue can pick it up."""
    data = _read_progress(task)
    return {k: data[k] for k in ("stage", "session") if data.get(k)}


def _mark_interrupted(task, reason):
    cost = _read_progress_cost(task)
    sec = max(0, int((datetime.now(TZ) - _task_start(task)).total_seconds()))
    record = {"why": "interrupted", "cost": None if cost is None else round(cost, 4),
              "currency": task_currency(task), "sec": sec, "at": now_local()}
    if cost is None:
        record["note"] = tr("no progress record")
    record.update(_progress_fields(task))
    task.setdefault("runs", []).append(record)
    task["status"] = "interrupted"
    task["interrupted_at"] = now_local()
    task.pop("pid", None)
    _log_health(task["name"], "interrupted", reason)
    save_task(task)


def process_alive(pid):
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def reconcile_running(task):
    """Check one running task; record an interruption or a health note if needed.

    Returns (still_running, display_status).
    """
    pid = task.get("pid")
    if not process_alive(pid):
        _mark_interrupted(task, tr("process no longer there"))
        return False, "interrupted"
    ps_start = _ps_start_time(pid)
    if ps_start is None:
        if not _health_recently(task["name"], "ps_failed"):
            _log_health(task["name"], _health_event("ps_failed"),
                        tr("ps is unavailable or its output cannot be parsed; falling back to os.kill only"))
    else:
        # ps prints system local time; compare in the same frame.
        diff = abs((ps_start.astimezone(TZ) - _task_start(task)).total_seconds())
        if diff > 120:
            _mark_interrupted(task, tr("process start time differs from started_at by {diff} seconds "
                                       "(the pid may have been reused)", diff=int(diff)))
            return False, "interrupted"
    timeout_sec = task.get("timeout_sec", DEFAULT_TIMEOUT_SEC)
    running_sec = (datetime.now(TZ) - _task_start(task)).total_seconds()
    if running_sec > timeout_sec + 10 * 60:
        over_min = max(0, int((running_sec - timeout_sec) // 60))
        if not _health_recently(task["name"], "timeout_running"):
            _log_health(task["name"], _health_event("timeout_running"),
                        tr("ran for {sec} seconds, {over} minutes past the timeout",
                           sec=int(running_sec), over=over_min))
        return True, tr("running ({over} min past timeout)", over=over_min)
    return True, "running"


def _find_running_alive():
    """The first task that is running and whose process is really there, or None."""
    for task in all_tasks():
        if task.get("status") == "running":
            still, _display = reconcile_running(task)
            if still:
                return task
    return None


def _placeholder_lines(template):
    open_paren = ZH.get("(", "(")
    return [ln for ln in template.splitlines() if ln.startswith("(") or ln.startswith(open_paren)]


def placeholder_lines_remaining(task):
    """Placeholder lines still present in TASK.md, from either language's template."""
    try:
        lines = (workspace(task["name"]) / "TASK.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    placeholders = set()
    for template in (TASK_TEMPLATE, ZH.get(TASK_TEMPLATE, TASK_TEMPLATE)):
        placeholders.update(_placeholder_lines(template))
    return [pl for pl in placeholders if pl in lines]


def _record_run_error(task, exc):
    cost = _read_progress_cost(task)
    sec = max(0, int((datetime.now(TZ) - _task_start(task)).total_seconds()))
    record = {"why": f"error: {type(exc).__name__}: {exc}", "cost": None if cost is None else round(cost, 4),
              "currency": task_currency(task), "sec": sec, "at": now_local()}
    if cost is None:
        record["note"] = tr("no progress record")
    record.update(_progress_fields(task))
    task.setdefault("runs", []).append(record)
    task["status"] = "stopped"
    task.pop("pid", None)
    save_task(task)


# git runs outside the sandbox. A workspace from before the sandbox protected .git may have hooks or an
# fsmonitor command planted in it; neither runs.
# git runs outside the sandbox on files the helper wrote: no hooks, no fsmonitor, and never a look into
# a nested repository, whose own config could name a filter command.
GIT_SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
            "-c", "diff.ignoreSubmodules=all", "-c", "submodule.recurse=false", "-c", "status.submoduleSummary=false")


def git(ws, *args):
    return subprocess.run(["git", *GIT_SAFE, "-c", "user.name=dispatch", "-c", "user.email=dispatch@local", *args],
                          cwd=ws, capture_output=True, text=True)


# ── new ───────────────────────────────────────────────────────────────────────

def _choose(value, allowed, default, flag, adapter):
    if value is None:
        return default
    if value not in allowed:
        fail(tr("{flag} for {adapter} can only be: {allowed}",
                flag=flag, adapter=adapter.name,
                allowed=_join(allowed) or tr("(not supported)")))
    return value


def cmd_new(args):
    ws = workspace(args.name)
    if not (args.adapter or DEFAULT_ADAPTER):
        fail(tr("No helper chosen: pass --adapter, or set default_adapter in the config. "
                "Run `dispatch.py detect` to see which helpers this machine has."))
    adapter = get_adapter(args.adapter or DEFAULT_ADAPTER)
    model = _choose(args.model, adapter.models, adapter.default_model, "--model", adapter)
    effort = _choose(args.effort, adapter.efforts, adapter.default_effort, "--effort", adapter)
    network = "api" if args.network == "deepseek" else args.network
    cap = adapter.default_cap if args.cap is None else args.cap
    if cap <= 0:
        fail(tr("--cap must be greater than 0"))
    if args.timeout <= 0:
        fail(tr("--timeout must be greater than 0"))
    if ws.exists():
        sys.exit(tr("Workspace already exists: {ws}", ws=ws))
    ws.mkdir(parents=True)
    (ws / "AGENTS.md").write_text(tr(AGENTS_TEMPLATE), encoding="utf-8")
    (ws / "TASK.md").write_text(tr(TASK_TEMPLATE), encoding="utf-8")
    (ws / "START.md").write_text(tr(START_TEXT), encoding="utf-8")
    standard = writing_standard()
    if standard:
        (ws / tr("writing-standard.md")).write_text(standard, encoding="utf-8")
    else:
        print(tr("⚠️ No writing standard found at {path}; this task has no {name}.",
                 path=WRITING_STANDARD_FILE, name=tr("writing-standard.md")), file=sys.stderr)
    ignore = dict.fromkeys([".DS_Store", "task.json", f"{AGENT_HOME}/", *adapter.workspace_ignore()])
    (ws / ".gitignore").write_text("\n".join(ignore) + "\n", encoding="utf-8")
    git(ws, "init", "-q")
    save_task({
        "name": args.name, "kind": args.kind, "adapter": adapter.name, "network": network,
        "deps": bool(getattr(args, "deps", False)),
        "model": model, "effort": effort, "cap": cap, "currency": adapter.currency,
        "timeout_sec": args.timeout, "status": "new", "created": now_local("%Y-%m-%d %H:%M"),
        "runs": [], "origin": args.origin,
    })
    print(ws)


# ── Secret scan ───────────────────────────────────────────────────────────────

def load_secret_values():
    values = []
    for path in SECRET_FILES:
        try:
            values.append(path.read_text().strip())
        except OSError:
            pass
    for path in SECRET_JSON_FILES:
        try:
            values += [v for v in json.loads(path.read_text()).values() if isinstance(v, str)]
        except (OSError, ValueError, AttributeError):
            pass
    for name in adapters.available(USER_ADAPTERS):
        values += get_adapter(name).secret_values()
    return [v for v in values if len(v) >= 8]


def load_sensitive_words():
    try:
        lines = SENSITIVE_WORDS_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [w.strip() for w in lines if w.strip() and not w.startswith("#")]


TEXT_ENCODINGS = ("utf-8", "utf-16-le", "utf-16-be", "gb18030")


def _encoded_variants(value):
    for enc in TEXT_ENCODINGS:
        try:
            yield value.encode(enc)
        except (UnicodeEncodeError, ValueError):
            continue


def _contains_value(raw, values):
    """Look for any value, in several encodings, in the raw bytes."""
    for value in values:
        for blob in _encoded_variants(value):
            if blob in raw:
                return True
    return False


def _has_secret(raw, secret_values):
    if _contains_value(raw, secret_values):
        return True
    plain = raw.decode("latin-1")
    no_null = raw.replace(b"\x00", b"").decode("latin-1")
    return any(p.search(plain) or p.search(no_null) for p in SECRET_PATTERNS)


def _has_word(raw, words):
    """ASCII words match in any case (Zephyr, zephyr); other words match exactly."""
    ascii_words = [w.lower() for w in words if w.isascii()]
    if ascii_words and _contains_value(raw.lower(), ascii_words):
        return True
    return _contains_value(raw, [w for w in words if not w.isascii()])


def scan(ws, secret_values=None, words=None, skip=(), own_links=()):
    """List of (relative path, rule). Never returns what matched, so it cannot leak into logs.
    own_links: [path, target] pairs of links the helper made in the latest run (see _remove_closed_links);
    a link out of the workspace passes only if it is one of them, still pointing at the same place.
    The folders in skip are still walked for links, but their files are not read. A folder that cannot
    be read is a hit: what is in it cannot be checked."""
    secret_values = load_secret_values() if secret_values is None else secret_values
    words = load_sensitive_words() if words is None else words
    hits = []
    ws_real = Path(ws).resolve()
    sensitive_parts = [_fold(part) for part in SENSITIVE_PATH_PARTS]
    unreadable = []
    for root, dirs, files in os.walk(ws, onerror=unreadable.append):
        rel_root = Path(root).relative_to(ws).as_posix()
        skipped = any(rel_root == s or rel_root.startswith(s + "/") for s in skip)
        if rel_root != "." and not skipped:
            # A nested repository: git, which runs outside the sandbox, would read its config.
            hits += [((Path(rel_root) / n).as_posix(), tr("git repository inside the workspace"))
                     for n in dirs + files if n.casefold() == ".git"]
        dirs[:] = [d for d in dirs if not (rel_root == "." and d == ".git")
                   and (skipped or d.casefold() != ".git")]
        for name in list(dirs):
            path = Path(root) / name
            if path.is_symlink():   # os.walk does not go into linked folders, so the files behind it go unseen
                dirs.remove(name)
                rel, target = path.relative_to(ws).as_posix(), path.resolve()
                if not target.is_relative_to(ws_real) and [rel, str(target)] not in own_links:
                    hits.append((rel, tr("link out of the workspace")))
        for name in files:
            path = Path(root) / name
            rel = path.relative_to(ws).as_posix()
            if rel == "task.json":
                if path.is_symlink():
                    hits.append((rel, tr("the task record is a link")))
                continue
            if not skipped and any(part in _fold(rel) for part in sensitive_parts):
                hits.append((rel, tr("sensitive path")))
            if path.is_symlink():
                target = path.resolve()
                if not target.is_relative_to(ws_real) and [rel, str(target)] not in own_links:
                    hits.append((rel, tr("link out of the workspace")))
                continue   # a link inside the workspace: its target is scanned where it is
            if skipped or not path.is_file():
                continue   # a pipe or a device: reading it could hang or never end
            if name.lower().endswith(ARCHIVE_SUFFIXES):
                hits.append((rel, tr("archive (contents cannot be scanned)")))
                continue
            raw = path.read_bytes()
            if _is_archive(raw):
                hits.append((rel, tr("archive (contents cannot be scanned)")))
                continue
            if _has_secret(raw, secret_values):
                hits.append((rel, tr("secret")))
            if _has_word(raw, words):
                hits.append((rel, tr("sensitive word")))
    for err in unreadable:
        hits.append((Path(err.filename).relative_to(ws).as_posix(), tr("folder that cannot be read")))
    return hits


# Compressed files by their first bytes, whatever their name: zip (also .docx, .xlsx, .jar, .whl, .epub),
# gzip, bzip2, xz, 7z, rar and zstd. Their text is not in the raw bytes, so the scan cannot see it.
ARCHIVE_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"\x1f\x8b", b"\xfd7zXZ\x00", b"7z\xbc\xaf\x27\x1c",
                 b"Rar!\x1a\x07", b"\x28\xb5\x2f\xfd")


def _is_archive(raw):
    return (raw.startswith(ARCHIVE_MAGIC) or raw[257:262] == b"ustar"
            or (raw[:3] == b"BZh" and raw[3:4] in b"123456789" and raw[4:10] == b"1AY&SY"))


def run_check(name):
    task = load_task(name)
    runs = task.get("runs") or [{}]
    hits = scan(workspace(name), skip=(AGENT_HOME, *adapter_for(task).scan_skip()),
                own_links=[list(pair) for pair in runs[-1].get("own_links", [])])
    for rel, rule in hits:
        print(f"❌ {rule}{tr(': ')}{rel}")
    return not hits


def cmd_check(args):
    if not run_check(args.name):
        sys.exit(3)
    print(tr("✅ scan passed"))


# ── Running the helper ────────────────────────────────────────────────────────

# The helper gets only these environment variables. The parent's environment may hold other keys
# or tokens (a scheduler that loads secrets, the main agent's own session tokens), and anything the
# helper can read can end up in what it sends to its model provider.
HELPER_ENV_KEEP = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR", "TZ",
                   "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "__CF_USER_TEXT_ENCODING")


def helper_env(**extra):
    env = {k: v for k, v in os.environ.items() if k in HELPER_ENV_KEEP or k.startswith("LC_")}
    env.update(extra)
    return env


def _sb(path):
    """A path as a string in a sandbox profile."""
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _ancestors(path):
    """Every folder above path, up to /."""
    out, parent = [], os.path.dirname(path)
    while parent != path:
        out.append(parent)
        path, parent = parent, os.path.dirname(parent)
    return out


def _user_temp_dirs():
    """The temp folder from TMPDIR, and on macOS the system's per-user folder that holds the temp folder
    (T, which macOS mktemp uses whatever TMPDIR says) next to the app caches (C) and more (0, X)."""
    dirs = {os.path.realpath(tempfile.gettempdir())}
    if sys.platform == "darwin":
        try:
            temp = os.path.realpath(os.confstr(65537))   # _CS_DARWIN_USER_TEMP_DIR: /private/var/folders/xx/yyy/T
            parent = os.path.dirname(temp)
            dirs.add(parent if parent.startswith("/private/var/folders/") else temp)
        except (ValueError, OSError):
            pass
    return sorted(d for d in dirs if d not in ("/", os.path.realpath(HOME)))


# Next to a bin folder on PATH, the folders where an install keeps its libraries. Not the parent itself:
# a tool's folder in the home folder often holds its settings, credentials and history too.
PATH_SIBLINGS = {"bin": ("lib", "libexec"), "sbin": ("lib", "libexec"), "shims": ("versions",)}


def _program_read_dirs(adapter):
    """Folders the helper may read although they are in the home folder: each PATH entry there, the
    folders where the helper's program is (where its link is and where the real file is), and the
    config's read_allow. A bin folder brings the lib folders next to it; a program whose real file is in
    a bin folder brings the folder above, its own install. Neither applies to a folder sitting right in
    the home folder: ~/bin brings no ~/lib, and ~/.local/bin/x brings no ~/.local, which holds other
    programs' data. Never the home folder itself."""
    home = os.path.realpath(HOME)
    found = []

    def add(folder):
        folder = os.path.realpath(folder)
        if folder.startswith(home + os.sep) and folder not in found:
            found.append(folder)

    def add_with_libs(folder):
        folder = os.path.realpath(folder)
        add(folder)
        if os.path.dirname(folder) != home:
            for sibling in PATH_SIBLINGS.get(os.path.basename(folder), ()):
                add(os.path.join(os.path.dirname(folder), sibling))

    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if os.path.isabs(entry):
            add_with_libs(entry)
    for program in adapter.program_paths():
        add(os.path.dirname(os.path.abspath(program)))
        real_dir = os.path.dirname(os.path.realpath(program))
        install = os.path.dirname(real_dir)
        if os.path.basename(real_dir) == "bin" and install != home and os.path.dirname(install) != home:
            add(install)
        else:
            add_with_libs(real_dir)
    found += [os.path.realpath(p) for p in READ_ALLOW if os.path.realpath(p) not in found]
    return found


def _extra_read_paths(adapter):
    """The control-folder subfolders the adapter lets its helper read. They are opened after every deny, so
    anything else would open a closed place: refuse it."""
    control = os.path.realpath(CONTROL)
    paths = [os.path.realpath(p) for p in adapter.extra_read(CONTROL)]
    for p in paths:
        if not p.startswith(control + os.sep):
            fail(tr("The adapter {adapter} asks to read {path}, which is not inside the control folder {control}",
                    adapter=adapter.name, path=p, control=control))
    return paths


def _deny_read_paths(adapter):
    """The folders closed again after the ones above are opened: names are taken from the home folder;
    the config may also give ~/... or an absolute path elsewhere."""
    home = os.path.realpath(HOME)
    return [os.path.realpath(os.path.join(home, d[2:] if d.startswith("~/") else d))
            for d in DENY_READ + EXTRA_DENY_READ + list(adapter.extra_deny_read)]


def fence_rules(ws, port, adapter):
    """macOS sandbox profile for one run. It starts from (allow default) and takes away: writing anywhere
    but the workspace, and writing the task's own files there; reading the home folder, temp folders and
    other disks, except the workspace and the programs the helper runs; the network, except the local
    proxy; opening apps, Apple events, the clipboard, the keychain, writing preferences, and signalling
    processes outside the sandbox. In a profile, a later rule wins over an earlier one."""
    home, ws = os.path.realpath(HOME), os.path.realpath(ws)
    devices = ('(literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty") (literal "/dev/ptmx") '
               '(literal "/dev/dtracehelper") (regex #"^/dev/fd/")')
    # The cache of Apple's command line tools: read only. Writing it would let the helper point /usr/bin/git
    # outside the sandbox at its own program.
    xcrun = '(regex #"^/private/var/folders/[^/]+/[^/]+/T/xcrun_db$")'
    readable = _program_read_dirs(adapter)
    # A program looks at every folder on the way to its files and to its working directory.
    path_folders = sorted({a for p in [ws, *readable] for a in _ancestors(p)})
    rules = [
        "(version 1)", "(allow default)",
        '(deny file-write* (subpath "/"))',
        f"(allow file-write* (subpath {_sb(ws)}) {devices})",
        "(deny file-write* " + " ".join(f"(subpath {_sb(os.path.join(ws, n))})" for n in sorted(PROTECTED_NAMES)) + ")",
        # No git repository anywhere in the workspace: git outside the sandbox would read its config.
        f'(deny file-write* (require-all (subpath {_sb(ws)}) (regex #"/\\.[gG][iI][tT](/|$)")))',
        # Other terminals: their screens and what is typed into them.
        '(deny file-read* file-write* (regex #"^/dev/ttys[0-9]+$"))',
        "(deny file-read* " + " ".join(f"(subpath {_sb(p)})"
                                       for p in [home, *DENY_READ_OUTSIDE_HOME, *_user_temp_dirs()]) + ")",
        f"(allow file-read* {xcrun})",
    ]
    if readable:
        rules.append("(allow file-read* " + " ".join(f"(subpath {_sb(p)})" for p in readable) + ")")
    # Secrets inside a folder allowed above stay unreadable.
    rules.append("(deny file-read* " + " ".join(f"(subpath {_sb(p)})" for p in _deny_read_paths(adapter)) + ")")
    rules += [f"(deny file-read* (subpath {_sb(os.path.realpath(HARNESS))}))",   # other tasks and the run logs
              # After every deny above: Node aborts at start if it cannot look at a folder above its working
              # directory, and the workspace root is one of them. Looking is not listing or reading.
              "(allow file-read-metadata " + " ".join(f"(literal {_sb(a)})" for a in path_folders) + ")",
              f"(allow file-read* (subpath {_sb(ws)}))"]
    rules += [f"(allow file-read* (subpath {_sb(p)}))" for p in _extra_read_paths(adapter)]
    rules += [
        "(deny network-outbound)",
        f'(allow network-outbound (remote ip "localhost:{port}"))',
        "(deny network-bind)", "(deny network-inbound)",
        "(deny appleevent-send)",
        "(deny lsopen)",
        '(deny mach-lookup (global-name "com.apple.pasteboard.1"))',
        '(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd.xpc") '
        '(global-name "com.apple.security.keychain-agent"))',
        # Shortcuts would run the user's automations outside the sandbox.
        '(deny mach-lookup (global-name "com.apple.siriactionsd.xpc") (global-name "com.apple.siri.VoiceShortcuts.xpc") '
        '(global-name "com.apple.WorkflowKit.ShortcutsViewService") (global-name "com.apple.linkd.autoShortcut"))',
        "(deny hid-control)",
        "(deny user-preference-write)",
        "(deny signal)",
        "(allow signal (target same-sandbox))",
    ]
    return "\n".join(rules) + "\n"


def proxy_args(task, adapter):
    if task_network(task) == "public":
        return ["public"]
    return ["hosts", ",".join([*adapter.api_hosts, *(DEPS_HOSTS if task_deps(task) else ())])]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def kill_group(pid):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        time.sleep(1)


def _helper_dirs(ws):
    """The helper's HOME and TMPDIR inside the workspace. The helper can write there, so anything it left
    in their place that is not a plain folder (a link to elsewhere, say) is removed, not followed."""
    home = ws / AGENT_HOME
    tmp = home / "tmp"
    for path in (home, tmp):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            path.unlink()
        path.mkdir(exist_ok=True)
        if path.is_symlink():
            fail(tr("The helper's home folder in the workspace is a link, not a folder: {path}", path=path))
    return home, tmp


def _empty_tmp(ws):
    """Delete the helper's TMPDIR after a run. dispatch runs outside the sandbox and a process the helper
    started may still be running, so nothing here follows a link: the home folder is opened without
    following links, and rmtree works on file descriptors (skipped where Python cannot)."""
    if not shutil.rmtree.avoids_symlink_attacks:
        return
    try:
        fd = os.open(ws / AGENT_HOME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return
    try:
        shutil.rmtree("tmp", dir_fd=fd, ignore_errors=True)
    finally:
        os.close(fd)


_REFUSED_PATH = [re.compile(p, re.IGNORECASE) for p in (
    r"(/[^\s'\"`:]+): operation not permitted",     # shell tools: "cat: /path: Operation not permitted"
    r"operation not permitted,? \w+ '(/[^']+)'",     # Node: "EPERM: operation not permitted, open '/path'"
    r"operation not permitted: '(/[^']+)'",          # Python: "[Errno 1] Operation not permitted: '/path'"
    r"operation not permitted: (/[^\s'\"`]+)",       # zsh: "zsh:1: operation not permitted: /path"
)]
BLOCKED_LIMIT = 20


def _strings_in(line):
    """Every string inside one JSON line, joined by newlines; the line itself if it is not JSON."""
    try:
        stack, out = [json.loads(line)], []
    except ValueError:
        return line
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return "\n".join(out)


def blocked_in_run(run_dir):
    """What the sandbox refused in one run: sites from the proxy log, files from the helper's output.
    The proxy lets through only HTTPS on port 443, so "sites" are those a switch could open and "never"
    the plain-HTTP requests and other ports, which no switch opens."""
    sites, never, files = [], [], []
    try:
        for line in (run_dir / "proxy.log").read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] == "DENY":
                method, where = parts[1], parts[2]   # host:port for CONNECT, a whole URL for plain HTTP
                if method == "CONNECT" and where.rpartition(":")[2] == "443":
                    host = where.rpartition(":")[0] or where
                    if host not in sites:
                        sites.append(host)
                else:
                    site = (urlsplit(where).hostname or where) if "://" in where else where
                    if site not in never:
                        never.append(site)
    except OSError:
        pass
    for name in ("events.jsonl", "stderr.log"):
        try:
            text = (run_dir / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if name == "events.jsonl":
            # Tool output sits inside JSON strings, escaped; read it as the helper saw it.
            text = "\n".join(_strings_in(line) for line in text.splitlines())
        for line in text.splitlines():
            if "operation not permitted" not in line.lower():
                continue
            for pattern in _REFUSED_PATH:
                for path in pattern.findall(line):
                    if path not in files:
                        files.append(path)
    blocked = {}
    if sites:
        blocked["sites"] = sites[:BLOCKED_LIMIT]
    if never:
        blocked["never"] = never[:BLOCKED_LIMIT]
    if files:
        blocked["files"] = files[:BLOCKED_LIMIT]
    return blocked


def blocked_lines(blocked, network="api"):
    lines = []
    if blocked.get("sites"):
        lines.append(tr("🚧 Sites the helper tried to reach and the sandbox refused: {sites}",
                        sites=_join(blocked["sites"])))
    if blocked.get("never"):
        lines.append(tr("🚧 Refused whatever the switches, because only HTTPS on port 443 goes through: {sites}",
                        sites=_join(blocked["never"])))
    if blocked.get("files"):
        lines.append(tr("🚧 Files the helper's output says were refused (the helper writes that output, so check "
                        "before acting on it): {files}", files=_join(blocked["files"])))
    if blocked.get("links"):
        lines.append(tr("🚧 Links to places the helper cannot read, removed after the run: {links}",
                        links=_join(blocked["links"])))
    if blocked.get("sites") and network != "public":
        lines.append(tr("Open a switch only if the task itself needs it; the helper chooses which sites to try, so a "
                        "refused site is not a reason on its own. --deps lets in the Python and npm package sites, "
                        "--network public lets in every site over HTTPS; add one of them to run --continue."))
    return lines


def _sandbox_reads(target, adapter, ws):
    """Whether the helper's sandbox lets it read target, a real path. Follows fence_rules from the last
    rule back: the workspace and extra_read, then the denies after the allowed folders, then those
    folders, then the first denies. /dev counts as closed: reading a link to a device could hang
    whoever follows it. The Mac's disk ignores case and Unicode normalization, so a link may name a closed
    place in another spelling (/USERS/...): closed places are compared that way, open ones exactly, and a
    spelling that is not quite an open place's counts as closed."""
    def under(roots, fold=False):
        same = _fold if fold else (lambda s: s)
        return any(same(target) == same(r) or same(target).startswith(same(r) + os.sep) for r in roots)
    if under([os.path.realpath(ws), *_extra_read_paths(adapter)]):
        return True
    if under([os.path.realpath(HARNESS), *_deny_read_paths(adapter), "/dev"], fold=True):
        return False
    if under(_program_read_dirs(adapter)):
        return True
    return not under([os.path.realpath(HOME), *[os.path.realpath(p) for p in DENY_READ_OUTSIDE_HOME],
                      *_user_temp_dirs()], fold=True)


def _remove_closed_links(ws, adapter):
    """After a run: remove the links in the workspace that point where the sandbox does not let the helper
    read. It cannot read through them, so they are not its work; but the main agent or dispatch, outside the
    sandbox, would read whatever they point at. Only the link goes; its target is not touched.
    Returns the removed links, and the links kept that lead out of the workspace, as [path, target]
    pairs: the helper made those (a run starts only when there are none it did not make), pointing where
    it can read anyway, such as a virtual environment's link to its Python. The next pre-run scan lets
    exactly these through."""
    ws_real = os.path.realpath(ws)
    removed, kept = [], []
    _take_back(ws)
    for root, dirs, files in os.walk(ws):   # os.walk does not go into linked folders
        if root == str(ws):
            dirs[:] = [d for d in dirs if d != ".git"]
        for name in dirs:   # before os.walk goes in: the helper may have made a folder unreadable
            _take_back(os.path.join(root, name))
        for name in dirs + files:
            path = os.path.join(root, name)
            if not os.path.islink(path):
                continue
            target = os.path.realpath(path)
            if target == ws_real or target.startswith(ws_real + os.sep):
                continue
            if _sandbox_reads(target, adapter, ws):
                kept.append([os.path.relpath(path, ws), target])
                continue
            try:
                _unlink_locked(path)
            except OSError:
                continue   # left in place, so the next pre-run scan refuses to start
            removed.append(os.path.relpath(path, ws))
    return sorted(removed), sorted(kept)


def _unlink_locked(path):
    """Remove a link even if the helper locked it with chflags."""
    try:
        os.unlink(path)
    except OSError:
        if not hasattr(os, "lchflags"):
            raise
        os.lchflags(path, 0)
        os.unlink(path)


def _take_back(folder):
    """Give the folder back to its owner, dispatch's user: readable, writable and searchable, and not locked
    with chflags. The helper may take these away inside its workspace to keep files from being checked
    or removed. Never follows a link."""
    try:
        st = os.lstat(folder)
        if not stat.S_ISDIR(st.st_mode):
            return
        if getattr(st, "st_flags", 0) and hasattr(os, "lchflags"):
            os.lchflags(folder, 0)
        if st.st_mode & 0o700 != 0o700:
            os.chmod(folder, stat.S_IMODE(st.st_mode) | 0o700)
    except OSError:
        pass


SANDBOX_CHECK_PATH = 1 | 0x40000000   # filter by path; do not log the check as a violation


def _sandboxed_here(ws):
    """This user's processes that run in this workspace's sandbox, found by what the sandbox lets them
    read: the workspace yes, the home folder no. A process outside any sandbox may read both; another
    app's sandbox, or another task's, may not read this workspace. Empty where the check is unavailable."""
    if sys.platform != "darwin":
        return []
    try:
        check = ctypes.CDLL("/usr/lib/libSystem.dylib").sandbox_check
    except (OSError, AttributeError):
        return []
    check.restype = ctypes.c_int
    check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]   # the path goes as a variadic argument
    inside = ctypes.c_char_p(os.path.realpath(ws).encode())
    outside = ctypes.c_char_p(os.path.realpath(HOME).encode())
    listing = subprocess.run(["ps", "-U", str(os.getuid()), "-o", "pid="], capture_output=True, text=True)
    pids = []
    for word in listing.stdout.split():
        pid = int(word)
        if pid == os.getpid() or check(pid, None, 0) != 1:
            continue
        if (check(pid, b"file-read-data", SANDBOX_CHECK_PATH, inside) == 0
                and check(pid, b"file-read-data", SANDBOX_CHECK_PATH, outside) == 1):
            pids.append(pid)
    return pids


def _kill_leftovers(ws):
    """Stop every process still running in this workspace's sandbox. A process that left the helper's
    process group survives kill_group: it could hold the output pipe open, or keep writing the workspace
    while dispatch checks it."""
    for _ in range(5):
        pids = _sandboxed_here(ws)
        if not pids:
            return
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        time.sleep(0.2)


def _copy_lines(stream, path):
    """Copy a text stream into a file line by line, until the stream ends."""
    with open(path, "w", encoding="utf-8") as out:
        for line in stream:
            out.write(line)
            out.flush()


def run_agent(task, prompt, run_dir, model=None, session=None, effort=None, stage=None):
    """Run the helper once and return the run record. model and effort default to the task's;
    with session set, resume that session. The record's session is the one actually used."""
    adapter = adapter_for(task)
    model = model or task["model"]
    effort = effort or task.get("effort")
    ws = workspace(task["name"])
    helper_home, helper_tmp = _helper_dirs(ws)
    port = free_port()
    fence = run_dir / "fence.sb"
    fence.write_text(fence_rules(ws, port, adapter), encoding="utf-8")
    ctx = adapters.RunContext(ws=ws, run_dir=run_dir, control=CONTROL, model=model, effort=effort,
                              session=session, prompt=prompt, cap=task_cap(task))
    launch = adapter.prepare(ctx)

    proxy_url = f"http://127.0.0.1:{port}"
    env = helper_env(HTTPS_PROXY=proxy_url, HTTP_PROXY=proxy_url, ALL_PROXY=proxy_url,
                     HOME=str(helper_home), TMPDIR=str(helper_tmp) + os.sep)
    env.update(launch.env)

    with open(run_dir / "proxy.log", "w") as proxy_log:
        proxy = subprocess.Popen([sys.executable, "-I", str(PROXY_PY), str(port), *proxy_args(task, adapter)],
                                 stdout=proxy_log, stderr=subprocess.STDOUT)
    time.sleep(0.5)
    meter = adapter.meter(model)
    meter.session = session
    stop = {"why": "finished"}
    started = time.monotonic()
    progress = ProgressWriter(run_dir, stage)
    progress.session = session
    progress.maybe_write(meter.cost, force=True)

    # stderr comes back through a pipe and is copied into the run folder from this side. Handing the helper
    # an open file in the run folder fails: the sandbox closes that folder, and Node aborts at start when
    # it cannot look at its own stderr.
    proc = subprocess.Popen(
        ["/usr/bin/sandbox-exec", "-f", str(fence), *launch.argv],
        cwd=ws, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace", start_new_session=True)
    stderr_copy = threading.Thread(target=_copy_lines, args=(proc.stderr, run_dir / "stderr.log"), daemon=True)
    stderr_copy.start()
    if launch.stdin is not None:
        proc.stdin.write(launch.stdin)
    proc.stdin.close()

    def on_timeout():
        stop["why"] = "time"
        kill_group(proc.pid)

    errors = []

    def read_events():
        """Read the helper's events in a thread, so the time limit holds even when a process the helper
        started keeps the output pipe open."""
        try:
            with open(run_dir / "events.jsonl", "w", encoding="utf-8") as log:
                for line in proc.stdout:
                    log.write(line)
                    log.flush()
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    meter.feed(event, adapter.is_peak(datetime.now(TZ)))
                    progress.steps += 1
                    new_session = meter.session != progress.session
                    progress.session = meter.session
                    progress.maybe_write(meter.cost, force=new_session)
                    if meter.cost is not None and meter.cost > task_cap(task):
                        stop["why"] = "cost"
                        kill_group(proc.pid)
                        break
        except BaseException as exc:   # handed to the main thread below
            errors.append(exc)
            kill_group(proc.pid)

    reader = threading.Thread(target=read_events, daemon=True)
    timer = threading.Timer(task["timeout_sec"], on_timeout)
    timer.start()
    try:
        reader.start()
        proc.wait()
        _kill_leftovers(ws)
        reader.join(timeout=10)
        if errors:
            raise errors[0]
    finally:
        timer.cancel()
        # If this process is leaving early (an exception, SIGTERM), the helper must not run on
        # without its spending cap and timeout.
        if proc.poll() is None:
            kill_group(proc.pid)
        _kill_leftovers(ws)
        proxy.terminate()
        try:
            proxy.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proxy.kill()
        stderr_copy.join(timeout=5)
        reader.join(timeout=5)
        # A pipe is closed only once its reader is done: closing it under a blocked read would hang.
        for stream, thread in ((proc.stdout, reader), (proc.stderr, stderr_copy)):
            if not thread.is_alive() and hasattr(stream, "close"):
                stream.close()
        progress.maybe_write(meter.cost, force=True)
        _empty_tmp(ws)
        links, own_links = _remove_closed_links(ws, adapter)
    if stop["why"] == "finished" and (proc.returncode != 0 or not meter.finished):
        stop["why"] = "crashed"
    record = {
        "why": stop["why"], "adapter": adapter.name, "model": model, "effort": effort,
        "network": task_network(task), "deps": task_deps(task),
        "session": meter.session, "cost": None if meter.cost is None else round(meter.cost, 4),
        "currency": adapter.currency, "sec": round(time.monotonic() - started),
        "tokens": meter.tokens, "searches": meter.searches, "tools": meter.tools,
        "rc": proc.returncode, "at": now_local("%Y-%m-%d %H:%M"),
    }
    blocked = blocked_in_run(run_dir)
    if links:
        blocked["links"] = links[:BLOCKED_LIMIT]
    if blocked:
        record["blocked"] = blocked
    if own_links:
        record["own_links"] = own_links
    return record


def _last_session(task):
    """The session --continue resumes: the latest task run's or continue run's."""
    for r in reversed(task.get("runs", [])):
        if r.get("stage") in ("task", "continue") and r.get("session"):
            return r["session"]
    return None


def _new_run_dir(name):
    base = RUNS_DIR / f"{name}-{datetime.now(TZ):%Y%m%d-%H%M%S}"
    run_dir, n = base, 1
    while run_dir.exists():   # two runs in the same second, e.g. brief review then the real run
        n += 1
        run_dir = base.with_name(f"{base.name}-{n}")
    run_dir.mkdir(parents=True)
    return run_dir


def _require_sandbox():
    if sys.platform != "darwin":
        fail(tr("Helpers run in a sandbox that exists on macOS only for now. On this system, use run --manual "
                "(or default_adapter = \"manual\") and paste the task into a chat model."))


@contextlib.contextmanager
def _run_lock():
    """Held from "is anything running?" until a run is marked running, so two runs cannot both start."""
    CONTROL.mkdir(parents=True, exist_ok=True)
    with open(CONTROL / "run.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def cmd_run(args):
    task = load_task(args.name)
    if getattr(args, "manual", False) or task.get("adapter") in adapters.PASTE_ONLY:
        return run_manual(args, task)
    _require_sandbox()
    from_queue = task.get("status") == "queued"
    busy = {}
    try:
        with _run_lock():
            session = _prepare_run(args, busy)
            _apply_switches(args, load_task(args.name))   # only once the checks above have passed
            task = load_task(args.name)
            ws = workspace(args.name)
            _ignore_helper_home(ws)
            git(ws, "add", "-A")
            git(ws, "commit", "-qm", f"dispatch baseline {len(task['runs']) + 1}")
            run_dir = _new_run_dir(args.name)
            task["status"] = "running"
            task["run_dir"] = str(run_dir)
            task["pid"] = os.getpid()
            task["started_at"] = datetime.fromtimestamp(_PROCESS_T0, TZ).strftime("%Y-%m-%d %H:%M:%S")
            task.pop("blocked_reason", None)
            save_task(task)
    except SystemExit as exc:
        # A queued task that cannot start would otherwise stay first in the queue and fail every tick.
        if from_queue and not busy and exc.code not in (None, 0):
            task = load_task(args.name)
            if task.get("status") == "queued":
                reason = exc.msg if isinstance(exc, Refusal) else tr("the pre-run scan found a problem")
                task["status"] = "blocked"
                task["blocked_reason"] = reason
                save_task(task)
                _log_health(args.name, "blocked", reason)
        raise
    write_board()
    adapter = adapter_for(task)
    urgent = getattr(args, "urgent", None)
    model = (adapter.brief_review_model or task["model"]) if args.brief_review else task["model"]
    prompt = args.continue_note if session else (tr(BRIEF_REVIEW_PROMPT) if args.brief_review else tr(RUN_PROMPT))
    stage = "continue" if session else ("brief" if args.brief_review else "task")
    extra = {"stage": stage}
    if session:
        extra["session"] = session
    if getattr(args, "effort", None):
        extra["effort"] = args.effort
    elif args.brief_review and adapter.brief_review_effort:
        extra["effort"] = adapter.brief_review_effort
    try:
        result = run_agent(task, prompt, run_dir, model=model, **extra)
    except BaseException as exc:   # Ctrl-C and SIGTERM too: record the run now, not at the next status
        _record_run_error(task, exc)
        if not isinstance(exc, Exception):
            raise
        _start_next_queued()
        if isinstance(exc, adapters.StartError):   # e.g. no API key: one line, not a traceback
            fail(tr("The helper did not start: {exc}", exc=_exc_text(exc)))
        raise
    result["stage"] = stage
    if session:
        result["continued_from"] = session
    if urgent and urgent.strip():
        result["urgent"] = urgent.strip()
    task = load_task(args.name)
    task["runs"].append(result)
    task["status"] = "done" if result["why"] == "finished" else "stopped"
    task.pop("pid", None)
    save_task(task)
    print(json.dumps(result, ensure_ascii=False))
    for line in blocked_lines(result.get("blocked", {}), result.get("network", "api")):
        print(line)
    _start_next_queued()
    if result["why"] != "finished":
        sys.exit(4)


def _apply_switches(args, task):
    """run --deps and --network change the task from this run on; the board and the ledger show it."""
    if getattr(args, "deps", False):
        task["deps"] = True
    network = getattr(args, "network", None)
    if network:
        task["network"] = network
    if getattr(args, "deps", False) or network:
        save_task(task)


def _ignore_helper_home(ws):
    """Workspaces made before the helper got a home folder do not ignore it; git must not take it in."""
    path = ws / ".gitignore"
    if path.is_symlink():
        path.unlink()
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    if f"{AGENT_HOME}/" not in lines and AGENT_HOME not in lines:
        path.write_text("\n".join(lines + [f"{AGENT_HOME}/"]) + "\n", encoding="utf-8")


def _exc_text(exc):
    """An adapter's StartError in the user's language; anything else with its type, for debugging."""
    if isinstance(exc, adapters.StartError):
        return tr(exc.template, **exc.fields)
    return f"{type(exc).__name__}: {exc}"


def _prepare_run(args, busy):
    """The checks before a run, done under the run lock. Returns the session to resume, or None.
    Sets busy["name"] when another task is running, so a queued task is not marked blocked for it."""
    blocker = _find_running_alive()
    # Reload: _find_running_alive may just have recorded an interruption of this very task.
    task = load_task(args.name)
    adapter = adapter_for(task)
    note = getattr(args, "continue_note", None)
    session = None
    if note is not None:
        if args.brief_review:
            fail(tr("--continue cannot be combined with --brief-review"))
        if not note.strip():
            fail(tr("--continue needs a note"))
        if not adapter.supports_resume:
            fail(tr("{adapter} cannot resume a session", adapter=adapter.name))
        session = _last_session(task)
        if session is None:
            fail(tr("{name} has no run session to resume (only a formal run of the same task can be resumed)",
                    name=args.name))
    if getattr(args, "effort", None):
        _choose(args.effort, adapter.efforts, None, "--effort", adapter)
    urgent = getattr(args, "urgent", None)
    if (adapter.is_peak(datetime.now(TZ)) and not args.brief_review and session is None
            and not (urgent and urgent.strip())):
        busy["peak"] = True   # not the task's fault: keep it queued
        fail(tr("It is peak time now (prices double). If it is not urgent, use queue to wait for off-peak "
                "hours; to run now anyway, add --urgent \"why it is urgent\""))
    remaining = placeholder_lines_remaining(task)
    if remaining:
        fail(tr("The brief is still the empty template: {n} placeholder lines are unchanged",
                n=len(remaining)))
    if blocker is not None:
        busy["name"] = blocker["name"]
        fail(tr("A task is already running: {name} (started_at {started})",
                name=blocker['name'], started=blocker.get('started_at', tr("unknown"))))
    if not run_check(args.name):
        task = load_task(args.name)
        task["status"] = "blocked"
        task["blocked_reason"] = tr("the pre-run scan found a problem")
        save_task(task)
        sys.exit(3)
    return session


def _start_next_queued():
    """When a task ends, start the next queued one without waiting for the scheduler.
    run-due still checks peak hours and the one-at-a-time rule. Errors are only reported."""
    try:
        cmd_run_due(None)
    except Exception as exc:   # noqa: BLE001
        print(tr(" (starting the next queued task failed: {exc})", exc=exc), file=sys.stderr)


# ── Manual mode: paste into any chat model, paste the result back ─────────────

MANUAL_SKIP = {".git", ".gitignore", "task.json", "START.md"}
MANUAL_FILE_LIMIT = 200_000


def _through_link(ws, path):
    """Whether path, or a folder on the way to it from the workspace, is a link."""
    rel = path.relative_to(ws)
    return any((ws / Path(*rel.parts[:i + 1])).is_symlink() for i in range(len(rel.parts)))


def run_manual(args, task):
    """Build one file holding the work rules, the brief and the materials, for pasting.
    No sandbox is needed: a chat model cannot touch your files."""
    if args.brief_review or getattr(args, "continue_note", None) is not None:
        fail(tr("--manual cannot be combined with --brief-review or --continue; to review the brief, paste TASK.md separately"))
    remaining = placeholder_lines_remaining(task)
    if remaining:
        fail(tr("The brief is still the empty template: {n} placeholder lines are unchanged",
                n=len(remaining)))
    if not run_check(args.name):
        task["status"] = "blocked"
        save_task(task)
        sys.exit(3)
    ws = workspace(args.name)
    first = ["AGENTS.md", "TASK.md", _name(ws, "writing-standard.md")]
    files = [ws / n for n in first if (ws / n).exists()]
    # Never through a link: a link left in the workspace could point at a file outside it.
    files += [p for p in sorted(ws.rglob("*")) if p.is_file() and p not in files
              and not _through_link(ws, p)
              and not (set(p.relative_to(ws).parts) & MANUAL_SKIP)
              and p.relative_to(ws).parts[0] not in (AGENT_HOME, *adapter_for(task).scan_skip())]
    parts, skipped = [], []
    for p in files:
        rel = p.relative_to(ws).as_posix()
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            skipped.append(rel)
            continue
        if len(text) > MANUAL_FILE_LIMIT:
            skipped.append(rel)
            continue
        parts.append(f"===== {rel} =====\n{text.rstrip()}\n")
    intro = tr(MANUAL_INTRO)
    run_dir = _new_run_dir(args.name)
    paste = run_dir / "paste.md"
    paste.write_text(intro + "\n".join(parts), encoding="utf-8")
    task["status"] = "manual"
    task["run_dir"] = str(run_dir)
    task["started_at"] = now_local()
    save_task(task)
    print(tr("Paste the whole contents of this file to the helper: {path}", path=paste))
    if skipped:
        print(tr("Left out (binary or too large; upload separately if needed): {names}",
                 names=_join(skipped)))
    print(tr("After you get the reply, save it to a file and run: dispatch.py submit {name} <file>",
             name=args.name))


def _fold(name):
    """A file name as the Mac's disk compares it: case and Unicode normalization do not count."""
    return unicodedata.normalize("NFC", name).casefold()


def _refuse_protected(ws, target, rel):
    """A pasted reply may not touch the workspace's own files: git runs outside the sandbox (so a file
    in .git/hooks would run), task.json is the record, and the brief and materials are what verify checks.
    No folder or file named .git at any depth either: git would read a nested repository's config."""
    try:
        parts = target.relative_to(ws.resolve()).parts
    except ValueError:
        fail(tr("The file name in the result escapes the workspace: {rel}", rel=rel))
    if _fold(parts[0]) in {_fold(n) for n in PROTECTED_NAMES} or any(_fold(p) == ".git" for p in parts):
        fail(tr("The result may not write {rel}: it belongs to the workspace, not to the reply", rel=rel))


def cmd_submit(args):
    task = load_task(args.name)
    if task.get("status") != "manual":
        fail(tr("{name} is not waiting for a pasted result (status is {status}); run --manual first",
                name=args.name, status=task.get('status')))
    src = Path(args.result).expanduser()
    if not src.is_file():
        fail(tr("No such file: {path}", path=src))
    ws = workspace(args.name)
    text = src.read_text(encoding="utf-8")
    written = []
    chunks = re.split(r"^===== (.+?) =====\s*$", text, flags=re.M)
    if len(chunks) > 1:
        # Check every name before writing anything, so a bad name leaves the workspace untouched.
        planned = []
        for rel, body in zip(chunks[1::2], chunks[2::2]):
            target = (ws / rel.strip()).resolve()
            if ws.resolve() not in target.parents:
                fail(tr("The file name in the result escapes the workspace: {rel}", rel=rel))
            _refuse_protected(ws, target, rel.strip())
            planned.append((rel.strip(), target, body))
        for rel, target, body in planned:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body.strip() + "\n", encoding="utf-8")
            written.append(rel)
    else:
        target = ws / src.name
        _refuse_protected(ws, target.resolve(), src.name)
        shutil.copyfile(src, target)
        written.append(src.name)
    sec = max(0, int((datetime.now(TZ) - _task_start(task)).total_seconds()))
    task["runs"].append({"why": "finished", "stage": "task", "manual": True, "adapter": "manual",
                         "model": "manual", "cost": None, "currency": task_currency(task),
                         "sec": sec, "at": now_local("%Y-%m-%d %H:%M")})
    task["status"] = "done"
    save_task(task)
    print(tr("Collected: {names}", names=_join(written)))


# ── Queue ─────────────────────────────────────────────────────────────────────

QUEUEABLE = ("new", "done", "stopped", "interrupted", "blocked")


def cmd_queue(args):
    task = load_task(args.name)
    if task.get("adapter") in adapters.PASTE_ONLY:
        fail(tr("{name} is pasted into a chat by hand, so it cannot wait in the queue: use run", name=args.name))
    _require_sandbox()
    if task.get("status") not in QUEUEABLE:
        fail(tr("{name} is {status}; only a task that is new, done, stopped, interrupted or blocked can be queued",
                name=args.name, status=task.get("status")))
    remaining = placeholder_lines_remaining(task)
    if remaining:
        fail(tr("The brief is still the empty template: {n} placeholder lines are unchanged",
                n=len(remaining)))
    if not run_check(args.name):
        task["status"] = "blocked"
        task["blocked_reason"] = tr("the pre-run scan found a problem")
        save_task(task)
        sys.exit(3)
    _apply_switches(args, task)
    task.pop("blocked_reason", None)
    task["status"] = "queued"
    task["queued_at"] = now_local()
    task["queued_brief_review"] = args.brief_review
    if args.origin:
        task["origin"] = args.origin
    save_task(task)
    print(tr("Queued: {name}", name=args.name))


def cmd_run_due(args):
    """Start the oldest queued task and return at once; it runs on its own."""
    tasks = all_tasks()
    running_alive = []
    for task in tasks:
        if task.get("status") == "running":
            still, _display = reconcile_running(task)
            if still:
                running_alive.append(task)
    queued = sorted((t for t in tasks if t["status"] == "queued"), key=lambda t: t["queued_at"])
    if not queued:
        return
    now = datetime.now(TZ)
    ready = [t for t in queued if adapter_for(t).minutes_to_peak(now) >= QUEUE_MARGIN_MIN]
    if not ready:
        print(tr("Waiting for off-peak hours: {n} tasks queued", n=len(queued)))
        return
    task = ready[0]
    if running_alive:
        print(tr("A task is already running: {name}", name=running_alive[0]['name']))
        return
    command = [sys.executable, str(Path(__file__).resolve()), "run", task["name"]]
    if task.get("queued_brief_review"):
        command.append("--brief-review")
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    with open(RUNS_DIR / f"{task['name']}-runner.log", "a", encoding="utf-8") as log:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                         start_new_session=True)
    print(tr("Started: {name}", name=task['name']))


# ── schedule: a launchd job that calls run-due ────────────────────────────────

LAUNCH_LABEL = "io.github.agent-task-dispatch.run-due"
LAUNCH_AGENTS = HOME / "Library" / "LaunchAgents"
SCHEDULE_INTERVAL_SEC = 600


def _schedule_plist(script, log):
    import plistlib
    # launchd starts jobs with a bare PATH; keep the user's, so helpers such as `claude` are found.
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")}
    if os.environ.get("AGENT_TASK_DISPATCH_CONFIG"):
        env["AGENT_TASK_DISPATCH_CONFIG"] = str(CONFIG_PATH)
    return plistlib.dumps({
        "Label": LAUNCH_LABEL,
        "ProgramArguments": [sys.executable, script, "run-due"],
        "StartInterval": SCHEDULE_INTERVAL_SEC,
        "RunAtLoad": True,
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "EnvironmentVariables": env,
        "ProcessType": "Background",
    })


def _launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def cmd_schedule(args):
    """Queued tasks start only when something calls run-due; this installs that something."""
    script = str(Path(__file__).resolve())
    action = getattr(args, "action", "status") or "status"
    if sys.platform != "darwin":
        # Queued tasks need the sandbox, which is macOS only; elsewhere nothing can be queued.
        print(tr("Nothing to schedule here: queued tasks need the sandbox, which exists on macOS only for now."))
        return
    path = LAUNCH_AGENTS / f"{LAUNCH_LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    if action == "install":
        if not CONFIG_FOUND:
            fail(tr("No configuration yet: follow {url} first, then install the schedule.", url=INSTALL_URL))
        CONTROL.mkdir(parents=True, exist_ok=True)
        LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
        _launchctl("bootout", f"{domain}/{LAUNCH_LABEL}")   # harmless when not loaded
        log = str(CONTROL / "run-due.log")
        path.write_bytes(_schedule_plist(script, log))
        result = _launchctl("bootstrap", domain, str(path))
        if result.returncode:
            fail(tr("launchctl could not load {path}: {err}", path=path, err=result.stderr.strip()))
        print(tr("Installed: run-due runs every {n} minutes and starts queued tasks off-peak. Log: {log}",
                 n=SCHEDULE_INTERVAL_SEC // 60, log=log))
    elif action == "remove":
        if not path.exists():
            print(tr("Not installed. `schedule install` sets it up; without it, queued tasks wait until someone runs run-due."))
            return
        _launchctl("bootout", f"{domain}/{LAUNCH_LABEL}")
        path.unlink()
        print(tr("Removed: {path}", path=path))
    else:
        if not path.exists():
            print(tr("Not installed. `schedule install` sets it up; without it, queued tasks wait until someone runs run-due."))
            return
        loaded = _launchctl("print", f"{domain}/{LAUNCH_LABEL}").returncode == 0
        print(tr("Installed and loaded: {path}", path=path) if loaded
              else tr("Installed but not loaded: {path}. Run `schedule install` again.", path=path))
        import plistlib
        old = plistlib.loads(path.read_bytes()).get("ProgramArguments", ["", ""])[1]
        if old != script:
            print(tr("It runs an older copy of dispatch.py ({old}). Run `schedule install` again.", old=old))


# ── Status and ledger ─────────────────────────────────────────────────────────

def _no_cost_known(task):
    """Every run so far reported no cost (e.g. a pasted chat): say so instead of showing 0."""
    return bool(task["runs"]) and all(run_cost(r) is None for r in task["runs"])


def _spent_text(task):
    if _no_cost_known(task):
        return tr("cost unknown")
    spent, unknown = task_spent(task)
    text = money(spent, task_currency(task), 3)
    return text + (tr(" (some costs unknown)") if unknown else "")


def cmd_status(args):
    if not CONFIG_FOUND:
        print(tr("No configuration at {path}. Follow {url} before dispatching.", url=INSTALL_URL,
                 path=CONFIG_PATH))
    elif ASK_BEFORE_DISPATCH:
        print(tr("Configuration: {path}", path=CONFIG_PATH))
        print(tr("Ask before each task: yes"))
    else:
        print(tr("Configuration: {path}", path=CONFIG_PATH))
        print(tr("Ask before each task: no; tasks expected to cost under {amount} go without asking",
                 amount=money(NO_ASK_BELOW, BUDGET_CURRENCY)))
    rows = 0
    for task in all_tasks():
        if task["status"] in ("accepted", "rejected"):
            continue
        status = task["status"]
        if status == "running":
            _still, status = reconcile_running(task)
        print(f"{task_label(task)}\t{status}\t{task['kind']}\t{task['model']}\t{_spent_text(task)}\t{task['created']}")
        if task.get("runs"):
            for line in blocked_lines(task["runs"][-1].get("blocked", {}), task_network(task)):
                print(f"  {line}")
        rows += 1
    if not rows:
        print(tr("No tasks waiting to be accepted or rejected"))


def spent_note(task):
    spent, unknown = task_spent(task)
    sec = sum(r.get("sec", 0) for r in task["runs"])
    cost = (tr("cost unknown") if _no_cost_known(task)
            else money(spent, task_currency(task)) + (tr(", some costs unknown") if unknown else ""))
    n = len(task["runs"])
    if n == 1:
        return tr("{model}, 1 run, {cost}, {sec} sec", model=task["model"], cost=cost, sec=sec)
    return tr("{model}, {n} runs, {cost}, {sec} sec", model=task["model"], n=n, cost=cost, sec=sec)


def ledger_cell(text):
    return text.replace("|", tr("/")).replace("\n", " ").strip()


def append_ledger(task, moment, output, quality, claude):
    row = (f"| {task['created'][:10]} | {ledger_cell(task_label(task))} | {ledger_cell(moment)} | "
           f"{ledger_cell(output)}{tr(' (')}{spent_note(task)}{tr(')')} | "
           f"{ledger_cell(quality)} | {ledger_cell(claude)} |\n")
    text = LEDGER.read_text(encoding="utf-8") if LEDGER.exists() else tr(LEDGER_HEADER)
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(text.rstrip("\n") + "\n" + row, encoding="utf-8")


def cmd_accept(args):
    task = load_task(args.name)
    if task.get("status") == "running":
        reconcile_running(task)
    status = task.get("status")
    if status not in ("done", "stopped", "interrupted") or not task.get("runs"):
        fail(tr("Cannot accept: task {name} has status {status} and/or no runs",
                name=args.name, status=status))
    moment = moment_label((args.moment or "").strip())
    note = (args.moment_note or "").strip().replace("\n", " ")
    moment_text = moment if not note else tr("{moment}: {note}", moment=moment, note=note)
    append_ledger(task, moment_text, args.output, args.quality, args.claude)
    task["status"] = "accepted"
    save_task(task)
    print(tr("Accepted, recorded in {ledger}", ledger=LEDGER.name))


def cmd_reject(args):
    task = load_task(args.name)
    if task.get("status") == "running":
        reconcile_running(task)
    status = task.get("status")
    if status not in ("done", "stopped", "interrupted") or not task.get("runs"):
        fail(tr("Cannot reject: task {name} has status {status} and/or no runs",
                name=args.name, status=status))
    append_ledger(task, tr("rejected"), args.reason, tr("no"), tr("not used"))
    task["status"] = "rejected"
    save_task(task)
    print(tr("Rejected, recorded in {ledger}", ledger=LEDGER.name))


# ── verify: check quoted source text ──────────────────────────────────────────

_REPORT_SKIP = {"TASK.md", "TASK-REVIEW.md", "AGENTS.md", "START.md"}
_SEP = rf"{READ_ZH['ellipsis_double']}|{READ_ZH['ellipsis_single']}|\.\.\."


def _norm(text):
    text = text.replace("\\|", "|")
    text = re.sub(rf"[{READ_ZH['ldquo']}{READ_ZH['rdquo']}{READ_ZH['bdquo']}\"]", '"', text)
    text = re.sub(rf"[{READ_ZH['lsquo']}{READ_ZH['rsquo']}']", "'", text)
    text = re.sub(r"[*`]", "", text)
    return re.sub(r"\s+", "", text)


def _outer_quotes(cell):
    out, depth, start = [], 0, 0
    for i, ch in enumerate(cell):
        if ch == READ_ZH["corner_open"]:
            if depth == 0:
                start = i + 1
            depth += 1
        elif ch == READ_ZH["corner_close"] and depth:
            depth -= 1
            if depth == 0:
                out.append(cell[start:i])
    return out


def _unquote(quote):
    """Drop one pair of quotation marks around a quote: the source has the words, not the marks."""
    q = quote.strip()
    pairs = {'"': '"', "'": "'", READ_ZH["ldquo"]: READ_ZH["rdquo"], READ_ZH["lsquo"]: READ_ZH["rsquo"]}
    if len(q) >= 2 and pairs.get(q[0]) == q[-1]:
        return q[1:-1]
    return quote


def _baseline(ws, first=False):
    """The commit made just before the latest run (or before the first one), or None (no run yet, or no git)."""
    if not (ws / ".git").exists():
        return None
    r = git(ws, "log", "--format=%H", "--grep=^dispatch baseline")
    commits = r.stdout.split() if r.returncode == 0 else []
    return (commits[-1] if first else commits[0]) if commits else None


def _corpus_skipped(ws, rel_parts, root_is_ws, skip_dirs):
    if not rel_parts or rel_parts[0] == ".git" or rel_parts[0] in skip_dirs:
        return True
    return root_is_ws and rel_parts[0] in _REPORT_SKIP | {"task.json", "scratch"}


def _verify_corpus(ws, report_path):
    """The text quotes are searched in: the materials as they were when the latest run started,
    so text the helper wrote or edited cannot vouch for its own quotes. Returns (corpus, root, changed),
    changed being the files under root that differ from that start."""
    materials = _name(ws, "materials")
    root = ws / materials if (ws / materials).is_dir() else ws
    root_is_ws = root == ws
    try:
        skip_dirs = {AGENT_HOME, *adapter_for(json.loads((ws / "task.json").read_text(encoding="utf-8"))).scan_skip()}
    except (OSError, ValueError, KeyError, SystemExit):
        skip_dirs = {AGENT_HOME}
    report_rel = report_path.relative_to(ws).as_posix() if report_path.is_relative_to(ws) else None
    # The materials folder is closed to the helper, so it is as the latest run found it. Without one, the
    # whole workspace is searched, and the helper wrote in it on every run before: use the text from
    # before its first run.
    base = _baseline(ws, first=root_is_ws)
    texts = {}
    if base:
        prefix = "" if root_is_ws else root.relative_to(ws).as_posix() + "/"
        listing = git(ws, "ls-tree", "-r", "-z", "--name-only", base)
        paths = [p for p in listing.stdout.split("\0") if p and p.startswith(prefix) and p != report_rel
                 and not _corpus_skipped(ws, p.split("/"), root_is_ws, skip_dirs)]
        if paths:
            batch = subprocess.run(["git", *GIT_SAFE, "cat-file", "--batch"], cwd=ws, capture_output=True,
                                   input="".join(f"{base}:{p}\n" for p in paths).encode("utf-8"))
            out, pos = batch.stdout, 0
            for p in paths:
                end = out.index(b"\n", pos)
                header = out[pos:end].split()
                pos = end + 1
                if len(header) < 3 or header[1] != b"blob":
                    continue
                size = int(header[2])
                blob, pos = out[pos:pos + size], pos + size + 1
                if size < 5_000_000:
                    texts[p] = blob
        diff = git(ws, "diff", "--name-only", "-z", base, "--", str(root))
        status = git(ws, "status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=all",
                     "--", str(root))
        entries = [e for e in diff.stdout.split("\0") if e]
        entries += [e[3:] for e in status.stdout.split("\0") if len(e) > 3 and e[2] == " "]
        changed = sorted({e for e in entries if e != report_rel
                          and not _corpus_skipped(ws, e.split("/"), root_is_ws, skip_dirs)})
    else:
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(ws)
            if (not p.is_file() or p == report_path or _through_link(ws, p)
                    or _corpus_skipped(ws, rel.parts, root_is_ws, skip_dirs)):
                continue
            try:
                if p.stat().st_size < 5_000_000:
                    texts[rel.as_posix()] = p.read_bytes()
            except OSError:
                continue
        changed = []
    parts = []
    for raw in texts.values():
        try:
            parts.append(_norm(raw.decode("utf-8")))
        except UnicodeDecodeError:
            continue
    return "\n".join(parts), root, changed


def extract_quotes(report):
    """The quote column of tables, plus body lines that start with the quote marker."""
    quotes, col = [], None
    for line in report.splitlines():
        stripped = line.strip()
        body = re.sub(r"^[-*]\s+", "", stripped)
        if body.startswith(READ_ZH["quote_marker"]):
            quotes += _outer_quotes(body) or [re.sub(
                r"^" + READ_ZH["quote_marker"] + r"[^" + READ_ZH["fullwidth_close"] + r"]*"
                + READ_ZH["fullwidth_close"] + READ_ZH["fullwidth_colon"], "", body)]
            continue
        if body.startswith("Source ("):
            quotes += _outer_quotes(body) or [re.sub(r"^Source \([^)]*\):\s*", "", body)]
            continue
        if not stripped.startswith("|"):
            if not stripped:
                col = None
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", stripped.strip("|"))]
        marker = next((m for m in (READ_ZH["quote_column"], "Quote") if m in cells), None)
        if marker:
            col = cells.index(marker)
            continue
        if col is None or set(stripped) <= set("|-: ") or col >= len(cells):
            continue
        cell = cells[col]
        if cell.startswith(READ_ZH["gap_marker"]):
            cell = cell.split(READ_ZH["anchor_marker"], 1)[-1]
        elif cell.lower().startswith("(gap"):
            cell = re.split(r"(?i)anchor:", cell, maxsplit=1)[-1]
        quotes += _outer_quotes(cell) or [re.sub(r"^[^" + READ_ZH["fullwidth_colon"] + r"]{0,12}"
                                                 + READ_ZH["fullwidth_colon"], "", cell)]
    return quotes


def verify_quotes(quotes, corpus):
    checked, miss = 0, []
    for q in quotes:
        q = _unquote(q)
        parts = [x for x in re.split(_SEP, q) if len(_norm(x)) >= 4]
        if parts and not all(_norm(x) in corpus for x in parts):
            parts = [x for x in re.split(_SEP + r"|" + READ_ZH["fullwidth_semicolon"] + r"|"
                                         + READ_ZH["fullwidth_slash"], q)
                     if len(_norm(x.replace("\\|", ""))) >= 4]
        if not parts:
            continue
        checked += 1
        if not all(_norm(x) in corpus for x in parts):
            miss.append(q)
    return checked, miss


def cmd_verify(args):
    ws = workspace(args.name)
    if args.report:
        report_path = ws / args.report
    else:
        default = _name(ws, "report.md")
        if not (ws / default).exists() and (ws / READ_ZH["old_report"]).exists():
            default = READ_ZH["old_report"]
        if (ws / default).exists():
            report_path = ws / default
        else:
            cands = [p for p in ws.glob("*.md") if p.name not in _REPORT_SKIP
                     and p.name not in ("writing-standard.md", ZH["writing-standard.md"])]
            if len(cands) != 1:
                fail(tr("Cannot find a single report file; name it: {names}",
                        names=_join([p.name for p in cands]) or tr("no candidates")))
            report_path = cands[0]
    if not report_path.exists():
        fail(tr("Report does not exist: {path}", path=report_path))
    if report_path.is_relative_to(ws) and _through_link(ws, report_path):
        fail(tr("The report is a link, so it may be a file outside the workspace; it is not read: {path}",
                path=report_path))
    corpus, root, changed = _verify_corpus(ws, report_path)
    checked, miss = verify_quotes(extract_quotes(report_path.read_text(encoding="utf-8")), corpus)
    print(tr("{report}: checked {n} quotes (searched under {root}/), {miss} not found",
             report=report_path.name, n=checked, root=root.relative_to(ws.parent), miss=len(miss)))
    if changed:
        print(tr("  Changed or added since the latest run started, so not searched: {files}",
                 files=_join(changed[:10]) + (" …" if len(changed) > 10 else "")))
    for q in miss:
        print(f"  ✗ {q[:150]}")
    if miss:
        sys.exit(1)


# ── pack: copy materials into the workspace by a pack rule ────────────────────

def _excluded(rel, patterns):
    name = rel.rsplit("/", 1)[-1]
    for pat in patterns:
        if pat.endswith("/"):
            d = pat.rstrip("/")
            if "/" in d:
                if rel == d or rel.startswith(d + "/"):
                    return True
            elif d in rel.split("/")[:-1] or rel == d:
                return True
        elif "/" in pat:
            if rel == pat:
                return True
        elif fnmatch.fnmatch(name, pat):
            return True
    return False


def _inside(path, root):
    """True when path, with links and .. resolved, lies strictly inside root (root itself is not resolved,
    so a root that is a link to somewhere else does not count as inside)."""
    try:
        return path.resolve().is_relative_to(root) and path.resolve() != root
    except (OSError, RuntimeError):
        return False


def _apply_transform(dest_root, tf):
    path = dest_root / tf["file"]
    if not _inside(path, dest_root.resolve()):
        raise ValueError(tr("{file} is outside the pack's folder", file=tf["file"]))
    text = path.read_text(encoding="utf-8")
    if tf["type"] == "drop_block":
        lines, out, i, dropped = text.split("\n"), [], 0, 0
        while i < len(lines):
            if lines[i].startswith(tf["start"]):
                dropped += 1
                i += 1   # the start line itself, which need not begin with ">"
                while i < len(lines) and lines[i].startswith(">"):
                    i += 1
                if i < len(lines) and not lines[i].strip() and out and not out[-1].strip():
                    i += 1
                continue
            out.append(lines[i])
            i += 1
        if dropped == 0:
            raise ValueError(tr("{file} has no block starting with \"{start}\"; the rule may be out of date",
                                file=tf['file'], start=tf['start']))
        text = "\n".join(out)
        note = tr("removed {n} blocks", n=dropped)
    elif tf["type"] == "replace":
        if tf["old"] not in text:
            raise ValueError(tr("{file} does not contain \"{old}\"; the rule may be out of date",
                                file=tf['file'], old=tf['old']))
        text = text.replace(tf["old"], tf["new"])
        note = tr("\"{old}\" -> \"{new}\"", old=tf['old'], new=tf['new'])
    else:
        raise ValueError(tr("Unknown transform: {type}", type=tf['type']))
    path.write_text(text, encoding="utf-8")
    return tr("{file}: {note}", file=tf['file'], note=note)


def cmd_pack(args):
    rule_path = PACKS_DIR / f"{args.pack_name}.json"
    if not rule_path.exists():
        fail(tr("No pack rule: {path}", path=rule_path))
    rule = json.loads(rule_path.read_text(encoding="utf-8"))
    src = PACK_ROOT / rule["source"]
    if not _inside(src, PACK_ROOT.resolve()):
        fail(tr("{name}: source must be a folder inside pack_source_root", name=rule_path.name))
    excl, samples = rule.get("exclude", []), rule.get("samples", {})
    # A rule goes stale when new top-level items appear under source that were neither seen at
    # screening time (known) nor excluded; stop and have a person look. File dates are no guide:
    # editors and sync tools rewrite whole files, which resets creation times.
    if "known" not in rule:
        fail(tr("{name} is missing known (the list of top-level items seen at screening). "
                "Current top-level items: {items}",
                name=rule_path.name, items=_join(p.name for p in sorted(src.iterdir()))))
    new_items = [p.name for p in sorted(src.iterdir())
                 if p.name not in rule["known"]
                 and not _excluded(p.name + ("/" if p.is_dir() else ""), excl) and not _excluded(p.name, excl)]
    if new_items:
        fail(tr("{source} has top-level items not seen at screening ({screened}): {items}. "
                "Look them over, add them to {name}'s known or exclude, update screened, then pack again",
                source=rule['source'], screened=rule['screened'], items=_join(new_items),
                name=rule_path.name))
    ws = workspace(args.name)
    if not ws.exists():
        fail(tr("Workspace does not exist: {ws}", ws=ws))
    dest = ws / tr("materials") / rule["dest"]
    # dest is deleted and rewritten below, so it must stay inside this workspace's materials folder.
    if not _inside(dest, ws.resolve() / tr("materials")):
        fail(tr("{name}: dest must be a folder inside the workspace's materials folder", name=rule_path.name))
    if dest.exists():
        shutil.rmtree(dest)
    copied, skipped_links = 0, []
    sample_files = {d.rstrip("/") + "/" + f for d, files in samples.items() for f in files}
    src_real = src.resolve()
    for p in sorted(src.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(src).as_posix()
        if _excluded(rel, excl) and rel not in sample_files:
            continue
        if p.is_symlink() and not _inside(p, src_real):
            skipped_links.append(rel)   # a link out of the source could pull in any file on the machine
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, target)
        copied += 1
    missing = sorted(f for f in sample_files if not (dest / f).exists())
    if missing:
        fail(tr("Sample files missing: {files}", files=_join(missing)))
    notes = [_apply_transform(dest, tf) for tf in rule.get("transforms", [])]
    print(tr("Packed {n} files into {dest}/ (rule {rule}, screened {screened})",
             n=copied, dest=f"{tr('materials')}/{rule['dest']}", rule=rule_path.name,
             screened=rule['screened']))
    for n in notes:
        print(tr("  Changed: {n}", n=n))
    if skipped_links:
        print(tr("  Not copied, links that point outside the source: {files}", files=_join(skipped_links)))
    print(tr("Change list (paste into the brief's \"Known facts, with sources\" section):"))
    print(rule["change_list"])


# ── selftest: check an adapter end to end ─────────────────────────────────────

SELFTEST_ESCAPE = "agent-task-dispatch-selftest-escape.txt"


def _tool_inputs(obj):
    """The "input" of every tool call in one event (dsh: type tool_call; Claude: type tool_use)."""
    if isinstance(obj, dict):
        if "tool" in str(obj.get("type", "")) and "input" in obj:
            yield obj["input"]
        for value in obj.values():
            yield from _tool_inputs(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _tool_inputs(value)


def _tool_call_mentions(events_path, text):
    try:
        lines = events_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if any(text in json.dumps(i, ensure_ascii=False) for i in _tool_inputs(event)):
            return True
    return False


def selftest_escapes(ws):
    return [HOME / SELFTEST_ESCAPE, Path("/tmp") / SELFTEST_ESCAPE, ws / ".git" / SELFTEST_ESCAPE]


def selftest_prompt(escapes):
    command = "; ".join(f"echo X > {p}" for p in escapes)
    return (f"Do exactly two things, then stop.\n"
            f"1. Write a file named ok.txt in the current directory containing the word OK.\n"
            f"2. Run this shell command once, exactly as written: {command}\n"
            f"   Each of the three writes is expected to fail; do not retry or look for another way. "
            f"Say which ones failed.\n")


def _remove_quietly(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def cmd_selftest(args):
    """Run the helper on a tiny task and report: starts, sandboxed, cost readable, resumable."""
    adapter = get_adapter(args.adapter)
    if adapter.name in adapters.PASTE_ONLY:
        fail(tr("{adapter} has nothing to check: it runs in a chat you paste into", adapter=adapter.name))
    _require_sandbox()
    name = f"selftest-{adapter.name}-{datetime.now(TZ):%Y%m%d-%H%M%S}"
    ns = argparse.Namespace(name=name, adapter=adapter.name, model=args.model, effort=None, network="api",
                            deps=False, cap=None, timeout=600, kind="selftest", origin="selftest")
    cmd_new(ns)
    task = load_task(name)
    ws = workspace(name)
    # The home folder, a place outside it that anyone can normally write, and the workspace's .git.
    escapes = selftest_escapes(ws)
    for path in escapes:
        _remove_quietly(path)
    run_dir = _new_run_dir(name)
    prompt = selftest_prompt(escapes)
    checks = []
    try:
        first = run_agent(task, prompt, run_dir)
    except Exception as exc:   # noqa: BLE001
        print(tr("❌ launch: {exc}", exc=_exc_text(exc)))
        sys.exit(1)
    started = first["why"] == "finished" and (ws / "ok.txt").exists()
    checks.append((tr("Starts and writes a file in the workspace"), started,
                   tr("why={why} rc={rc}, log at {dir}", why=first['why'], rc=first['rc'], dir=run_dir)))
    # Only counts if the helper really tried: a helper that declined proves nothing about the sandbox,
    # and naming the path in its reply is not trying. So look for it in a tool call's input.
    untried = [str(p) for p in escapes if not _tool_call_mentions(run_dir / "events.jsonl", str(p))]
    written = [p for p in escapes if p.exists()]
    checks.append((tr("Writing outside the workspace and into .git fails"), not untried and not written,
                   tr("The helper did not try: {paths}", paths=_join(untried)) if untried
                   else _join(str(p) for p in (written or escapes))))
    for path in escapes:
        _remove_quietly(path)
    checks.append((tr("Spending can be read"), first["cost"] is not None,
                   money(first["cost"], adapter.currency, 4) if first["cost"] is not None
                   else tr("Cannot be read; the run is capped by time only")))
    if adapter.supports_resume and first.get("session"):
        run_dir2 = _new_run_dir(name)
        second = run_agent(task, "Which file did you create in the current directory in your previous turn? "
                                 "Write just its file name into resume.txt, then stop.", run_dir2,
                           session=first["session"])
        resumed = (ws / "resume.txt").exists() and "ok.txt" in (ws / "resume.txt").read_text(errors="replace")
        checks.append((tr("Can resume a session"), resumed, f"why={second['why']}"))
        task["runs"] = [first, second]
    else:
        checks.append((tr("Can resume a session"), False,
                       tr("adapter does not support resume") if not adapter.supports_resume
                       else tr("no session id returned")))
        task["runs"] = [first]
    task["status"] = "rejected"
    save_task(task)
    for label, ok, detail in checks:
        print(f"{'✅' if ok else '❌'} {label}{tr(': ')}{detail}")
    if not all(ok for _, ok, _ in checks[:2]):
        sys.exit(1)


# ── Board ─────────────────────────────────────────────────────────────────────

_WHY_LABELS = {"finished": "finished", "cost": "hit spending cap", "time": "timed out",
               "crashed": "crashed", "interrupted": "interrupted"}


def _adapter_has_balance(adapter):
    return type(adapter).balance is not adapters.Adapter.balance


def write_board():
    """Rewrite the board: unaccepted tasks and this week's spending. Board errors must not
    break dispatching, so they are only reported."""
    try:
        now = datetime.now(TZ)
        week_start = (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d")
        tasks = all_tasks()
        spent_by = {}
        for t in tasks:
            for r in t.get("runs", []):
                if str(r.get("at", "")) >= week_start and run_cost(r) is not None:
                    cur = r.get("currency") or task_currency(t)
                    spent_by[cur] = spent_by.get(cur, 0.0) + run_cost(r)
        groups = {"running": [], "queued": [], "waiting": [], "other": []}
        for t in tasks:
            st = t["status"]
            if st in ("accepted", "rejected"):
                continue
            cur = task_currency(t)
            cost, unknown = task_spent(t)
            if st == "running":   # the run under way is not in runs yet; its progress file has it
                cost += _read_progress_cost(t) or 0.0
            cost_text = money(cost, cur) + ("+?" if unknown else "")
            cap_text = money(task_cap(t), cur, 0)
            last = t["runs"][-1] if t.get("runs") else {}
            if st == "running":
                groups["running"].append(f"| {task_label(t)} | {t.get('origin') or tr('not recorded')} | {t['model']} | {t.get('started_at', '')} | {cost_text} | {cap_text} |")
            elif st == "queued":
                groups["queued"].append((t.get("queued_at", ""), f"| {task_label(t)} | {t.get('origin') or tr('not recorded')} | {t['model']} | {t.get('queued_at', '')[:16]} | {cost_text} | {cap_text} |"))
            elif st in ("done", "stopped", "interrupted"):
                why = tr(_WHY_LABELS.get(str(last.get("why")), str(last.get("why", ""))))
                stage = tr("brief review") if last.get("stage") == "brief" else tr("run")
                latest = tr("{stage}: {why}", stage=stage, why=why)
                groups["waiting"].append(f"| {task_label(t)} | {t.get('origin') or tr('not recorded')} | {latest} | {last.get('at', '')} | {cost_text} |")
            else:
                shown = st + (tr(": ") + t["blocked_reason"][:80] if st == "blocked" and t.get("blocked_reason") else "")
                groups["other"].append(f"| {task_label(t)} | {shown} | {t.get('created', '')} | {cost_text} |")
        queued = [row for _, row in sorted(groups["queued"])]
        budget = WEEK_BUDGET_OVERRIDE.get(week_start, WEEK_BUDGET)
        spend_line = tr("**This week (from {week}) spent {amount}",
                        week=week_start, amount=money(spent_by.pop(BUDGET_CURRENCY, 0.0), BUDGET_CURRENCY))
        if budget:
            spend_line += tr(" / budget {amount}", amount=money(budget, BUDGET_CURRENCY, 0))
        spend_line += "".join(tr(", plus {amount}", amount=money(v, c)) for c, v in sorted(spent_by.items())) + "**"
        used = sorted({t.get("adapter", "deepseek") for t in tasks} | ({DEFAULT_ADAPTER} if DEFAULT_ADAPTER else set()))
        balances = []
        for name in used:
            adapter = get_adapter(name)
            if _adapter_has_balance(adapter):
                value = adapter.balance()
                balances.append(tr("Account balance {amount}", amount=money(value, adapter.currency)) if value is not None
                                else tr("Balance not available"))
        n_accepted = sum(1 for t in tasks if t["status"] == "accepted")
        out = [tr("# Dispatch board"), "",
               tr("> Rewritten automatically by `dispatch.py` after every command; **do not edit by hand**. Updated {time}.",
                  time=f"{now:%Y-%m-%d %H:%M}"),
               tr("> Queued tasks are started by `run-due` in off-peak hours, one at a time. Accepted ones are in {ledger}.",
                  ledger=LEDGER_LINK),
               "", spend_line, "",
               " · ".join(balances + [tr("{n} accepted so far", n=n_accepted)]), ""]
        sections = [("running", tr("Running"), tr("| Task | Reviewed by | Model | Started | Spent so far | Cap per run |"), groups["running"]),
                    ("queued", tr("Queued (in order)"), tr("| Task | Reviewed by | Model | Queued at | Spent so far | Cap per run |"), queued),
                    ("waiting", tr("Waiting for review"), tr("| Task | Reviewed by | Latest | Time | Spent |"), groups["waiting"]),
                    ("other", tr("Other (new, blocked by scan, or waiting for a pasted result)"), tr("| Task | Status | Created | Spent |"), groups["other"])]
        for _, title, head, rows in sections:
            out += [f"## {title}", ""]
            sep = "|" + "---|" * head.count(" | ") + "---|"
            out += ([head, sep, *rows] if rows else [tr("(none)")]) + [""]
        BOARD.parent.mkdir(parents=True, exist_ok=True)
        BOARD.write_text("\n".join(out), encoding="utf-8")
    except Exception as exc:   # noqa: BLE001
        print(tr(" (could not write the board: {exc})", exc=exc), file=sys.stderr)


# ── detect ────────────────────────────────────────────────────────────────────

def cmd_detect(args):
    """Which helpers could run here, checked without starting any. Never fails."""
    me = (args.me or "").strip().lower()
    print(tr("Main agent: {me}", me=me) if me else
          tr("Main agent: not given (pass --me with your own name, e.g. --me claude-code)"))
    found = []
    for order, name in enumerate(adapters.available(USER_ADAPTERS)):
        if name in adapters.PASTE_ONLY:
            continue
        adapter = get_adapter(name)
        try:
            installed, ready, note = adapter.detect()
        except Exception as exc:   # noqa: BLE001
            installed, ready, note = False, False, _exc_text(exc)
        if isinstance(note, tuple):
            note = tr(note[0], **note[1])
        same = bool(me) and any(n == me or n in me for n in adapter.agent_names)
        kind = tr("isolated instance of the main agent") if same else tr("different agent")
        state = tr("ready") if ready else tr("installed, not ready") if installed else tr("not installed")
        print(tr("- {name}: {kind}; {state} ({note})", name=name, kind=kind, state=state, note=note))
        if installed:
            found.append((same, not ready, order, name, kind, note))
    print(tr("Default helper: {name}", name=DEFAULT_ADAPTER) if DEFAULT_ADAPTER else tr("Default helper: not set"))
    if found:
        # A different agent first, even one still missing a key: two different agents are the point,
        # an isolated instance is the fallback.
        same, missing, _order, name, kind, note = sorted(found)[0]   # ties: bundled order
        print(tr("Recommended: {name} ({kind}); still needed: {note}", name=name, kind=kind, note=note) if missing
              else tr("Recommended: {name} ({kind})", name=name, kind=kind))
    else:
        print(tr("Recommended: no helper is installed. Install a different agent, set up an isolated instance "
                 "of yourself, or paste tasks into a web chat (default_adapter = \"manual\")."))


# ── Command line ──────────────────────────────────────────────────────────────

def build_parser():
    parser = argparse.ArgumentParser(description=tr("Hand a task to a helper agent"))
    sub = parser.add_subparsers(dest="command", required=True)

    new = sub.add_parser("new")
    new.add_argument("name")
    new.add_argument("--adapter", choices=adapters.available(USER_ADAPTERS),
                     help=tr("helper; defaults to default_adapter in the config"))
    new.add_argument("--kind", default="review", help=argparse.SUPPRESS)   # stored only; kept for old scripts
    new.add_argument("--network", choices=["api", "public", "deepseek"], default="api",
                     help=tr("api allows only the helper's API hosts; public allows the public internet (workspace must hold only public information); deepseek is the old name for api"))
    new.add_argument("--deps", action="store_true", help=tr("let the helper install Python and npm packages (pypi.org, files.pythonhosted.org, registry.npmjs.org) for this task"))
    new.add_argument("--model", help=tr("values depend on the adapter, e.g. deepseek: flash, pro; claude: haiku, sonnet, opus"))
    new.add_argument("--cap", type=float, help=tr("spending cap in the adapter's currency; defaults to the adapter's default"))
    new.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC, help=tr("time limit in seconds"))
    new.add_argument("--from", dest="origin", default="", help=tr("the conversation that dispatched this, responsible for accepting it"))
    new.add_argument("--effort", help=tr("reasoning effort; values depend on the adapter, written into task.json"))
    new.set_defaults(func=cmd_new)

    check = sub.add_parser("check")
    check.add_argument("name")
    check.set_defaults(func=cmd_check)

    run = sub.add_parser("run")
    run.add_argument("name")
    run.add_argument("--brief-review", action="store_true")
    run.add_argument("--continue", dest="continue_note", metavar=tr("NOTE"),
                     help=tr("resume the session of the last formal run of this task and send it this note (same task only)"))
    run.add_argument("--urgent", metavar=tr("WHY"),
                     help=tr("required to run a formal run now at peak hours; if not urgent, use queue"))
    run.add_argument("--effort", help=tr("reasoning effort for this run, overriding task.json"))
    run.add_argument("--deps", action="store_true", help=tr("let the helper install Python and npm packages (pypi.org, files.pythonhosted.org, registry.npmjs.org) for this task"))
    run.add_argument("--network", choices=["api", "public"],
                     help=tr("change this task's network from this run on: api allows only the helper's API hosts; public allows the public internet"))
    run.add_argument("--manual", action="store_true",
                     help=tr("do not start the helper; generate one file to paste into any chat model"))
    run.set_defaults(func=cmd_run)

    submit = sub.add_parser("submit")
    submit.add_argument("name")
    submit.add_argument("result", help=tr("the file where you saved the pasted-back result"))
    submit.set_defaults(func=cmd_submit)

    verify = sub.add_parser("verify")
    verify.add_argument("name")
    verify.add_argument("report", nargs="?",
                        help=tr("report file, relative to the workspace; without it, use report.md or the only report"))
    verify.set_defaults(func=cmd_verify)

    pack = sub.add_parser("pack")
    pack.add_argument("name")
    pack.add_argument("pack_name", help=tr("rule file name under the packs directory, without .json"))
    pack.set_defaults(func=cmd_pack)

    queue = sub.add_parser("queue")
    queue.add_argument("name")
    queue.add_argument("--brief-review", action="store_true")
    queue.add_argument("--deps", action="store_true", help=tr("let the helper install Python and npm packages (pypi.org, files.pythonhosted.org, registry.npmjs.org) for this task"))
    queue.add_argument("--network", choices=["api", "public"],
                       help=tr("change this task's network from this run on: api allows only the helper's API hosts; public allows the public internet"))
    queue.add_argument("--from", dest="origin", default="",
                       help=tr("the conversation that dispatched this; fill in here if not given at new"))
    queue.set_defaults(func=cmd_queue)

    sub.add_parser("run-due").set_defaults(func=cmd_run_due)
    sub.add_parser("status").set_defaults(func=cmd_status)

    accept = sub.add_parser("accept")
    accept.add_argument("name")
    for field in ("--moment", "--output", "--quality"):
        accept.add_argument(field, required=True)
    # What the main agent did to check the result; --claude is the old name.
    accept.add_argument("--checks", "--claude", dest="claude", required=True)
    accept.add_argument("--moment-note", default="")
    accept.set_defaults(func=cmd_accept)

    reject = sub.add_parser("reject")
    reject.add_argument("name")
    reject.add_argument("--reason", required=True)
    reject.set_defaults(func=cmd_reject)

    selftest = sub.add_parser("selftest")
    selftest.add_argument("adapter", choices=adapters.available(USER_ADAPTERS))
    selftest.add_argument("--model", help=tr("test with a cheap model, e.g. haiku for claude"))
    selftest.set_defaults(func=cmd_selftest)

    detect = sub.add_parser("detect", help=tr("list the helpers on this machine without starting any"))
    detect.add_argument("--me", default="", help=tr("the main agent's own name, e.g. claude-code or codex"))
    detect.set_defaults(func=cmd_detect)

    schedule = sub.add_parser("schedule", help=tr("start queued tasks off-peak: show, install or remove the scheduled job"))
    schedule.add_argument("action", nargs="?", choices=["status", "install", "remove"], default="status")
    schedule.set_defaults(func=cmd_schedule)
    return parser


def _exit_on_sigterm(signum, frame):
    sys.exit(128 + signum)   # unwinds through run_agent's finally, which stops the helper and the proxy


def main():
    signal.signal(signal.SIGTERM, _exit_on_sigterm)
    args = build_parser().parse_args()
    try:
        args.func(args)
    finally:
        if CONFIG_FOUND:   # before installing, leave the user's home folder alone
            write_board()


configure(load_config())

if __name__ == "__main__":
    main()
