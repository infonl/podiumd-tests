"""Included by snippets with `# include: _oi_accounts`: create prepared Open Inwoner accounts."""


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
