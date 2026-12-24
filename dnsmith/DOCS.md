<p align="center">
<img src="https://raw.githubusercontent.com/duczz/ha-dnsmith/main/dnsmith/logo.png" width="360" alt="DNSmith">
</p>

Alle deine Dynamic-DNS-Einträge an einer Stelle. Diese Seite erklärt das
Einrichten, woher die IP-Adressen kommen und was zu tun ist, wenn etwas
klemmt.

## Einrichten

1. App installieren und starten.
2. Auf **Öffnen** klicken — die Oberfläche läuft über Ingress, es ist kein
   Port nach außen offen.
3. **+ Anbieter hinzufügen**, Anbieter suchen, Zugangsdaten eintragen.
4. **Zugangsdaten prüfen** oder **Angaben prüfen** (je nachdem, ob sich der
   Anbieter vorab abfragen lässt), dann **Eintrag anlegen**.

Es gibt keine YAML-Konfiguration. Alles läuft über die Oberfläche.

## Was DNSmith unterstützt

64 Anbieter sind in DNSmith hinterlegt, alle mit eigenem Formular. Drei davon
sind generische Einträge für alles, was nicht eigens aufgeführt ist:

- **Generisches DynDNS2** für jeden Dienst, der das klassische Protokoll
  spricht — Update-URL, Benutzername, Passwort.
- **Eigener HTTP-Provider** für alles Übrige: Methode, Authentifizierung,
  Parameternamen und Erfolgskriterium sind frei einstellbar.
- **Eigener DNS-Server (RFC 2136)** für einen selbst betriebenen autoritativen
  Server (BIND, PowerDNS, Knot, Technitium): DNSmith sendet ein mit TSIG
  signiertes Update. Der Server braucht eine Zone mit erlaubten dynamischen
  Updates, einen TSIG-Schlüssel und eine Adresse, die DNSmith erreicht.

Damit lässt sich praktisch jeder Anbieter anbinden, auch wenn er nicht in der
Liste steht.

## Woher die IP-Adressen kommen

Normalerweise ermittelt DNSmith beide Adressen selbst über das Internet. Unter
**Einstellungen → Woher die IP-Adressen kommen** lässt sich das je
Adressfamilie ändern:

- **Automatisch** — der Normalfall.
- **Aus einer Home-Assistant-Entität** — für Anschlüsse, bei denen der
  Container die Adresse nicht selbst sehen kann. Bei DS-Lite ist das der
  Regelfall: keine öffentliche IPv4, und oft keine IPv6-Route im Container,
  obwohl die Router-Integration die externe Adresse längst kennt. Die Entität
  muss die Adresse als Zustand enthalten.
- **Feste Adresse** — für Anschlüsse mit fester IP.
- **Nicht verwenden** — diese Familie wird gar nicht aktualisiert.

Liefert eine Entität gerade keinen Wert oder etwas, das keine öffentliche
Adresse ist, lässt DNSmith den Eintrag **unangetastet** und schreibt den Grund
in die Übersicht. Einen Eintrag auf etwas Falsches zu setzen wäre schlimmer,
als ihn kurz veralten zu lassen.

## IPv6

IPv6 ist gleichberechtigt, nicht nachgerüstet. Ein Eintrag kann A, AAAA oder
beides pflegen.

**Wenn keine öffentliche IPv6-Adresse gefunden wird**, liegt das fast immer
daran, dass Docker in Home Assistant kein IPv6 hat. Bei Installationen ab
Mitte 2025 ist es voreingestellt; ältere brauchen einmalig:

```
ha docker options --enable-ipv6=true
```

danach einen Neustart des Hosts. DNSmith zeigt diesen Hinweis auch selbst an,
wenn es die Situation erkennt.

## Was die Oberfläche erklärt, statt es dich suchen zu lassen

- **CGNAT.** Liegt deine IPv4 im Bereich 100.64.0.0/10, teilst du sie dir mit
  anderen Kunden. Der DNS-Eintrag lässt sich aktualisieren, erreichbar wird
  dein Anschluss über IPv4 trotzdem nicht. DNSmith sagt das, statt dich
  stundenlang Ports prüfen zu lassen.
