"""The `rk` command line.

Every command is declared here with its final arguments, so `--help` already describes the whole
tool. Commands that aren't built yet print which phase delivers them (see TODO.md) and exit
with `NOT_IMPLEMENTED`.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from repo_kit import __version__, output, unattended
from repo_kit.config import PROFILES
from repo_kit.errors import Problem, RkError

NOT_IMPLEMENTED = 2

Handler = Callable[[argparse.Namespace], int]
if TYPE_CHECKING:
    from repo_kit import worktree

    # Subscriptable only for the type checker, not at runtime.
    SubParsers = argparse._SubParsersAction[argparse.ArgumentParser]


PROFILE_HELP = (
    "the branch model for a new .repo-kit.toml: dev-main (PRs into dev, releases on main), "
    "main-only (one trunk, main, with releases) or live (one trunk, main, which is what runs: no "
    "releases). Ignored when the file exists"
)

JSON_FLAG = argparse.ArgumentParser(add_help=False)
JSON_FLAG.add_argument(
    "--json", action="store_true", help="print one rk/1 JSON document on stdout, nothing else"
)


def _not_implemented(command: str, phase: str) -> Handler:
    def handler(args: argparse.Namespace) -> int:
        print(f"rk {command}: not implemented yet (Phase {phase})", file=sys.stderr)
        return NOT_IMPLEMENTED

    return handler


def _print_changes(changed: list[str]) -> None:
    print("Changed:" if changed else "Changed: nothing")
    for item in changed:
        print(f"  - {item}")


_stderr_say = output.stderr_say


def _wt_run(ctx: worktree.Context, action: str, args: argparse.Namespace) -> dict[str, Any]:
    """Run one `wt` command; its `result` for the JSON document."""
    from repo_kit import worktree

    if action == "start":
        started = worktree.start_worktree(
            ctx,
            args.branch,
            args.from_branch,
            args.link,
            args.no_setup,
            args.if_missing,
            task=args.task,
        )
        return {
            "branch": started.branch,
            "task": started.task,
            "path": str(started.path),
            "base": started.base,
            "start_point": started.start_point,
            "existed": started.existed,
            "setup": started.setup,
            "setup_left": {
                "changed": list(started.setup_changed),
                "ignored": list(started.setup_ignored),
            },
        }
    if action == "sync":
        synced = worktree.sync(ctx, args.branch)
        return {"branch": synced.branch, "base": synced.base, "pushed": synced.pushed}
    if action == "publish":
        done = worktree.publish(ctx, args.branch)
        return {
            "branch": done.branch,
            "base": done.base,
            "published": done.published,
            "commits": [
                {"local": c.local, "published": c.published, "verified": c.verified}
                for c in done.commits
            ],
        }
    removed = worktree.done(
        ctx,
        args.branch,
        allow_unmerged=args.allow_unmerged,
        discard_changes=args.discard_changes,
        delete_unpushed=args.delete_unpushed,
    )
    path = str(removed.removed_path) if removed.removed_path else None
    return {"branch": removed.branch, "removed_path": path}


def _wt_json(action: str, args: argparse.Namespace) -> int:
    from repo_kit import worktree

    command = f"wt {action}"
    ctx: worktree.Context | None = None
    try:
        ctx = worktree.Context.load(Path.cwd())
        ctx.say = _stderr_say
        ctx.child_to_stderr = True
        if action == "list":
            statuses, note = worktree.worktree_statuses(ctx)
            result: dict[str, Any] = worktree.list_result(statuses, note)
        else:
            result = _wt_run(ctx, action, args)
    except RkError as exc:
        print(f"rk: {exc}", file=sys.stderr)
        changed = ctx.changed if ctx else []
        output.emit(output.envelope(command, False, changed, None, exc.errors))
        return exc.exit_code
    output.emit(output.envelope(command, True, ctx.changed, result))
    return 0


def _wt_handler(action: str) -> Handler:
    def handler(args: argparse.Namespace) -> int:
        # Imported here so `rk --help` and the not-yet-built commands don't need git.
        from repo_kit import worktree

        if args.json:
            return _wt_json(action, args)
        ctx = worktree.Context.load(Path.cwd())
        if action == "list":
            return worktree.list_worktrees(ctx)  # read-only: no `Changed:` list
        try:
            _wt_run(ctx, action, args)
        finally:
            _print_changes(ctx.changed)
        return 0

    return handler


def _update_prs(args: argparse.Namespace) -> int:
    # Imported here so `rk --help` and the not-yet-built commands don't load it.
    from repo_kit import reconcile

    report = reconcile.run(Path.cwd(), dry_run=args.dry_run)
    _print_changes(report.changed)
    return 1 if report.failed else 0


def _sync_json(args: argparse.Namespace) -> int:
    from repo_kit import files, git

    def work(
        changed: list[str], say: Callable[[str], None]
    ) -> tuple[dict[str, Any], list[Problem]]:
        found: dict[str, bool] = {}
        code = files.run_sync(
            Path.cwd(),
            check=True,
            changed=changed,
            say=say,
            resolve_sha=git.resolve_release_sha,
            found=found,
        )
        errors: list[Problem] = []
        if code and not found["in_sync"]:
            errors.append(
                Problem("out_of_sync", "out of sync with repo-kit: run `rk sync` and commit it")
            )
        elif code:
            errors.append(Problem("not_ref_pinned", files.NO_REF_PIN))
        return {"in_sync": found["in_sync"], "ref_pinned": found["ref_pinned"]}, errors

    return output.run_json("sync", work)


def _sync(args: argparse.Namespace) -> int:
    from repo_kit import bootstrap, files, git

    if args.json:
        if not args.check:
            print("rk sync: --json needs --check", file=sys.stderr)
            return 2
        return _sync_json(args)
    changed: list[str] = []
    try:
        return files.run_sync(
            Path.cwd(),
            check=args.check,
            changed=changed,
            adopt=args.adopt,
            confirm=bootstrap.ask,
            resolve_sha=git.resolve_release_sha,
        )
    finally:
        if not args.check:
            _print_changes(changed)


def _configure(args: argparse.Namespace) -> int:
    from repo_kit import bootstrap

    changed: list[str] = []
    try:
        bootstrap.run_configure(
            Path.cwd(), changed=changed, dry_run=args.dry_run, replace_key=args.replace_key
        )
    finally:
        _print_changes(changed)
    return 0


def _secrets(action: str) -> Handler:
    def handler(args: argparse.Namespace) -> int:
        from repo_kit import credentials

        if action == "show":
            return credentials.run_show()
        if action == "recipients":
            credentials.run_recipients()
            return 0
        changed: list[str] = []
        code = 0
        try:
            if action == "init":
                code = credentials.run_init(file=args.file, changed=changed)
            elif action == "set-app":
                credentials.run_set_app(
                    args.app, client_id=args.client_id, pem=Path(args.pem), changed=changed
                )
            elif action == "rotate":
                credentials.run_rotate(args.app, pem=Path(args.pem), changed=changed)
            elif action == "remove-recipient":
                credentials.run_remove_recipient(
                    args.recipient, include_self=args.include_self, changed=changed
                )
            else:
                credentials.run_add_recipient(args.recipient, label=args.label, changed=changed)
        finally:
            _print_changes(changed)
        return code

    return handler


def _install(args: argparse.Namespace) -> int:
    from repo_kit import bootstrap

    changed: list[str] = []
    try:
        bootstrap.run_install(Path.cwd(), profile=args.profile, changed=changed, hooks=args.hooks)
    finally:
        _print_changes(changed)
    return 0


def _problems(document: dict[str, Any] | None) -> list[Problem]:
    errors = (document or {}).get("errors") or []
    return [
        Problem(e.get("code", "error"), e.get("message", ""), e.get("override"))
        for e in errors
        if isinstance(e, dict)
    ]


def _upgrade(args: argparse.Namespace) -> int:
    from repo_kit import bootstrap, engine

    def run(changed: list[str], say: Callable[[str], None]) -> Any:
        return bootstrap.run_upgrade(
            Path.cwd(), args.version, changed=changed, say=say, latest=args.latest,
            uv=engine.UvCli(),
        )  # fmt: skip

    if args.json:

        def work(
            changed: list[str], say: Callable[[str], None]
        ) -> tuple[dict[str, Any] | None, list[Problem]]:
            outcome = run(changed, say)
            if isinstance(outcome, engine.Delegated):
                doc = outcome.document or {}
                changed.extend(doc.get("changed", []))
                return doc.get("result"), _problems(doc)
            return (
                {
                    "current": outcome.current,
                    "target": outcome.target,
                    "files": list(outcome.files),
                },
                [],
            )

        return output.run_json("upgrade", work)

    changed: list[str] = []
    code = 0
    try:
        outcome = run(changed, print)
        if isinstance(outcome, engine.Delegated):
            changed.extend((outcome.document or {}).get("changed", []))
            code = outcome.code
    finally:
        _print_changes(changed)
    return code


def _bootstrap(args: argparse.Namespace) -> int:
    from repo_kit import bootstrap

    changed: list[str] = []
    try:
        bootstrap.run_bootstrap(Path.cwd(), profile=args.profile, changed=changed)
    finally:
        _print_changes(changed)
    return 0


def _new(args: argparse.Namespace) -> int:
    from repo_kit import new

    def run(changed: list[str], say: Callable[[str], None]) -> new.NewResult:
        return new.run_new(
            Path(args.into) if args.into else Path.cwd(),
            args.name,
            args.starter,
            owner=args.owner,
            private=not args.public,
            changed=changed,
            say=say,
        )

    if args.json:
        return output.run_json("new", lambda changed, say: (run(changed, say).as_dict(), []))
    changed: list[str] = []
    try:
        result = run(changed, print)
    except RkError:
        _print_changes(changed)
        raise
    _print_changes(changed)
    print("Next:")
    for step in result.next_steps:
        print(f"  - {step}")
    return 0


def _check_json(kind: str, args: argparse.Namespace) -> int:
    from repo_kit import checks

    def work(
        changed: list[str], say: Callable[[str], None]
    ) -> tuple[dict[str, Any], list[Problem]]:
        found: dict[str, Any] = {}
        cwd = Path.cwd()
        if kind == "commits":
            checks.run_commits(cwd, args.range, say=say, found=found)
            errors = [
                Problem("bad_commit_header", f"{p['sha']} {p['message']}: {p['subject']}")
                for p in found["problems"]
            ]
        elif kind == "commit-msg":
            checks.run_commit_msg(cwd, Path(args.file), say=say, found=found)
            errors = [
                Problem("bad_commit_header", f"{p}: {found['header']}") for p in found["problems"]
            ]
        elif kind == "zizmor-reasons":
            checks.run_zizmor_reasons(cwd, say=say, found=found)
            errors = [Problem("bad_zizmor_suppression", p) for p in found["problems"]]
        else:
            checks.run_pr_title(cwd, args.title, author=args.author, say=say, found=found)
            errors = [Problem("bad_pr_title", found["problem"])] if found["problem"] else []
        return found, errors

    return output.run_json(f"check {kind}", work)


def _check(kind: str) -> Handler:
    def handler(args: argparse.Namespace) -> int:
        from repo_kit import checks

        if kind == "pre-commit":
            from repo_kit import tasks

            return tasks.run_pre_commit(Path.cwd(), args.json)
        if args.json:
            return _check_json(kind, args)
        if kind == "commits":
            return checks.run_commits(Path.cwd(), args.range)
        if kind == "commit-msg":
            return checks.run_commit_msg(Path.cwd(), Path(args.file))
        if kind == "zizmor-reasons":
            return checks.run_zizmor_reasons(Path.cwd())
        return checks.run_pr_title(Path.cwd(), args.title, author=args.author)

    return handler


def _commit(args: argparse.Namespace) -> int:
    from repo_kit import commit

    def run(changed: list[str], say: Callable[[str], None]) -> dict[str, Any]:
        data = commit.read_message(args.message_file, sys.stdin.buffer.read)
        return commit.commit(Path.cwd(), data, args.path, changed=changed, say=say).as_dict()

    if args.json:
        return output.run_json("commit", lambda changed, say: (run(changed, say), []))
    changed: list[str] = []
    try:
        run(changed, print)
    finally:
        _print_changes(changed)
    return 0


def _github_json(args: argparse.Namespace) -> int:
    from repo_kit import github_config

    def work(
        changed: list[str], say: Callable[[str], None]
    ) -> tuple[dict[str, Any], list[Problem]]:
        lines: list[str] = []

        def tee(line: str) -> None:
            lines.append(line)
            say(line)

        code = github_config.run_github(Path.cwd(), apply_changes=False, say=tee)
        errors = [Problem("github_differs", "GitHub differs from .repo-kit.toml")] if code else []
        return {"differs": bool(code), "lines": lines}, errors

    return output.run_json("github diff", work)


def _github(apply_changes: bool) -> Handler:
    def handler(args: argparse.Namespace) -> int:
        from repo_kit import github_config

        if getattr(args, "json", False):
            if apply_changes:
                print("rk github apply: --json isn't supported: apply asks first", file=sys.stderr)
                return 2
            return _github_json(args)
        if not apply_changes:
            return github_config.run_github(Path.cwd(), apply_changes=False)
        changed: list[str] = []
        code = github_config.run_github(Path.cwd(), apply_changes=True, changed=changed)
        _print_changes(changed)
        return code

    return handler


def _prune_json(args: argparse.Namespace) -> int:
    from repo_kit import branches

    def work(
        changed: list[str], say: Callable[[str], None]
    ) -> tuple[dict[str, Any], list[Problem]]:
        report: list[dict[str, Any]] = []
        code = branches.run_prune(
            Path.cwd(), apply=args.apply, changed=changed, say=say, report=report
        )
        failed = [b["name"] for b in report if b["outcome"] == "failed"]
        errors = [Problem("prune_failed", f"couldn't delete {', '.join(failed)}")] if code else []
        return {"applied": args.apply, "branches": report}, errors

    return output.run_json("branches prune", work)


def _prune(args: argparse.Namespace) -> int:
    from repo_kit import branches

    if args.json:
        return _prune_json(args)
    changed: list[str] = []
    code = branches.run_prune(Path.cwd(), apply=args.apply, changed=changed)
    if args.apply:
        _print_changes(changed)
    return code


def _doctor(args: argparse.Namespace) -> int:
    from repo_kit import doctor

    if not args.json:
        return doctor.run_doctor(Path.cwd())

    def work(
        changed: list[str], say: Callable[[str], None]
    ) -> tuple[dict[str, Any], list[Problem]]:
        found = doctor.run_checks(Path.cwd())
        return doctor.result(found), doctor.failures(found)

    return output.run_json("doctor", work)


def _status(args: argparse.Namespace) -> int:
    from repo_kit import doctor, status

    if not args.json:
        return status.run_status(Path.cwd())

    def work(
        changed: list[str], say: Callable[[str], None]
    ) -> tuple[dict[str, Any], list[Problem]]:
        report = status.load(Path.cwd())
        return status.result(report), doctor.failures(list(report.checks))

    return output.run_json("status", work)


def _fleet_list_json() -> int:
    from repo_kit import fleet
    from repo_kit.config import load_user_config

    try:
        return fleet.run_list(load_user_config(), as_json=True)
    except RkError as exc:
        print(f"rk: {exc}", file=sys.stderr)
        output.emit(output.envelope("fleet list", False, [], None, exc.errors))
        return exc.exit_code


def _fleet_engine(args: argparse.Namespace) -> int | None:
    """`rk fleet upgrade <version>|--latest` when this rk isn't that release: install it once,
    then run the fleet upgrade with the installed rk. None when this rk is the one to use."""
    from repo_kit import engine, files, github

    target = engine.target_version(args.version, args.latest, github.latest_release)
    running = __version__
    if target is None or running in (files.UNRELEASED, target):
        return None
    uv = engine.UvCli()
    if mismatch := engine.path_mismatch(uv):
        print(f"warning: {engine.mismatch_text(*mismatch)}", file=sys.stderr)
    tail = ["fleet", "upgrade", target]
    tail += ["--apply"] if args.apply else []
    for slug in args.repo:
        tail += ["--repo", slug]
    own: list[str] = []
    if args.json:

        def work(
            changed: list[str], say: Callable[[str], None]
        ) -> tuple[dict[str, Any] | None, list[Problem]]:
            outcome = engine.install_and_run(
                target, [*tail, "--json"], cwd=Path.cwd(), changed=changed, uv=uv, capture=True,
                say=say,
            )  # fmt: skip
            doc = outcome.document or {}
            changed.extend(doc.get("changed", []))
            return doc.get("result"), _problems(doc)

        return output.run_json("fleet upgrade", work)
    outcome = engine.install_and_run(
        target, tail, cwd=Path.cwd(), changed=own, uv=uv, capture=False
    )
    _print_changes(own)
    return outcome.code


def _fleet_json(action: str, args: argparse.Namespace) -> int:
    from repo_kit import fleet, git
    from repo_kit.config import load_user_config

    def work(
        changed: list[str], say: Callable[[str], None]
    ) -> tuple[dict[str, Any], list[Problem]]:
        user = load_user_config()
        rows: list[fleet.RepoResult] = []
        if action == "doctor":
            fleet.run_doctor(user, args.repo, say=say, found=rows)
        elif action == "sync":
            fleet.run_sync_check(user, args.repo, say=say, found=rows)
        else:
            fleet.run_upgrade(
                user,
                args.repo,
                apply=args.apply,
                resolve_sha=git.resolve_release_sha,
                say=say,
                found=rows,
            )
            changed.extend(fleet.opened(rows))
        return fleet.run_document(rows)

    return output.run_json(f"fleet {action}", work)


def _fleet(action: str) -> Handler:
    def handler(args: argparse.Namespace) -> int:
        from repo_kit import fleet, git
        from repo_kit.config import load_user_config

        if action == "upgrade":
            delegated = _fleet_engine(args)
            if delegated is not None:
                return delegated
        if action == "list" and args.json:
            return _fleet_list_json()
        if action != "configure" and args.json:
            return _fleet_json(action, args)
        user = load_user_config()
        if action == "list":
            return fleet.run_list(user)
        if action == "doctor":
            return fleet.run_doctor(user, args.repo)
        if action == "sync":
            return fleet.run_sync_check(user, args.repo)
        if action == "configure":
            return fleet.run_configure(
                user, args.repo, dry_run=args.dry_run, replace_key=args.replace_key
            )
        return fleet.run_upgrade(
            user, args.repo, apply=args.apply, resolve_sha=git.resolve_release_sha
        )

    return handler


def _add_fleet(sub: SubParsers) -> None:
    fleet = sub.add_parser(
        "fleet", help="doctor, sync --check, configure and upgrade across every adopting repo"
    )
    fleet_sub = fleet.add_subparsers(dest="fleet_command", required=True, metavar="<command>")
    only = argparse.ArgumentParser(add_help=False)
    only.add_argument(
        "--repo",
        action="append",
        default=[],
        metavar="OWNER/NAME",
        help="only this repo from [fleet.repos] (repeatable)",
    )

    fleet_sub.add_parser(
        "list",
        parents=[JSON_FLAG],
        help="the repos in [fleet.repos] and whether each path is its checkout",
    ).set_defaults(handler=_fleet("list"))
    fleet_sub.add_parser(
        "doctor", parents=[only, JSON_FLAG], help="rk doctor in each repo (read-only)"
    ).set_defaults(handler=_fleet("doctor"))
    sync = fleet_sub.add_parser(
        "sync", parents=[only, JSON_FLAG], help="rk sync --check in each repo (read-only)"
    )
    sync.add_argument(
        "--check", action="store_true", required=True, help="the only mode: write nothing"
    )
    sync.set_defaults(handler=_fleet("sync"))
    configure = fleet_sub.add_parser(
        "configure", parents=[only], help="rk configure in each repo, asking before each one"
    )
    configure.add_argument("--dry-run", action="store_true", help="report what would change")
    configure.add_argument(
        "--replace-key", action="store_true", help="overwrite the private key secrets if set"
    )
    configure.set_defaults(handler=_fleet("configure"))
    upgrade = fleet_sub.add_parser(
        "upgrade",
        parents=[only, JSON_FLAG],
        help="one rk upgrade PR per repo (a dry run without --apply)",
    )
    upgrade.add_argument("--apply", action="store_true", help="push the branches and open the PRs")
    upgrade.add_argument(
        "version",
        nargs="?",
        help="vX.Y.Z; installs that rk with uv once when it isn't the running one",
    )
    upgrade.add_argument(
        "--latest", action="store_true", help="the newest repo-kit release (asks GitHub)"
    )
    upgrade.set_defaults(handler=_fleet("upgrade"))


def _tasks(action: str) -> Handler:
    def handler(args: argparse.Namespace) -> int:
        from repo_kit import tasks

        cwd = Path.cwd()
        if action == "check":
            return tasks.run_check(cwd, args.json, args.offline, args.merged)
        if action == "list":
            return tasks.run_list(
                cwd, args.json, args.offline, args.status, args.owner, args.phase, args.ready
            )
        if action == "show":
            return tasks.run_show(cwd, args.id, args.json, args.offline)
        if action == "render":
            return tasks.run_render(cwd, args.json, args.check)
        return tasks.run_next(cwd, args.owner, args.json, args.offline)

    return handler


def _add_tasks(sub: SubParsers) -> None:
    from repo_kit.tasks import OWNERS, STATES, STATUSES

    tasks = sub.add_parser(
        "tasks", help="the task file (tasks.toml): check, list, show, next, render"
    )
    tasks_sub = tasks.add_subparsers(dest="tasks_command", required=True, metavar="<command>")
    offline = argparse.ArgumentParser(add_help=False)
    offline.add_argument(
        "--offline", action="store_true", help="don't ask GitHub: PR-based states show `?`"
    )

    check = tasks_sub.add_parser(
        "check", parents=[JSON_FLAG, offline], help="validate the task file (read-only)"
    )
    check.add_argument(
        "--merged",
        action="store_true",
        help="instead, list the open tasks whose PR has merged (the lead marks them done)",
    )
    check.set_defaults(handler=_tasks("check"))

    listing = tasks_sub.add_parser(
        "list", parents=[JSON_FLAG, offline], help="every task with its derived state"
    )
    listing.add_argument(
        "--status",
        choices=sorted({*STATUSES, *STATES}),
        help="only tasks with this stored status or derived state",
    )
    listing.add_argument("--owner", choices=OWNERS, help="only this owner (`lead` includes `any`)")
    listing.add_argument("--phase", metavar="KEY", help="only this phase")
    listing.add_argument("--ready", action="store_true", help="only ready tasks")
    listing.set_defaults(handler=_tasks("list"))

    show = tasks_sub.add_parser(
        "show", parents=[JSON_FLAG, offline], help="one task, its dependencies and its state"
    )
    show.add_argument("id", help="the task's id")
    show.set_defaults(handler=_tasks("show"))

    nxt = tasks_sub.add_parser(
        "next", parents=[JSON_FLAG, offline], help="the one ready task to start next"
    )
    nxt.add_argument(
        "--owner",
        choices=OWNERS,
        default="lead",
        help="who can take it (default lead, which includes `any`)",
    )
    nxt.set_defaults(handler=_tasks("next"))

    render = tasks_sub.add_parser(
        "render",
        parents=[JSON_FLAG],
        help="write the tasks block of [tasks].render (such as TODO.md) from the task file",
    )
    render.add_argument(
        "--check", action="store_true", help="write nothing: show the diff and exit 1 if it differs"
    )
    render.set_defaults(handler=_tasks("render"))


def _add_worktree(sub: SubParsers) -> None:
    wt = sub.add_parser("wt", help="one branch = one worktree = one Claude session")
    wt_sub = wt.add_subparsers(dest="wt_command", required=True, metavar="<command>")

    start = wt_sub.add_parser(
        "start", parents=[JSON_FLAG], help="create a branch and its worktree, then set it up"
    )
    start.add_argument(
        "branch", nargs="?", help="branch name, as <type>/<description> (or use --task)"
    )
    start.add_argument(
        "--task",
        metavar="ID",
        help="start this task from the task file, as <type>/<id>, if it is ready (no branch)",
    )
    start.add_argument(
        "--from",
        dest="from_branch",
        metavar="BRANCH",
        help="branch off this instead of the profile's default base",
    )
    start.add_argument(
        "--link",
        action="append",
        default=[],
        metavar="PKG=BRANCH",
        help="use a local worktree of a GTH package (repeatable)",
    )
    start.add_argument("--no-setup", action="store_true", help="skip [worktree].setup")
    start.add_argument(
        "--if-missing",
        action="store_true",
        help="if this branch's worktree already exists, return it instead of refusing",
    )
    run_start = _wt_handler("start")

    def start_handler(args: argparse.Namespace) -> int:
        if bool(args.task) == bool(args.branch):
            start.error("give either a branch or --task <id>, not both and not neither")
        return run_start(args)

    start.set_defaults(handler=start_handler)

    sync = wt_sub.add_parser(
        "sync", parents=[JSON_FLAG], help="merge the remote branch and its PR base, check, push"
    )
    sync.add_argument("branch", nargs="?", help="defaults to the current worktree's branch")
    sync.set_defaults(handler=_wt_handler("sync"))

    publish = wt_sub.add_parser(
        "publish",
        parents=[JSON_FLAG],
        help="wt sync, publishing through the GitHub API (signed as the App in GH_TOKEN)",
    )
    publish.add_argument("branch", nargs="?", help="defaults to the current worktree's branch")
    publish.set_defaults(handler=_wt_handler("publish"))

    done = wt_sub.add_parser(
        "done", parents=[JSON_FLAG], help="remove a finished worktree and its branch"
    )
    done.add_argument("branch", nargs="?", help="defaults to the current worktree's branch")
    done.add_argument(
        "--allow-unmerged", action="store_true", help="allow a PR that isn't merged or closed"
    )
    done.add_argument(
        "--discard-changes", action="store_true", help="allow uncommitted changes, which are lost"
    )
    done.add_argument(
        "--delete-unpushed", action="store_true", help="allow unpushed commits, which are lost"
    )
    done.set_defaults(handler=_wt_handler("done"))

    listing = wt_sub.add_parser(
        "list",
        parents=[JSON_FLAG],
        help="list this repo's worktrees, their PRs and any unsaved work (read-only)",
    )
    listing.set_defaults(handler=_wt_handler("list"))


def _add_pr_side(sub: SubParsers) -> None:
    update = sub.add_parser("update-prs", help="merge each ready PR's base into it (run by CI)")
    update.add_argument("--dry-run", action="store_true", help="report what would happen")
    update.set_defaults(handler=_update_prs)

    commit = sub.add_parser(
        "commit",
        parents=[JSON_FLAG],
        help="commit a message given as data, checked by the commit rule (never pushes)",
    )
    source = commit.add_mutually_exclusive_group(required=True)
    source.add_argument("--message-file", metavar="FILE", help="the message, stored byte for byte")
    source.add_argument(
        "--message",
        choices=["-"],
        help="`-`: read the message from stdin, stored byte for byte",
    )
    commit.add_argument(
        "--path",
        action="append",
        default=[],
        metavar="P",
        help="stage this path first, as a literal pathspec (repeatable)",
    )
    commit.set_defaults(handler=_commit)

    check = sub.add_parser("check", help="commit and PR title rules (used by pr-checks)")
    check_sub = check.add_subparsers(dest="check_command", required=True, metavar="<command>")
    commits = check_sub.add_parser(
        "commits", parents=[JSON_FLAG], help="check every non-merge commit in a range"
    )
    commits.add_argument("range", help="revision range, such as origin/dev..HEAD")
    commits.set_defaults(handler=_check("commits"))
    msg = check_sub.add_parser(
        "commit-msg", parents=[JSON_FLAG], help="check one message file (commit-msg hook)"
    )
    msg.add_argument("file")
    msg.set_defaults(handler=_check("commit-msg"))
    pre = check_sub.add_parser(
        "pre-commit",
        parents=[JSON_FLAG],
        help="check the staged task file against its render (pre-commit hook)",
    )
    pre.set_defaults(handler=_check("pre-commit"))
    title = check_sub.add_parser(
        "pr-title", parents=[JSON_FLAG], help="check a PR title against [checks].pr_title"
    )
    title.add_argument("title")
    title.add_argument(
        "--author", help="the PR author's login, from the event; Dependabot's PRs are exempt"
    )
    title.set_defaults(handler=_check("pr-title"))
    zizmor = check_sub.add_parser(
        "zizmor-reasons",
        parents=[JSON_FLAG],
        help="check zizmor suppressions give a reason and no audit is disabled",
    )
    zizmor.set_defaults(handler=_check("zizmor-reasons"))


def _add_setup_side(sub: SubParsers) -> None:
    sync = sub.add_parser(
        "sync", parents=[JSON_FLAG], help="render managed files and blocks into this repo"
    )
    mode = sync.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="write nothing; fail if anything differs from the pinned version",
    )
    mode.add_argument(
        "--adopt",
        action="store_true",
        help="take over existing files after showing each difference",
    )
    sync.set_defaults(handler=_sync)

    github = sub.add_parser(
        "github", parents=[JSON_FLAG], help="rulesets and repo settings (`diff` by default)"
    )
    github.set_defaults(handler=_github(False))
    gh_sub = github.add_subparsers(dest="github_command", metavar="<command>")
    gh_sub.add_parser(
        "diff", parents=[JSON_FLAG], help="live GitHub state vs config (read-only)"
    ).set_defaults(handler=_github(False))
    gh_sub.add_parser("apply", help="apply after showing the diff and asking").set_defaults(
        handler=_github(True)
    )

    branches = sub.add_parser("branches", help="branch housekeeping")
    br_sub = branches.add_subparsers(dest="branches_command", required=True, metavar="<command>")
    prune = br_sub.add_parser(
        "prune", parents=[JSON_FLAG], help="list (or delete) branches whose PR is merged"
    )
    prune.add_argument("--apply", action="store_true", help="delete instead of listing")
    prune.set_defaults(handler=_prune)

    install = sub.add_parser(
        "install", help="seed .repo-kit.toml, sync, add the plugin, create the base branch"
    )
    install.add_argument("--profile", default="dev-main", choices=PROFILES, help=PROFILE_HELP)
    install.add_argument(
        "--hooks", action="store_true", help="also install the commit-msg and pre-commit hooks"
    )
    install.set_defaults(handler=_install)

    configure = sub.add_parser(
        "configure",
        help="enrol this repo for gth-pr-bot and gth-release-bot: labels, Client IDs and keys",
    )
    configure.add_argument("--dry-run", action="store_true", help="report what would change")
    configure.add_argument(
        "--replace-key", action="store_true", help="overwrite the private key secrets if set"
    )
    configure.set_defaults(handler=_configure)

    secrets = sub.add_parser("secrets", help="the Apps' credentials, in a sops + age file")
    sec_sub = secrets.add_subparsers(dest="secrets_command", required=True, metavar="<command>")
    init = sec_sub.add_parser(
        "init",
        help="set this machine up: age key, user config entry, credentials file (safe to re-run)",
    )
    init.add_argument(
        "--file",
        metavar="PATH",
        help="where the shared credentials file goes (default: ~/OneDrive/repo-kit/"
        "secrets.sops.json, or the home folder without OneDrive)",
    )
    init.set_defaults(handler=_secrets("init"))
    set_app = sec_sub.add_parser("set-app", help="store an App's Client ID and private key")
    set_app.add_argument("app", choices=["pr-bot", "release-bot"])
    set_app.add_argument("--client-id", required=True, help="the App's Client ID (Iv23…)")
    set_app.add_argument("--pem", required=True, metavar="PATH", help="the App's downloaded .pem")
    set_app.set_defaults(handler=_secrets("set-app"))
    rotate = sec_sub.add_parser(
        "rotate", help="store a new private key for an App and list the repos to update"
    )
    rotate.add_argument("app", choices=["pr-bot", "release-bot"])
    rotate.add_argument("--pem", required=True, metavar="PATH", help="the new downloaded .pem")
    rotate.set_defaults(handler=_secrets("rotate"))
    add = sec_sub.add_parser(
        "add-recipient", help="let another machine's age key decrypt the credentials file"
    )
    add.add_argument("recipient", metavar="AGE_PUBLIC_KEY", help="age1…, from `rk secrets init`")
    add.add_argument("--label", help="a name for the machine, shown by `rk secrets recipients`")
    add.set_defaults(handler=_secrets("add-recipient"))
    sec_sub.add_parser(
        "recipients", help="list the age keys (machines) that can decrypt the credentials file"
    ).set_defaults(handler=_secrets("recipients"))
    remove = sec_sub.add_parser(
        "remove-recipient", help="stop an age key decrypting the file, and re-encrypt it"
    )
    remove.add_argument("recipient", metavar="AGE_PUBLIC_KEY_OR_LABEL")
    remove.add_argument(
        "--include-self", action="store_true", help="allow removing this machine's own key"
    )
    remove.set_defaults(handler=_secrets("remove-recipient"))
    sec_sub.add_parser(
        "show", help="list each App's Client ID and whether its key is present (never the key)"
    ).set_defaults(handler=_secrets("show"))

    new = sub.add_parser(
        "new",
        parents=[JSON_FLAG],
        help="create a GitHub repo from a starter and bootstrap it",
    )
    new.add_argument("name", help="the repo name: lowercase letters, digits and hyphens")
    new.add_argument("--starter", required=True, help="python-lib or python-service")
    new.add_argument("--owner", help="the account or org to create it under (default: you)")
    new.add_argument("--public", action="store_true", help="create it public (default: private)")
    new.add_argument("--into", help="the folder to create the checkout in (default: here)")
    new.set_defaults(handler=_new)

    bootstrap = sub.add_parser("bootstrap", help="install + configure + doctor")
    bootstrap.add_argument("--profile", default="dev-main", choices=PROFILES, help=PROFILE_HELP)
    bootstrap.set_defaults(handler=_bootstrap)

    upgrade = sub.add_parser(
        "upgrade",
        parents=[JSON_FLAG],
        help="move the version pin to this rk's release and re-render",
    )
    upgrade.add_argument(
        "version",
        nargs="?",
        help="vX.Y.Z; installs that rk with uv when it isn't the running one. Defaults to this rk",
    )
    upgrade.add_argument(
        "--latest", action="store_true", help="the newest repo-kit release (asks GitHub)"
    )
    upgrade.set_defaults(handler=_upgrade)

    doctor = sub.add_parser("doctor", parents=[JSON_FLAG], help="read-only health check")
    doctor.set_defaults(handler=_doctor)

    status = sub.add_parser(
        "status",
        parents=[JSON_FLAG],
        help="worktrees and PRs, doctor's result and the pin, in one read-only summary",
    )
    status.set_defaults(handler=_status)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rk",
        description="repo-kit: worktree sessions, PRs that stay current, shared repo setup.",
    )
    parser.add_argument("--version", action="version", version=f"rk {__version__}")
    parser.add_argument(
        "--unattended",
        action="store_true",
        help="never prompt, and refuse what needs a person (also RK_UNATTENDED=1)",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")
    _add_worktree(sub)
    _add_pr_side(sub)
    _add_setup_side(sub)
    _add_fleet(sub)
    _add_tasks(sub)
    _add_memory(sub)
    return parser


def _memory(action: str) -> Handler:
    def handler(args: argparse.Namespace) -> int:
        from repo_kit import memory

        if action == "show":
            return memory.run_show(Path.cwd(), args.repo, args.plugin_root, args.json, args.hook)
        return memory.run_check(args.plugin_root, args.json, not args.no_local)

    return handler


def _add_memory(sub: SubParsers) -> None:
    mem = sub.add_parser("memory", help="layered memory for Claude sessions (docs/memory.md)")
    mem_sub = mem.add_subparsers(dest="memory_command", required=True, metavar="<command>")
    root = argparse.ArgumentParser(add_help=False)
    root.add_argument(
        "--plugin-root",
        type=Path,
        metavar="DIR",
        help="the plugin's folder, holding memory/ (default $CLAUDE_PLUGIN_ROOT)",
    )

    show = mem_sub.add_parser(
        "show", parents=[JSON_FLAG, root], help="print what a session here gets (read-only)"
    )
    show.add_argument("--repo", metavar="OWNER/NAME", help="this repo's layer instead of origin's")
    show.add_argument(
        "--hook",
        action="store_true",
        help="SessionStart hook: read the hook JSON on stdin, print plain text, never fail",
    )
    show.set_defaults(handler=_memory("show"))

    check = mem_sub.add_parser(
        "check", parents=[JSON_FLAG, root], help="every layer against its budget (read-only)"
    )
    check.add_argument("--no-local", action="store_true", help="only the plugin's layers (for CI)")
    check.set_defaults(handler=_memory("check"))


def main(argv: Sequence[str] | None = None) -> int:
    output.tolerate_unencodable()
    args = build_parser().parse_args(argv)
    unattended.set_flag(args.unattended)
    try:
        if unattended.enabled():
            unattended.prevent_prompts()
            unattended.guard(args)
    except RkError as exc:
        print(f"rk: {exc}", file=sys.stderr)
        if getattr(args, "json", False):
            command = unattended.command_name(args)
            output.emit(output.envelope(command, False, [], None, exc.errors))
        return exc.exit_code
    try:
        handler: Handler = args.handler
        return handler(args)
    except RkError as exc:
        print(f"rk: {exc}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
