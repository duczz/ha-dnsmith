<!-- Erzeugt von tools/gen_docs.py. Nicht von Hand bearbeiten. -->

# DDNSS.de

Kostenloser deutscher DDNS-Dienst mit eigenen Domains.

Website: <https://ddnss.de>

Einordnung: deutschsprachig, kostenlos, DynDNS2

## Was der Anbieter kann

| | |
|---|---|
| IP-Versionen | IPv4 und IPv6 |
| TTL einstellbar | nein |
| Proxy-Schalter | nein |

## Felder

| Feld | Beschriftung | Typ | Nötig | Bedeutung |
|---|---|---|---|---|
| `username` | Update-Benutzername | Text | erforderlich | Nicht die Anmeldung der Website: Im Control Center auf der Seite „Update-Zugangsdaten“ anlegen. Zugangsdaten aus der Zeit vor dem Umbau von ddnss.de gelten weiter. |
| `password` | Update-Passwort | Zugangsdaten | erforderlich | Steht auf derselben Seite. ddnss.de bietet dort auch einen Update-Key an, DNSmith braucht aber Benutzername und Passwort. |
| `dual_stack` | Dual Stack | Ja/Nein | optional | Beispiel: `false`. |

## Ratenbegrenzung

DDNSS verlangt mindestens fünf Minuten Abstand zwischen zwei Updates und erlaubt je Host 60 Änderungen in 24 Stunden.

Kürzestes sinnvolles Intervall: 5m.

---

Stand: 24.12.2026.
