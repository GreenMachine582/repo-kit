"""The one exception type rk shows to people.

Raise `RkError` (or a subclass) for a refusal or a failure the user can act on. `cli.main` prints
its message to stderr and exits `exit_code` (1 for a refusal, 3 for an `EnvironmentProblem`);
anything else is a bug and keeps its traceback. With `--json` the same error becomes an `rk/1`
document (see docs/api.md): `code` is the stable name, `override` the flag that would allow it.
"""

from __future__ import annotations

from dataclasses import dataclass

REFUSED = "refused"
ENVIRONMENT = "environment"


@dataclass(frozen=True)
class Problem:
    """One reason for a refusal, as the `errors` entries of an `rk/1` document."""

    code: str
    message: str
    override: str | None = None


class RkError(Exception):
    """A refusal or failure with a message meant for the user."""

    exit_code = 1

    def __init__(
        self,
        message: str = "",
        *,
        code: str = REFUSED,
        override: str | None = None,
        problems: list[Problem] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.override = override
        self.problems = problems

    @property
    def errors(self) -> list[Problem]:
        """Every reason this error stands for: the collected `problems`, or just this one."""
        return self.problems or [Problem(self.code, str(self), self.override)]


class EnvironmentProblem(RkError):
    """The machine, not the request, is the trouble: git or gh missing, the network down."""

    exit_code = 3

    def __init__(self, message: str = "", *, code: str = ENVIRONMENT, override: str | None = None):
        super().__init__(message, code=code, override=override)
