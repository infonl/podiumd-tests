"""Read-only: the path of the CMS page of each apphook in Open Inwoner. Params: apphooks.

Returns {apphook: "/<path>/"} for each apphook a page has; an environment picks its own slugs.
"""


def run(params):
    from cms.models import Page
    from django.conf import settings

    paths = {}
    for apphook in params["apphooks"]:
        page = Page.objects.filter(application_urls=apphook).first()
        if page is not None:
            paths[apphook] = f"/{page.get_path(settings.LANGUAGE_CODE)}/"
    return paths
