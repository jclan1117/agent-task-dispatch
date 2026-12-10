"""Static check: in scripts/*.py, CJK characters live only in ZH values, MOMENTS labels, or READ_ZH values."""
import ast
import re
from pathlib import Path

from tests.helpers import DispatchTestCase

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "agent-task-dispatch" / "scripts"

CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")

# The only dicts whose string values may contain CJK.
ALLOWED_TABLES = {"ZH", "MOMENTS", "READ_ZH"}


def _allowed_string_ids(tree):
    allowed = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ALLOWED_TABLES:
                    for sub in ast.walk(node.value):
                        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                            allowed.add(id(sub))
    return allowed


class StaticCjkTest(DispatchTestCase):
    def test_cjk_only_in_allowed_tables(self):
        bad = []
        for path in sorted(SCRIPTS.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            allowed = _allowed_string_ids(tree)
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                        and CJK_RE.search(node.value) and id(node) not in allowed):
                    bad.append(f"{path.relative_to(SCRIPTS)}:{node.lineno}: {node.value[:60]!r}")
        self.assertEqual(bad, [])


class EveryTrHasChineseTest(DispatchTestCase):
    """A tr("...") literal missing from ZH silently prints English in Chinese mode."""

    def test_every_tr_literal_is_in_zh(self):
        import dispatch as d
        tree = ast.parse((SCRIPTS / "dispatch.py").read_text(encoding="utf-8"))
        missing = [(n.lineno, n.args[0].value) for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "tr"
                   and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value not in d.ZH]
        self.assertEqual(missing, [])


class AdapterReasonsHaveChineseTest(DispatchTestCase):
    """detect() reasons in the bundled adapters are (template, values); each template needs a ZH entry."""

    def test_adapter_templates_are_in_zh(self):
        import dispatch as d
        missing = []
        for path in sorted((SCRIPTS / "adapters").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (isinstance(node, ast.Tuple) and len(node.elts) == 2
                        and isinstance(node.elts[0], ast.Constant) and isinstance(node.elts[0].value, str)
                        and isinstance(node.elts[1], ast.Dict) and node.elts[0].value not in d.ZH):
                    missing.append((path.name, node.lineno, node.elts[0].value))
        self.assertEqual(missing, [])
