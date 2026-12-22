"""The credentials bootstrap creates, kept in one Secret in the environment's namespace.

Only this Secret holds them: never the repository, never a local file. The
SecretResolver reads it as the last source, so tests use bootstrap
credentials without profile entries.
"""

from __future__ import annotations

from threading import RLock
from typing import TYPE_CHECKING

from podiumd_tests.json_data import section
from podiumd_tests.kube import decode_secret

if TYPE_CHECKING:
    from podiumd_tests.kube import Kube

STORE_NAME = "podiumd-tests-credentials"
MANAGED_BY = {"app.kubernetes.io/managed-by": "podiumd-tests"}


class CredentialStore:
    """Read and write the bootstrap credentials Secret."""

    def __init__(self, kube: Kube) -> None:
        self.kube: Kube = kube
        # Bootstrap steps run in parallel and each write reads, merges and puts the whole Secret.
        self._lock: RLock = RLock()

    def read(self) -> dict[str, str]:
        """All stored values; empty when the Secret does not exist."""
        with self._lock:
            secret = self.kube.get_optional("secret", STORE_NAME)
        return decode_secret(section(secret, "data")) if secret else {}

    def write(self, values: dict[str, str]) -> None:
        """Merge values into the Secret, creating it when needed. Values go over stdin, not argv."""
        with self._lock:
            self._put(self.read() | values)

    def remove(self, *keys: str) -> None:
        """Drop keys; the Secret itself is deleted when nothing is left."""
        with self._lock:
            remaining = {key: value for key, value in self.read().items() if key not in keys}
            if remaining:
                # Replaced, not deleted and recreated: SecretResolver reads the Secret without this lock, from the
                # other steps' threads. apply would keep the dropped keys.
                self.kube.replace(self._manifest(remaining))
            else:
                self.kube.delete("secret", STORE_NAME)

    def _put(self, values: dict[str, str]) -> None:
        self.kube.apply(self._manifest(values))

    def _manifest(self, values: dict[str, str]) -> dict[str, object]:
        return {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": STORE_NAME, "namespace": self.kube.namespace, "labels": MANAGED_BY},
            "type": "Opaque",
            "stringData": values,
        }
