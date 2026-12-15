"""The bootstrap record: a ConfigMap in the environment that says who bootstrapped it, when and with which steps."""

from __future__ import annotations

import dataclasses
import hashlib
import json

from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.config import REPO_ROOT
from podiumd_tests.credential_store import MANAGED_BY
from podiumd_tests.results import now_iso
from podiumd_tests.results import suite_commit

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from podiumd_tests.bootstrap.runner import Outcome
    from podiumd_tests.kube import Kube

NAME = "podiumd-tests-bootstrap"
IN_PLACE = frozenset(("created", "present"))
GONE = frozenset(("removed", "absent"))


def read(kube: Kube) -> dict[str, str]:
    """Return the record's fields (at, by, suite, steps); empty where no bootstrap left one."""
    found = kube.get_optional("configmap", NAME) or {}
    return cast("dict[str, str]", found.get("data") or {})


def fingerprint(step: object) -> str:
    """Return a hash of the step's definition: its fields, with functions by name; code and comments do not count."""
    text = json.dumps(step, default=_plain, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _plain(value: object) -> object:
    """Return what json.dumps can encode for a value it cannot."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: getattr(value, field.name) for field in dataclasses.fields(value)}
    if isinstance(value, (set, frozenset)):
        return sorted(map(repr, cast("frozenset[object]", value)))
    if callable(value):
        return f"{getattr(value, '__module__', '')}.{getattr(value, '__qualname__', '')}"
    return repr(value)


def _fingerprints(fields: Mapping[str, str]) -> dict[str, str]:
    return json.loads(fields.get("fingerprints") or "{}")


def outdated(kube: Kube, current: Mapping[str, str]) -> set[str]:
    """Return the steps whose recorded fingerprint differs from current; a step recorded without one is not."""
    recorded = _fingerprints(read(kube))
    return {name for name, value in current.items() if recorded.get(name, value) != value}


def update(kube: Kube, outcomes: Sequence[Outcome], who: str, current: Mapping[str, str]) -> None:
    """Record the steps a bootstrap put in place or an unbootstrap removed, with the fingerprints of those in place.

    No steps left removes the record.
    """
    fields = read(kube)
    steps = set(fields.get("steps", "").split())
    steps |= {outcome.step for outcome in outcomes if outcome.action in IN_PLACE}
    steps -= {outcome.step for outcome in outcomes if outcome.action in GONE}
    if not steps:
        kube.delete("configmap", NAME)
        return
    prints = _fingerprints(fields)
    prints |= {outcome.step: current[outcome.step] for outcome in outcomes if outcome.action in IN_PLACE}
    prints = {name: value for name, value in prints.items() if name in steps}
    names = " ".join(sorted(steps))
    fields = {
        "at": now_iso(),
        "by": who,
        "suite": suite_commit(REPO_ROOT),
        "steps": names,
        "fingerprints": json.dumps(prints, sort_keys=True),
    }
    metadata = {"name": NAME, "namespace": kube.namespace, "labels": MANAGED_BY}
    kube.apply({"apiVersion": "v1", "kind": "ConfigMap", "metadata": metadata, "data": fields})


def describe(kube: Kube) -> str:
    """One line for people: when, by whom and with how many steps the environment was last bootstrapped."""
    fields = read(kube)
    if not fields:
        return f"no bootstrap record (ConfigMap {NAME})"
    count = len(fields.get("steps", "").split())
    when, who, suite = (fields.get(name) for name in ("at", "by", "suite"))
    return f"last changed {when} by {who}, suite {suite}, {count} steps recorded"
