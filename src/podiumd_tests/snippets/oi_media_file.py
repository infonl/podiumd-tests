"""A public django-filer file in Open Inwoner, served from /media/filer_public/ like an uploaded image or document.

Actions: status (with its url), apply, remove. Params: action, name, content.
"""


def run(params):
    from filer.models import File

    files = File.objects.filter(original_filename=params["name"], is_public=True)
    if params["action"] == "remove":
        for found in files:
            found.delete()
        return {"present": False}
    found = files.first()
    if params["action"] == "apply" and found is None:
        found = _create(params)
    return {"present": found is not None, "url": found.url if found else None}


def _create(params):
    from django.core.files.base import ContentFile
    from filer.models import File

    upload = ContentFile(params["content"].encode(), name=params["name"])
    return File.objects.create(file=upload, original_filename=params["name"], name=params["name"], is_public=True)
