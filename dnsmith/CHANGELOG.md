# Changelog

Alle nennenswerten Änderungen an diesem Projekt werden hier festgehalten.

## [0.1.7] - 2026-12-25

### Neu
- **Wildcard für die ganze Domain:** Als Subdomain ist jetzt `*` möglich,
  sofern der Anbieter solche Einträge unterstützt.
- **GoDaddy:** Anmeldung mit Personal Access Token. GoDaddy hat das bisherige
  Schlüsselpaar für Domains abgekündigt („through 2026“). Bestehende Einträge
  laufen weiter, solange GoDaddy es annimmt.
- **Dynu:** Subdomains mit eigenem DNS-Eintrag lassen sich jetzt aktualisieren.
  Bisher lehnte Dynu sie mit „Zugangsdaten abgelehnt“ ab. Dafür im Eintrag
  „Subdomain mit eigenem DNS-Eintrag“ wählen; der Eintrag muss bei Dynu schon
  existieren. Steht bisher der ganze Name im Feld „Domain“, einen neuen Eintrag
  anlegen und Domain und Subdomain trennen. Bestehende Einträge bleiben
  unverändert.

### Entfernt
- **DNS-O-Matic:** Der Dienst ist abgeschaltet. Ein vorhandener Eintrag wird als
  unbekannter Anbieter angezeigt und lässt sich löschen. Wer DNS-O-Matic für
  OpenDNS genutzt hat, legt den Eintrag direkt mit dem Anbieter „OpenDNS“ an.

### Behoben
- **DreamHost:** DNSmith nutzt jetzt die neue Schnittstelle, die alte gibt es
  nicht mehr. **Dafür ist ein neuer API-Key nötig** (für „DNS“ die Stufe
  „Full Access“), alte Keys lehnt DreamHost ab. Als aktualisiert gilt ein Eintrag
  erst, wenn DreamHost die Änderung ausgeführt hat.
- **dnsHome.de:** Ein dort unbekannter Hostname wurde als erfolgreiches Update
  gemeldet. Er wird jetzt als Fehler angezeigt.
- **DDNSS.de:** Ein unbekannter Host, ein gesperrtes Konto und ein erreichtes
  Anfrage- oder Tageslimit werden erkannt und erklärt. Das Formular fragt
  nach „Update-Benutzername“ und „Update-Passwort“; die Anmeldung der Website
  funktioniert dort nicht.
- **Scaleway:** Ohne TTL kann Scaleway die Änderung ablehnen. Bleibt das Feld
  leer, gilt jetzt 3600. Bestehende Einträge ohne TTL einmal öffnen und
  speichern.
- **netcup:** Das Formular weist darauf hin, dass Domains mit CloudDNS noch nicht
  unterstützt werden.
- **Hetzner:** Scheitert nur die Nachfrage, ob eine angenommene Änderung
  ausgeführt wurde, steht das jetzt so da und nicht mehr als Ablehnung.
- **OVH DynHost und Gandi:** OVH-Updates gehen an die aktuelle Adresse aus der
  Anleitung, der alte Gandi-API-Key wird so gesendet, wie Gandi es dokumentiert.
- **Leere TTL:** Bei bunny.net, Gandi, Hostinger, name.com, Servercow,
  Spaceship, Vercel und Vultr ging ein leer gelassenes TTL-Feld als
  ungültiger Leerwert an den Anbieter, bei Hetzner beim ersten Anlegen. Jetzt
  gilt dann der Standardwert des Anbieters.
- **Zonen mit vielen Einträgen:** Bei Aliyun, Linode, name.com, Vercel und
  Vultr suchte DNSmith den Eintrag nur auf der ersten Seite der Liste und legte
  ihn sonst ein zweites Mal an. Jetzt werden alle Seiten gelesen. Antworten
  über 64 KB werden nicht mehr abgeschnitten.
