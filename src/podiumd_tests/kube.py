"""Thin typed wrapper around the kubectl CLI.

Every call passes --context and --namespace explicitly, so the current
kubectl context never matters. The command line is kept in errors, so a
failing call can be pasted into a terminal and rerun.
"""

from __future__ import annotations

import base64
import fcntl
import json
import queue
import re
import threading
import time

from contextlib import contextmanager
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING
from typing import cast
from urllib.parse import urlsplit

from podiumd_tests.django_shells import SERVER
from podiumd_tests.django_shells import DjangoShell
from podiumd_tests.django_shells import ShellGoneError
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.process import ProcessError
from podiumd_tests.process import Runner
from podiumd_tests.process import run_checked
from podiumd_tests.process import run_process
from podiumd_tests.process import start_process

if TYPE_CHECKING:
    import subprocess  # nosec B404  # type only

    from collections.abc import Generator
    from collections.abc import Iterable
    from collections.abc import Mapping
    from collections.abc import Sequence

    from podiumd_tests.json_data import JsonObject

DEFAULT_TIMEOUT = 30
# kubectl logs -l reads at most this many pods at once.
MAX_LOG_PODS = 20
# Django project path in every Maykin image (Open Zaak, Open Klant, Objecten, Open Inwoner).
MANAGE_PY = "/app/src/manage.py"
READ_STDIN = "import sys; exec(sys.stdin.read())"
SHELL = ("python", MANAGE_PY, "shell", "-c")
DJANGO_VALUE_MARKER = "PTEST_VALUE="
SERVICE_HOST = re.compile(r"^(?P<service>[a-z0-9-]+)\.(?P<namespace>[a-z0-9-]+)\.svc(\.cluster\.local)?$")
FORWARDING = re.compile(r"^Forwarding from 127\.0\.0\.1:(\d+) -> \d+$")


# The address port_forward listens on.
LOOPBACK = "127.0.0.1"


class KubeError(ProcessError):
    """kubectl failed or returned something unexpected."""


