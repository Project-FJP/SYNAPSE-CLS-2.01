"""Prüft, ob ein gefundener Gedächtniseintrag tatsächlich zur gestellten Frage passt.

Der SDR-Abgleich allein genügt dafür nicht: Die CA3-Vervollständigung zieht jede Anfrage auf einen
gespeicherten Eintrag, sodass auch fachfremde Fragen eine kleine Rekonstruktionslücke erreichen.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from collections.abc import Iterable
from enum import IntEnum
from functools import lru_cache

import snowballstemmer

from synapse_cls.core.fast_extractor import DOMAIN_ALIASES


class Relevance(IntEnum):
    NONE = 0
    PARTIAL = 1
    FULL = 2


_STOPWORDS: frozenset[str] = frozenset(
    # Englisch: Artikel, Pronomen, Fragewörter, Hilfsverben, Präpositionen
    """
    a an the this that these those i you he she it we they me him her us them my your his its our their
    who whom whose what which when where why how long much many often is are was were be been being am
    do does did done has have had having can could will would shall should may might must
    of in on at to from by for with about into onto over under as than then and or but not no nor if so
    there here please tell show give know any some all
    der die das den dem des ein eine einer eines einem einen dieser diese dieses diesem diesen
    ich du er sie es wir ihr mich dich ihn uns euch mir dir ihm ihnen mein dein sein unser euer
    meine deine seine unsere eure meiner deiner seiner unserer
    wer wen wem wessen was welche welcher welches welchen welchem wann wo woher wohin warum wieso wie
    lange viel viele oft ist sind war waren bin bist wird werden wurde wurden hat habe haben hatte hatten
    kann können konnte soll sollen sollte muss müssen darf dürfen
    von vom im in am an auf aus bei beim mit nach zu zum zur für über unter um als und oder aber nicht
    kein keine wenn ob da dort hier bitte sag zeig gibt es man
    """.split()  # noqa: SIM905
    # Bedeutungsarme Verben: "läuft auf", "nutzt" und "verwendet" fragen dieselbe Tatsache ab
    + """
    use uses used using run runs running get gets got work works
    nutzt nutzen genutzt benutzt verwendet verwenden läuft laufen
    """.split()  # noqa: SIM905
)

_CAMEL_RE = re.compile(r"(?<=[a-zäöüß0-9])(?=[A-ZÄÖÜ])")
_TOKEN_RE = re.compile(r"[^\W_]+")

_EN = snowballstemmer.stemmer("english")
_DE = snowballstemmer.stemmer("german")
# RATIONALE: Snowball-Stemmer halten den aktuellen Wortzustand im Objekt und sind nicht threadsicher.
_STEM_LOCK = threading.Lock()


@lru_cache(maxsize=16384)
def _stems(word: str) -> frozenset[str]:
    with _STEM_LOCK:
        return frozenset((word, _EN.stemWord(word), _DE.stemWord(word)))


def _words(text: str) -> list[str]:
    split = _CAMEL_RE.sub(" ", unicodedata.normalize("NFKC", text))
    return [t.casefold() for t in _TOKEN_RE.findall(split)]


def _content_terms(text: str) -> list[tuple[str, ...]]:
    """Zerlegt Text in Begriffe; "PaymentService" und "unique_tok_0" bleiben je ein Begriff aus Teilen."""
    raw_tokens = re.findall(r"\w+", unicodedata.normalize("NFKC", text))
    parts = (tuple(w for w in _words(tok) if w not in _STOPWORDS) for tok in raw_tokens)
    return list(dict.fromkeys(p for p in parts if p))


def _stem_set(words: Iterable[str]) -> frozenset[str]:
    return frozenset(s for w in words for s in _stems(w))


def _is_covered(term: tuple[str, ...], stems: frozenset[str]) -> bool:
    return all(
        _stems(word) & stems
        or any(_stems(alias) & stems for alias in DOMAIN_ALIASES.get(word, ()))
        for word in term
    )


def fulltext_query(query: str) -> str | None:
    """Baut eine FTS5-Suche aus den Inhaltswörtern; Wortformen trifft sie über Präfixe des Wortstamms."""
    variants: dict[str, None] = {}
    for word in (w for term in _content_terms(query) for w in term):
        for form in (word, *DOMAIN_ALIASES.get(word, ())):
            variants[f'"{form}"'] = None
            stem = min(_stems(form), key=lambda s: (len(s), s))
            if len(stem) >= 4:
                variants[f'"{stem}"*'] = None
    return " OR ".join(variants) or None


def assess_relevance(query: str, evidence: str, subjects: Iterable[str]) -> Relevance | None:
    """Vergleicht die Inhaltswörter der Frage mit einem Eintrag; ``None``, wenn die Frage keine enthält.

    FULL: Jedes Inhaltswort ist belegt. PARTIAL: Mindestens die Hälfte ist belegt und die Frage nennt
    das Subjekt des Eintrags. Ohne diese Bedingung würde der Port von Dienst B eine Frage nach
    Dienst A beantworten, weil "port" und "service" übereinstimmen.
    """
    terms = _content_terms(query)
    if not terms:
        return None
    evidence_stems = _stem_set(_words(evidence))
    covered = sum(1 for t in terms if _is_covered(t, evidence_stems))
    if covered == len(terms):
        return Relevance.FULL
    if covered * 2 < len(terms):
        return Relevance.NONE

    subject_terms = [found for s in subjects if (found := _content_terms(s))]
    if not subject_terms:
        return Relevance.PARTIAL
    query_stems = _stem_set(word for term in terms for word in term)
    names_subject = any(all(_is_covered(t, query_stems) for t in found) for found in subject_terms)
    return Relevance.PARTIAL if names_subject else Relevance.NONE
