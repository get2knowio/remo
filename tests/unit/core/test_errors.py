from __future__ import annotations

import pytest

from remo_cli.core.errors import (
    MissingDependencyError,
    OperationFailedError,
    PreconditionError,
    ProviderError,
    UserAbortedError,
)


@pytest.mark.parametrize(
    ("error_cls", "expected_exit_code"),
    [
        (ProviderError, 1),
        (MissingDependencyError, 1),
        (PreconditionError, 1),
        (OperationFailedError, 1),
        (UserAbortedError, 3),
    ],
)
def test_exit_codes(error_cls: type[ProviderError], expected_exit_code: int) -> None:
    assert error_cls("boom").exit_code == expected_exit_code


@pytest.mark.parametrize(
    "error_cls",
    [MissingDependencyError, PreconditionError, OperationFailedError, UserAbortedError],
)
def test_subclasses_of_provider_error(error_cls: type[ProviderError]) -> None:
    assert issubclass(error_cls, ProviderError)


def test_message_preserved_and_str() -> None:
    err = ProviderError("something failed")
    assert err.message == "something failed"
    assert str(err) == "something failed"


def test_carries_underlying_detail() -> None:
    err = OperationFailedError("playbook failed (rc=4)")
    assert "rc=4" in str(err)


def test_move_errors_carry_their_stage_and_exit_1() -> None:
    from remo_cli.core.errors import MoveInterruptedError, MoveVerificationError

    err = MoveInterruptedError("copied", "stopped after the copy")
    assert err.stage == "copied" and str(err) == "stopped after the copy"
    assert err.exit_code == 1
    assert isinstance(err, OperationFailedError)
    verify = MoveVerificationError("verified", "differs")
    assert isinstance(verify, MoveInterruptedError) and verify.exit_code == 1


def test_home_errors_are_precondition_errors_with_exit_code_1() -> None:
    from remo_cli.core.errors import ConsentRequiredError, TargetChangedError, UnknownTargetError

    for cls in (UnknownTargetError, TargetChangedError, ConsentRequiredError):
        err = cls("nope")
        assert isinstance(err, PreconditionError)
        assert err.exit_code == 1
        assert str(err) == "nope"


def test_consent_required_carries_the_cost_notice() -> None:
    from remo_cli.core.errors import ConsentRequiredError

    assert ConsentRequiredError("start?", cost_notice="costs money").cost_notice == "costs money"
    assert ConsentRequiredError("start?").cost_notice == ""


def test_prerequisite_install_error_carries_the_command_and_status() -> None:
    from remo_cli.core.errors import PrerequisiteInstallError

    err = PrerequisiteInstallError("the install command failed", ["brew", "install", "fzf"], 1)
    assert isinstance(err, OperationFailedError)
    assert err.exit_code == 1
    assert err.command == ["brew", "install", "fzf"] and err.exit_status == 1
    assert str(err) == "the install command failed"
