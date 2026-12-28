"""Layered memory for Claude sessions: what every session in every repo should know.

A root holds `global/*.md`, loaded in every session, and `repos/<owner>-<name>/*.md`, loaded when
the session's git `origin` is that repo. Two roots are read, both optional: the plugin's own
`memory/` (public, shipped with the plugin) and the local one (`~/.claude/memory`, or
`$RK_MEMORY_DIR`), which stays on the machine. The repo comes from `origin`, never from the path,
so every clone and every worktree of a repo gets the same layer.

Layers are appended global first, then repo; plugin before local within each. A local file with
the same name as a plugin file replaces it, and a repo-layer file can drop global files for its
repo with `overrides: [name, ...]` in its frontmatter. See docs/memory.md.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from repo_kit import git, output
from repo_kit.errors import Problem, RkError

ENV_DIR = "RK_MEMORY_DIR"
ENV_PLUGIN_ROOT = "CLAUDE_PLUGIN_ROOT"
BOM = "\ufeff"
# SessionStart caps injected text at 10,000 characters. The two budgets plus the tags and the
# save rule stay under it; the index of notes that didn't fit uses what is left, up to CAP.
BUDGETS = {"global": 5000, "repo": 3600}
CAP = 9800
MORE_ROOM = 200  # the "... and N more, in <folder>/" line
LAYERS = ("global", "repo")
Result = tuple[dict[str, Any], list[Problem]]

SAVE_RULE = """\
<memory-rules>
These notes come from repo-kit's memory layers (docs/memory.md in repo-kit), not from this repo.
A later layer, this repo's CLAUDE.md and CLAUDE.local.md win where they disagree with them.
To save a lesson that should reach other repos, clones or machines: one that holds in every repo
goes in {local}/global/, one for this repo only in {local}/repos/{slug}/. Claude Code's own auto
memory keeps only what belongs to this one folder, such as in-flight state or local paths. One
fact per file, a short name. Check these notes and the files that already exist first, and update
the one that covers it: never add a near-copy. A general rule safe to publish can be proposed for
repo-kit's plugins/repo-kit/memory/global/ in a PR.
</memory-rules>"""


@dataclass(frozen=True)
class Note:
    layer: str  # "global" or "repo"
    origin: str  # "plugin" or "local"
    name: str  # the file name without `.md`
    path: Path
    body: str
    overrides: tuple[str, ...] = ()
    description: str = ""
    repos: tuple[str, ...] = ()  # a global note's `repos:` patterns; empty means every repo

    def applies_to(self, slug: str | None) -> bool:
        if not self.repos:
            return True
        return slug is not None and any(fnmatchcase(slug.lower(), p.lower()) for p in self.repos)

    @property
    def label(self) -> str:
        return f"{self.origin}:{self.name}"

    @property
    def block(self) -> str:
        tag = f'<memory layer="{self.layer}" source="{self.label}">'
        return f"{tag}\n{self.body}\n</memory>"

    @property
    def index_line(self) -> str:
        about = f": {self.description}" if self.description else ""
        return f"- {self.label}{about} ({self.path.as_posix()})"


@dataclass
class Layer:
    name: str
    budget: int
    notes: list[Note] = field(default_factory=list)
    dropped: list[Note] = field(default_factory=list)  # over budget: listed in the index instead
    skipped: list[str] = field(default_factory=list)  # left out by a repo file's `overrides`

    @property
    def chars(self) -> int:
        return sum(len(n.block) + 1 for n in self.notes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "layer": self.name,
            "budget": self.budget,
            "chars": self.chars,
            "files": [f"{n.origin}:{n.name}" for n in self.notes],
            "dropped": [n.label for n in self.dropped],
            "skipped": self.skipped,
        }


@dataclass
class Composition:
    slug: str | None
    roots: dict[str, Path | None]
    layers: list[Layer]

    def text(self, local: Path) -> str:
        parts = [n.block for layer in self.layers for n in layer.notes]
        dropped = [n for layer in self.layers for n in layer.dropped]
        if not parts and not dropped:
            return ""
        rules = SAVE_RULE.format(local=local.as_posix(), slug=self.slug or "<owner>-<name>")
        if dropped:
            parts.append(_index(dropped, CAP - len(rules) - sum(len(p) + 1 for p in parts)))
        parts.append(rules)
        return "\n".join(parts) + "\n"


def _index(dropped: list[Note], room: int) -> str:
    """Notes over their layer's budget, one line each, so Claude can read the file when relevant."""
    head = "<memory-index>\nNot loaded, to stay in budget. Read a file when it bears on the work:"
    lines = [head]
    used = len(head) + len("\n</memory-index>") + 1
    for i, note in enumerate(dropped):
        # Keep room for the closing "... and N more" line while more notes follow this one.
        reserve = MORE_ROOM if i < len(dropped) - 1 else 0
        if used + len(note.index_line) + 1 + reserve > room:
            lines.append(f"- ... and {len(dropped) - i} more, in {note.path.parent.as_posix()}/")
            break
        lines.append(note.index_line)
        used += len(note.index_line) + 1
    return "\n".join(lines) + "\n</memory-index>"


