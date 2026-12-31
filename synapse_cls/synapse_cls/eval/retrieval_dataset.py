"""Feste Notizen und Fragen für den Vergleich mit einer einfachen Stichwortsuche.

Der Satz wurde geschrieben, bevor die Suche darauf gemessen wurde. Bitte nicht an die Ergebnisse
anpassen: Wer Fragen austauscht, weil SYNAPSE sie verfehlt, macht den Vergleich wertlos.
"""

from __future__ import annotations

from typing import Literal, NamedTuple

QuestionKind = Literal["direct", "paraphrase", "unrelated"]


class Note(NamedTuple):
    note_id: str
    text: str


class Question(NamedTuple):
    language: Literal["de", "en"]
    kind: QuestionKind
    text: str
    answer_id: str | None


NOTES: tuple[Note, ...] = (
    Note("de01", "Der Router im Keller hat die Firmware 7.59 und wird sonntags neu gestartet."),
    Note("de02", "Die Kundendatenbank liegt auf dem Server Atlas in Hamburg."),
    Note("de03", "Lena übernimmt ab April die Buchhaltung."),
    Note("de04", "Das WLAN für Gäste ist vom internen Netz getrennt."),
    Note("de05", "Der Mietvertrag für das Büro läuft bis Ende 2028."),
    Note("de06", "Das Passwort des Admin-Kontos wird alle 90 Tage geändert."),
    Note("de07", "Die Webseite wird mit Caddy statt mit Nginx ausgeliefert."),
    Note("de08", "Bilder werden vor dem Hochladen auf 1600 Pixel verkleinert."),
    Note("de09", "Der Kaffeeautomat wird jeden Freitag gereinigt."),
    Note("de10", "Rechnungen über 5000 Euro muss die Geschäftsführung freigeben."),
    Note("de11", "Der neue Bildschirm hat 27 Zoll und eine Auflösung von 1440p."),
    Note("de12", "Für Tickets nutzen wir Zammad, nicht mehr OTRS."),
    Note("en01", "The staging cluster has four nodes and runs Kubernetes 1.31."),
    Note("en02", "Customer support is available from 8 am to 6 pm on weekdays."),
    Note("en03", "Marta is responsible for the mobile app."),
    Note("en04", "Log files are deleted after 30 days."),
    Note("en05", "The payment provider is Mollie because its fees are lower."),
    Note("en06", "All laptops use full disk encryption."),
    Note("en07", "The quarterly report is due on the tenth of the month."),
    Note("en08", "The API rate limit is 100 requests per minute."),
    Note("en09", "The warehouse in Leipzig closes at noon on Saturdays."),
    Note("en10", "New employees receive their badge at the reception."),
    Note("en11", "The search index is rebuilt every six hours."),
    Note("en12", "Our main competitor lowered prices by ten percent."),
)

QUESTIONS: tuple[Question, ...] = (
    Question("de", "direct", "Welche Firmware hat der Router im Keller?", "de01"),
    Question("de", "direct", "Auf welchem Server liegt die Kundendatenbank?", "de02"),
    Question("de", "direct", "Wer übernimmt die Buchhaltung?", "de03"),
    Question("de", "direct", "Bis wann läuft der Mietvertrag?", "de05"),
    Question("de", "direct", "Wie oft wird das Passwort geändert?", "de06"),
    Question("de", "direct", "Womit wird die Webseite ausgeliefert?", "de07"),
    Question("de", "direct", "Wann wird der Kaffeeautomat gereinigt?", "de09"),
    Question("de", "direct", "Was nutzen wir für Tickets?", "de12"),
    Question("en", "direct", "How many nodes does the staging cluster have?", "en01"),
    Question("en", "direct", "When is customer support available?", "en02"),
    Question("en", "direct", "Who is responsible for the mobile app?", "en03"),
    Question("en", "direct", "When are log files deleted?", "en04"),
    Question("en", "direct", "Which payment provider do we use?", "en05"),
    Question("en", "direct", "When is the quarterly report due?", "en07"),
    Question("en", "direct", "What is the API rate limit?", "en08"),
    Question("en", "direct", "How often is the search index rebuilt?", "en11"),
    Question("de", "paraphrase", "Können Besucher auf unsere Firmenrechner zugreifen?", "de04"),
    Question("de", "paraphrase", "Wer kümmert sich künftig um die Finanzen?", "de03"),
    Question("de", "paraphrase", "Wann müssen wir spätestens aus den Räumen ausziehen?", "de05"),
    Question("de", "paraphrase", "Wer genehmigt teure Ausgaben?", "de10"),
    Question("de", "paraphrase", "Wie groß ist der Monitor?", "de11"),
    Question("de", "paraphrase", "Wie groß dürfen Fotos sein?", "de08"),
    Question("en", "paraphrase", "What happens to our data if a notebook is stolen?", "en06"),
    Question("en", "paraphrase", "How long do we keep old records of system activity?", "en04"),
    Question("en", "paraphrase", "How often may a client call the interface?", "en08"),
    Question("en", "paraphrase", "Where does a new colleague get an access card?", "en10"),
    Question("en", "paraphrase", "Did a rival become cheaper?", "en12"),
    Question("en", "paraphrase", "Until when can I pick up goods at the weekend?", "en09"),
    Question("de", "unrelated", "Wie hoch ist der Mount Everest?", None),
    Question("de", "unrelated", "Wann hat Jonas Geburtstag?", None),
    Question("de", "unrelated", "Welche Farbe hat das Auto?", None),
    Question("de", "unrelated", "Wer hat die Weltmeisterschaft gewonnen?", None),
    Question("en", "unrelated", "Who painted the Mona Lisa?", None),
    Question("en", "unrelated", "What is the best recipe for pancakes?", None),
    Question("en", "unrelated", "How far away is the moon?", None),
    Question("en", "unrelated", "Which train goes to Vienna?", None),
)
