"""Open Formulieren's own checks of its live forms (the bin/report_*.py scripts of its image).

Returns {"defects": {script: output}, "review": {script: output}} with only the scripts that found something:
defects are broken now, review is what the script says to check before or after an upgrade. Params: none.
"""

DEFECTS = (
    "report_component_problems",
    "report_invalid_form_logic",
    "report_file_component_inconsistent_catalogues",
)
REVIEW = (
    "report_conditional_eq_properties",
    "report_logic_with_deprecated_clear_on_hide_behavior",
)
# report_component_problems' main() needs its command line options.
OPTIONS = {"report_component_problems": {"component_types": (), "check_html_usage": False}}
# A live form is active and not deleted; a form definition counts when a live form uses it.
LIVE = {
    "Form": {"active": True, "_is_deleted": False},
    "FormDefinition": {"formstep__form__active": True, "formstep__form___is_deleted": False},
}


def _found(names):
    import contextlib
    import importlib
    import io

    found = {}
    for name in names:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            ok = importlib.import_module(name).main(skip_setup=True, **OPTIONS.get(name, {}))
        if not ok:
            found[name] = output.getvalue()[-2000:]
    return found


def _live_rows(manager, live):
    all_rows = type(manager).get_queryset
    return lambda: all_rows(manager).filter(**live).distinct()


def run(_params):
    import contextlib
    import sys

    from unittest import mock

    from openforms.forms import models

    sys.path.insert(0, "/app/bin")
    # The scripts read every form and form definition, also of deleted forms: their managers show only the live ones.
    with contextlib.ExitStack() as patched:
        for model, live in LIVE.items():
            manager = getattr(models, model).objects
            patched.enter_context(mock.patch.object(manager, "get_queryset", _live_rows(manager, live)))
        return {"defects": _found(DEFECTS), "review": _found(REVIEW)}