- **IPv4 und IPv6 getrennt behandelt:** Schlägt bei Anbietern mit einem Aufruf
  je Adressfamilie nur eine der beiden fehl, wird die andere trotzdem
  geschrieben und nicht bei jedem Versuch erneut gesendet. Ausnahme: Ist
  unklar, ob ein IPv4-Update angekommen ist, geht IPv6 noch einmal mit, weil
  manche Anbieter es dabei löschen. Eine neue
  Adresse wartet auch nicht mehr mit, wenn der Anbieter nur die andere Familie
  ablehnt (bisher bis zu 2 Stunden). Die technischen Details nennen die betroffene
  Familie.
- **Gelöschte zweite Adresse:** Manche Anbieter löschen IPv6, wenn sie nur von
  IPv4 hören. War IPv6 in dem Moment nicht ermittelbar, blieb das unbemerkt.
  Es wird jetzt nachgesendet, sobald die Adresse wieder bekannt ist.
- **Status während der Abklingzeit:** Wartet eine Änderung auf das Ende der
  Abklingzeit, steht dort „wartet auf Abklingzeit“ mit Uhrzeit statt „aktuell“.
- **Keine überflüssigen Updates nach einem Ausfall der IP-Ermittlung:** Ist die
  Adresse danach dieselbe, wird nichts mehr gesendet.
- **Einstellungen wirken sofort:** Ein kürzeres Prüfintervall oder eine andere
  IP-Quelle gilt ab dem nächsten Durchgang, nicht erst nach Ablauf des alten
  Intervalls.
- **Eigene Update-URL:** Parameter, die schon in der URL stehen (`?key=…`),
  gingen beim Aufruf verloren. Beim eigenen HTTP-Provider lassen sich die
  Parameternamen für IPv4, IPv6 und Hostname jetzt wirklich leer lassen.
- **Formulare bleiben stehen:** Ein fertiges Update oder die regelmäßige
  Aktualisierung der Übersicht ersetzt kein geöffnetes Formular mehr.
  Ein Doppelklick auf „Eintrag anlegen“ sendet nur eine Anfrage.
- **Beschädigte `secrets.json`:** DNSmith startet trotzdem, zeigt den Grund an
  und lässt die Datei unverändert, statt in einer Neustartschleife zu hängen.
- **Unbekannter Anbieter:** Ein Eintrag, dessen Anbieter diese Version nicht
  kennt, legt nicht mehr die ganze Übersicht lahm. Er lässt sich ansehen und
  löschen.
- **Speichern schlägt fehl:** Eine Änderung, die nicht geschrieben werden
  konnte (etwa bei voller Platte), gilt auch im laufenden Betrieb nicht.
- **Kleinere Korrekturen:** Ein Punkt am Ende von Domain oder Subdomain wird
  entfernt. Werte mit falschem Typ lehnt die API ab, statt sie zu speichern.
  Ein fehlgeschlagener Eintrag behält während der Abklingzeit seine Begründung.

### Sicherheit
- **Schlüssel in der Update-URL:** Im Export ohne Zugangsdaten sind die Werte
  hinter dem `?` jetzt geschwärzt, ebenso mögliche Schlüssel im Pfad.
  Erkennbare Schlüssel erscheinen auch nicht mehr im Protokoll und in Fehlermeldungen.
- **Schutz vor Adressen im lokalen Netz:** Veraltete lokale IPv6-Adressen
  (`fec0::/10`) sind jetzt ebenfalls gesperrt.

## [0.1.6] - 2026-11-29

### Neu
- **Eigener DNS-Server (RFC 2136, „nsupdate“):** Ein neuer Eintrag aktualisiert
  A und AAAA direkt auf einem selbst betriebenen autoritativen Server wie
  BIND, PowerDNS, Knot oder Technitium. Anmeldung über einen TSIG-Schlüssel
  (Schlüsselname, Algorithmus, Geheimnis), Übertragung per TCP oder UDP.
  Das Update ersetzt den Eintrag in einem einzigen Paket. „Angaben prüfen“
  zeigt schon vor dem Speichern, ob die Serveradresse zulässig ist und der
  Name sich auflösen lässt, ohne ein Update zu senden. Ist der Server nicht
  erreichbar, nennen die Meldungen, was am eigenen Server zu prüfen ist.

