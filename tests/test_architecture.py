import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_docengine_does_not_import_app():
    for path in (ROOT / "docengine").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            assert not any(name.split(".")[0] == "app" for name in names), path
