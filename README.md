# TV-Playlist: Kurdisch, Türkisch, Deutsch

`playlist.m3u` wird alle 6 Stunden automatisch neu erzeugt (GitHub Actions).

- Quelle: iptv-org (Sprachlisten kur, ckb, tur, deu) plus `extra.m3u` für eigene Sender
- Jeder Stream wird geprüft (Playlist und erstes Segment). Ein bisher funktionierender
  Stream fliegt erst raus, wenn er zweimal in Folge ausfällt.
- Sortiert nach Sprache. Ganz oben stehen die Nachrichtensender („Nachrichten | Kurdisch/Türkisch/Deutsch"), danach die übrigen Sender je Sprache („Kurdisch", „Türkisch", „Deutsch").
- Sender mit „Not 24/7" und gesperrte Nicht-DE-Streams werden weggelassen.
- Ist das Ergebnis unplausibel klein, bleibt die alte Playlist unverändert.

**Wunschsender:** In `wishlist.json` stehen Sender, nach denen die Automatik bei jedem Lauf aktiv sucht
(feste Links, offizielle Webseiten, iptv-org, Free-TV und per GitHub-Codesuche in anderen Playlists).
Der erste Treffer, der wirklich läuft, wird übernommen und in der passenden Rubrik einsortiert.
Links mit Zugangsdaten (Bezahl-IPTV) werden nie übernommen. Das Ergebnis steht in `STATUS.md`.
Neuen Wunschsender ergänzen: einen Block in `wishlist.json` hinzufügen.

Eigenen Sender ergänzen: Eintrag in `extra.m3u` hinzufügen und committen.

Abruf-URL in der IPTV-App:
`https://raw.githubusercontent.com/Ferhat5800/tv-playlist/main/playlist.m3u`

## Gruppen

Nachrichten zuerst, danach je Sprache: Sender, `Musik | Sprache`, `Kinder & Anime | Sprache` (inkl. internationale Anime-/Animationssender). Erwachsenen- und Teleshopping-Sender werden gefiltert. Bezahl-/Piraten-Streams werden bewusst nicht uebernommen.