### Sicherheit
- **Neue, begrenzte Ausnahme vom Schutz vor Adressen im lokalen Netz:** Der
  Eintrag „Eigener DNS-Server (RFC 2136)“ darf private Adressen erreichen,
  weil ein eigener DNS-Server dort steht. Das Formular weist darauf hin.
  Loopback, Link-Local, Multicast und reservierte Bereiche bleiben gesperrt;
  für alle anderen Anbieter gilt die strenge Prüfung unverändert.

## [0.1.5] - 2026-11-02

### Verbessert
- **Aktualisierte Bausteine:** Die Mindestversionen von starlette (1.10),
  pydantic (2.14) und cryptography (50.0.2) sind angehoben, damit das Image mit
  den aktuellen Bibliotheken gebaut wird. In der Oberfläche ändert sich nichts.

## [0.1.4] - 2026-10-26

### Verbessert
- **Die öffentlichen Adressen oben in der Übersicht** brachen auf dem Handy um:
  eine volle IPv6-Adresse passte bei 20 px nicht in eine Zeile. Die Schrift
  wird jetzt kleiner, wenn der Platz nicht reicht (auf einem 375 px breiten
  Bildschirm etwa 13 px, auf breiten Bildschirmen bis 20 px), und die Adresse
  bleibt einzeilig.

## [0.1.3] - 2026-10-23

### Behoben
- **Wechselt ein Anbieter zwischen Störung und Ablehnung**, wie Dynu es bei
  einem Ausfall tat (Zeitüberschreitung, dann „badauth", dann wieder
  Zeitüberschreitung), begann die Wartezeit bei jedem Wechsel von vorn. Der
  Eintrag wurde dann über einen Tag lang alle 5 Minuten angefragt. Störungen
  und Ablehnungen werden jetzt getrennt gezählt und steigen beide weiter; erst
  ein Erfolg, eine Änderung am Eintrag oder ein Neustart der App setzt sie
  zurück. Ein Tippfehler nach einem Ausfall bleibt bei 5 Minuten, denn die
  Ablehnungen fangen bei null an.

- **Der Hinweis bei einer Zeitüberschreitung** riet, das Zeitlimit zu erhöhen.
  Das lässt sich nirgends einstellen. Jetzt steht dort „Der Anbieter hat nicht
  rechtzeitig geantwortet." ohne Handlungsempfehlung.

