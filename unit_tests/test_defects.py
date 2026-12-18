"""Unit tests for the known-defect symptom."""

from types import SimpleNamespace

import pytest

from podiumd_tests.defects import ENVIRONMENT_ISSUES
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import expect_environment_issue
from podiumd_tests.defects import symptom
from podiumd_tests.wait import WaitTimeoutError


def _fail(error: Exception) -> None:
    with symptom():
        raise error


def test_a_failed_check_in_the_block_is_the_symptom():
    with pytest.raises(DefectSymptomError, match="stays nog_niet"):
        _fail(WaitTimeoutError("stays nog_niet"))


def test_other_errors_pass_through():
    with pytest.raises(KeyError):
        _fail(KeyError("url"))


def test_a_passing_block_raises_nothing():
    with symptom():
        checked = True
    assert checked


@pytest.mark.parametrize(
    ("listed", "expected"),
    [("open-inwoner-13, kiss-1", [(False, "[open-inwoner-13] theme")]), ("kiss-1", []), ("", [])],
)
def test_an_environment_issue_xfails_only_where_the_profile_lists_it(env_factory, profile_factory, listed, expected):
    markers = []
    request = SimpleNamespace(applymarker=markers.append)
    env = env_factory(profile_factory(settings={ENVIRONMENT_ISSUES: listed}))
    expect_environment_issue(request, env, "open-inwoner-13", "theme")  # pyright: ignore[reportArgumentType]
    assert [(marker.kwargs["strict"], marker.kwargs["reason"]) for marker in markers] == expected
