"""Typed provider error taxonomy (contracts/errors.md).

Business-layer verbs (providers/*.py, core templates) raise these instead of
calling sys.exit or raising bare RuntimeError. There is exactly one
translation boundary from exception to process exit code: the CLI factory's
``provider_command`` wrapper (cli/providers/factory.py). Non-CLI consumers
(the web service) catch ``ProviderError`` directly.
"""

from __future__ import annotations


class ProviderError(Exception):
    """Base class for all provider-layer failures.

    ``exit_code`` is the process exit code the CLI translation boundary
    should use when this error escapes a command callback.
    """

    exit_code = 1

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        return self.message


class MissingDependencyError(ProviderError):
    """An optional provider SDK (boto3, hcloud, ...) is not installed."""


class PreconditionError(ProviderError):
    """Invalid input, entry not found, wrong state, or an unknown provider type."""


class OperationFailedError(ProviderError):
    """A subprocess/playbook/API call failed; message carries the underlying detail."""


class UserAbortedError(ProviderError):
    """The user declined a confirmation prompt."""

    exit_code = 3


class OperationInterruptedError(ProviderError):
    """Ctrl-C or SIGTERM stopped the operation (an Ansible play, say).

    Exits 130 (128 + SIGINT), as the bare ``sys.exit(130)`` it replaces did,
    while letting ``--json`` callers get their error document.
    """

    exit_code = 130


class UnknownHostError(PreconditionError):
    """No registered host matches the name given; the message lists the ones that do."""


class LocalRsyncError(PreconditionError):
    """``remo cp``: this machine's rsync is missing or cannot be used safely.

    Raised before any host is contacted; the message names the remedy.
    """


class MoveInterruptedError(OperationFailedError):
    """A project move stopped part-way (spec 041).

    ``stage`` is where it stopped; the message says what is on which host
    and how to finish (re-run the same command) or roll back.
    """

    def __init__(self, stage: str, message: str) -> None:
        super().__init__(message)
        self.stage = stage


class MoveVerificationError(MoveInterruptedError):
    """The destination copy of a moved project did not match the source.

    The staging copy is discarded and the source is left in place.
    """


class UnknownTargetError(PreconditionError):
    """``remo home``: the identifier was not issued by this Home process (spec 042)."""


class TargetChangedError(PreconditionError):
    """``remo home``: the registry entry, project or host identity behind a row changed (spec 042)."""


class ConsentRequiredError(PreconditionError):
    """``remo home``: starting a stopped billable host needs the person's confirmation.

    ``cost_notice`` is the provider's notice, shown in the page before anything starts.
    """

    def __init__(self, message: str, cost_notice: str = "") -> None:
        super().__init__(message)
        self.cost_notice = cost_notice


class AnsibleCollectionsError(OperationFailedError):
    """Installing the Ansible Galaxy collections a playbook needs failed.

    Raised before any playbook runs (spec 043 T023), so ``--json`` callers get
    their error document instead of a bare process exit. ``requirements_file``
    is the ``requirements.yml`` that could not be installed.
    """

    def __init__(self, message: str, requirements_file: str) -> None:
        super().__init__(message)
        self.requirements_file = requirements_file


class PrerequisiteInstallError(OperationFailedError):
    """``remo local``: the package-manager command the person agreed to failed (spec 043).

    ``command`` is the argument list that ran and ``exit_status`` its status
    (127 when the program was not found). Nothing was registered.
    """

    def __init__(self, message: str, command: list[str], exit_status: int) -> None:
        super().__init__(message)
        self.command = list(command)
        self.exit_status = exit_status
