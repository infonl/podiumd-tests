"""The failure a known defect causes, apart from the test's other failures.

Every check error of the suite (UnexpectedStatusError, WaitTimeoutError) is an AssertionError, so an xfail with
raises=AssertionError also hides a broken setup; raises=DefectSymptomError hides only the checks in a `symptom()` block.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Generator

    from podiumd_tests.environment import Environment

# Profile setting: the known issues (ids) of an environment's own content, such as its theme or its forms.
ENVIRONMENT_ISSUES = "environment_issues"


class DefectSymptomError(AssertionError):
    """A check in a symptom() block failed."""


@contextmanager
def symptom() -> Generator[None]:
    """Raise an AssertionError of the block as DefectSymptomError."""
    try:
        yield
    except DefectSymptomError:
        raise
    except AssertionError as error:
        raise DefectSymptomError(str(error)) from error


def expect_environment_issue(request: pytest.FixtureRequest, env: Environment, issue: str, reason: str) -> None:
    """Mark the test a non-strict xfail of the symptom where the profile lists the issue in environment_issues.

    Non-strict: the environment's owner fixes its content without a suite change.
    """
    if issue in env.profile.setting_list(ENVIRONMENT_ISSUES):
        request.applymarker(pytest.mark.xfail(strict=False, raises=DefectSymptomError, reason=f"[{issue}] {reason}"))
