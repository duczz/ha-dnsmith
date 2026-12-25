<!-- Erzeugt von tools/gen_docs.py. Nicht von Hand bearbeiten. -->

# Dynu

Kommerzieller DDNS-Anbieter mit kostenlosem Tarif, eigenen Domains und DynDNS2-kompatibler Schnittstelle.

Website: <https://www.dynu.com>

Einordnung: kommerziell, kostenlos, DynDNS2

## Was der Anbieter kann

| | |
|---|---|
| IP-Versionen | IPv4 und IPv6 |
| TTL einstellbar | nein |
| Proxy-Schalter | nein |

## Verfahren

Dieser Anbieter bietet mehr als einen Weg, den Eintrag zu aktualisieren. Welche Felder zu welchem gehören, steht dort als "nur bei mode = ...".

- **Bei Dynu angelegte Domain** _(Vorgabe)_
- **Subdomain mit eigenem DNS-Eintrag**

## Felder

| Feld | Beschriftung | Typ | Nötig | Bedeutung |
|---|---|---|---|---|
| `mode` | Was wird aktualisiert? | Auswahl | optional | Standard ist der unter "DDNS Services" angelegte Name, z. B. beispiel.ddnsgeek.com. "Subdomain mit eigenem DNS-Eintrag" ist für Namen darunter, z. B. nas.beispiel.ddnsgeek.com: als Domain dann beispiel.ddnsgeek.com eintragen, als Subdomain nas. Der A- oder AAAA-Eintrag muss bei Dynu schon existieren, sonst meldet Dynu Erfolg, ohne etwas zu ändern. Steht bei einem gespeicherten Eintrag der ganze Name im Feld Domain, bitte einen neuen Eintrag anlegen. Vorgabe: `domain`. |
| `username` | Benutzername | Text | erforderlich | Der Benutzername des Dynu-Accounts. |
| `password` | Passwort oder IP-Update-Passwort | Zugangsdaten | erforderlich | Dynu empfiehlt ein eigenes IP-Update-Passwort statt des Account-Passworts. Es steht im Control Panel unter "IP Update Password". |
| `group` | Gruppe | Text | optional (nur bei mode = domain) | Nur nötig, wenn mehrere Hostnamen in einer Dynu-Gruppe gemeinsam aktualisiert werden sollen. Sonst leer lassen. |

## Hinweise

> Wichtig bei Dynu: Die Hauptdomain (z. B. beispiel.ddnsgeek.com) wird über den DDNS-Dienst aktualisiert. Falls auf dynu.com unter "Control Panel" → "DDNS Services" → [Domain anklicken] im unteren Abschnitt "DNS Records" manuelle A- oder AAAA-Einträge für die Domain existieren (erkennbar am Button "Remove DNS Record"), überschreiben diese die dynamische IP. Diese manuellen Records müssen dort einmalig per "Remove DNS Record" gelöscht werden, damit Dynu die dynamische IP für die Domain übernimmt.

> Subdomains ohne eigenen DNS-Eintrag brauchen keinen Eintrag in DNSmith: Ist bei Dynu "Wildcard" aktiv, folgen sie der Hauptdomain.

> Dynu meldet auch einen unbekannten Hostnamen als abgelehnte Zugangsdaten. Stimmt das Passwort, dann Domain, Subdomain und die Auswahl "Was wird aktualisiert?" prüfen.

---

Stand: 24.12.2026.
