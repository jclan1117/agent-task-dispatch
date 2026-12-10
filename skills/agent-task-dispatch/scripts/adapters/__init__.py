"""Helper-agent adapters.

An adapter tells dispatch.py how to run one kind of helper agent. Everything else in
dispatch.py (workspaces, the secret scan, the sandbox, the queue, the spending cap,
the ledger, the board, verify, pack) does not know which model it is talking to.

Each adapter answers six questions:

1. How to start it: command line, environment, files to write before each run,
   which hosts the proxy lets it reach, where its program is (program_paths), and the control-folder
   subfolders it must read (extra_read).
2. How to read spending: a Meter turns each output line into a running cost.
   A meter that cannot tell the cost leaves it as None; the run is then capped
   by time only.
3. How to resume a session: resume arguments, or unsupported.
4. Which options exist and when prices are higher: models, effort levels,
   peak hours.
5. Which currency it bills in. Caps, the board and the ledger use it as is.
6. Optionally, how to read the account balance.

To add a helper, copy one of the adapters here, then run
`dispatch.py selftest <adapter>` until the first two checks pass (it starts; writing
outside the workspace fails). See references/adapters.md.
"""

import importlib
import importlib.util
from dataclasses import dataclass, field
from pathlib import Path

ADAPTERS = ("deepseek", "claude", "manual")
# Not a program on this machine: detect leaves it out, selftest and queue refuse it.
PASTE_ONLY = ("manual",)


@dataclass
class RunContext:
    """What dispatch.py knows about one run, handed to Adapter.prepare()."""
    ws: Path               # the task workspace (the helper's working directory)
    run_dir: Path          # logs for this run; the helper cannot read it
    control: Path          # <workspace root>/_control
    model: str
    effort: str | None
    session: str | None    # set when resuming
    prompt: str
    cap: float             # spending cap, in the adapter's currency


class StartError(RuntimeError):
    """The helper cannot be started (no key, wrong kind of adapter). message is an English template with
    {fields}; dispatch translates it for the user's language. Your own adapters may raise it too."""

    def __init__(self, message, **fields):
        super().__init__(message.format(**fields))
        self.template = message
        self.fields = fields


@dataclass
class Launch:
    argv: list
    env: dict = field(default_factory=dict)   # added on top of the proxy settings
    stdin: str | None = None


class Meter:
    """Reads the helper's output events. Subclasses fill in feed()."""

    def __init__(self, model):
        self.model = model
        self.cost = None        # running cost; None while unknown
        self.session = None     # session id, if the helper reports one
        self.finished = False   # the helper said it is done
        self.tokens = 0
        self.searches = 0
        self.tools = {}

    def feed(self, event, peak):
        raise NotImplementedError


class Adapter:
    name = ""
    currency = "USD"
    models = ()
    default_model = None
    efforts = ()                 # empty: the helper has no effort setting
    default_effort = None
    brief_review_model = None    # model and effort for --brief-review
    brief_review_effort = None
    api_hosts = ()               # what the "api" network mode lets through
    default_cap = 1.0
    supports_resume = False
    # Readable-denied paths in the home folder, besides the shared list.
    extra_deny_read = ()

    def __init__(self, settings=None, home=None):
        self.settings = settings or {}
        self.home = Path(home or Path.home())

    def is_peak(self, moment):
        return False

    def minutes_to_peak(self, moment):
        return float("inf")

    def extra_read(self, control):
        """Directories under the workspace root the helper must read (e.g. config patches)."""
        return []

    def program_paths(self):
        """Where the helper's program is. A program installed in the home folder is unreadable otherwise:
        the sandbox opens the folder each path is in and the real file's folder; when that one is a `bin`,
        it opens the folder above instead, unless that folder sits directly in the home folder."""
        return []

    def secret_values(self):
        """Secrets this adapter knows about, so the scan can block them in the workspace."""
        return []

    def scan_skip(self):
        """Workspace-relative directories the secret scan skips, besides the helper's home
        (.agent-home), which dispatch always skips."""
        return ()

    def workspace_ignore(self):
        """Extra lines for the workspace .gitignore."""
        return ()

    def prepare(self, ctx):
        raise NotImplementedError

    def meter(self, model):
        raise NotImplementedError

    def balance(self):
        return None

    # Agent names this adapter runs, as a main agent would report itself (e.g. "claude-code").
    # `detect` uses them to tell an isolated instance of the main agent from a different agent.
    agent_names = ()

    def detect(self):
        """Without starting the helper: (installed, ready, note). ready means it could run now.
        note is a string, or (English template, format values) so dispatch.py can translate it."""
        return False, False, ("this adapter cannot check itself; run selftest", {})


def available(user_dir=None):
    """Bundled adapters, then the user's own: one <name>.py each in user_dir."""
    names = list(ADAPTERS)
    if user_dir and Path(user_dir).is_dir():
        names += sorted(p.stem for p in Path(user_dir).glob("*.py")
                        if p.stem not in names and not p.stem.startswith("_"))
    return tuple(names)


def load(name, settings=None, home=None, user_dir=None):
    if name in ADAPTERS:
        module = importlib.import_module(f"adapters.{name}")
    else:
        path = Path(user_dir) / f"{name}.py" if user_dir else None
        if not path or not path.is_file():
            raise ValueError(name)
        spec = importlib.util.spec_from_file_location(f"user_adapter_{name}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module.ADAPTER(settings, home)


def read_secret_file(path, field=None):
    """A key stored as plain text, or as one field of a JSON file. Missing: None."""
    import json
    try:
        text = Path(path).expanduser().read_text(encoding="utf-8")
    except OSError:
        return None
    if field:
        try:
            value = json.loads(text).get(field)
        except (ValueError, AttributeError):
            return None
        return value if isinstance(value, str) else None
    # Terminals can wrap a pasted token; whitespace is never part of one.
    return "".join(text.split()) or None
