"""Set fields of the Open Inwoner account with a BSN; their old values, to set back.

Params: bsn (or email), fields ({field: value}; a date as "YYYY-MM-DD", null clears). email also sets
verified_email. With params count ({field: value}, e.g. {"kvk": ...}) instead: how many accounts match.
With params create ({"bsn": ..., "email": ..., "cases_notifications": true or false}): a new DigiD account.
With params delete (a BSN): delete the accounts with that BSN.
With params delete_phones (a BSN): delete the phone numbers of the account with that BSN.
"""


def run(params):
    from open_inwoner.accounts.models import User

    if "count" in params:
        return User.objects.filter(**params["count"]).count()
    if "create" in params:
        email = params["create"]["email"]
        user = User.objects.create_user(
            email,
            bsn=params["create"]["bsn"],
            login_type="digid",
            verified_email=email,
            cases_notifications=params["create"]["cases_notifications"],
        )
        return user.pk
    if "delete" in params:
        return User.objects.filter(bsn=params["delete"]).delete()[0]
    if "delete_phones" in params:
        from open_inwoner.accounts.choices import DigitalAddressType
        from open_inwoner.accounts.models import DigitalAddress

        phones = DigitalAddress.objects.filter(user__bsn=params["delete_phones"], type=DigitalAddressType.phone)
        return phones.delete()[0]
    lookup = {"email": params["email"]} if "email" in params else {"bsn": params["bsn"]}
    user = User.objects.get(**lookup)
    fields = dict(params["fields"])
    if "email" in fields:
        fields["verified_email"] = fields["email"]
    old = {field: _plain(getattr(user, field)) for field in fields}
    for field, value in fields.items():
        setattr(user, field, value)
    user.save()
    return old


def _plain(value):
    return value.isoformat() if hasattr(value, "isoformat") else value
