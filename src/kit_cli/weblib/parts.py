"""Part data from distributor APIs. Keys come from the machine config, `[web]`."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any

from kit_cli.errors import USAGE, KitError
from kit_cli.weblib import fetch

MOUSER = "https://api.mouser.com/api/v1/search/partnumber"
DIGIKEY_TOKEN = "https://api.digikey.com/v1/oauth2/token"  # noqa: S105 -- an address
DIGIKEY_SEARCH = "https://api.digikey.com/products/v4/search/keyword"
LIMIT = 5


def _json(url: str, data: bytes, headers: dict[str, str]) -> dict[str, Any]:
    reply = fetch.send(url, data, headers)
    where = url.split("?", 1)[0]  # a query may carry a key: never print it
    if reply.status >= fetch.REDIRECT:
        code = fetch.BLOCKED if reply.status in (401, 403, 429) else fetch.UNREACHABLE
        raise KitError(f"{where}: HTTP {reply.status}: check the key and the daily limit", code)
    return json.loads(reply.body)


def mouser(part: str, key: str) -> list[dict[str, Any]]:
    body = json.dumps({"SearchByPartRequest": {"mouserPartNumber": part}}).encode()
    found = _json(f"{MOUSER}?{urllib.parse.urlencode({'apiKey': key})}", body, {"Content-Type": "application/json"})
    if found.get("Errors"):
        raise KitError(f"Mouser: {found['Errors'][0].get('Message', 'refused')}", fetch.BLOCKED)
    return [
        {
            "source": "mouser",
            "maker": item.get("Manufacturer"),
            "part": item.get("ManufacturerPartNumber"),
            "description": item.get("Description"),
            "datasheet": item.get("DataSheetUrl") or None,
            "page": item.get("ProductDetailUrl"),
            "status": item.get("LifecycleStatus"),
            "attributes": {a.get("AttributeName"): a.get("AttributeValue") for a in item.get("ProductAttributes") or []},
        }
        for item in (found.get("SearchResults") or {}).get("Parts", [])[:LIMIT]
    ]


def digikey(part: str, client: str, secret: str) -> list[dict[str, Any]]:
    form = urllib.parse.urlencode({"client_id": client, "client_secret": secret, "grant_type": "client_credentials"}).encode()
    token = _json(DIGIKEY_TOKEN, form, {"Content-Type": "application/x-www-form-urlencoded"})["access_token"]
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}", "X-DIGIKEY-Client-Id": client}
    found = _json(DIGIKEY_SEARCH, json.dumps({"Keywords": part, "Limit": LIMIT}).encode(), headers)
    return [
        {
            "source": "digikey",
            "maker": (item.get("Manufacturer") or {}).get("Name"),
            "part": item.get("ManufacturerProductNumber"),
            "description": (item.get("Description") or {}).get("ProductDescription"),
            "datasheet": item.get("DatasheetUrl") or None,
            "page": item.get("ProductUrl"),
            "status": (item.get("ProductStatus") or {}).get("Status"),
            "attributes": {p.get("ParameterText"): p.get("ValueText") for p in item.get("Parameters") or []},
        }
        for item in found.get("Products", [])[:LIMIT]
    ]


def search(part: str, keys: dict[str, Any]) -> list[dict[str, Any]]:
    """Every configured source's answers. One source failing does not hide the other's."""
    asks = []
    if keys.get("mouser_key"):
        asks.append(lambda: mouser(part, keys["mouser_key"]))
    if keys.get("digikey_id") and keys.get("digikey_secret"):
        asks.append(lambda: digikey(part, keys["digikey_id"], keys["digikey_secret"]))
    if not asks:
        raise KitError("no API key: set mouser_key, or digikey_id and digikey_secret, under [web] in the machine config", USAGE)
    found: list[dict[str, Any]] = []
    errors: list[KitError] = []
    for ask in asks:
        try:
            found.extend(ask())
        except KitError as error:
            errors.append(error)
    if not found and errors:
        raise errors[0]
    if not found:
        raise KitError(f"no distributor lists {part!r}", fetch.NOT_FOUND)
    return found
