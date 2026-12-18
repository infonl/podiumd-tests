"""The djangocms-versioning versions of an Open Inwoner CMS page; action draft first adds a draft of its published one.

Params: slug, action "read" or "draft". Returns {"versions": {pk: state}}, with "draft": the new draft's pk.
"""


def run(params):
    from djangocms_versioning.constants import PUBLISHED

    result = {}
    if params["action"] == "draft":
        published = _versions(params["slug"]).get(state=PUBLISHED)
        result["draft"] = str(published.copy(published.created_by).pk)
    result["versions"] = {str(version.pk): version.state for version in _versions(params["slug"])}
    return result


def _versions(slug):
    from cms.models import PageContent
    from djangocms_versioning.models import Version

    contents = PageContent.admin_manager.filter(page__urls__slug=slug).values_list("pk", flat=True)
    return Version.objects.filter(object_id__in=list(contents), content_type__model="pagecontent")
