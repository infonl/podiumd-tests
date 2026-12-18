"""Open Inwoner's search: products by name and keyword, filtering on onderwerp, feedback, switching it off.

Ported from TA interaction 107 and regression 161 (the anonymous search) and the draaiboek's Portaal
search cases. The products and categories are the test's own (snippet oi_search_data); search
needs the onderwerpen page with ProductsApphook (bootstrap openinwoner-cms-pages) to link its hits.
One test switches search off for the whole site, so the module runs on one worker.
"""

from __future__ import annotations

import re
import secrets

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests import defects
from podiumd_tests.bootstrap.openinwoner import SITE_CONFIGURATION
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.openinwoner import PORTAAL
from podiumd_tests.openinwoner import search_data
from podiumd_tests.openinwoner import search_page
from podiumd_tests.openinwoner import set_config_fields
from podiumd_tests.responses import expect_status
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterator

    import requests

    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("openinwoner", "cluster"),
    pytest.mark.xdist_group("openinwoner-search"),
]

# Words that occur only in the test's own products; a hex suffix keeps runs apart. Their first
# letters differ: the index also matches word prefixes (edge n-grams).
SUFFIX = secrets.token_hex(3)
PASPOORT, GROFVUIL = f"paspoort{SUFFIX}", f"grofvuil{SUFFIX}"
KEYWORD, BOTH = f"reisdocument{SUFFIX}", f"beide{SUFFIX}"
# The name of the passport's onderwerp (category).
BURGERZAKEN = f"Burgerzaken {SUFFIX}"
# A typo within the first three letters: a query sharing a word's first three letters finds it by prefix.
MISSPELT = "Paaspoort"
# Each Open Inwoner process caches SiteConfiguration for SOLO_CACHE_TIMEOUT (5 s) in local memory.
SOLO_TIMEOUT = 30


@pytest.fixture(scope="module", name="categories")
def fixture_categories(
    podiumd_env: Environment, run_tag: str, need_bootstrap: Callable[..., None]
) -> Iterator[dict[str, str]]:
    """Two published products in their own categories; the categories' slugs by name."""
    need_bootstrap("openinwoner-cms-pages")
    tag = f"{run_tag}-zoeken"
    products: list[dict[str, object]] = [
        {"name": f"Paspoort {PASPOORT} {BOTH}", "keywords": [KEYWORD], "category": BURGERZAKEN},
        {"name": f"Grofvuil {GROFVUIL} {BOTH}", "category": f"Afval {SUFFIX}"},
    ]
    created = search_data(podiumd_env, "apply", tag, products)
    yield {name: str(slug) for name, slug in section(created, "categories").items()}
    search_data(podiumd_env, "remove", tag)


def hits(http: requests.Session, urls: dict[str, str], **params: str) -> list[str]:
    """The names of the test's products on the results page of a search."""
    html = search_page(http, urls["openinwoner"], **params)
    return sorted(set(re.findall(rf"(?:Paspoort|Grofvuil) \w+{SUFFIX}", html)))


@pytest.mark.parametrize("query", ["informatie", "ptest-xyzzy-geen-resultaat"])
@pytest.mark.source(
    "TA interaction/107-portaal-zoeken.spec.ts",
    "The portal search page answers and renders its search form, also for a query without matches.",
)
@pytest.mark.source(
    "TA regression/161-portaal-low-prio-coverage.spec.ts",
    "Search accepts a query on information content; a query without matches shows a follow-up message with tips.",
)
@pytest.mark.scenario("""
    Given a visitor of Open Inwoner
    When the visitor searches for a word, with or without matches
    Then the results page shows the search form
    And a search without matches says that nothing was found
""")
def test_search_answers(http: requests.Session, urls: dict[str, str], query: str) -> None:
    """Search answers with its form; a query without hits says so (TA int-107, reg-161c/d)."""
    html = expect_status(http.get(f"{urls['openinwoner']}/search/", params={"query": query}), HTTPStatus.OK).text
    assert 'name="query"' in html
    if "geen" in query:
        assert "We konden geen zoekresultaten vinden" in html


@pytest.mark.tc("OI-092")
@pytest.mark.usefixtures("categories")
@pytest.mark.parametrize(
    "query",
    [
        pytest.param(PASPOORT, id="name"),
        pytest.param(KEYWORD, id="keyword"),
        pytest.param(
            BURGERZAKEN,
            id="onderwerp",
            marks=[
                pytest.mark.source(PORTAAL, "Er kan gezocht worden op onderwerpen"),
                pytest.mark.xfail(
                    strict=True,
                    raises=DefectSymptomError,
                    reason="[open-inwoner-9] Open Inwoner 2.5.1: the search matches a product's name, summary,"
                    " content and keywords, not the names of its onderwerpen (ProductSearch.fields); not yet"
                    " reported upstream",
                ),
            ],
        ),
    ],
)
@pytest.mark.source("draaiboek OI-092", "Portal search can search on products.")
@pytest.mark.scenario("""
    Given two published products of different onderwerpen in Open Inwoner
    When a visitor searches for a word of a product's name, its keyword or the name of its onderwerp
    Then only that product is found
""")
def test_search_finds_a_product(http: requests.Session, urls: dict[str, str], query: str) -> None:
    """A product is found by a word of its name, its keyword and its onderwerp's name, and only that product."""
    found = hits(http, urls, query=query)
    with defects.symptom():
        assert found == [f"Paspoort {PASPOORT}"]


