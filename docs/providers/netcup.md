<!-- Erzeugt von tools/gen_docs.py. Nicht von Hand bearbeiten. -->

# netcup

Deutscher Hoster. Braucht API-Schlüssel und API-Passwort — zwei verschiedene Dinge.

Website: <https://www.netcup.com>

Einordnung: deutschsprachig, DNS-Anbieter

## Was der Anbieter kann

| | |
|---|---|
| IP-Versionen | IPv4 und IPv6 |
| TTL einstellbar | nein |
| Proxy-Schalter | nein |

## Felder

| Feld | Beschriftung | Typ | Nötig | Bedeutung |
|---|---|---|---|---|
| `customer_number` | Kundennummer | Text | erforderlich | Die netcup-Kundennummer, wie sie im Kundenkonto oben steht. Beispiel: `111111`. |
| `api_key` | API-Key | Zugangsdaten | erforderlich | Der Schlüssel, der deinen API-Zugang identifiziert. Im netcup Customer Control Panel im API-Bereich erzeugen; mehrere Keys sind möglich. Gemeint ist der Abschnitt „Legacy API Keys“, nicht der neuere für CloudDNS. |
| `password` | API-Passwort | Zugangsdaten | erforderlich | Ausdrücklich nicht dein Kontopasswort. netcup erlaubt genau ein API-Passwort pro Konto; es gilt für alle deine API-Keys und wird ebenfalls im CCP im API-Bereich erzeugt. |

## Hinweise

> Gilt nur für Domains mit den bisherigen DNS-Einstellungen. netcup stellt Domains schrittweise auf CloudDNS um; sie brauchen eine andere Schnittstelle, die DNSmith noch nicht unterstützt. Du erkennst sie im CCP bei der Domain am Reiter „CloudDNS“ statt „DNS“.

---

Stand: 24.12.2026.
