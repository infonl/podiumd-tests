"""`kubectl drain` of a node in the background; cleanup uncordons it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from podiumd_tests.process import start_process

if TYPE_CHECKING:
    import subprocess  # nosec B404  # type only

    from podiumd_tests.kube import Kube
    from podiumd_tests.seed.registry import ResourceRegistry

DRAIN_ARGS = ("--ignore-daemonsets", "--delete-emptydir-data")


def start_drain(kube: Kube, registry: ResourceRegistry, node: str, timeout: int) -> subprocess.Popen[str]:
    """Start draining the node; the registry uncordons it at cleanup."""
    registry.add(f"uncordon {node}", lambda: kube.run("uncordon", node))
    return start_process(kube.command("drain", node, *DRAIN_ARGS, f"--timeout={timeout}s"))


def finish_drain(kube: Kube, node: str, process: subprocess.Popen[str], timeout: int) -> None:
    """Wait for the drain, then uncordon the node; AssertionError when `kubectl drain` failed."""
    out, _ = process.communicate(timeout=timeout + 60)
    if process.returncode != 0:
        msg = f"kubectl drain {node} failed: {out[-2000:]}"
        raise AssertionError(msg)
    kube.run("uncordon", node)
