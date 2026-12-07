"""Included by snippets with `# include: _oi_accounts`: delete Open Inwoner accounts, create prepared ones."""


def delete_accounts(users):
    # Rendering a page for a logged-in account creates CMS static alias Versions with
    # created_by that account, a protected, non-null foreign key: hand them over to another user,
    # a superuser when there is one (with SSO-only admins there is none).
    from django.contrib.auth import get_user_model
    from djangocms_versioning.models import Version

    versions = Version.objects.filter(created_by__in=users)
    if versions.exists():
        others = get_user_model().objects.exclude(pk__in=users.values("pk"))
        heir = others.order_by("-is_superuser", "-is_staff", "pk").first()
        if heir is None:
            msg = "no other Open Inwoner user to own the CMS versions of the test accounts"
            raise LookupError(msg)
        versions.update(created_by=heir)
    return users.delete()[0]


def create_prepared_accounts(prepared):
    from open_inwoner.accounts.choices import LoginTypeChoices
    from open_inwoner.accounts.models import User

    for user in prepared:
        if User.objects.filter(bsn=user["bsn"]).exists():
            continue
        User.objects.create(
            bsn=user["bsn"],
            email=user["email"],
            verified_email=user["email"],
            first_name=user["first"],
            last_name=user["last"],
            login_type=LoginTypeChoices.digid,
            is_active=True,
        )
