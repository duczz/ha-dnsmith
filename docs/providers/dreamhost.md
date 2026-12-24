<!-- Erzeugt von tools/gen_docs.py. Nicht von Hand bearbeiten. -->

# DreamHost

US-Hoster. DNS-Einträge werden über die DreamHost-API geändert.

Website: <https://www.dreamhost.com>

Einordnung: DNS-Anbieter

## Was der Anbieter kann

| | |
|---|---|
| IP-Versionen | IPv4 und IPv6 |
| TTL einstellbar | nein |
| Proxy-Schalter | nein |

## Felder

| Feld | Beschriftung | Typ | Nötig | Bedeutung |
|---|---|---|---|---|
| `key` | API-Key | Zugangsdaten | erforderlich | Nicht dein Panel-Passwort. Im DreamHost-Panel auf der Seite „API Keys“ erzeugen und für „DNS“ die Stufe „Full Access“ wählen. Ältere Keys gelten nicht mehr: DreamHost hat die frühere Schnittstelle abgeschaltet. |

## Ratenbegrenzung

300 Änderungen je Stunde und Konto, Abfragen bis zu 500 je Minute.

---

Stand: 24.12.2026.