@pytest.mark.tc("OI-093", "OI-095")
@pytest.mark.source("draaiboek OI-093", "Portal search can search on onderwerpen.")
@pytest.mark.source("draaiboek OI-095", "Portal search results can be filtered.")
@pytest.mark.scenario("""
    Given two published products of different onderwerpen in Open Inwoner
    When a visitor searches for a word both products contain
    Then both products are found
    When the visitor filters the results on one onderwerp
    Then only that onderwerp's product is found
""")
def test_results_filter_on_onderwerp(http: requests.Session, urls: dict[str, str], categories: dict[str, str]) -> None:
    """Both products match; filtering on an onderwerp (category) keeps only that onderwerp's product."""
    assert hits(http, urls, query=BOTH) == [f"Grofvuil {GROFVUIL}", f"Paspoort {PASPOORT}"]
    afval = categories[f"Afval {SUFFIX}"]
    assert hits(http, urls, query=BOTH, categories=afval) == [f"Grofvuil {GROFVUIL}"]


@pytest.mark.tc("OI-094")
@pytest.mark.source("draaiboek OI-094", "Feedback can be given on a portal search.")
@pytest.mark.scenario("""
    Given a search in Open Inwoner that finds a product
    When the visitor gives positive feedback with a remark on the results
    Then Open Inwoner stores the feedback with the search it was given on
""")
@pytest.mark.usefixtures("categories")  # results to give feedback on
def test_feedback_on_a_search_is_stored(
    http: requests.Session, urls: dict[str, str], podiumd_env: Environment, run_tag: str
) -> None:
    """Feedback given on a results page is kept with the search it was given on."""
    search = f"{urls['openinwoner']}/search/?query={PASPOORT}"
    page = expect_status(http.get(search), HTTPStatus.OK).text
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
    assert token, "no feedback form on the results page"
    remark = f"{run_tag}-zoeken nuttig"
    form = {"csrfmiddlewaretoken": token[1], "positive": "true", "remark": remark}
    expect_status(http.post(search, data=form, headers={"Referer": search}), HTTPStatus.OK)
    stored = entries(search_data(podiumd_env, "feedback", f"{run_tag}-zoeken")["feedback"])
    assert [(f["positive"], f["remark"]) for f in stored] == [(True, remark)]
    assert PASPOORT in str(stored[0]["query"])


@pytest.mark.tc("OI-097")
@pytest.mark.usefixtures("categories")
@pytest.mark.xfail(
    strict=True,
    reason="[open-inwoner-3] Open Inwoner offers no 'did you mean': a search without hits shows fixed tips only; its"
    " fuzzy matching lives in the autocomplete, not on the results page",
)
@pytest.mark.source("draaiboek OI-097", "Without results for a search, the portal suggests what was probably meant.")
@pytest.mark.scenario("""
    Given a published product in Open Inwoner
    When a visitor searches for the product's name with a typo in its first letters
    Then the results page says nothing was found
    And it suggests the product that was probably meant
""")
def test_no_results_suggest_what_was_meant(http: requests.Session, urls: dict[str, str]) -> None:
    """A misspelt search without hits suggests the product that was probably meant."""
    html = expect_status(http.get(f"{urls['openinwoner']}/search/", params={"query": MISSPELT}), HTTPStatus.OK).text
    content = html.split('<main id="content"')[1].split("</main>")[0]
    assert "We konden geen zoekresultaten vinden" in content
    assert PASPOORT in content


def _restore_search(podiumd_env: Environment, old: dict[str, object], search_on: Callable[[], bool]) -> None:
    """Set the search settings back and wait until the search answers again."""
    set_config_fields(podiumd_env, SITE_CONFIGURATION, **old)
    wait_until(search_on, timeout=SOLO_TIMEOUT, description="search back on")


@pytest.mark.tc("OI-098", "OI-099")
@pytest.mark.source(
    "draaiboek OI-098", "After search is switched off in the admin, the end user cannot use the search function."
)
@pytest.mark.source(
    "draaiboek OI-099",
    "After search is switched off in the admin, the end user cannot use direct links to overview pages.",
)
@pytest.mark.scenario("""
    Given search is switched off in the Open Inwoner admin
    When a visitor opens the search page
    Then the portal answers page not found
    And the homepage shows no search form
""")
def test_search_can_be_switched_off(http: requests.Session, urls: dict[str, str], podiumd_env: Environment) -> None:
    """With search switched off in the admin, the search page and links to it answer 404, and the form is gone."""
    search = f"{urls['openinwoner']}/search/"

    def is_search_answering(status: HTTPStatus) -> bool:
        return http.get(search, params={"query": PASPOORT}).status_code == status

    def is_form_shown() -> bool:
        return 'id="search-form"' in expect_status(http.get(f"{urls['openinwoner']}/"), HTTPStatus.OK).text

    old = set_config_fields(podiumd_env, SITE_CONFIGURATION, search_enabled=False)
    try:
        wait_until(
            lambda: is_search_answering(HTTPStatus.NOT_FOUND) and not is_form_shown(),
            timeout=SOLO_TIMEOUT,
            description="search off",
        )
    finally:
        _restore_search(podiumd_env, old, lambda: is_search_answering(HTTPStatus.OK))
