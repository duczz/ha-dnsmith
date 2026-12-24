"""DreamHost.

Not a request block because every write is asynchronous: the API answers 202
with a task and does the work afterwards. The change can still fail then, so
the answer to the write says that DreamHost took the job, not that the record
changed. The task has to be asked until it is through.

This is the /v1 API. The one before it (a single address with a cmd parameter)
is gone, and the keys made for it went with it: a key from then is refused
here like a wrong one, which is why the message names that case.
"""

from __future__ import annotations

import ipaddress
import json
import time
import urllib.parse
from typing import Any

from ..base import AdapterError
from .support import Api, Context, ask_after_accept, succeeded

BASE = "https://api.dreamhost.com/v1"

# DreamHost's own example takes six seconds. The budget is the upper bound for
# one record, because a scheduler pass must not hang on it.
POLL_INTERVAL = 1.0
POLL_BUDGET = 20.0


def update(api: Api, values: dict[str, Any], ctx: Context, *, sleep=time.sleep):
    api = api.with_headers(Authorization=f"Bearer {values['key']}", Accept="application/json")
    zone = f"{BASE}/dns/{urllib.parse.quote(ctx.domain, safe='')}"
    # Names are relative to the zone, and the zone itself is "@".
    name = ctx.subdomain or "@"

    listing = _call(api, zone, params={"name": name, "type": ctx.rrtype})
    records = [entry for entry in (listing or {}).get("data") or []
               if isinstance(entry, dict)
               and str(entry.get("name", "")).lower() == name.lower()
               and entry.get("type") == ctx.rrtype]

    # Any of them, not just the first: setting a second record to an address
    # the name already has is refused as a duplicate.
    if any(_same_address(entry.get("value"), ctx.ip) for entry in records):
        return succeeded("Der Eintrag war bereits aktuell.")

    target = {"name": name, "type": ctx.rrtype, "fields": {"ip": ctx.ip}}
    if not records:
        _finish(api, _call(api, zone, method="POST", json_body={"records": [target]}), sleep)
        return succeeded("Der Eintrag wurde beim Anbieter angelegt.")

    current = next((entry for entry in records if not entry.get("isProtected")), None)
    if current is None:
        raise _protected()
    _finish(api, _call(api, zone, method="PUT", json_body={
        # The value exactly as it was listed: that is what identifies a record.
        "currentRecord": {"name": current["name"], "type": ctx.rrtype,
                          "value": current["value"]},
        "newRecord": target,
    }), sleep)
    return succeeded()


def _same_address(value: Any, wanted: str) -> bool:
    try:
        return ipaddress.ip_address(str(value)) == ipaddress.ip_address(wanted)
    except ValueError:
        return False


def _protected() -> AdapterError:
    return AdapterError(
        "config",
        "Dieser Eintrag ist bei DreamHost nicht änderbar. "
        "Solche Einträge verwaltet DreamHost selbst.",
    )


def _call(api: Api, url: str, **kwargs: Any) -> Any:
    """One call, with the refusals DreamHost gives a reason for."""
    status, body = api.call(url, **kwargs)
    detail = body[:200]
    try:
        answer = json.loads(body) if body.strip() else None
    except ValueError:
        answer = None
    code = str(answer.get("code") or "") if isinstance(answer, dict) else ""

    if status == 401:
        raise AdapterError(
            "auth",
            "DreamHost hat den API-Key abgelehnt. Keys der früheren Schnittstelle "
            "gelten nicht mehr, es braucht einen neuen.",
            detail=detail,
        )
    if status == 403 and code == "dns_record_protected":
        raise _protected()
    if status == 403:
        raise AdapterError(
            "auth",
            "DreamHost lässt diesen API-Key den Eintrag nicht ändern. Er braucht "
            "im Panel für „DNS“ die Stufe „Full Access“.",
            detail=detail,
        )
    if status == 404 and code == "domain_not_found":
        raise AdapterError(
            "not_found", "Diese Domain gibt es im DreamHost-Konto des API-Keys nicht.",
            detail=detail,
        )
    if status == 404:
        raise AdapterError("not_found", "Den Eintrag gibt es bei DreamHost nicht.", detail=detail)
    if status == 409 and code == "dns_record_coexistence_not_allowed":
        raise AdapterError(
            "config",
            "Unter diesem Namen steht bei DreamHost schon ein Eintrag, der keinen "
            "zweiten neben sich duldet, etwa ein CNAME.",
            detail=detail,
        )
    if status == 429:
        raise AdapterError(
            "rate_limit", "DreamHost hat zu viele Anfragen erhalten.", detail=detail)
    if status not in (200, 202) or not isinstance(answer, dict):
        raise AdapterError(
            "provider_response", f"DreamHost hat mit HTTP {status} geantwortet.", detail=detail)
    return answer


def _finish(api: Api, task: dict[str, Any], sleep) -> None:
    """Wait until the change is through, or say why it is not."""
    deadline = time.monotonic() + POLL_BUDGET

    while True:
        status = str(task.get("status") or "")
        if status == "success":
            return
        # The list of states may grow, so only the ones that mean "over"
        # count as failed. An unknown one is asked about again.
        if status in ("failure", "died", "killed", "canceled"):
            raise AdapterError(
                "provider_response",
                "DreamHost hat die Änderung angenommen, aber nicht zu Ende geführt.",
                detail=f"Task {task.get('taskId')}: {status}",
            )
        if not task.get("taskId") or time.monotonic() >= deadline:
            raise AdapterError(
                "timeout",
                "DreamHost hat die Änderung angenommen, sie war aber nach "
                f"{POLL_BUDGET:.0f} Sekunden noch nicht abgeschlossen. Der Eintrag kann "
                "trotzdem gesetzt worden sein.",
            )
        sleep(POLL_INTERVAL)
        number = urllib.parse.quote(str(task["taskId"]), safe="")
        task = ask_after_accept("DreamHost", lambda: _call(api, f"{BASE}/tasks/{number}"))
