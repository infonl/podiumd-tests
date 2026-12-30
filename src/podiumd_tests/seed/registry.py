"""Cleanup of created resources.

Factories register a deleter for everything they create. On teardown the
registry deletes in reverse order (LIFO), also when the test failed, and
reports every deleter that failed instead of stopping at the first one.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from itertools import groupby
from typing import TYPE_CHECKING

from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.django_snippets import try_snippets

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Generator
    from collections.abc import Sequence

    from podiumd_tests.kube import Kube


@dataclass(frozen=True)
class _Snippet:
    kube: Kube
    deployment: str
    name: str
    params: dict[str, object]


@dataclass(frozen=True)
class _Entry:
    description: str
    delete: Callable[[], object]
    snippet: _Snippet | None = None


class CleanupError(Exception):
    """One or more deleters failed; the message lists them all."""


class ResourceRegistry:
    """Created resources of one test, with their deleters."""

    def __init__(self, run_tag: str, *, keep: bool = False) -> None:
        self.run_tag: str = run_tag
        self.keep: bool = keep
        self._entries: list[_Entry] = []

    def __len__(self) -> int:
        return len(self._entries)

    def tagged(self, name: str) -> str:
        """Return a name carrying the run tag, so sweep can find leftovers."""
        return f"{self.run_tag}-{name}"

    def add(self, description: str, delete: Callable[[], object]) -> None:
        """Register a deleter for a created resource."""
        self._entries.append(_Entry(description, delete))

    def add_snippet(self, description: str, kube: Kube, deployment: str, name: str, params: dict[str, object]) -> None:
        """Register a snippet as deleter; cleanup runs consecutive snippets of one deployment in one Django shell.

        The snippet must be safe to run twice: when the shell fails, cleanup runs each snippet of it again.
        """
        snippet = _Snippet(kube, deployment, name, params)
        self._entries.append(_Entry(description, lambda: run_snippet(kube, deployment, name, params), snippet))

    def cleanup(self) -> list[str]:
        """Delete everything; return the descriptions kept (with keep=True) or raise CleanupError."""
        entries = self._entries
        self._entries = []
        if self.keep:
            return [entry.description for entry in entries]
        errors: list[str] = []
        for _, group in groupby(reversed(entries), _batch_key):
            errors.extend(_delete_batch(list(group)))
        if errors:
            msg = f"cleanup failed for: {'; '.join(errors)}"
            raise CleanupError(msg)
        return []


def _batch_key(entry: _Entry) -> object:
    """Snippets of one deployment share a key; any other entry has its own."""
    return (id(entry.snippet.kube), entry.snippet.deployment) if entry.snippet else id(entry)


def _delete_batch(entries: list[_Entry]) -> list[str]:
    """Delete the entries, in one Django shell when they are snippets of one deployment; the errors."""
    if len(entries) > 1 and _run_batch(entries):
        return []
    errors: list[str] = []
    for entry in entries:
        try:
            entry.delete()
        except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught  # collect all, report together
            errors.append(f"{entry.description}: {type(exc).__name__}: {exc}")
    return errors


def _run_batch(entries: Sequence[_Entry]) -> bool:  # noqa: FNE005  # runs the snippets
    """Run the entries' snippets in one Django shell; False when that failed, to run each and report which one."""
    snippets = [entry.snippet for entry in entries if entry.snippet]
    calls = [(snippet.name, snippet.params) for snippet in snippets]
    return try_snippets(snippets[0].kube, snippets[0].deployment, calls) is not None


@contextmanager
def own_registry(run_tag: str, *, keep: bool) -> Generator[ResourceRegistry]:
    """Yield a registry for a module-scoped fixture; its cleanup runs on exit, also on failure."""
    registry = ResourceRegistry(run_tag, keep=keep)
    try:
        yield registry
    finally:
        registry.cleanup()
