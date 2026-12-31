from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping

import snowballstemmer

from synapse_cls.core.relevance import STOPWORDS

_K1 = 1.5
_B = 0.75
_WORD = re.compile(r"\w+")


class BM25Baseline:
    """Gewöhnliche Stichwortsuche (Okapi BM25) als Vergleich, unabhängig von der SYNAPSE-Engine.

    `stemmed=True` ergänzt Wortstämme (de/en) und Stoppwörter und ist damit der stärkere Gegner.
    """

    def __init__(self, notes: Mapping[str, str], *, stemmed: bool = False) -> None:
        self._stemmed = stemmed
        self._german = snowballstemmer.stemmer("german")
        self._english = snowballstemmer.stemmer("english")
        self._terms = {note_id: Counter(self._tokenize(text)) for note_id, text in notes.items()}
        self._lengths = {note_id: sum(terms.values()) for note_id, terms in self._terms.items()}
        self._average_length = max(1.0, sum(self._lengths.values()) / max(1, len(notes)))
        self._document_frequency = Counter(t for terms in self._terms.values() for t in terms)

    def _tokenize(self, text: str) -> list[str]:
        words = _WORD.findall(text.lower())
        if not self._stemmed:
            return words
        return [
            self._german.stemWord(self._english.stemWord(word))
            for word in words
            if word not in STOPWORDS
        ]

    def _score(self, note_id: str, query_terms: list[str]) -> float:
        terms = self._terms[note_id]
        total = len(self._terms)
        length_norm = _K1 * (1 - _B + _B * self._lengths[note_id] / self._average_length)
        score = 0.0
        for term in query_terms:
            count = terms.get(term, 0)
            if count:
                frequency = self._document_frequency[term]
                idf = math.log(1 + (total - frequency + 0.5) / (frequency + 0.5))
                score += idf * count * (_K1 + 1) / (count + length_norm)
        return score

    def search(self, query: str, *, top_k: int) -> list[str]:
        """Liefert die besten Notizen; leer, wenn kein Wort der Frage vorkommt."""
        query_terms = self._tokenize(query)
        scored = [(self._score(note_id, query_terms), note_id) for note_id in self._terms]
        ranked = sorted((-score, note_id) for score, note_id in scored if score > 0)
        return [note_id for _, note_id in ranked[:top_k]]
