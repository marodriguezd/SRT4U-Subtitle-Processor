"""Optional real Marian check. NEVER runs in the normal suite.

It downloads the pinned EN->ES model pair on first use (~157 MB) and
translates a sentence-aligned sample (one sentence per line) through the
real provider, asserting the chrF floor of the translation study (68.23
cue-by-cue on TED2020; the floor leaves room for CPU quantization)::

    SRT4U_TEST_REAL_MARIAN=1 SRT4U_TEST_MARIAN_SOURCE=/path/sample.en.txt \
        SRT4U_TEST_MARIAN_REFERENCE=/path/sample.es.txt \
        python -m pytest tests/test_translation_marian_real.py -q -s
"""

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("SRT4U_TEST_REAL_MARIAN") != "1",
    reason="real Marian runtime required (SRT4U_TEST_REAL_MARIAN=1)",
)


def _chrf(hypotheses, references) -> float:
    """Corpus chrF (word order 2), the translation study's metric."""
    from sacrebleu.metrics import CHRF

    return CHRF().corpus_score(hypotheses, [references]).score


def test_real_marian_en_es_meets_the_study_floor():
    source_path = os.environ.get("SRT4U_TEST_MARIAN_SOURCE", "")
    reference_path = os.environ.get("SRT4U_TEST_MARIAN_REFERENCE", "")
    if not source_path or not reference_path:
        pytest.skip("SRT4U_TEST_MARIAN_SOURCE / _REFERENCE are not set")
    sources = [
        line.strip()
        for line in open(source_path, encoding="utf-8").read().splitlines()
        if line.strip()
    ]
    references = [
        line.strip()
        for line in open(reference_path, encoding="utf-8").read().splitlines()
        if line.strip()
    ]
    assert sources and len(sources) == len(references)

    from application.services.translation_marian import MarianProvider

    provider = MarianProvider()
    outputs = provider.translate_group(sources, "en", "es")
    assert len(outputs) == len(sources)
    assert all(text.strip() for text in outputs)
    floor = float(os.environ.get("SRT4U_TEST_MARIAN_MIN_CHRF", "65.0"))
    score = _chrf(outputs, references)
    print(
        f"\nreal Marian EN->ES: chrF {score:.2f} (floor {floor}) "
        f"on {provider.device}/{provider.compute_type}"
    )
    assert score >= floor
