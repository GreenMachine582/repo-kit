"""No subprocess call in `src/` runs a shell: arguments are always a list, never a string, and
`shell=True` never appears (CLAUDE.md: subprocesses take argument lists). An AST scan, so a new
call can't slip past review."""

from __future__ import annotations

import ast
from pathlib import Path

import repo_kit

SRC = Path(repo_kit.__file__).parent
RUNNERS = {"run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput"}
OS_SHELLS = {"system", "popen"}


def _string_like(node: ast.expr) -> bool:
    """A command given as text: a literal, an f-string, `%`/`+` building or `.format(...)`."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str | bytes)
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, ast.Mod | ast.Add) and (
            _string_like(node.left) or _string_like(node.right)
        )
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"format", "join"}
        and isinstance(node.func.value, ast.Constant)
    )


def violations(source: str, name: str = "<src>") -> list[str]:
    """Every shell use in `source`, as `name:line: why`."""
    tree = ast.parse(source)
    imported = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "subprocess"
        for alias in node.names
    }
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        owner = (
            func.value.id
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
            else None
        )
        attr = func.attr if isinstance(func, ast.Attribute) else None
        if owner == "os" and attr in OS_SHELLS:
            found.append(f"{name}:{node.lineno}: os.{attr} runs a shell")
        is_subprocess = (owner == "subprocess" and attr in RUNNERS) or (
            isinstance(func, ast.Name) and func.id in imported and func.id in RUNNERS
        )
        if not is_subprocess:
            continue
        for kw in node.keywords:
            if kw.arg == "shell" and not (
                isinstance(kw.value, ast.Constant) and kw.value.value is False
            ):
                found.append(f"{name}:{node.lineno}: shell= is set")
        command = (
            node.args[0]
            if node.args
            else next((kw.value for kw in node.keywords if kw.arg == "args"), None)
        )
        if command is not None and _string_like(command):
            found.append(f"{name}:{node.lineno}: the command is a string, not a list")
    return found


def test_no_subprocess_call_in_src_takes_a_shell_string():
    found = []
    for path in sorted(SRC.rglob("*.py")):
        found += violations(path.read_text(encoding="utf-8"), str(path.relative_to(SRC)))
    assert found == []


def test_the_scan_catches_each_way_of_running_a_shell():
    bad = [
        "import subprocess\nsubprocess.run('git status')",
        "import subprocess\nsubprocess.run(['git'], shell=True)",
        "import subprocess\nsubprocess.Popen(f'git {x}')",
        "import subprocess\nsubprocess.check_output('git ' + x)",
        "from subprocess import run\nrun('ls %s' % x)",
        "import subprocess\nsubprocess.run(args='git')",
        "import os\nos.system('ls')",
    ]
    for source in bad:
        assert violations(source), source


def test_the_scan_allows_argument_lists():
    good = [
        "import subprocess\nsubprocess.run(['git', 'status'], shell=False)",
        "import subprocess\nsubprocess.run(args, cwd=cwd)",
        "import subprocess\nsubprocess.run([*prefix, 'git'])",
    ]
    for source in good:
        assert violations(source) == [], source
