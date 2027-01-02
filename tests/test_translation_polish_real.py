"""Optional real polish check. NEVER runs in the normal suite.

It downloads the pinned llama.cpp runtime and the Qwen3.5-4B model on
first use (unless SRT4U_LLAMA_BIN / SRT4U_POLISH_MODEL point at local
copies), polishes a Marian translation of the TED2020 sample and asserts
the layer does not degrade it: corpus chrF of the polished output stays
within the tolerance of the Marian input's chrF against the same human
reference, and the declared backend is printed, never assumed::

    SRT4U_TEST_REAL_POLISH=1 SRT4U_TEST_POLISH_SOURCE=/path/sample.en.txt \
        SRT4U_TEST_POLISH_DRAFT=/path/sample.marian.es.txt \
        SRT4U_TEST_POLISH_REFERENCE=/path/sample.es.txt \
        python -m pytest tests/test_translation_polish_real.py -q -s

The full study-method measurement (chrF/BLEU, register and terminology,
before and after) lives with the piece's artifacts; this test is the
repeatable floor, not the measurement itself.
"""

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("SRT4U_TEST_REAL_POLISH") != "1",
    reason="real polish runtime required (SRT4U_TEST_REAL_POLISH=1)",
)


def _read_lines(path):
    return [
        line.strip()
        for line in open(path, encoding="utf-8").read().splitlines()
        if line.strip()
    ]


def _chrf(hypotheses, references) -> float:
    """Corpus chrF (word order 2), the translation study's metric."""
    from sacrebleu.metrics import CHRF

    return CHRF().corpus_score(hypotheses, [references]).score


def test_real_polish_does_not_degrade_the_marian_output():
    source_path = os.environ.get("SRT4U_TEST_POLISH_SOURCE", "")
    draft_path = os.environ.get("SRT4U_TEST_POLISH_DRAFT", "")
    reference_path = os.environ.get("SRT4U_TEST_POLISH_REFERENCE", "")
    if not source_path or not draft_path or not reference_path:
        pytest.skip("SRT4U_TEST_POLISH_SOURCE / _DRAFT / _REFERENCE are not set")
    sources = _read_lines(source_path)
    drafts = _read_lines(draft_path)
    references = _read_lines(reference_path)
    assert sources and len(sources) == len(drafts) == len(references)

    from application.services.translation_polish import QwenPolishService

    service = QwenPolishService()
    polished, report = service.polish(sources, drafts, "en", "es")
    print(
        f"\nreal polish: status={report.status} backend={report.backend} "
        f"expected={report.backend_expected} diverged={report.backend_diverged} "
        f"polished={report.polished_cues}/{report.total_cues}"
    )
    assert report.status == "applied"
    assert report.backend is not None
    assert len(polished) == len(drafts)
    assert all(text.strip() for text in polished)
    before = _chrf(drafts, references)
    after = _chrf(polished, references)
    tolerance = float(os.environ.get("SRT4U_TEST_POLISH_CHRF_TOLERANCE", "1.0"))
    print(f"chrF Marian {before:.2f} -> polished {after:.2f} (tol {tolerance})")
    assert after >= before - tolerance
