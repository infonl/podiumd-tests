# Open requests for podiumd-minikube

## BAG mock: pand, openbare ruimte and woonplaats of Dam 1

The BAG mock answers 404 to the three objects its adres 0363200003761447 links to:

- `GET /lvbag/individuelebevragingen/v2/panden/0363100012168052`
- `GET /lvbag/individuelebevragingen/v2/openbareruimten/0363300000003186`
- `GET /lvbag/individuelebevragingen/v2/woonplaatsen/3594`

ZAC reads each through `GET /rest/bag/{PAND|OPENBARE_RUIMTE|WOONPLAATS}/{id}`, and Open Zaak fetches the same URL to
validate the zaakobject when ZAC links it to a zaak. `tests/component/zac/test_zac_bag.py::test_bag_object_is_linked_once_and_unlinked`
needs them (the ZAC manual offers these BAG object types). Bodies as the BAG API v2 answers them; the real BAG has
these three objects.
