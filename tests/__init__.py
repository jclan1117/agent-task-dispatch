"""Test package entry: before any test module imports dispatch, point the config at a
non-existent file and add the code under test (skills/agent-task-dispatch/scripts first,
then scripts) to sys.path."""
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent

# With no config file load_config returns {} and configure uses only in-memory defaults;
# importing creates no directories, writes no files and reads nothing from the home directory.
os.environ["AGENT_TASK_DISPATCH_CONFIG"] = str(_ROOT / "nonexistent-config.toml")


def _scripts_dir():
    for candidate in (_ROOT / "skills" / "agent-task-dispatch" / "scripts", _ROOT / "scripts"):
        if (candidate / "dispatch.py").is_file() and (candidate / "adapters").is_dir():
            return candidate
    raise RuntimeError("code under test not found: need a folder holding both dispatch.py and adapters/")


_SCRIPTS = _scripts_dir()
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
