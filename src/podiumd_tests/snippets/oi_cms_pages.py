"""Wiring W5 in Open Inwoner: the CMS pages the portal needs, and the contact form switched on.

TA seed-oi-cms-pages.sh. CMS 4 with djangocms-versioning: a page is published through its
Version. An apphook with an app_config (ProfileApphook) answers 404 until a config with its
namespace exists. A redirect page (redirect: a URL name, reverse_id) is a side navigation entry for
a view of another page's apphook, as Open Inwoner's setup_configuration makes it. Actions: status,
apply, remove. Params: action, pages ([{slug, title, apphook, namespace, template, home, plugin ({slot, type,
fields}), redirect, reverse_id}]; the home page first, the others its children, all in the navigation; apply moves a page
of its author found elsewhere and leaves the environment's own pages as they are), author (email of the inactive user
that creates the pages; Version.created_by needs a user and a fresh Open Inwoner has none; remove deletes the pages it
authored), contact_email
(KlantenSysteemConfig.register_contact_email when empty), record ({"app_configs": [[apphook, config pk]],
"contact_email": old value}), which remove undoes.
"""

HOME = "home"


def run(params):
    from django.db import transaction

    # CMS 5 locks the page tree inside a transaction; it also undoes a half-done apply or remove.
    with transaction.atomic():
        return _run(params)


def _run(params):
    from cms.models import Page
    from cms.utils.apphook_reload import mark_urlconf_as_changed
    from open_inwoner.openklant.models import KlantenSysteemConfig

    existing = {wanted["slug"]: _find(Page, wanted) for wanted in params["pages"]}
    config = KlantenSysteemConfig.get_solo()
    missing_configs = [wanted for wanted in params["pages"] if _missing_app_config(wanted)]
    if params["action"] == "status":
        home = _home(params, existing)
        author = params["author"]
        pages = all(_in_place(wanted, page, home, author) for wanted, page in _pairs(params, existing))
        present = pages and not missing_configs and bool(config.register_contact_email)
        return {"present": present}
    record = params.get("record") or {}
    if params["action"] == "remove":
        _remove(Page, params, record, config)
        mark_urlconf_as_changed()
        return {"present": False}
    _apply(params, existing, missing_configs, config, record)
    # The running web processes load apphook URLs once; this makes them reload on their next request.
    mark_urlconf_as_changed()
    return {"present": True, "record": record}


def _apply(params, existing, missing_configs, config, record):
    home = None
    for wanted, found in _pairs(params, existing):
        page = _create(wanted, _author(params), home) if found is None else found
        if _authored(page, params["author"]):
            _place(wanted, page, home)
        if wanted.get("home"):
            home = page
    record.setdefault("app_configs", [])
    for wanted in missing_configs:
        app_config = _app_config_model(wanted).objects.create(namespace=wanted["namespace"])
        record["app_configs"].append([wanted["apphook"], app_config.pk])
    if not config.register_contact_email:
        record.setdefault("contact_email", config.register_contact_email)
        config.register_contact_email = params["contact_email"]
        config.save()


def _place(wanted, page, home):
    if not wanted.get("home"):
        _put_under(page, home)
    elif not page.is_home:
        page.set_as_homepage()
    _show_in_navigation(page)


def _in_place(wanted, page, home, author):
    if page is None:
        return False
    if not _authored(page, author):
        return True
    placed = page.is_home if wanted.get("home") else home is not None and page.parent_id == home.pk
    return placed and not _contents(page).filter(in_navigation=False).exists()


def _home(params, existing):
    return next((existing[wanted["slug"]] for wanted in params["pages"] if wanted.get("home")), None)


def _authored(page, author):
    return _contents(page).filter(created_by=author).exists()


def _contents(page):
    from cms.models import PageContent

    return PageContent.admin_manager.filter(page=page)


