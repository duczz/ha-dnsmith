<!-- Erzeugt von tools/gen_docs.py. Nicht von Hand bearbeiten. -->

# GoDaddy

Großer US-Registrar. Neue Zugänge nutzen einen Personal Access Token.

Website: <https://www.godaddy.com>

Einordnung: Registrar

## Was der Anbieter kann

| | |
|---|---|
| IP-Versionen | IPv4 und IPv6 |
| TTL einstellbar | nein |
| Proxy-Schalter | nein |

## Anmeldeverfahren

Dieser Anbieter kennt mehrere Wege, und sie schließen einander aus — du füllst genau einen aus.

**Personal Access Token** _(empfohlen)_

Felder: `personal_access_token`

Auf developer.godaddy.com unter „API Tokens“ erzeugen, mit den Rechten domains.domain:read und domains.dns:update.

**API-Key und Secret (veraltet)** _(veraltet)_

Felder: `key`, `secret`

Der alte Weg. GoDaddy hat ihn für Domains abgekündigt („through 2026“). Bestehende Einträge laufen weiter, solange GoDaddy den Key annimmt; danach hier auf den Token umstellen.

## Felder

| Feld | Beschriftung | Typ | Nötig | Bedeutung |
|---|---|---|---|---|
| `personal_access_token` | Personal Access Token | Zugangsdaten | je nach Verfahren | — |
| `key` | API-Key (veraltet) | Zugangsdaten | je nach Verfahren | Der öffentliche Teil des Schlüsselpaars von developer.godaddy.com — unbedingt ein Production-Key, kein Test-Key. Form xxxxxxxx_yyyyyyyy; das Format wird streng geprüft. |
| `secret` | API-Secret (veraltet) | Zugangsdaten | je nach Verfahren | Das zugehörige Secret von derselben Seite, nicht dein GoDaddy-Passwort. |

## Ratenbegrenzung

20.000 API-Aufrufe im Monat im kostenlosen Kontingent. Eine Minutengrenze nennt GoDaddy nicht mehr.

## Hinweise

> API-Zugriff setzt ein GoDaddy-Konto mit mindestens einer aktiven Domain voraus. Scheitert die Verbindung mit "Access denied", liegt es meist daran und nicht an den Zugangsdaten.

---

Stand: 24.12.2026.
