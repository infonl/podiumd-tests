"""Open Notificaties' own abonnement on kanaal autorisaties, which keeps its cached applicaties current."""

from __future__ import annotations

from collections import Counter
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.seed.opennotificaties import abonnementen
from podiumd_tests.seed.opennotificaties import subscribed_kanalen

if TYPE_CHECKING:
    from collections.abc import Sequence

    from podiumd_tests.environment import Environment

# Open Notificaties' callback for its own abonnement on kanaal autorisaties.
CALLBACKS = "/api/v1/callbacks"
# Non-strict: most estates add it in their own values, and minikube and kees00 follow them.
WITHOUT_AC_SUBSCRIPTION = pytest.mark.xfail(
    strict=False,
    raises=DefectSymptomError,
    reason="[podiumd-chart-44] the podiumd chart (4.10.1) gives Open Notificaties no subscription on kanaal "
    "autorisaties, so its cached applicaties never refresh (view-config: Listens to AC notifications? Nee)",
)
# Non-strict: the environment's abonnement decides.
CALLBACKS_REFUSED = pytest.mark.xfail(
    strict=False,
    raises=DefectSymptomError,
    reason="[externalspodiumd-6] Open Notificaties' abonnement on kanaal autorisaties carries a Bearer token that does "
    "not verify with its notificaties secret, so every callback answers 403; not reported upstream",
)


def expect_autorisaties_abonnement(request: pytest.FixtureRequest, env: Environment) -> None:
    """Fail as xfail podiumd-chart-44 unless Open Notificaties has its own abonnement on kanaal autorisaties."""
    subscribed = "autorisaties" in subscribed_kanalen(abonnementen(env), CALLBACKS)
    if not subscribed:
        request.applymarker(WITHOUT_AC_SUBSCRIPTION)
        msg = f"no abonnement on kanaal autorisaties with callback ...{CALLBACKS}"
        raise DefectSymptomError(msg)


def refused(statuses: Sequence[int | None]) -> list[int | None]:
    """Return the statuses that are no 2xx; None is a failed connection."""
    return [
        status for status in statuses if status is None or not HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES
    ]


def expect_callbacks_accepted(request: pytest.FixtureRequest, statuses: Sequence[int | None]) -> None:
    """Fail as xfail externalspodiumd-6 unless Open Notificaties' own callback answered 2xx to each delivery."""
    if refused(statuses):
        request.applymarker(CALLBACKS_REFUSED)
        msg = f"{len(statuses)} deliveries to ...{CALLBACKS} by status: {dict(Counter(statuses))}"
        raise DefectSymptomError(msg)