- **DS-Lite.** Keine IPv4, aber IPv6: DNSmith schlägt vor, betroffene Einträge
  auf „Nur IPv6“ umzustellen, statt IPv4-Updates dauerhaft scheitern zu lassen.
- **Fehler mit nächstem Schritt.** Statt „HTTP 401“ steht dort, was abgelehnt
  wurde und was zu prüfen ist. Die Originalmeldung bleibt aufklappbar.

## Zugangsdaten

- liegen getrennt von der Konfiguration in `/config/dnsmith/secrets.json`
  mit Rechten 0600,
- werden von der Oberfläche nie zurückgegeben — ein gespeichertes Feld zeigt
  „Gespeichert — leer lassen, um es zu behalten“, nicht den Wert,
- erscheinen in keinem Log; ein Filter entfernt sie auch aus Fehlermeldungen
  und Stacktraces,
- sind im Export standardmäßig **nicht** enthalten. Ein Export mit
  Zugangsdaten ist im Klartext lesbar — behandle ihn wie ein Passwort.

Eine Ausnahme ist ein Schlüssel, der in der **Update-URL** selbst steht
(`?key=…`), möglich bei „Generisches DynDNS2“ und „Eigener HTTP-Provider“. Die
URL ist ein normales Feld und bleibt in der Oberfläche und in `config.json`
lesbar. Im Export ohne Zugangsdaten sind alle Werte hinter dem `?` geschwärzt.
Im Pfad der URL (`/update/abc123…`) wird geschwärzt, was ein Schlüssel sein
kann: der Teil nach einem Wort wie `token` oder `key` und jeder Teil ab 16
Zeichen mit Ziffern und Buchstaben, außer Hostnamen. Ein kürzerer Schlüssel
oder einer nur aus Buchstaben oder nur aus Ziffern kann stehen bleiben. Sieh deshalb vor dem
Weitergeben nach. Im Protokoll wird weniger entfernt, damit es lesbar bleibt:
ein Wert, dessen Name auf einen Schlüssel endet (`?key=…`, `?password=…`), und
eine erkennbar zufällige Zeichenfolge.

Für Cloudflare empfiehlt die Oberfläche ausdrücklich ein API-Token mit der
Berechtigung `Zone → DNS → Edit`, beschränkt auf die betroffene Zone, statt
des Global API Key. Der Hinweis steht direkt am Feld.

### Warum sie nicht verschlüsselt sind

`secrets.json` liegt im Klartext auf der Platte. Das ist kein Versehen,
sondern die gleiche Entscheidung, die Home Assistant selbst trifft:

- Add-on-Optionen legt der Supervisor unverschlüsselt in `/data/options.json`
  ab. Der Schema-Typ `password` maskiert das Feld nur in der Oberfläche.
  Einen Secret-Store oder Schlüsseldienst gibt es in der Add-on-API nicht.
- Home Assistant Core speichert sämtliche Integrations-Zugangsdaten im
  Klartext in `/config/.storage/core.config_entries`.

Ein Schlüssel müsste auf demselben Datenträger neben den Daten liegen, damit
DNSmith ohne Zutun starten kann — und DNSmith muss das echte Passwort bei
jeder Aktualisierung an den Anbieter senden. Verschlüsselung wäre also
Verschleierung, kein Schutz. Wer Dateizugriff auf die Instanz hat, hat
ohnehin `secrets.yaml`, Auth-Tokens und alle Integrationen.

Geschützt wird stattdessen alles, was leichter abfließt: Werte erscheinen
nicht in API-Antworten, nicht in Logs und nicht im Export.

### Zugangsdaten im Backup

`backup: hot` bedeutet, dass `secrets.json` in Home-Assistant-Backups
enthalten ist — im Klartext. Das ist gewollt: ohne die Datei wäre ein Restore
unbrauchbar, und das Backup enthält ohnehin `secrets.yaml` und alle
Integrations-Zugangsdaten. Wer ein Backup außer Haus gibt, nutzt die
verschlüsselten Backups von Home Assistant.

