"""DeepSeek Harness (`dsh`) as the helper.

Notes from running it since 2026-11:
- Off-peak prices apply outside 09:00-12:00 and 14:00-18:00 Beijing time on weekdays;
  peak is twice the price. Queue big jobs for off-peak hours.
- flash for checklist-style work (compare item by item) and brief reviews;
  pro for reasoning, research, writing or reviewing code.
- Sub-agents run in separate sessions whose usage is missing from the --json events,
  so they are disabled; otherwise the cost cap cannot see what they spend.
- flash rejects reasoningEffort "medium" (UNSUPPORTED_REASONING_EFFORT), so only low/high.
"""

import json
import os
import shutil
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from adapters import Adapter, Launch, Meter, StartError, read_secret_file

BEIJING = ZoneInfo("Asia/Shanghai")
DEFAULT_DSH = "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
MODELS = {"flash": "deepseek-flash", "pro": "deepseek-v4-pro"}
# Off-peak price in CNY per million tokens; peak doubles it (official price page, 2026-11-06).
PRICES = {
    "flash": {"cache": 0.02, "input": 1.0, "output": 4.0},
    "pro":   {"cache": 0.15, "input": 4.5, "output": 13.5},
}
SEARCH_PRICE = 0.005   # CNY per web_search query
DISABLED_ENTRIES = ["tool-subagent", "tool-subagent-fork", "tool-workflow"]


def is_peak(moment=None):
    """Weekdays 9-12 and 14-18 Beijing time. Public holidays count as peak: overestimates only."""
    now = (moment or datetime.now(BEIJING)).astimezone(BEIJING)
    return now.weekday() < 5 and (9 <= now.hour < 12 or 14 <= now.hour < 18)


def minutes_to_peak(moment=None):
    """Minutes until the next peak starts; 0 during peak."""
    now = (moment or datetime.now(BEIJING)).astimezone(BEIJING)
    if is_peak(now):
        return 0
    for days in range(8):
        day = (now + timedelta(days=days)).replace(minute=0, second=0, microsecond=0)
        if day.weekday() >= 5:
            continue
        for hour in (9, 14):
            start = day.replace(hour=hour)
            if start > now:
                return (start - now).total_seconds() / 60
    return float("inf")


def step_cost(usage, model, peak):
    price = PRICES[model]
    factor = 2 if peak else 1
    return factor * (usage.get("inputTokens", 0) * price["input"]
                     + usage.get("cacheReadTokens", 0) * price["cache"]
                     + usage.get("outputTokens", 0) * price["output"]) / 1e6


def model_patch(model, effort="high"):
    entries = [f'- id: agent-default-model\n  name: "@deepseek-ai/dsh-agent-default-model"\n'
               f'  config:\n    provider: deepseek-official\n    model: {MODELS[model]}\n'
               f'    reasoningEffort: {effort}\n']
    entries += [f"- id: {entry}\n  disabled: true\n" for entry in DISABLED_ENTRIES]
    return "".join(entries)


class CostMeter(Meter):
    """Reads `dsh --json` events and adds up the cost."""

    def __init__(self, model):
        super().__init__(model)
        self.cost = 0.0

    def feed(self, event, peak):
        kind = event.get("type")
        if kind == "status" and event.get("usage"):
            self.cost += step_cost(event["usage"], self.model, peak)
            self.tokens += event["usage"].get("totalTokens", 0)
        elif kind == "tool_call":
            tool = event.get("tool", "")
            self.tools[tool] = self.tools.get(tool, 0) + 1
            if tool == "web_search":
                queries = len((event.get("input") or {}).get("queries") or [1])
                self.searches += queries
                self.cost += queries * SEARCH_PRICE
        if kind in ("session", "final") and event.get("sessionId"):
            self.session = event["sessionId"]
        if kind == "final":
            self.finished = True


class DeepSeek(Adapter):
    name = "deepseek"
    currency = "CNY"
    models = tuple(MODELS)
    default_model = "flash"
    efforts = ("low", "high")
    default_effort = "high"
    brief_review_model = "flash"
    # 2026-11-23: the same brief at low found 15 issues for 0.21 CNY, at high 16 for 0.48; mostly the same.
    brief_review_effort = "low"
    api_hosts = ("api.deepseek.com",)
    default_cap = 7.0
    supports_resume = True
    extra_deny_read = (".dsh/.credentials.yaml",)
    agent_names = ("deepseek", "dsh", "deepseek harness")

    def is_peak(self, moment):
        return is_peak(moment)

    def minutes_to_peak(self, moment):
        return minutes_to_peak(moment)

    def _key_location(self):
        return (self.settings.get("api_key_file", "~/.config/agent-task-dispatch/deepseek_key"),
                self.settings.get("api_key_field"))

    def api_key(self):
        if os.environ.get("DEEPSEEK_API_KEY"):
            return os.environ["DEEPSEEK_API_KEY"]
        path, field = self._key_location()
        return read_secret_file(path, field)

    def secret_values(self):
        key = self.api_key()
        return [key] if key else []

    def extra_read(self, control):
        return [control / "patches"]

    def program_paths(self):
        dsh = self._dsh()
        return [dsh] if dsh else []

    def prepare(self, ctx):
        patches = ctx.control / "patches"
        patches.mkdir(parents=True, exist_ok=True)
        effort = ctx.effort or self.default_effort
        patch = patches / f"{ctx.model}-{effort}.yml"
        patch.write_text(model_patch(ctx.model, effort), encoding="utf-8")
        key = self.api_key()
        if not key:
            path, _ = self._key_location()
            raise StartError("no DeepSeek API key: set DEEPSEEK_API_KEY or write it to {path}", path=path)
        # Not found: keep the configured name, so the start error names what was tried.
        dsh = self._dsh() or self.settings.get("dsh") or DEFAULT_DSH
        argv = [dsh, "--profile", "headless", "--patch", str(patch),
                *(["--session-id", ctx.session] if ctx.session else []), "--json", "-"]
        env = {"DEEPSEEK_API_KEY": key, "DSH_PERMISSION_MODE": "danger-full-access", "NODE_USE_ENV_PROXY": "1"}
        return Launch(argv=argv, env=env, stdin=ctx.prompt)

    def meter(self, model):
        return CostMeter(model)

    def _dsh(self):
        """The configured path (default: inside the macOS app), else `dsh` on PATH (npm install)."""
        dsh = self.settings.get("dsh") or DEFAULT_DSH
        if os.path.exists(dsh):
            return dsh
        return shutil.which(dsh) or shutil.which("dsh")

    def _not_found(self):
        return ("dsh not found: install DeepSeek Harness (`npm install -g @deepseek-ai/dsh`) "
                "or set `dsh` under [adapters.deepseek]", {})

    def detect(self):
        dsh = self._dsh()
        if not dsh:
            return False, False, self._not_found()
        if not self.api_key():
            path, _ = self._key_location()
            return True, False, ("no API key: set DEEPSEEK_API_KEY or write it to {path}", {"path": path})
        return True, True, dsh

    def balance(self):
        """Account balance in CNY, or None. Other tools may spend from the same account,
        so it has to come from the API, not from this tool's records."""
        try:
            import urllib.request
            req = urllib.request.Request("https://api.deepseek.com/user/balance",
                                         headers={"Authorization": f"Bearer {self.api_key()}",
                                                  "Accept": "application/json"})
            infos = json.loads(urllib.request.urlopen(req, timeout=5).read()).get("balance_infos", [])
            return next((float(b["total_balance"]) for b in infos if b.get("currency") == "CNY"), None)
        except Exception:   # noqa: BLE001
            return None


ADAPTER = DeepSeek
