"""Unit tests for the source marker checks."""

import pytest

from podiumd_tests.sources import regressietestscript
from podiumd_tests.sources import source_problems


class FakeItem:
    nodeid: str = "t.py::test_x"

    def __init__(self, *markers):
        self.markers: tuple[pytest.Mark, ...] = markers

    def iter_markers(self, _name):
        return iter(self.markers)


@pytest.mark.parametrize(
    ("markers", "problem"),
    [
        ((), "no @pytest.mark.source(origin, reason)"),
        ((pytest.mark.source("TA x.spec.ts").mark,), "source needs two texts"),
        ((pytest.mark.source("TA x.spec.ts", " ").mark,), "source needs two texts"),
        ((pytest.mark.source("TA x.spec.ts", "why").mark,), None),
        ((pytest.mark.source(regressietestscript("ZAC"), "why").mark,), None),
    ],
)
def test_source_problems(markers, problem):
    found = source_problems(FakeItem(*markers))  # pyright: ignore[reportArgumentType]  # duck-typed pytest.Item
    if problem is None:
        assert found == []
    else:
        assert len(found) == 1, found
        assert problem in found[0]


def test_regressietestscript_names_the_tab():
    assert regressietestscript("ZAC").endswith("(Functionele tests ZAC)")
    assert regressietestscript("Open Inwoner 2.5.0", "Testscript").endswith("(Testscript Open Inwoner 2.5.0)")
    assert regressietestscript("Continuïteit - Connectiviteit", "").endswith("(Continuïteit - Connectiviteit)")
