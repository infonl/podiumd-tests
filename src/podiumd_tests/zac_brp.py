"""ZAC's BRP protocollering: the headers ZAC sends with each BRP call, from its settings and its log."""

from __future__ import annotations

import re
import time

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.json_data import json_lines
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import component_variables
from podiumd_tests.workloads import component_versions
from podiumd_tests.zac_beheer import listed_values

if TYPE_CHECKING:
    from collections.abc import Mapping

    import requests

    from podiumd_tests.environment import Environment

RAADPLEEG = "RaadpleegMetBurgerservicenummer"
ZOEK_NAAM_GEBOORTEDATUM = "ZoekMetGeslachtsnaamEnGeboortedatum"
BRP_LOGGER = "nl.info.client.brp.BrpClientService"
CALL_LOGGED = "PersonenApi.personen() >>>"
QUERY_TYPE = re.compile(r"^query type = (?P<type>\S+)$", re.MULTILINE)
CONTEXT = re.compile(r"^context = \[(?P<headers>.*)\]$", re.MULTILINE)
# A header in the logged context: "x-doelbinding=BRPACT-Totaal, x-gebruiker=..."
HEADER = re.compile(r"(?:^|, )(?P<name>[\w-]+)=(?P<value>.*?)(?=, [\w-]+=|$)")
# ZAC logs each BRP call at BRP_LOG_LEVEL (java.util.logging, case-sensitive); WildFly writes INFO and higher.
WRITTEN_LEVELS = frozenset(("INFO", "WARNING", "SEVERE"))
# ZAC logs only the names of the protocollering headers from this release on (#8080).
NAMES_ONLY = (5, 14, 0)
# The fields of a zaaktype's brpDoelbindingen: ZAC's referentietabel of its values and the variable of its default.
ZAAKTYPE_FIELDS = {
    "zoekWaarde": ("brp-doelbinding-zoek-waarde", "BRP_DOELBINDING_ZOEKMET"),
    "raadpleegWaarde": ("brp-doelbinding-raadpleeg-waarde", "BRP_DOELBINDING_RAADPLEEGMET"),
    "verwerkingregisterWaarde": ("brp-verwerkingregister-waarde", "BRP_VERWERKINGSREGISTER"),
}
LOG_TIMEOUT = 30
# Seconds read back before the start, for a clock difference between this console and the node.
LOG_MARGIN = 5


@dataclass(frozen=True)
class BrpCall:
    """A BRP call in ZAC's log: its query type and the protocollering headers ZAC sent."""

    query_type: str
    headers: Mapping[str, str]


def brp_calls(log: str) -> list[BrpCall]:
    """Return the BRP calls in ZAC's JSON log."""
    calls: list[BrpCall] = []
    for record in json_lines(log):
        message = str(record.get("message", ""))
        if record.get("loggerName") != BRP_LOGGER or not message.startswith(CALL_LOGGED):
            continue
        query_type, context = QUERY_TYPE.search(message), CONTEXT.search(message)
        logged = context["headers"] if context else ""
        headers = {found["name"]: found["value"] for found in HEADER.finditer(logged)}
        calls.append(BrpCall(query_type["type"] if query_type else "", headers))
    return calls


@dataclass(frozen=True)
class Protocollering:
    """ZAC's BRP protocollering settings: its BRP_* variables."""

    variables: Mapping[str, str]

    def is_on(self, name: str) -> bool:
        """Whether the switch variable is true."""
        return self.variables.get(name, "").lower() == "true"

    def skip_reason(self) -> str | None:
        """Why ZAC's log shows no protocollering headers; None when it does."""
        if not self.is_on("BRP_PROTOCOLLERING_ENABLED"):
            return "ZAC sends no BRP protocollering headers: BRP_PROTOCOLLERING_ENABLED is not true"
        level = self.variables.get("BRP_LOG_LEVEL", "")
        if level not in WRITTEN_LEVELS:
            return f"ZAC writes no log line per BRP call: BRP_LOG_LEVEL is {level or 'unset'}, not INFO"
        return None

    def headers(self, doelbinding: str, user: str, register: str = "", zaaktype: str = "") -> dict[str, str]:
        """Return the headers ZAC sends: register "" is the default; zaaktype, the omschrijving it extends it with."""
        verwerking = register or self.variables.get("BRP_VERWERKINGSREGISTER", "")
        if zaaktype and self.is_on("BRP_VERWERKINGSREGISTER_EXT_WITH_ZAAKTYPE"):
            verwerking = f"{verwerking}@{zaaktype}"
        values = {
            "BRP_DOELBINDING_HEADER": doelbinding,
            "BRP_VERWERKING_HEADER": verwerking,
            "BRP_GEBRUIKER_HEADER": user,
            "BRP_ORIGIN_OIN_HEADER": self.variables.get("BRP_ORIGIN_OIN", ""),
            "BRP_TOEPASSING_HEADER": self.variables.get("BRP_TOEPASSING", ""),
        }
        names = {header: self.variables.get(header, "") for header in values}
        return {names[header]: value for header, value in values.items() if names[header]}


def protocollering(env: Environment) -> Protocollering:
    """Return ZAC's BRP protocollering settings; skips the test unless ZAC's log shows the headers' values."""
    variables = {name: min(values) for name, values in component_variables(env, "zac").items()}
    found = Protocollering({name: value for name, value in variables.items() if name.startswith("BRP_")})
    reason = found.skip_reason()
    if reason:
        pytest.skip(f"{reason} on {env.profile.name}")
    version = component_versions(env, ["zac"]).get("zac")
    if version is None:
        pytest.skip("ZAC's version is unknown: from 5.14 on ZAC logs only the names of the BRP protocollering headers")
    if version >= NAMES_ONLY:
        shown = ".".join(map(str, version))
        pytest.skip(f"ZAC {shown} logs only the names of the BRP protocollering headers (#8080), not their values")
    return found


def zaaktype_waarden(http: requests.Session, zac_url: str, settings: Protocollering) -> dict[str, str]:
    """Return brpDoelbindingen for zaakafhandelparameters: per field its referentietabel's first non-default value."""
    found: dict[str, str] = {}
    for field, (tabel, default) in ZAAKTYPE_FIELDS.items():
        values = listed_values(http, zac_url, tabel)
        others = [value for value in values if value != settings.variables.get(default)]
        if not others:
            pytest.skip(f"ZAC's referentietabel {tabel} has no value but {default}: add one in ZAC's beheer")
        found[field] = others[0]
    return found


def wait_for_brp_call(
    env: Environment, started: float, query_type: str, headers: Mapping[str, str], *, times: int = 1
) -> None:
    """Wait until ZAC logged `times` BRP calls of query_type with these headers since started (time.monotonic())."""

    def has_logged() -> bool:
        since = f"{int(time.monotonic() - started) + LOG_MARGIN}s"
        calls = brp_calls(env.kube.logs(env.deployment_for("zac"), since=since, container="zac"))
        # Only the expected headers: the others can hold the BRP API key.
        sent = [(call.query_type, {name: call.headers.get(name) for name in headers}) for call in calls]
        if sent.count((query_type, dict(headers))) >= times:
            return True
        msg = f"ZAC logged fewer than {times} {query_type} calls with headers {dict(headers)}; it logged {sent}"
        raise AssertionError(msg)

    wait_until(has_logged, timeout=LOG_TIMEOUT, description=f"ZAC's log of a BRP call {query_type}")
