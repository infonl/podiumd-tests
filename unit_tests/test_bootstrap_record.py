"""Unit tests for the bootstrap record."""

import json

from podiumd_tests.bootstrap import record
from podiumd_tests.bootstrap.runner import Outcome
from podiumd_tests.kube import Kube

WHO = "podiumd-tests kees@laptop pid 1 bootstrap e (pipeline-148 run 7)"


def stored(steps):
    return json.dumps({"data": {"at": "2026-12-01T10:00:00+00:00", "by": WHO, "suite": "abc1234", "steps": steps}})


def test_a_bootstrap_adds_its_steps_to_the_record_and_an_unbootstrap_takes_them_out(fake_runner):
    kube = Kube("ctx", "podiumd", fake_runner)
    fake_runner.answers = {"get configmap": (0, stored("a b")), "apply": (0, ""), "delete": (0, "")}
    outcomes = [Outcome("c", "created"), Outcome("b", "present"), Outcome("d", "failed"), Outcome("a", "removed")]
    record.update(kube, outcomes, WHO)
    written = json.loads(next(stdin for stdin in fake_runner.stdins if stdin))
    assert (written["metadata"]["name"], written["data"]["steps"], written["data"]["by"]) == (record.NAME, "b c", WHO)
    record.update(kube, [Outcome("a", "removed"), Outcome("b", "absent")], WHO)
    assert fake_runner.calls[-1][-3:] == ["configmap", record.NAME, "--ignore-not-found"]


def test_the_record_is_described_in_one_line(fake_runner):
    kube = Kube("ctx", "podiumd", fake_runner)
    fake_runner.answers = {"get configmap": (0, stored("a b"))}
    assert record.describe(kube) == f"last changed 2026-12-01T10:00:00+00:00 by {WHO}, suite abc1234, 2 steps recorded"
    fake_runner.answers = {"get configmap": (0, "")}
    assert record.describe(kube) == "no bootstrap record (ConfigMap podiumd-tests-bootstrap)"
