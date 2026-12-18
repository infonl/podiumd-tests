"""Unit tests for the checks of Open Notificaties' own abonnement on kanaal autorisaties."""

from types import SimpleNamespace

import pytest

from podiumd_tests import opennotificaties
from podiumd_tests.defects import DefectSymptomError


def test_refused_keeps_non_2xx_and_failed_connections():
    assert opennotificaties.refused([200, 204, 403, None, 500]) == [403, None, 500]


def test_accepted_callbacks_apply_no_marker():
    markers = []
    opennotificaties.expect_callbacks_accepted(SimpleNamespace(applymarker=markers.append), [200, 204])  # pyright: ignore[reportArgumentType]
    assert markers == []


def test_refused_callback_is_the_externalspodiumd_6_symptom():
    markers = []
    with pytest.raises(DefectSymptomError, match="403"):
        opennotificaties.expect_callbacks_accepted(SimpleNamespace(applymarker=markers.append), [403])  # pyright: ignore[reportArgumentType]
    assert markers == [opennotificaties.CALLBACKS_REFUSED]


def test_missing_abonnement_is_the_podiumd_chart_44_symptom(monkeypatch):
    monkeypatch.setattr(opennotificaties, "abonnementen", lambda _env: [])
    markers = []
    with pytest.raises(DefectSymptomError):
        opennotificaties.expect_autorisaties_abonnement(SimpleNamespace(applymarker=markers.append), None)  # pyright: ignore[reportArgumentType]
    assert markers == [opennotificaties.WITHOUT_AC_SUBSCRIPTION]