def _put_under(page, home):
    if page.parent_id != home.pk:
        # Treebeard computes the new path from the stored tree fields, which an earlier move changed.
        home.refresh_from_db()
        page.refresh_from_db()
        page.move_page(home, "last-child")


def _show_in_navigation(page):
    # A queryset update: published content of djangocms-versioning refuses a save.
    _contents(page).filter(in_navigation=False).update(in_navigation=True)


def _pairs(params, existing):
    return [(wanted, existing[wanted["slug"]]) for wanted in params["pages"]]


def _find(page_model, wanted):
    found = page_model.objects.filter(application_urls=wanted["apphook"]).first() if wanted.get("apphook") else None
    # The environment's own page with this slug or reverse_id: a second page with either is refused.
    found = found or page_model.objects.filter(urls__slug=wanted["slug"]).first()
    if found is None and _reverse_id(wanted):
        return page_model.objects.filter(reverse_id=_reverse_id(wanted)).first()
    return found


def _reverse_id(wanted):
    return HOME if wanted.get("home") else wanted.get("reverse_id")


def _app_config_model(wanted):
    from cms.apphook_pool import apphook_pool

    return getattr(apphook_pool.get_apphook(wanted["apphook"]), "app_config", None) if wanted.get("apphook") else None


def _missing_app_config(wanted):
    model = _app_config_model(wanted)
    return model is not None and not model.objects.filter(namespace=wanted["namespace"]).exists()


def _author_users(params):
    from django.contrib.auth import get_user_model

    return get_user_model().objects.filter(email=params["author"])


def _author(params):
    user = _author_users(params).first()
    if user is None:
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(email=params["author"], is_active=False)
        user.set_unusable_password()
        user.save()
    return user


def _create(wanted, user, home):
    from cms import api

    kwargs = {
        "title": wanted["title"],
        "template": wanted["template"],
        "language": "nl",
        "slug": wanted["slug"],
        # As Open Inwoner's setup_configuration: a home page outside the navigation hides its children too.
        "in_navigation": True,
        # The side navigation needs a home page with reverse_id HOME.
        "reverse_id": _reverse_id(wanted),
        "created_by": user,
        # The side navigation lists the home page's children.
        "parent": home,
    }
    if wanted.get("redirect"):
        from cms.utils.apphook_reload import reload_urlconf
        from django.urls import reverse

        # The apphook page it points to may be new in this transaction.
        reload_urlconf()
        kwargs["redirect"] = reverse(wanted["redirect"])
    if wanted.get("apphook"):
        kwargs["apphook"] = wanted["apphook"]
        kwargs["apphook_namespace"] = wanted["namespace"]
    page = api.create_page(**kwargs)
    if wanted.get("plugin"):
        content = _contents(page).filter(language="nl").latest("pk")
        plugin = wanted["plugin"]
        placeholder = content.get_placeholders().get(slot=plugin["slot"])
        api.add_plugin(placeholder, plugin["type"], "nl", **plugin.get("fields", {}))
    _publish(page, user)
    return page


def _versions(page):
    from djangocms_versioning.models import Version

    content_pks = list(page.pagecontent_set(manager="admin_manager").values_list("pk", flat=True))
    return Version.objects.filter(object_id__in=content_pks, content_type__model="pagecontent")


def _publish(page, user):
    from djangocms_versioning.constants import DRAFT

    for version in _versions(page):
        if version.state == DRAFT:
            version.publish(user)


def _remove(page_model, params, record, config):
    from cms.models import PageContent

    for apphook, pk in record.get("app_configs", []):
        _app_config_model({"apphook": apphook}).objects.filter(pk=pk).delete()
    authored = PageContent.admin_manager.filter(created_by=params["author"]).values_list("page", flat=True)
    # Children first: deleting a page deletes its subtree.
    for page in page_model.objects.filter(pk__in=list(authored)).order_by("-depth"):
        _versions(page).delete()
        page.delete()
    _author_users(params).delete()
    if "contact_email" in record:
        config.register_contact_email = record["contact_email"]
        config.save()