### Verbessert
- **Die Protokollzeile nennt, wie lange der Versuch gedauert hat**
  („failed after 12.5 s"), außer bei einem unerwarteten Fehler der App. So
  lässt sich ein langsam antwortender Anbieter von einem unterscheiden, der gar
  nicht antwortet.
- **Die Übersicht ist kompakter und der ganze Eintrag klickbar.** Ein Klick auf
  eine beliebige Stelle des Eintrags öffnet ihn, der Knopf „Bearbeiten"
  entfällt; ein Pfeil am Rand zeigt, dass der Eintrag anklickbar ist. Der
  Status steht als Marke hinter dem Namen, dazu ein farbiger Punkt links; die
  Zeile darunter nennt Anbieter, IP-Version, Zeitpunkt, bei einem
  fehlgeschlagenen Eintrag den nächsten Versuch und die aktuellen Adressen.
  Die Zeile wird beim Überfahren hervorgehoben. Die Fehlermeldung hat keinen
  Kasten mehr:
  „Was prüfen?" und „Technische Details" klappen darunter auf. Die Zahl der
  Einträge steht als Marke hinter der Überschrift („2 von 4 fehlerhaft"), die
  eigene Kachel dafür entfällt. **Einschränkung:** Text in der Zeile (etwa die
  Adressen) lässt sich nicht mehr mit der Maus markieren, weil die ganze Zeile
  klickbar ist; Strg+A und Kopieren funktionieren weiter.
- **Formulare etwas kompakter**, damit sie zur Übersicht passen: kleinere
  Abstände (Innenrand der Karten 16 statt 18 px, wie bei Home Assistants
  eigenen Karten) und niedrigere Eingabefelder. Die Knöpfe „Einstellungen
  speichern" und „Mit/Ohne Zugangsdaten exportieren" haben jetzt die Größe der
  Knöpfe in der Übersicht, die Export-Knöpfe sind nicht mehr unterstrichen. Auf
  breiten Bildschirmen stehen die Felder der Einstellungen in zwei Spalten, im
  Formular eines Eintrags die Karten „Adresse" und „Zugangsdaten" (die Auswahl
  des Anmeldeverfahrens und Kontrollkästchen mit Hilfetext nehmen die ganze
  Breite). Die Seite soll beim Wechsel zwischen Übersicht und Einstellungen
  nicht mehr seitlich springen (Platz für die Bildlaufleiste bleibt
  reserviert).
- **Ein gespeichertes Passwort oder ein gespeicherter Schlüssel** zeigt im Feld
  nur noch „Gespeichert — leer lassen, um es zu behalten". Die zusätzliche Zeile
  „•••••••• gespeichert" darunter entfällt, sie sagte dasselbe und blieb auch
  stehen, wenn man einen neuen Wert eintippte.

## [0.1.2] - 2026-10-21

### Geändert
- **Wiederholung nach Fehlern:** Bisher verdoppelte sich die Wartezeit nach
  jedem Fehlschlag bis auf sechs Stunden, gleich welcher Art. Fiel ein
  Anbieter nachts aus, blieb der Eintrag auch nach dessen Rückkehr bis zu
  sechs Stunden veraltet. Jetzt gilt: bei einer Störung (keine Antwort,
  Serverfehler, nicht lesbare Antwort) höchstens 30 Minuten; bei abgelehnten
  Zugangsdaten oder Angaben drei Versuche (sofort, nach 5, nach 10 Minuten),
  danach 30 und 60 Minuten, zuletzt alle zwei Stunden. Ein Wechsel der
  Fehlerart beginnt die Zählung neu.
- **Die Übersicht zeigt bei einem fehlgeschlagenen Eintrag, wann der nächste
  Versuch ansteht.**

### Verbessert
- **Jeder fehlgeschlagene Versuch steht im Protokoll der App**, mit Adresse,
  Anbieter, Fehlercode und der Wartezeit bis zum nächsten Versuch. Bisher
  blieb ein Ausfall über Nacht dort unsichtbar; nachvollziehen ließ er sich nur
  in der Oberfläche, solange die App lief. Der Text des Anbieters steht nicht
  im Protokoll.

## [0.1.1] - 2026-10-07

### Behoben
- **Adresse aus einer Home-Assistant-Entität:** der Zugriff auf
  `http://supervisor/core/api` braucht `homeassistant_api`, die App hatte nur
  `hassio_api` angefordert. Die ungenutzten Rechte `hassio_api` und
  `discovery` sind entfallen.
- **„Angaben prüfen" bei den zehn Anbietern mit eigenem Modul** (Porkbun,
  Hetzner, OVH, Route 53, …) meldete fälschlich „fehlt noch das
  Adapter-Modul".
- **Geänderte Einstellungen eines Eintrags** wurden erst bei der nächsten
  IP-Änderung angewendet, korrigierte Zugangsdaten warteten einen Backoff von
  bis zu sechs Stunden ab. Speichern aktualisiert jetzt sofort, wenn sich Felder
  oder Zugangsdaten geändert haben, und setzt Backoff und Sperre zurück.
- **Ohne bekannte IP-Adresse** wurde der Anbieter trotzdem aufgerufen (der
  eigene HTTP-Provider sendete die Anfrage ohne Adresse), und ein Ausfall der
  IP-Ermittlung verlängerte den Backoff aller Einträge. Jetzt bleibt der
  Eintrag unangetastet, der Grund steht in der Übersicht.
- **Eine kurz nicht ermittelbare Adressfamilie** (etwa IPv6) löste bei
  Doppelstack-Einträgen zwei unnötige Updates aus und landete als
  „vorherige Adresse" in der Historie.
- **Sperren des Anbieters** (`abuse`, `badagent`) wurden von „Aktualisieren"
  und „Alle aktualisieren" übergangen.
- **Derselbe Eintrag konnte zweimal gleichzeitig aktualisiert werden**, etwa
  direkt nach dem Anlegen, wenn gerade ein Durchlauf startete.
- **Die Übersicht blockierte die ganze Oberfläche**, solange die IP-Ermittlung
  lief — sie lief im Event-Loop statt in einem Worker-Thread.
- **Bei unlesbarer Konfiguration** antworteten Änderungen mit einem nackten
  „Internal Server Error" und wurden halb ausgeführt (Eintrag im Speicher,
  Zugangsdaten auf der Platte). Jetzt wird vorher abgelehnt, mit Begründung.
