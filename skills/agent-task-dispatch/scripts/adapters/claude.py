"""Claude Code in headless mode (`claude -p`) as the helper. When the main agent is also
Claude Code, this is an isolated instance of it; otherwise it is a different agent.

What it gives you: a fresh context that has not heard your conversation (a cold read),
nothing new to sign up for, and it works on the first try for anyone using Claude Code.
What it does not give you: a different model's blind spots. It also costs more than
cheaper helpers; with a subscription the cost comes out of your plan's usage.

Login: the helper's config directory is its home inside the workspace (.agent-home), so it
cannot read your ~/.claude (your conversations and memory). An empty config directory is not logged in,
so the helper uses a long-lived token from `claude setup-token`, stored in a file only you
can read (default ~/.config/agent-task-dispatch/claude_token).
"""

import math
import shutil

from adapters import Adapter, Launch, Meter, StartError, read_secret_file

CONFIG_DIR = ".agent-home"   # the helper's home inside the workspace; dispatch also sets HOME to it


def _budget(cap):
    """Claude's own budget flag, in whole cents rounded up: rounding to the nearest cent would turn a cap
    under half a cent into 0. dispatch still stops the run at the exact cap from the cost it reads."""
    return f"{max(0.01, math.ceil(cap * 100 - 1e-9) / 100):.2f}"


class StreamMeter(Meter):
    """Reads `--output-format stream-json --verbose` events.

    The final `result` event carries total_cost_usd (API-price equivalent) and the session id.
    Until then the cost is unknown; --max-budget-usd enforces the cap inside Claude Code.
    """

    def feed(self, event, peak):
        if event.get("session_id"):
            self.session = event["session_id"]
        kind = event.get("type")
        if kind == "assistant":
            message = event.get("message") or {}
            usage = message.get("usage") or {}
            self.tokens += sum(usage.get(k, 0) or 0 for k in
                               ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                "cache_creation_input_tokens"))
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tool = block.get("name", "")
                    self.tools[tool] = self.tools.get(tool, 0) + 1
        elif kind == "result":
            if event.get("total_cost_usd") is not None:
                self.cost = float(event["total_cost_usd"])
            self.finished = not event.get("is_error") and event.get("subtype") == "success"


class Claude(Adapter):
    name = "claude"
    currency = "USD"
    models = ("haiku", "sonnet", "opus")
    default_model = "sonnet"
    efforts = ("low", "medium", "high")
    default_effort = None          # Claude Code's own default
    brief_review_model = "haiku"
    brief_review_effort = None
    api_hosts = ("api.anthropic.com",)
    default_cap = 1.0
    supports_resume = True
    agent_names = ("claude-code", "claude code", "claude")

    def _token_file(self):
        return self.settings.get("token_file", "~/.config/agent-task-dispatch/claude_token")

    def token(self):
        return read_secret_file(self._token_file())

    def secret_values(self):
        token = self.token()
        return [token] if token else []

    def prepare(self, ctx):
        token = self.token()
        if not token:
            raise StartError("no Claude token: run `claude setup-token` and save it to {path}",
                             path=self._token_file())
        binary = self.settings.get("bin") or shutil.which("claude") or "claude"
        home = ctx.ws / CONFIG_DIR
        home.mkdir(exist_ok=True)
        argv = [binary, "-p", "--output-format", "stream-json", "--verbose",
                "--permission-mode", "bypassPermissions",
                "--model", ctx.model, "--max-budget-usd", _budget(ctx.cap)]
        if ctx.effort:
            argv += ["--effort", ctx.effort]
        if ctx.session:
            argv += ["--resume", ctx.session]
        # Claude Code keeps its own temp folder under /tmp whatever TMPDIR says; the sandbox closes /tmp,
        # so point it at the task's temp folder, which dispatch empties after each run.
        env = {"CLAUDE_CONFIG_DIR": str(home), "CLAUDE_CODE_TMPDIR": str(home / "tmp"),
               "CLAUDE_CODE_OAUTH_TOKEN": token, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
        return Launch(argv=argv, env=env, stdin=ctx.prompt)

    def meter(self, model):
        return StreamMeter(model)

    def program_paths(self):
        binary = shutil.which(self.settings.get("bin") or "claude")
        return [binary] if binary else []

    def detect(self):
        binary = self.settings.get("bin") or shutil.which("claude")
        if not binary or not shutil.which(binary):
            return False, False, ("claude not found on PATH", {})
        if not self.token():
            return True, False, ("no token: run `claude setup-token` and save it to {path}",
                                 {"path": self._token_file()})
        return True, True, binary


ADAPTER = Claude
