"""Unit tests for the node drain helpers."""

import subprocess

import pytest

from podiumd_tests import drain
from podiumd_tests.kube import Kube
from podiumd_tests.seed.registry import ResourceRegistry


def finished(code: int, out: str = "") -> subprocess.Popen[str]:
    script = 'printf "%s" "$1"; exit "$2"'
    return subprocess.Popen(["sh", "-c", script, "sh", out, str(code)], stdout=subprocess.PIPE, text=True)


def test_start_drain_registers_the_uncordon(monkeypatch, fake_runner):
    fake_runner.answers["uncordon"] = (0, "")
    started = []
    monkeypatch.setattr(drain, "start_process", lambda args: started.append(args) or finished(0))
    kube, registry = Kube("ctx", "podiumd", fake_runner), ResourceRegistry("ptest-abc123")
    drain.start_drain(kube, registry, "n1", 300)
    assert started[0][-5:] == ["drain", "n1", "--ignore-daemonsets", "--delete-emptydir-data", "--timeout=300s"]
    registry.cleanup()
    assert fake_runner.calls[-1][-2:] == ["uncordon", "n1"]


def test_finish_drain_uncordons_or_names_the_failure(fake_runner):
    fake_runner.answers["uncordon"] = (0, "")
    kube = Kube("ctx", "podiumd", fake_runner)
    drain.finish_drain(kube, "n1", finished(0), 10)
    assert fake_runner.calls[-1][-2:] == ["uncordon", "n1"]
    with pytest.raises(AssertionError, match="cannot evict pod"):
        drain.finish_drain(kube, "n2", finished(1, "error: cannot evict pod"), 10)
    assert fake_runner.calls[-1][-2:] == ["uncordon", "n1"]