- **Ein per API leer gesendetes Pflicht-Geheimnis** bestand die Prüfung und
  wurde dann gelöscht — der Eintrag scheiterte danach an jedem Update.
- **Eine URL ins lokale Netz** (eigener HTTP-Provider, generisches DynDNS2)
  wurde beim Speichern angenommen und scheiterte erst bei jedem Update; die
  Ablehnung erschien dann als „unbekannter Fehler" mit Stacktrace im Protokoll.
- **Fehlermarker eines Manifests** wurden als Teilzeichenkette gesucht und
  konnten in längeren Wörtern anschlagen; jetzt wie die Erfolgsmarker als Wort.
- **ZoneEdit** meldet jede Ablehnung mit HTTP 200; alles außer drei bekannten
  Texten galt als Erfolg.
- **Ungültige Intervalle** wie „5 min" wurden gespeichert und stillschweigend
  als fünf Minuten ausgeführt; jetzt werden sie mit Hinweis abgelehnt.
- **Die Protokollstufe** ließ sich nirgends einstellen, obwohl die Doku darauf
  verwies.

### Sicherheit
- **Die Oberfläche antwortet nur noch dem Ingress-Gateway.** Bisher konnte
  jede andere App im internen Netz von Home Assistant Port 8099 direkt
  erreichen — ohne Anmeldung, inklusive Export mit allen Zugangsdaten.
  Weiterleitungs-Header werden nicht mehr vertraut.

### Verbessert
- **Ausweichen auf die nächste Adresse:** hat ein Anbieter A- und
  AAAA-Einträge und der Container keine IPv6-Route, wird nach einem
  fehlgeschlagenen Verbindungsaufbau die nächste geprüfte Adresse versucht.
- **User-Agent mit Version** (`DNSmith/0.1.1 (+…)`), wie DynDNS2 und No-IP es
  verlangen.
- **Einträge pausieren:** Schalter „Eintrag aktiv" in der Bearbeitungsansicht.
- **Die Übersicht zeigt die aktuelle Adresse** jedes Eintrags.
- **Optionale Protokollstufe** (`log_level`) im Reiter „Konfiguration".

## [0.1.0] - 2026-10-03

Erste Fassung.

### Hinzugefügt
- **64 Anbieter** — 54 als deklaratives Manifest ohne eine Zeile
  Code, 10 als Python-Modul, wo die API eine Sitzung, eine Signatur oder ein
  Warten auf eine Aktion verlangt (Porkbun, DreamHost, DNSPod, Hetzner,
  Hetzner Cloud, netcup, OVH, Route 53, Aliyun, Google Cloud DNS).
- **Darunter zwei generische Anbieter** — Generisches DynDNS2 und ein eigener
  HTTP-Provider mit frei einstellbarer Methode, Authentifizierung,
  Parameternamen und Erfolgskriterium.
- **Zwei-Schritt-APIs bleiben Daten** — `lookup:` bindet Zone- und Record-IDs,
  bevor `request:` schreibt.
