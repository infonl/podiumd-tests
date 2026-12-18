"""CVE-2026-49825: whether lxml_html_clean's Cleaner(safe_attrs_only=False) keeps a javascript: URL in xlink:href.

Fixed by lxml_html_clean 0.4.5 together with lxml 6.1.1; the default Cleaner (safe_attrs_only=True) is not affected.
Params: none. version is None when lxml_html_clean is not installed.
"""

PAYLOAD = '<svg xmlns:xlink="http://www.w3.org/1999/xlink"><a xlink:href="javascript:alert(1)">x</a></svg>'


def run(_params):
    from importlib import metadata

    try:
        version = metadata.version("lxml_html_clean")
    except metadata.PackageNotFoundError:
        return {"version": None, "lxml": None, "keeps_javascript": False}
    from lxml_html_clean import Cleaner

    cleaned = Cleaner(safe_attrs_only=False).clean_html(PAYLOAD)
    return {"version": version, "lxml": metadata.version("lxml"), "keeps_javascript": "javascript:" in cleaned}
