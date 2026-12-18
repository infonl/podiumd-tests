"""ZAC's websocket: the screen events it pushes to a browser tab, which make its lists update without a reload."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.browser import share_cookies
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.wait import wait_until
from podiumd_tests.zac import LOGGED_IN_USER

if TYPE_CHECKING:
    import requests

    from playwright.sync_api import Page

    from podiumd_tests.json_data import JsonObject

WEBSOCKET_PATH = "/websocket"
# The context argument a test that listens needs: pytest.mark.browser_context_args(**BYPASS_CSP).
BYPASS_CSP = {"bypass_csp": True}
# Seconds the socket may take to open; page.evaluate itself waits without a limit.
OPEN_TIMEOUT = 30
# Opens the socket, sends the subscriptions once it is open, and keeps what arrives and the close code on window.
_OPEN = """([url, subscriptions, timeoutMs]) => new Promise((resolve, reject) => {
  const socket = new WebSocket(url);
  const timer = setTimeout(() => {
    socket.close();
    reject(new Error(`ZAC's websocket did not open within ${timeoutMs / 1000} s`));
  }, timeoutMs);
  window.zacScreenEvents = [];
  socket.onmessage = (message) => window.zacScreenEvents.push(JSON.parse(message.data));
  socket.onopen = () => {
    clearTimeout(timer);
    subscriptions.forEach((subscription) => socket.send(JSON.stringify(subscription)));
    resolve();
  };
  socket.onclose = (closed) => {
    window.zacSocketClosed = `${closed.code} ${closed.reason}`;
    reject(new Error(`ZAC closed the websocket: ${window.zacSocketClosed}`));
  };
})"""
_RECEIVED = "() => ({events: window.zacScreenEvents, closed: window.zacSocketClosed || null})"


def websocket_url(zac_url: str) -> str:
    """Return the URL of ZAC's websocket: ZAC's URL with ws or wss for http or https."""
    return f"ws{zac_url.removeprefix('http')}{WEBSOCKET_PATH}"


def subscription(resource: str) -> JsonObject:
    """Return ZAC's subscription message for every change (opcode and objectType ANY) of the resource."""
    return {
        "subscriptionType": "CREATE",
        "event": {"opcode": "ANY", "objectType": "ANY", "objectId": {"resource": resource}},
    }


def listen(page: Page, http: requests.Session, zac_url: str, resources: list[str]) -> None:
    """Open ZAC's websocket in the page as the session's user, and subscribe to the resources' changes.

    The page opens a JSON page of ZAC first: the socket needs ZAC's origin, and ZAC's app would open its own socket.
    The page's context needs bypass_csp (BYPASS_CSP): the edge gives the JSON answer the file CSP default-src 'none'.
    A page that Playwright serves itself does not work: Chromium's local network access check blocks its socket.
    """
    share_cookies(http, page)
    page.goto(zac_url + LOGGED_IN_USER)
    subscriptions = [subscription(resource) for resource in resources]
    page.evaluate(_OPEN, [websocket_url(zac_url), subscriptions, OPEN_TIMEOUT * 1000])


def pushed(page: Page) -> list[JsonObject]:
    """Return the screen events ZAC pushed to the page's socket; fails once ZAC closed it."""
    received = cast("JsonObject", page.evaluate(_RECEIVED))
    if received["closed"]:
        msg = f"ZAC closed the websocket: {received['closed']}"
        raise AssertionError(msg)
    return entries(received["events"])


def wait_pushed(page: Page, object_type: str, resources: list[str], *, timeout: float) -> list[JsonObject]:
    """Wait until ZAC pushed a screen event of the objectType about each resource; return one event per resource."""

    def found() -> list[JsonObject] | None:
        about = {
            str(section(event, "objectId").get("resource")): event
            for event in pushed(page)
            if event.get("objectType") == object_type
        }
        return [about[resource] for resource in resources] if set(resources) <= set(about) else None

    return wait_until(found, timeout=timeout, description=f"ZAC's push of {object_type} for {', '.join(resources)}")
