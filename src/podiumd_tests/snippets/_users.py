"""Included by snippets with `# include: _users`: delete Django users."""


def delete_users(selected):
    """Delete the users; CMS Versions they created are deleted (static alias drafts) or go to another user."""
    # Rendering a CMS page for a logged-in user creates a static alias draft with a Version whose created_by is that
    # user, a protected, non-null foreign key; the next render creates a missing draft again. The heir of other
    # Versions is a superuser when there is one (with SSO-only admins there is none).
    from importlib.util import find_spec

    if find_spec("djangocms_versioning") is not None:
        from django.contrib.auth import get_user_model
        from djangocms_versioning.constants import DRAFT
        from djangocms_versioning.models import Version

        versions = Version.objects.filter(created_by__in=selected)
        for draft in versions.filter(state=DRAFT, content_type__model="aliascontent"):
            # Version.delete() also deletes its content, and the alias with its last content.
            draft.delete()
        if versions.exists():
            others = get_user_model().objects.exclude(pk__in=selected.values("pk"))
            heir = others.order_by("-is_superuser", "-is_staff", "pk").first()
            if heir is None:
                msg = "no other user to own the CMS Versions of the test users"
                raise LookupError(msg)
            versions.update(created_by=heir)
    return selected.delete()[0]
