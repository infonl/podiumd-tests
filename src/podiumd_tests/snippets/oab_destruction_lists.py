"""Run-tagged vernietigingslijsten in Open Archiefbeheer: list or delete them, in any status.

The API deletes only a new list, and a list protects the users assigned to it. Actions: list (params prefix: names
starting with it), delete (params name).
"""


def run(params):
    from openarchiefbeheer.destruction.models import DestructionList

    if params["action"] == "list":
        found = DestructionList.objects.filter(name__startswith=params["prefix"])
        return sorted(found.values_list("name", flat=True))
    DestructionList.objects.filter(name=params["name"]).delete()
    return {"deleted": params["name"]}
