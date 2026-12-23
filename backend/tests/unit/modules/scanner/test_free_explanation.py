"""Day 9 (client report issue 5): Free setup detail must not repeat the Pro-only C numbers."""

from setup_batch import candidate, scorer

from tradelens.modules.scanner.service import free_explanation
from tradelens_engine.scoring.explain import sentences


def _setup():
    s = scorer()._new(candidate())
    assert s is not None
    return s


def test_free_explanation_drops_every_context_sentence():
    s = _setup()
    factors = [f.to_json() for f in s.factors]
    text = free_explanation(s.explanation, factors)
    pairs = list(zip(s.factors, sentences(s), strict=True))
    assert any(f.score == "C" for f, _ in pairs)
    for f, sentence in pairs:
        assert (sentence in text) == (f.score == "Q"), sentence
    assert text.startswith(s.explanation.split(" Met: ")[0])
    assert "Met: " in text and "Missed: " in text
    assert "Pro shows how the higher timeframes scored" in text


def test_free_explanation_keeps_quality_sentences():
    s = _setup()
    text = free_explanation(s.explanation, [f.to_json() for f in s.factors])
    assert "fair value gap" in text.lower()


def test_unparseable_text_falls_back_to_the_headline():
    text = free_explanation("Bullish BOS setup, combined 70 (Q 70, C 70). Odd text.", [])
    assert text.startswith("Bullish BOS setup, combined 70")
    assert "trend" not in text
