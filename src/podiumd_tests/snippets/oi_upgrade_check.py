"""The versions django-upgrade-check recorded in Open Inwoner, and the version the running code states.

Returns {"release", "git_sha", "records": [{"version", "git_sha", "machine_name"}]}, newest record first.
"""


def run(_params):
    from django.conf import settings
    from upgrade_check.models import Version

    records = Version.objects.order_by("-timestamp").values("version", "git_sha", "machine_name")
    return {"release": settings.RELEASE, "git_sha": settings.GIT_SHA, "records": list(records)}
