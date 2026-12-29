"""Whether any Open Inwoner webhook Subscription is on kanaal zaken."""


def run(_params):
    from notifications.models import Subscription

    return {"present": Subscription.objects.filter(channels__contains=["zaken"]).exists()}
