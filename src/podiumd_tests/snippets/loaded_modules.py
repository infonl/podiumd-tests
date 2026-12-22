"""Import every module of the app's own packages; report which of params modules were loaded. Params: modules.

Own packages: the installed Django apps outside site-packages. Test and migration modules are skipped.
"""

SKIPPED_PARTS = frozenset(("tests", "migrations", "conftest"))


def _own_packages():
    import sysconfig

    from django.apps import apps

    libraries = tuple({sysconfig.get_paths()["purelib"], sysconfig.get_paths()["platlib"]})
    return sorted(
        {config.name.split(".")[0] for config in apps.get_app_configs() if not config.path.startswith(libraries)}
    )


def _import_all(top, failed):
    import importlib
    import pkgutil

    package = importlib.import_module(top)
    names = [module.name for module in pkgutil.walk_packages(package.__path__, f"{top}.", onerror=failed.append)]
    imported = 0
    for name in names:
        if SKIPPED_PARTS.isdisjoint(name.split(".")):
            try:
                importlib.import_module(name)
            except Exception:  # noqa: BLE001  # the caller reports which modules failed
                failed.append(name)
            else:
                imported += 1
    return imported


def run(params):
    import sys

    own = _own_packages()
    failed = []
    imported = sum(_import_all(top, failed) for top in own)
    return {
        "packages": own,
        "imported": imported,
        "failed": failed,
        "loaded": {name: name in sys.modules for name in params["modules"]},
    }
