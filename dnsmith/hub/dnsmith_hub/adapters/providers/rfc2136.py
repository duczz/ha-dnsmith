"""RFC 2136 dynamic update ("nsupdate") against a self-run authoritative server.

Not a request block because there is no HTTP here at all: the update is a DNS
message, signed with a TSIG key and sent over UDP or TCP to the server the user
names. BIND, PowerDNS, Knot and Technitium all speak it, which is why this is
one module rather than one provider per server.

This module is the one place in DNSmith that is allowed to talk to an address
in the home network. A self-run name server sits there almost by definition, so
the SSRF guard's "everything not publicly routable is refused" cannot apply.
The exception is deliberately narrow and lives HERE, in `server_allowed()`:

- It is not a flag on ssrf.py and not a parameter of HTTPCaller. Every HTTP
  provider keeps the strict guard, and nothing that is not this module can
  reach the relaxed rule. tests/test_rfc2136.py pins both directions.
- It relaxes only what a name server needs: private and carrier-grade-NAT
  ranges. Loopback, link-local, multicast, reserved, the unspecified address
  and cloud metadata stay refused.
- It keeps the rest of the guard's discipline: the name is resolved once, EVERY
  answer must pass, and the datagram goes to the address that was approved
  rather than to a second resolution (DNS rebinding).

The form says in plain words that this entry talks to a server in the user's
own network; see the manifest.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import socket
from typing import Any

import dns.exception
import dns.message
import dns.name
import dns.query
import dns.rcode
import dns.tsig
import dns.update

from ..base import AdapterError
from .support import Api, Context, succeeded

DEFAULT_PORT = 53
DEFAULT_TTL = 300
TIMEOUT = 10.0

ALGORITHMS = {
    "hmac-sha256": dns.tsig.HMAC_SHA256,
    "hmac-sha384": dns.tsig.HMAC_SHA384,
    "hmac-sha512": dns.tsig.HMAC_SHA512,
    "hmac-sha1": dns.tsig.HMAC_SHA1,
}

# Cloud metadata is link-local and so already refused below, but it is the one
# target worth naming outright, as ssrf.py does.
_METADATA = frozenset({
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("fd00:ec2::254"),
})


_THIS_NETWORK = ipaddress.ip_network("0.0.0.0/8")


def server_allowed(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Whether a name server may be at this address.

    Looser than ssrf.is_public_address on exactly one point: private and
    carrier-grade-NAT space is fine, because that is where the server lives.
    """
    if isinstance(address, ipaddress.IPv6Address):
        # ::ffff:127.0.0.1 is 127.0.0.1, not an IPv6 address to be waved through.
        for inner in (address.ipv4_mapped, address.sixtofour,
                      address.teredo[1] if address.teredo else None):
            if inner is not None:
                return server_allowed(inner)

    if address in _METADATA:
        return False
    # "This network" (0.0.0.0/8) counts as private to the ipaddress module, but
    # no server lives there.
    if address.version == 4 and address in _THIS_NETWORK:
        return False
    return not (
        address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address.is_reserved
    )


def _resolve(host: str, port: int, transport: str) -> list:
    """Every address a name has. A seam for tests; nothing else replaces it."""
    kind = socket.SOCK_STREAM if transport == "tcp" else socket.SOCK_DGRAM
    try:
        infos = socket.getaddrinfo(host, port, type=kind)
    except socket.gaierror as error:
        raise AdapterError(
            "config", f"Der Hostname {host} konnte nicht aufgelöst werden.", detail=str(error),
        ) from error
    addresses = []
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if address not in addresses:
            addresses.append(address)
    return addresses


def approved_addresses(host: str, port: int, transport: str) -> list:
    """Resolve the server and refuse it unless every address passes."""
    host = host.strip()
    if not host:
        raise AdapterError("config", "Es wurde kein DNS-Server angegeben.")

    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        addresses = _resolve(host, port, transport)

    if not addresses:
        raise AdapterError("config", f"Der Hostname {host} konnte nicht aufgelöst werden.")

    # All of them, not the first: one bad answer in a round-robin set would
    # otherwise be enough to reach a host this module must not touch.
    for address in addresses:
        if not server_allowed(address):
            raise AdapterError(
                "config",
                f"{host} zeigt auf {address} — diese Adresse ist für einen DNS-Server nicht "
                "zulässig (Loopback, Link-Local, Multicast oder reserviert).",
            )
    return addresses


def _key(values: dict[str, Any]) -> dns.tsig.Key:
    name = str(values.get("tsig_key_name") or "").strip()
    secret = "".join(str(values.get("tsig_secret") or "").split())
    if not name or not secret:
        raise AdapterError("auth", "Es fehlen Schlüsselname oder Geheimnis für die TSIG-Signatur.")

    algorithm = ALGORITHMS.get(str(values.get("tsig_algorithm") or "hmac-sha256"))
    if algorithm is None:
        raise AdapterError("config", "Unbekannter TSIG-Algorithmus.")

    try:
        decoded = base64.b64decode(secret, validate=True)
        return dns.tsig.Key(dns.name.from_text(name), decoded, algorithm)
    except (binascii.Error, ValueError, dns.exception.DNSException) as error:
        raise AdapterError(
            "config",
            "Das TSIG-Geheimnis ist kein gültiges Base64, oder der Schlüsselname ist ungültig.",
        ) from error


_SIGNATURE_ERRORS = (
    dns.tsig.PeerError, dns.tsig.BadSignature, dns.tsig.BadKey,
    dns.message.UnknownTSIGKey, dns.message.BadTSIG,
)