- **Mehrere Betriebsarten je Anbieter** — ein Manifest kann sie mit `modes:`
  beschreiben. Noch nutzt kein Anbieter das.
- **Vier IP-Quellen je Adressfamilie** — automatisch, aus einer
  Home-Assistant-Entität, feste Adresse oder gar nicht. Liefert eine Entität
  keinen brauchbaren Wert, bleibt der Eintrag unangetastet.
- **Eingefügte Update-URLs werden auf ihren Schlüssel reduziert** — wer die
  komplette URL des Anbieters einfügt, bekommt daraus die einzelnen Felder.
- **„Verbindung testen" prüft die Anmeldung**, wo die API einen lesenden Aufruf
  zulässt. Wo es nicht geht, steht das ausdrücklich dabei.
- **Nach dem Anlegen wird sofort aktualisiert**, statt bis zum nächsten
  Intervall zu warten.
- **Wechsel der Anmeldevariante** — beim Speichern werden die Zugangsdaten der
  nicht gewählten Variante gelöscht (Dyn, spdyn, Gigahost).
- **Doppelstack-Einträge** — Anbieter mit einem einzelnen `myip`-Parameter
  bekommen einen Aufruf je Adressfamilie.
- **Signaturen aus der Standardbibliothek** — AWS SigV4 und Aliyun HMAC-SHA1
  mit `hmac` und `hashlib`. Nur Google Cloud DNS erzwingt mit seinem
  RS256-JWT die einzige anbieterbedingte Abhängigkeit (`cryptography`).
- **Prüfung der Platzhalter beim Erzeugen** — jeder `{platzhalter}` im
  `request`-Block muss von einem Formularfeld, einem Laufzeitwert oder einer
  `lookup`-Bindung gedeckt sein, sonst schlägt `tools/manifest_merge.py` fehl.
- **Anbieter-Logos** — 57 der 64 Anbieter zeigen ihr eigenes Icon; für die
  übrigen stehen Initialen. `tools/fetch_logos.py` holt sie nach.
- **Info-Reiter und Changelog-Dialog** in Home Assistant, dazu Logo und Icon
  auf der App-Seite.

### Sicherheit und Robustheit
- Ein Prozess, kein offener Port: die Oberfläche läuft ausschließlich über
  Ingress. Eigenes AppArmor-Profil.
- Jede vom Nutzer angegebene Adresse wird gegen lokale Netze geprüft
  (inklusive Schutz vor DNS-Rebinding); Weiterleitungen werden nicht verfolgt.
- Gespeicherte Zugangsdaten werden aus Logs und Fehlermeldungen herausgefiltert.
- Ein einzelner kaputter Eintrag legt den Scheduler nicht lahm.
- Eine unlesbare Konfiguration beendet den Prozess nicht. Die App startet,
  zeigt den Grund, lässt die Datei unangetastet und speichert nichts.

### Dokumentation
- README mit Funktionsliste, Voraussetzungen, Installation über das
  App-Repository und Doku-Übersicht; je Anbieter eine eigene Seite.
- Erklärt, warum Zugangsdaten unverschlüsselt in `secrets.json` liegen und was
  das für Home-Assistant-Sicherungen bedeutet.
- Dynu: Hinweis, dass manuell gesetzte DNS-Einträge den Abgleich überschreiben
  können. ChangeIP: die Beschreibung nennt, was der Dienst noch bietet
  (bezahltes DDNS für eigene Domains).

### Bekannte Grenzen
- Auf einem echten Gerät erprobt sind bisher die einfachen Anbieter; alles
  andere ist gegen aufgezeichnete Antworten getestet.
- **Hetzner** — die Bestätigung einer Änderung wird über `/zones/actions/{id}`
  abgefragt, den dokumentierten Zonen-Endpunkt. Mit einem eigenen Konto nicht
  erprobt.
- **Dynu** — eine Gruppe wird als `group` gesendet, wie Dynu es dokumentiert.
  Gegen ein echtes Konto mit Gruppe nicht geprüft.