## Sicherheit

- kein `host_network`, keine offenen Ports, kein `privileged`
- eigenes AppArmor-Profil, das vor allem die Netzwerkzugriffe begrenzt. Dateien
  schränkt es im Container nicht ein. Auf dem Gerät sind trotzdem nur die
  beiden Verzeichnisse erreichbar, die der App gehören: ihr
  Konfigurationsordner (`/config`) und `/data`
- kein zweiter Prozess; die Oberfläche antwortet nur dem Ingress-Gateway von
  Home Assistant (172.30.32.2) — andere Apps im internen Netz werden
  abgewiesen, auch wenn sie den Port kennen
- keine vom Nutzer angegebene URL darf ins lokale Netz zeigen:
  jede aufgelöste Adresse wird geprüft, Weiterleitungen werden nicht verfolgt
- **Einzige Ausnahme: der Eintrag „Eigener DNS-Server (RFC 2136)“.** Er
  spricht mit einem DNS-Server, der fast immer im eigenen Netz steht, und darf
  deshalb private Adressen (192.168.x.x, 10.x.x.x, 172.16–31.x.x, 100.64.x.x)
  erreichen. Loopback, Link-Local, Multicast und reservierte Bereiche bleiben
  gesperrt, jede aufgelöste Adresse wird geprüft. Die Ausnahme gilt nur für
  diesen einen Codepfad, nicht für andere Anbieter. Trage dort nur einen
  Server ein, dem du vertraust.

## Aufbau

Ein Prozess in einem Container. Was ein Anbieter technisch verlangt, steht als
Daten im jeweiligen Provider-Manifest und nicht in Programmcode; nur Anbieter,
deren API eine Sitzung oder eine Signatur braucht, haben ein eigenes Modul.

Schlägt ein Update fehl, betrifft das nur den einen Eintrag: die Oberfläche
bleibt erreichbar und zeigt den Grund.

