# TV-Playlist: Kurdisch, Türkisch, Deutsch

`playlist.m3u` wird alle 6 Stunden automatisch neu erzeugt (GitHub Actions).

- Quelle: iptv-org (Sprachlisten kur, ckb, tur, deu) plus `extra.m3u` für eigene Sender
- Jeder Stream wird geprüft (Playlist und erstes Segment). Ein bisher funktionierender
  Stream fliegt erst raus, wenn er zweimal in Folge ausfällt.
- Sortiert nach Sprache und Rubrik (z. B. „Deutsch | Nachrichten"): Nachrichten, Sport, Filme & Serien, Musik, Kinder, Doku & Wissen, Religion, Allgemein.
- Sender mit „Not 24/7" und gesperrte Nicht-DE-Streams werden weggelassen.
- Ist das Ergebnis unplausibel klein, bleibt die alte Playlist unverändert.

Eigenen Sender ergänzen: Eintrag in `extra.m3u` hinzufügen und committen.

Abruf-URL in der IPTV-App:
`https://raw.githubusercontent.com/Ferhat5800/tv-playlist/main/playlist.m3u`
