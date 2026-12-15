"""podiumd-tests' records in ConfigMaps of the environment, one JSON value per key; later runs elsewhere see them."""

from __future__ import annotations

import json

from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.credential_store import MANAGED_BY

if TYPE_CHECKING:
    from collections.abc import Mapping

    from podiumd_tests.kube import Kube

type Entry = dict[str, object]


def read(kube: Kube, name: str) -> dict[str, Entry]:
    """Return the ConfigMap's entries by key; empty when it does not exist."""
    found = kube.get_optional("configmap", name) or {}
    data = cast("dict[str, str]", found.get("data") or {})
    return {key: cast("Entry", json.loads(value)) for key, value in data.items()}


def write(kube: Kube, name: str, data: Mapping[str, Entry | None]) -> None:
    """Set each key to its entry, or remove it for None; creates the ConfigMap when absent.

    A merge patch of only these keys, so writers of other keys at the same time never overwrite each other.
    """
    if kube.get_optional("configmap", name) is None:
        metadata = {"name": name, "namespace": kube.namespace, "labels": MANAGED_BY}
        kube.apply({"apiVersion": "v1", "kind": "ConfigMap", "metadata": metadata})
    patch = {key: entry and json.dumps(entry) for key, entry in data.items()}
    kube.run("patch", "configmap", name, "--type", "merge", "--patch", json.dumps({"data": patch}))
