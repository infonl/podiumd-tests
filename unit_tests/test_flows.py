"""Unit tests for the flows' registry."""

import pytest

from podiumd_tests.components import COMPONENTS
from podiumd_tests.flows import ACTORS
from podiumd_tests.flows import COMPONENT_LABELS
from podiumd_tests.flows import FLOWS
from podiumd_tests.flows import LABELS


def test_component_labels_are_components_and_actors_are_not():
    assert set(COMPONENT_LABELS) <= set(COMPONENTS)
    assert not set(ACTORS) & set(COMPONENTS)


@pytest.mark.parametrize("name", sorted(FLOWS))
def test_flow_hops_have_labels_and_its_steps_name_a_test(name):
    flow = FLOWS[name]
    assert {node for hop in flow.hops for node in hop} <= set(LABELS)
    module, _, function = flow.steps.partition("::")
    assert module.startswith("tests/")
    assert module.endswith(".py")
    assert function.startswith("test_")