Verzeichnisaufbau und Entwicklung stehen in der
[README auf GitHub](https://github.com/duczz/ha-dnsmith#-aufbau).

## Aktualisieren

**Über das App-Repository installiert:** Home Assistant zeigt eine neue
Version als Update an — ein Klick genügt.

**Manuell installiert:** den Ordner `dnsmith` auf dem Home-Assistant-Gerät
**ersetzen, nicht überkopieren** — also erst löschen, dann den Ordner aus dem
ZIP des neuen Releases hineinlegen. Danach **⋮ → Nach Updates suchen** und das
angebotene Update installieren; das fertige Image wird dabei von ghcr.io
geladen.

Warum ersetzen: Kopieren überschreibt, was es findet, und lässt stehen, was in
der neuen Fassung fehlt. Einige Dateien liest Home Assistant direkt aus diesem
Ordner, etwa das Sicherheitsprofil `apparmor.txt`. Entfällt eine solche Datei
in einer neuen Fassung, bliebe beim Überkopieren die alte wirksam.

## Fehlersuche

**„Die gespeicherte Konfiguration konnte nicht gelesen werden"** — DNSmith
startet dann trotzdem, zeigt aber keine Einträge und speichert nichts. Die
Datei unter `/config/dnsmith/config.json` bleibt dabei unangetastet; der
Hinweis nennt den Grund. Häufigste Ursachen sind eine von Hand bearbeitete
Datei und eine Sicherung aus einer neueren DNSmith-Fassung. Nach dem
Reparieren die App neu starten.

**„Die gespeicherten Zugangsdaten konnten nicht gelesen werden“** — dasselbe
für `/config/dnsmith/secrets.json`. Die Einträge sind dann sichtbar, aber es
wird nichts aktualisiert und nichts gespeichert, bis die Datei repariert oder
aus einer Sicherung zurückgeholt und die App neu gestartet ist.

**Ein Eintrag bleibt auf „noch kein Update"** — DNSmith aktualisiert nur bei
tatsächlicher IP-Änderung. Über **Aktualisieren** lässt sich ein Update
erzwingen.

**Ein Eintrag steht auf „wartet auf Abklingzeit“** — eine Änderung ist
bekannt, das letzte Update liegt aber noch nicht lange genug zurück. Sie geht
zur angezeigten Uhrzeit von selbst raus, über **Aktualisieren** sofort.

**Ein Update ist fehlgeschlagen** — DNSmith versucht es von selbst wieder, die
Übersicht nennt die Uhrzeit des nächsten Versuchs. Bei einer Störung des
Anbieters (keine Antwort, Serverfehler) wächst die Wartezeit von 5 Minuten auf
höchstens 30 Minuten. Der Eintrag ist also höchstens 30 Minuten nach der
Rückkehr des Anbieters wieder aktuell, bei einem Prüfintervall über 30
Minuten entsprechend später. Wurden Zugangsdaten oder Angaben abgelehnt,
gibt es drei Versuche kurz hintereinander (sofort, nach 5 und nach 10
Minuten), danach wird nur noch alle 30 Minuten bis 2 Stunden gefragt, weil
sich das erst durch eine Änderung am Eintrag behebt. **Aktualisieren** fragt
sofort nach. Störungen und Ablehnungen werden getrennt gezählt: wechselt ein
Anbieter zwischen beiden, steigen beide Wartezeiten weiter. Jeder
fehlgeschlagene Versuch steht auch im Protokoll der App, mit Fehlercode, der
Dauer des Versuchs (außer bei einem unerwarteten Fehler) und der Wartezeit bis
zum nächsten Versuch.

**Zugangsdaten korrigiert** — ein Eintrag wird nach dem Speichern sofort
aktualisiert, sobald sich Felder oder Zugangsdaten geändert haben; eine
laufende Wartezeit nach Fehlern oder eine Sperre wird dabei zurückgesetzt.
Nur eine geänderte Bezeichnung löst nichts aus.

**Einen Eintrag vorübergehend anhalten** — in der Bearbeitungsansicht
„Eintrag aktiv" ausschalten. Der Eintrag bleibt gespeichert, der DNS-Eintrag
beim Anbieter unverändert.

**Ist eine Adressfamilie gerade nicht ermittelbar**, etwa weil der
IPv6-Dienst nicht antwortet, bleibt der zuletzt geschriebene Wert beim
Anbieter stehen, und DNSmith sendet nur, was sich tatsächlich geändert hat.
Wurde in der Zwischenzeit die andere Adresse geschrieben, geht die fehlende
einmal zusätzlich raus, sobald sie wieder bekannt ist: manche Anbieter löschen
sie, wenn sie nur von einer hören.
Ist gar keine Adresse bekannt, wird der Anbieter nicht angefragt.

**Nur IPv4 oder nur IPv6 schlägt fehl** — bei Anbietern, die je
Adressfamilie einen eigenen Aufruf brauchen, wird die andere trotzdem
geschrieben. Die technischen Details nennen die betroffene Familie, und
DNSmith versucht es mit ihr erneut. Klappt es dann mit IPv4, geht die
IPv6-Adresse einmal zusätzlich mit, damit am Ende beide stimmen. Ändert sich
während der Wartezeit die Adresse der Familie, die funktioniert, wartet sie
nicht mit, sondern geht im normalen Prüfintervall raus. Ausnahme: Hat der
Anbieter die Zugangsdaten abgelehnt, zu viele Anfragen gemeldet oder gesperrt,
gilt die Wartezeit für beide.

**Mehr im Protokoll sehen** — im Reiter **Konfiguration** der App
`log_level` auf `debug` stellen und die App neu starten. Zugangsdaten werden
auch dann herausgefiltert.

**Der Anbieter sperrt den Zugang** — meist die Folge wiederholter Updates mit
unveränderter Adresse. Intervall verlängern und warten, bis die Sperre
ausläuft.