class Kube:
    """kubectl bound to one context and default namespace."""

    def __init__(self, context: str, namespace: str, runner: Runner = run_process) -> None:
        self.context: str = context
        self.namespace: str = namespace
        self.runner: Runner = runner
        # Bootstrap runs steps one at a time: one long-lived shell per deployment saves Django's start per snippet.
        # Off for test runs, where every xdist worker would hold its own shell in each pod (Open VTB: 768Mi).
        self.long_lived_shells: bool = False
        self._shells: dict[str, DjangoShell] = {}

    def command(self, *args: str, namespace: str | None = None, all_namespaces: bool = False) -> list[str]:
        """Full kubectl argv for the given arguments."""
        if all_namespaces:
            return ["kubectl", "--context", self.context, *args, "--all-namespaces"]
        ns = self.namespace if namespace is None else namespace
        return ["kubectl", "--context", self.context, "--namespace", ns, *args]

    def run(
        self,
        *args: str,
        namespace: str | None = None,
        all_namespaces: bool = False,
        timeout: int = DEFAULT_TIMEOUT,
        stdin: str | None = None,
    ) -> str:
        """Run kubectl and return stdout; KubeError on failure."""
        command = self.command(*args, namespace=namespace, all_namespaces=all_namespaces)
        return run_checked(self.runner, command, timeout, KubeError, stdin)

    def apply(self, manifest: dict[str, object]) -> str:
        """`kubectl apply` a manifest given on stdin, so its values never appear in argv or errors."""
        return self.run("apply", "-f", "-", stdin=json.dumps(manifest))

    def replace(self, manifest: dict[str, object]) -> str:
        """`kubectl replace` an existing object with a manifest given on stdin: fields it leaves out are dropped."""
        return self.run("replace", "-f", "-", stdin=json.dumps(manifest))

    def delete(self, kind: str, name: str) -> str:
        """Delete an object; no error when it does not exist."""
        return self.run("delete", kind, name, "--ignore-not-found")

    def deploy(
        self, manifests: list[dict[str, object]], deployment: str, timeout: int, *, restart: bool = False
    ) -> None:
        """Apply manifests and wait until the Deployment has rolled out; restart: roll it even when unchanged."""
        for manifest in manifests:
            self.apply(manifest)
        self.roll_out(deployment, timeout, restart=restart)

    def roll_out(self, deployment: str, timeout: int, *, restart: bool = False) -> None:
        """Wait until the Deployment has rolled out; restart: start a rolling restart first."""
        if restart:
            self.run("rollout", "restart", f"deployment/{deployment}")
        self.run("rollout", "status", f"deployment/{deployment}", f"--timeout={timeout}s", timeout=timeout + 10)

    def delete_all(self, manifests: list[dict[str, object]]) -> None:
        """Delete the manifests' objects, last first."""
        for manifest in reversed(manifests):
            self.delete(str(manifest["kind"]).lower(), metadata_name(manifest))

    def get_json(self, *args: str, namespace: str | None = None, all_namespaces: bool = False) -> dict[str, object]:
        """`kubectl get ... -o json` as a dict."""
        args = ("get", *args, "-o", "json")
        found = self._get_object(args, namespace, all_namespaces=all_namespaces)
        if found is None:
            raise KubeError(self.command(*args, namespace=namespace, all_namespaces=all_namespaces), "empty output")
        return found

    def get_optional(self, kind: str, name: str, *, namespace: str | None = None) -> dict[str, object] | None:
        """One object as a dict, or None when it does not exist."""
        return self._get_object(("get", kind, name, "--ignore-not-found", "-o", "json"), namespace)

    def items(
        self, kind: str, *, namespace: str | None = None, all_namespaces: bool = False
    ) -> list[dict[str, object]]:
        """Return the items of a `kubectl get <kind>` list."""
        items = self.get_json(kind, namespace=namespace, all_namespaces=all_namespaces).get("items", [])
        return cast("list[dict[str, object]]", items) if isinstance(items, list) else []

    def api_reachable(self, timeout: int = 10) -> None:
        """Raise KubeError unless the API server answers /readyz."""
        self.run("get", "--raw", "/readyz", f"--request-timeout={timeout}s", timeout=timeout + 5)

    def logs(
        self,
        workload: str | JsonObject,
        *,
        since: str,
        container: str | None = None,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> str:
        """Return what every pod of a workload (a Deployment's name, or the object) logged in the last `since` (5m)."""
        found = self.get_json("deployment", workload) if isinstance(workload, str) else workload
        selector = section(section(section(found, "spec"), "selector"), "matchLabels")
        # A CronJob's pods can carry the workload's labels too (ZAC's zac-sig-del).
        labels = [f"{key}={value}" for key, value in selector.items()]
        labels.append("!job-name")
        args = ["logs", "-l", ",".join(labels), f"--since={since}", "--tail=-1", f"--max-log-requests={MAX_LOG_PODS}"]
        args += [f"--container={container}"] if container else []
        return self.run(*args, namespace=metadata_namespace(found) or None, timeout=timeout)

    def exec(self, deployment: str, *argv: str, timeout: int = DEFAULT_TIMEOUT) -> str:
        """Run a command in the first pod of a deployment; return its stdout."""
        return self.run("exec", f"deploy/{deployment}", "--", *argv, timeout=timeout)

    def exec_django_shell(self, deployment: str, code: str, timeout: int = 60) -> str:
        """Run Python code in `manage.py shell` of a Django deployment; return its stdout.

        The code goes over stdin, so nothing in it appears in argv or errors.
        The stdout also holds Django's own chatter ("118 objects imported
        automatically"); use django_values() to pick out the printed values.
        `shell -c` reads stdin itself: plain `shell` checks stdin without
        waiting and falls back to the interactive interpreter when the code
        has not arrived yet. With long_lived_shells a deployment's shell stays up between calls
        (django_shells); when it fails to answer, the code runs in a one-shot shell as without.
        """
        if self.long_lived_shells:
            command = self.command("exec", "-i", f"deploy/{deployment}", "--", *SHELL, SERVER)
            shell = self._shells.setdefault(deployment, DjangoShell(command, KubeError))
            with suppress(ShellGoneError):
                return shell.run(code, timeout)
        return self.run("exec", "-i", f"deploy/{deployment}", "--", *SHELL, READ_STDIN, stdin=code, timeout=timeout)

    @contextmanager
    def shells_kept(self) -> Generator[None]:
        """Keep each deployment's Django shell up for the block (long_lived_shells), and stop them after it."""
        self.long_lived_shells = True
        try:
            yield
        finally:
            self._stop_shells()

    @contextmanager
    def port_forward(
        self, service: str, port: int, *, namespace: str | None = None, timeout: int = DEFAULT_TIMEOUT
    ) -> Generator[int]:
        """Yield a free local port forwarded to a Service's port while the context is open."""
        command = self.command(
            "port-forward", f"service/{service}", f":{port}", f"--address={LOOPBACK}", namespace=namespace
        )
        try:
            process = start_process(command)
        except FileNotFoundError as exc:
            raise KubeError(command, "kubectl not found on PATH") from exc
        try:
            yield forwarded_port(command, process, timeout)
        finally:
            _stop(process, timeout)

    def secret_value(self, name: str, key: str, *, namespace: str | None = None) -> str:
        """Return the decoded value of one key of a Kubernetes secret, in the profile namespace unless given."""
        data = decode_secret(section(self.get_json("secret", name, namespace=namespace), "data"))
        if key not in data:
            raise KubeError(self.command("get", "secret", name, namespace=namespace), f"no key {key!r}")
        return data[key]

    def _get_object(
        self, args: tuple[str, ...], namespace: str | None, *, all_namespaces: bool = False
    ) -> dict[str, object] | None:
        out = self.run(*args, namespace=namespace, all_namespaces=all_namespaces)
        if not out.strip():
            return None
        command = self.command(*args, namespace=namespace, all_namespaces=all_namespaces)
        try:
            data: object = json.loads(out)
        except json.JSONDecodeError as exc:
            raise KubeError(command, f"invalid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise KubeError(command, "expected a JSON object")
        return cast("dict[str, object]", data)

    def _stop_shells(self) -> None:
        self.long_lived_shells = False
        for shell in self._shells.values():
            shell.close()
        self._shells.clear()


def _stop(process: subprocess.Popen[str], timeout: int) -> None:
    process.terminate()
    process.wait(timeout)


def forwarded_port(command: Sequence[str], process: subprocess.Popen[str], timeout: int) -> int:
    """Return the local port `kubectl port-forward` reports; KubeError when it exits or reports none in time.

    A thread keeps reading its output: kubectl blocks once a full pipe holds its "Handling connection" lines.
    """
    lines: queue.Queue[str] = queue.Queue()
    output = process.stdout

    def drain() -> None:
        for line in output or ():
            lines.put(line)
        lines.put("")

    threading.Thread(target=drain, daemon=True).start()
    return _reported_port(command, lines, timeout)


def _reported_port(command: Sequence[str], lines: queue.Queue[str], timeout: int) -> int:
    """Return the port in the first "Forwarding from" line; KubeError at the end of the output or after timeout."""
    seen: list[str] = []
    deadline = time.monotonic() + timeout
    remaining = deadline - time.monotonic()
    while remaining > 0:
        try:
            line = lines.get(timeout=remaining)
        except queue.Empty:
            break
        port = _forwarding_port(command, line, seen)
        if port is not None:
            return port
        remaining = deadline - time.monotonic()
    raise KubeError(command, f"no forwarded port within {timeout}s")


def _forwarding_port(command: Sequence[str], line: str, seen: list[str]) -> int | None:
    """Return the port of a "Forwarding from" line; KubeError at the end of the output ("").

    Any other line goes to seen, for that error.
    """
    if not line:
        raise KubeError(command, "".join(seen) or "exited")
    match = FORWARDING.match(line.strip())
    if match:
        return int(match.group(1))
    seen.append(line)
    return None


def cluster_service(url: str) -> tuple[str, str, int] | None:
    """Service, namespace and port of an http URL on a Service's cluster DNS name; None for any other URL."""
    parts = urlsplit(url)
    match = SERVICE_HOST.match(parts.hostname or "")
    if parts.scheme != "http" or match is None:
        return None
    return match["service"], match["namespace"], parts.port or 80


def decode_secret(data: Mapping[str, object]) -> dict[str, str]:
    """Return the base64 `data` of a Secret, decoded."""
    return {key: base64.b64decode(str(value)).decode() for key, value in data.items()}


def django_values(output: str) -> list[str]:
    """Return the values a Django shell printed as print("PTEST_VALUE=" + value), in order."""
    values = [
        line.removeprefix(DJANGO_VALUE_MARKER) for line in output.splitlines() if line.startswith(DJANGO_VALUE_MARKER)
    ]
    if not values:
        msg = f"no {DJANGO_VALUE_MARKER} line in Django shell output"
        raise ValueError(msg)
    return values


def metadata_name(item: Mapping[str, object]) -> str:
    """metadata.name of a Kubernetes object, or an empty string."""
    return str(section(item, "metadata").get("name", ""))


def metadata_labels(item: Mapping[str, object]) -> JsonObject:
    """metadata.labels of a Kubernetes object, or an empty mapping."""
    return section(section(item, "metadata"), "labels")


def is_condition_true(item: Mapping[str, object], kind: str) -> bool:
    """Whether the object's status has the condition of this type with status True."""
    matching = [
        condition for condition in entries(section(item, "status").get("conditions")) if condition.get("type") == kind
    ]
    return any(condition.get("status") == "True" for condition in matching)


def metadata_namespace(item: Mapping[str, object]) -> str:
    """metadata.namespace of a Kubernetes object, or an empty string."""
    return str(section(item, "metadata").get("namespace", ""))


def pods_by_ip(pods: Iterable[Mapping[str, object]], *, qualified: bool = False) -> dict[str, str]:
    """Return each pod's name by its pod IP; namespace/name when qualified."""
    return {
        str(section(pod, "status").get("podIP")): (
            f"{metadata_namespace(pod)}/{metadata_name(pod)}" if qualified else metadata_name(pod)
        )
        for pod in pods
    }


# Serialises refresh_context across processes: two overlapping refreshes would restore each other's switch.
REFRESH_LOCK = Path.home() / ".kube" / "podiumd-tests-refresh.lock"


def refresh_context(commands: Sequence[Sequence[str]], runner: Runner = run_process) -> None:
    """Run the commands that rewrite a context in the kubeconfig; the current context stays."""
    REFRESH_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with REFRESH_LOCK.open("w", encoding="utf-8") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        try:
            current = run_checked(runner, ["kubectl", "config", "current-context"], DEFAULT_TIMEOUT, KubeError).strip()
        except KubeError:  # a kubeconfig without current context
            current = ""
        for command in commands:
            run_checked(runner, list(command), 120, KubeError)
        if current:
            run_checked(runner, ["kubectl", "config", "use-context", current], DEFAULT_TIMEOUT, KubeError)


def context_names(runner: Runner = run_process) -> list[str]:
    """Contexts in the user's kubeconfig."""
    output = run_checked(runner, ["kubectl", "config", "get-contexts", "-o", "name"], DEFAULT_TIMEOUT, KubeError)
    return [line.strip() for line in output.splitlines() if line.strip()]