def local_root(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get(ENV_DIR):
        return Path(env[ENV_DIR]).expanduser()
    return (home or Path.home()) / ".claude" / "memory"


def plugin_root(given: Path | None, env: Mapping[str, str] | None = None) -> Path | None:
    """The plugin's `memory/`: from `--plugin-root`, else `$CLAUDE_PLUGIN_ROOT`, else none."""
    env = os.environ if env is None else env
    base = given or (Path(env[ENV_PLUGIN_ROOT]) if env.get(ENV_PLUGIN_ROOT) else None)
    return base / "memory" if base else None


def repo_slug(cwd: Path) -> str | None:
    """`owner-name` from the `origin` of the repo at `cwd`; none outside a GitHub repo."""
    try:
        url = git.remote_url(cwd)
    except (RkError, OSError):
        return None
    if not git.is_github_url(url):
        return None
    owner, name = git.parse_owner_repo(url)
    return f"{owner}-{name}"


def _split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """A leading `---` block of `key: value` lines, and the rest: enough for `overrides`."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    meta: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, sep, value = line.partition(":")
        if sep and not line.startswith((" ", "\t")):
            meta[key.strip()] = value.strip()
    return meta, text[end + 5 :]


def _names(value: str) -> tuple[str, ...]:
    value = value.strip().removeprefix("[").removesuffix("]")
    names = (v.strip().strip("\"'").removesuffix(".md") for v in value.split(","))
    return tuple(n for n in names if n)


def _read(path: Path, layer: str, origin: str) -> Note:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise RkError(f"{path}: not UTF-8 text", code="memory_unreadable") from exc
    text = text.replace("\r\n", "\n").lstrip(BOM)
    meta, body = _split_frontmatter(text)
    overrides = _names(meta.get("overrides", ""))
    description = meta.get("description", "").strip().strip("\"'")
    repos = _names(meta.get("repos", "")) if layer == "global" else ()
    return Note(layer, origin, path.stem, path, body.strip(), overrides, description, repos)


def _folder(root: Path | None, layer: str, slug: str | None) -> Path | None:
    if root is None:
        return None
    if layer == "global":
        return root / "global"
    return root / "repos" / slug if slug else None


def _gather(
    roots: dict[str, Path | None], layer: str, slug: str | None, lenient: bool = False
) -> list[Note]:
    """Plugin files, then local ones; a local file replaces a plugin file of the same name.

    With `lenient` (the hook), an unreadable file is skipped with a warning on stderr, so one bad
    note can't blank a session's whole memory; otherwise it is an error.
    """
    by_name: dict[str, Note] = {}
    order: list[str] = []
    for origin, root in roots.items():
        folder = _folder(root, layer, slug)
        if folder is None or not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            try:
                note = _read(path, layer, origin)
            except RkError as exc:
                if not lenient:
                    raise
                print(f"rk memory: skipped {exc}", file=sys.stderr)
                continue
            if note.name not in by_name:
                order.append(note.name)
            by_name[note.name] = note
    return [by_name[n] for n in order]


def compose(roots: dict[str, Path | None], slug: str | None, lenient: bool = False) -> Composition:
    repo_notes = _gather(roots, "repo", slug, lenient)
    skip = {name for note in repo_notes for name in note.overrides}
    layers = []
    global_notes = [n for n in _gather(roots, "global", None, lenient) if n.applies_to(slug)]
    for name, notes in (("global", global_notes), ("repo", repo_notes)):
        layer = Layer(name, BUDGETS[name])
        for note in notes:
            if name == "global" and note.name in skip:
                layer.skipped.append(note.label)
            elif layer.dropped or layer.chars + len(note.block) + 1 > layer.budget:
                layer.dropped.append(note)
            else:
                layer.notes.append(note)
        layers.append(layer)
    return Composition(slug, roots, layers)


def _roots(plugin: Path | None) -> dict[str, Path | None]:
    return {"plugin": plugin_root(plugin), "local": local_root()}


def _result(comp: Composition) -> dict[str, Any]:
    return {
        "repo": comp.slug,
        "roots": {k: (v.as_posix() if v else None) for k, v in comp.roots.items()},
        "layers": [layer.as_dict() for layer in comp.layers],
    }


def _resolve_slug(cwd: Path, repo: str | None) -> str | None:
    if repo is None:
        return repo_slug(cwd)
    owner, sep, name = repo.partition("/")
    if not (sep and owner and name and "/" not in name):
        raise RkError(f"--repo takes owner/name, not {repo!r}", code="bad_argument")
    return f"{owner}-{name}"


def run_show(
    cwd: Path, repo: str | None, plugin: Path | None, as_json: bool, hook: bool = False
) -> int:
    if hook:
        return run_hook(plugin)
    if as_json:

        def work(changed: list[str], say: Callable[[str], None]) -> Result:
            comp = compose(_roots(plugin), _resolve_slug(cwd, repo))
            return {**_result(comp), "text": comp.text(local_root())}, []

        return output.run_json("memory show", work)
    comp = compose(_roots(plugin), _resolve_slug(cwd, repo))
    text = comp.text(local_root())
    print(text, end="")
    for layer in comp.layers:
        if layer.dropped:
            names = ", ".join(n.label for n in layer.dropped)
            print(f"rk: memory: {layer.name} over budget, indexed only: {names}", file=sys.stderr)
    if not text:
        print("rk: memory: no memory files found", file=sys.stderr)
    return 0


def run_hook(plugin: Path | None, stdin: Any = None) -> int:
    """SessionStart: print the composed memory for the hook's `cwd`. Never fails the session.

    Claude Code speaks UTF-8 to hooks, while piped streams on Windows default to the locale
    codepage (cp1252), which would turn `…` into a byte that isn't UTF-8: so both are UTF-8 here.
    """
    try:
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
        # The hook JSON is UTF-8, perhaps with a BOM (a PowerShell pipe sends one), whatever
        # codepage sys.stdin would decode it with.
        if stdin is None and hasattr(sys.stdin, "buffer"):
            raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        else:
            raw = (stdin or sys.stdin).read()
        raw = raw.lstrip(BOM)
        data = json.loads(raw) if raw.strip() else {}
        cwd = Path(data.get("cwd") or Path.cwd())
        comp = compose(_roots(plugin), repo_slug(cwd), lenient=True)
        print(comp.text(local_root()), end="")
    except Exception as exc:  # noqa: BLE001 - a hook must never block a session
        print(f"rk memory: {exc}", file=sys.stderr)
    return 0


def _where(slug: str | None, layer: str) -> str:
    if slug is None:
        return "global"
    return f"repos/{slug}" if layer == "repo" else f"global, in {slug}"


def _check_roots(roots: dict[str, Path | None]) -> tuple[list[dict[str, Any]], list[Problem]]:
    """Every layer each root can give: global, and each repo folder, against its budget."""
    slugs = sorted(
        {
            p.name
            for root in roots.values()
            if root is not None and (root / "repos").is_dir()
            for p in (root / "repos").iterdir()
            if p.is_dir()
        }
    )
    checked: list[dict[str, Any]] = []
    problems: list[Problem] = []
    plain_global: list[str] = []
    for slug in [None, *slugs]:
        comp = compose(roots, slug)
        for layer in comp.layers:
            summary = layer.as_dict()
            files = summary["files"] + summary["dropped"]
            if slug is None and layer.name == "repo":
                continue
            if slug is None:
                plain_global = files
            # A repo's global layer is listed too when `repos:` filters or `overrides` change it.
            elif layer.name == "global" and files == plain_global:
                continue
            entry = {"repo": slug, **summary}
            checked.append(entry)
            # The public layer must fit: it is the same for everyone. A local layer that doesn't
            # is fine, since its extra notes are indexed, so only the plugin's count as a problem.
            public = [n.label for n in layer.dropped if n.origin == "plugin"]
            if public:
                where = _where(slug, layer.name)
                problems.append(
                    Problem(
                        "memory_over_budget",
                        f"{where}: the plugin's notes are over the {layer.budget}-character "
                        f"budget; indexed only: {', '.join(public)}",
                    )
                )
    return checked, problems


def run_check(plugin: Path | None, as_json: bool, local: bool = True) -> int:
    roots = _roots(plugin)
    if not local:
        roots["local"] = None

    def work(changed: list[str], say: Callable[[str], None]) -> Result:
        checked, problems = _check_roots(roots)
        result = {
            "roots": {k: (v.as_posix() if v else None) for k, v in roots.items()},
            "layers": checked,
        }
        return result, problems

    if as_json:
        return output.run_json("memory check", work)
    result, problems = work([], print)
    for entry in result["layers"]:
        where = _where(entry["repo"], entry["layer"])
        print(
            f"{where}: {entry['chars']}/{entry['budget']} characters, {len(entry['files'])} files"
        )
    for problem in problems:
        print(f"rk: {problem.message}", file=sys.stderr)
    return 1 if problems else 0
