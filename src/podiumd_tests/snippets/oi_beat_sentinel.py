"""The schedule of Open Inwoner's Beat health sentinel and the age of the liveness file beat touches on each publish.

Run in the beat deployment: the file is in its container. Returns {"crontab", "enabled", "liveness_age"}; crontab
null without the periodic task, liveness_age (seconds) null without the file.
"""

SENTINEL = "open_inwoner.celery.beat_health_sentinel"


def run(_params):
    import time

    from django_celery_beat.models import PeriodicTask
    from maykin_common.settings import get_setting

    task = PeriodicTask.objects.filter(task=SENTINEL).select_related("crontab").first()
    crontab = task and task.crontab
    schedule = None
    if crontab:
        fields = (crontab.minute, crontab.hour, crontab.day_of_month, crontab.month_of_year, crontab.day_of_week)
        schedule = " ".join(fields)
    liveness = get_setting("MKN_HEALTH_CHECKS_BEAT_LIVENESS_FILE")
    age = time.time() - liveness.stat().st_mtime if liveness.exists() else None
    return {"crontab": schedule, "enabled": bool(task and task.enabled), "liveness_age": age}
