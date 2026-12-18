"""Run Open Inwoner's interactive configuration checks as its admin does, also while ENABLE_INTERACTIVE_CHECKS is off.

Params: bsn, kvk_number. Returns {identifier: {"success", "message"}} for every registered check; fetch_userfeed runs
for the account with the bsn.
"""


def run(params):
    from maykin_config_checks.registry import registry
    from open_inwoner.accounts.models import User
    from open_inwoner.haalcentraal.models import HaalCentraalConfig
    from open_inwoner.kvk.models import KvKConfig
    from open_inwoner.openzaak.models import OpenZaakConfig

    bsn = {"bsn": params["bsn"]}
    inputs = {
        "fetch_brp": (bsn, HaalCentraalConfig.get_solo()),
        "fetch_cases": (bsn, OpenZaakConfig.get_solo()),
        "fetch_company": ({"kvk_number": params["kvk_number"]}, KvKConfig.get_solo()),
        "fetch_userfeed": ({}, User.objects.filter(bsn=params["bsn"]).first()),
    }
    results = {}
    for check in registry.get_checks():
        data, instance = inputs.get(check.identifier, ({}, None))
        result = check().run(data, instance=instance)
        results[check.identifier] = {"success": result.success, "message": str(result.message)}
    return results
