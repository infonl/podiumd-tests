"""Unit tests for Open VTB's Celery workloads, its publish schedule and publishing one bericht."""

import json

import pytest

from podiumd_tests.seed import openvtb


def deployments(fake_runner, *names):
    items = [{"metadata": {"name": name}} for name in ("openvtb", *names)]
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": items}))
    fake_runner.answers["get statefulsets"] = (0, json.dumps({"items": []}))


def test_missing_celery_names_the_missing_workloads(env_factory, fake_runner):
    deployments(fake_runner, "openvtb-beat")
    assert openvtb.missing_celery(env_factory()) == (
        "no openvtb-worker: Open VTB sends no CloudEvents (podiumd chart without helm-charts #746)"
    )


def test_missing_celery_is_none_with_worker_and_beat(env_factory, fake_runner):
    deployments(fake_runner, "openvtb-worker", "openvtb-beat")
    assert openvtb.missing_celery(env_factory()) is None


@pytest.mark.parametrize(("older", "outcome"), [(True, pytest.skip.Exception), (False, pytest.fail.Exception)])
def test_expect_celery_skips_before_the_chart_with_the_worker(env_factory, fake_runner, monkeypatch, older, outcome):
    deployments(fake_runner)
    monkeypatch.setattr(openvtb, "is_chart_older_than", lambda _env, version: older and version == openvtb.CELERY_CHART)
    with pytest.raises(outcome):
        openvtb.expect_celery(env_factory())


def test_enabled_schedules_are_the_crontabs_of_the_tasks_periodic_tasks(env_factory, fake_runner):
    deployments(fake_runner)
    fake_runner.answers["exec -i deploy/openvtb"] = (0, "chatter\nPTEST_VALUE=0 */1 * * *\nPTEST_VALUE=end\n")
    assert openvtb.enabled_schedules(env_factory(), openvtb.PUBLISH_TASK) == ["0 */1 * * *"]


def test_publish_bericht_sends_and_marks_only_that_bericht(env_factory, fake_runner):
    deployments(fake_runner)
    fake_runner.answers["exec -i deploy/openvtb"] = (0, "")
    openvtb.publish_bericht(env_factory(), "b-1")
    code = next(stdin for stdin in fake_runner.stdins if stdin and "send_bericht" in stdin)
    assert "uuid='b-1'" in code
    assert "mark_as_published.delay([pk])" in code


def test_due_berichten_runs_the_publish_task_without_publishing(env_factory, fake_runner):
    deployments(fake_runner)
    fake_runner.answers["exec -i deploy/openvtb"] = (0, "chatter\nPTEST_VALUE=b-1\nPTEST_VALUE=end\n")
    assert openvtb.due_berichten(env_factory(), ["b-1", "b-2"]) == ["b-1"]
    code = next(stdin for stdin in fake_runner.stdins if stdin and "send_berichten_events" in stdin)
    assert "mock.patch.object(tasks, 'chord')" in code
    assert "uuid__in=['b-1', 'b-2']" in code


def test_notifications_api_root_is_the_printed_api_root(env_factory, fake_runner):
    deployments(fake_runner)
    fake_runner.answers["exec -i deploy/openvtb"] = (0, "chatter\nPTEST_VALUE=https://on.test/api/v1/\n")
    assert openvtb.notifications_api_root(env_factory()) == "https://on.test/api/v1/"


def test_page_statuses_are_the_snippets_answer(env_factory, fake_runner):
    deployments(fake_runner)
    fake_runner.answers["exec -i deploy/openvtb"] = (0, 'PTEST_VALUE={"/admin/": 200}\n')
    assert openvtb.page_statuses(env_factory()) == {"/admin/": 200}


def test_status_changes_split_the_status_model():
    allowed = openvtb.status_changes(allowed=True)
    refused = openvtb.status_changes(allowed=False)
    assert ("open", "uitgevoerd") in allowed
    assert ("niet_uitgevoerd", "verwerkt") in allowed
    assert ("open", "verwerkt") in refused
    assert ("afgebroken", "open") in refused
    assert len(allowed) + len(refused) == 5 * 4
    assert not set(allowed) & set(refused)


def test_statuses_to_walks_from_open():
    assert openvtb.statuses_to("open") == []
    assert openvtb.statuses_to("afgebroken") == ["afgebroken"]
    assert openvtb.statuses_to("verwerkt") == ["uitgevoerd", "verwerkt"]


def test_expire_taak_expires_only_that_due_open_taak(env_factory, fake_runner):
    deployments(fake_runner)
    fake_runner.answers["exec -i deploy/openvtb"] = (0, "")
    openvtb.expire_taak(env_factory(), "t-1")
    code = next(stdin for stdin in fake_runner.stdins if stdin and "send_taak_expired" in stdin)
    assert "uuid='t-1', status=StatusTaak.OPEN" in code
    assert "chord([send_taak_expired.s(pk)])(mark_expired_sent.s())" in code