def _is_signature_problem(error: Exception) -> bool:
    """Whether dnspython refused an answer because of its TSIG.

    The common case is a server that does not accept the key: it answers
    unsigned (NOTAUTH or BADKEY), and dnspython, which expects a signed answer
    to a signed request, raises a FormError saying so rather than returning
    the response code. For the user that is a credentials problem.
    """
    return isinstance(error, _SIGNATURE_ERRORS) or (
        isinstance(error, dns.exception.FormError) and "TSIG" in str(error))


def _send(message, address, port: int, transport: str):
    send = dns.query.tcp if transport == "tcp" else dns.query.udp
    return send(message, str(address), port=port, timeout=TIMEOUT)


# The answer to what the server said, by response code. NOTAUTH is the code a
# server uses both for "I am not authoritative for that zone" and for a TSIG key
# it does not accept, so the message names both.
_REFUSALS = {
    "NOTAUTH": ("auth", "Der Server hat das Update nicht angenommen (NOTAUTH). Prüfe "
                        "Schlüsselname, Algorithmus und Geheimnis, und ob er für die Zone zuständig ist."),
    "REFUSED": ("auth", "Der Server hat das Update abgelehnt (REFUSED). Der Schlüssel darf "
                        "diesen Eintrag vermutlich nicht ändern — prüfe update-policy bzw. allow-update."),
    "NOTZONE": ("config", "Die Zone stimmt nicht (NOTZONE): der Server kennt sie nicht oder der "
                          "Eintrag liegt nicht in ihr."),
    "FORMERR": ("config", "Der Server hat das Update nicht verstanden (FORMERR)."),
    "NOTIMP": ("config", "Der Server unterstützt dynamische Updates nicht (NOTIMP)."),
    "NXDOMAIN": ("not_found", "Der Server meldet, dass der Name nicht existiert (NXDOMAIN)."),
    "SERVFAIL": ("provider_response", "Der Server meldet einen internen Fehler (SERVFAIL)."),
}


def update(api: Api, values: dict[str, Any], ctx: Context):
    # `api` is the HTTP client and is not used: this module has no HTTP path,
    # which is also why none of the HTTP guard's guarantees are inherited.
    try:
        port = int(values.get("port") or DEFAULT_PORT)
        ttl = int(values.get("ttl") or DEFAULT_TTL)
    except (TypeError, ValueError) as error:
        raise AdapterError("config", "Port und TTL müssen ganze Zahlen sein.") from error
    if not 0 < port < 65536:
        raise AdapterError("config", "Der Port muss zwischen 1 und 65535 liegen.")
    transport = str(values.get("transport") or "tcp")
    if transport not in ("tcp", "udp"):
        raise AdapterError("config", "Unbekannter Transport — möglich sind TCP und UDP.")

    zone = dns.name.from_text(str(values.get("zone") or ctx.domain).strip())
    name = dns.name.from_text(ctx.hostname)
    if not name.is_subdomain(zone):
        raise AdapterError(
            "config",
            f"{ctx.hostname} liegt nicht in der Zone {zone.to_text(omit_final_dot=True)}. "
            "Trage unter \"Zone\" die Zone ein, die der Server verwaltet.",
        )

    addresses = approved_addresses(str(values.get("server") or ""), port, transport)
    key = _key(values)

    # One message: delete the rrset, add the new one. The server applies an
    # UPDATE atomically, so the name is never left without an address — and a
    # repeat (the answer was lost, or the next address is tried) changes nothing.
    message = dns.update.UpdateMessage(zone, keyring=key)
    message.replace(name, ttl, ctx.rrtype, ctx.ip)

    failure: Exception | None = None
    for address in addresses:
        try:
            response = _send(message, address, port, transport)
            break
        except (dns.exception.Timeout, OSError, EOFError) as error:
            # EOFError is a TCP connection closed before any answer.
            failure = error
            continue
        except dns.exception.DNSException as error:
            if _is_signature_problem(error):
                raise AdapterError(
                    "auth",
                    "Die Antwort des Servers trägt keine gültige TSIG-Signatur. Schlüsselname, "
                    "Algorithmus und Geheimnis müssen mit dem Server übereinstimmen.",
                    detail=f"{type(error).__name__}: {error}"[:200],
                ) from error
            raise AdapterError(
                "provider_response", "Der DNS-Server hat unverständlich geantwortet.",
                detail=f"{type(error).__name__}: {error}"[:200],
            ) from error
    else:
        if isinstance(failure, dns.exception.Timeout):
            raise AdapterError("timeout", "Der DNS-Server hat nicht rechtzeitig geantwortet.",
                               detail=str(failure)) from failure
        raise AdapterError("network", "Der DNS-Server war nicht erreichbar.",
                           detail=str(failure)) from failure

    code = dns.rcode.to_text(response.rcode())
    if code != "NOERROR":
        kind, message_text = _REFUSALS.get(
            code, ("provider_response", f"Der DNS-Server hat mit {code} geantwortet."))
        raise AdapterError(kind, message_text, detail=code)

    # Anything on the path could have sent a bare NOERROR. Newer dnspython
    # refuses an unsigned answer to a signed request by itself, 2.8.0 does not
    # (measured 2026-11-28), so the check lives here and not in the library.
    # A signature that is present but wrong has already been refused above.
    if not response.had_tsig:
        raise AdapterError(
            "auth",
            "Die Antwort des Servers trägt keine TSIG-Signatur. Ein Server, der das "
            "Update mit diesem Schlüssel angenommen hat, signiert seine Antwort.",
            detail="NOERROR ohne TSIG",
        )
    return succeeded()
