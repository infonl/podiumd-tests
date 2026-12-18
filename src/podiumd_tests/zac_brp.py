"""ZAC's BRP protocollering: the headers ZAC sends with each BRP call, from its settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.basisregistraties import require_brp_mock
from podiumd_tests.workloads import component_variables
from podiumd_tests.zac_beheer import listed_values

if TYPE_CHECKING:
    from collections.abc import Mapping

    import requests

    from podiumd_tests.environment import Environment

# The fields of a zaaktype's brpDoelbindingen: ZAC's referentietabel of its values and the variable of its default.
ZAAKTYPE_FIELDS = {
    "zoekWaarde": ("brp-doelbinding-zoek-waarde", "BRP_DOELBINDING_ZOEKMET"),
    "raadpleegWaarde": ("brp-doelbinding-raadpleeg-waarde", "BRP_DOELBINDING_RAADPLEEGMET"),
    "verwerkingregisterWaarde": ("brp-verwerkingregister-waarde", "BRP_VERWERKINGSREGISTER"),
}


@dataclass(frozen=True)
class Protocollering:
    """ZAC's BRP protocollering settings: its BRP_* variables."""

    variables: Mapping[str, str]

    def is_on(self, name: str) -> bool:
        """Whether the switch variable is true."""
        return self.variables.get(name, "").lower() == "true"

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
    """Return ZAC's BRP protocollering settings; skips unless ZAC sends the headers to the BRP mock."""
    variables = {name: min(values) for name, values in component_variables(env, "zac").items()}
    found = Protocollering({name: value for name, value in variables.items() if name.startswith("BRP_")})
    if not found.is_on("BRP_PROTOCOLLERING_ENABLED"):
        pytest.skip(
            f"ZAC sends no BRP protocollering headers: BRP_PROTOCOLLERING_ENABLED is not true on {env.profile.name}"
        )
    require_brp_mock(env, "ZAC")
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
