"""Optional real-backend Cohere check. NEVER runs in the normal suite.

Prepared for the laptop session that also measures P0: it downloads the
pinned CrispASR runtime and the Cohere model on first use (~740 MB, more on
Linux with CUDA, where the pinned CUDA wheels come along) and transcribes
one real clip end to end. Run it explicitly on the target machine::

    SRT4U_TEST_REAL_COHERE=1 SRT4U_TEST_MEDIA=/path/clip.wav \
        SRT4U_TEST_REFERENCE=/path/reference.srt \
        SRT4U_TEST_EXPECT_BACKEND=cuda \
        python -m pytest tests/test_transcription_cohere_real.py -q -s

``SRT4U_TEST_REFERENCE`` is a human-verified subtitle or plain-text file;
the word error rate against it must stay under ``SRT4U_TEST_MAX_WER``
(default 0.08; the study measured 1.99 % ES / 4.08 % EN on the reference
corpus and 5.44 % ES / 4.18 % EN on the maintainer's own clips).
``SRT4U_TEST_EXPECT_BACKEND`` pins the declared-backend evidence rule: a
run that lands on any other backend fails here instead of passing quietly.

The pre-ASR router is certified here too: on a monolingual corpus clip
with ``SRT4U_TEST_LANGUAGE=auto`` the run must report
``language_switches == 0`` (no false splits) and annotate every segment
with the clip's language. For a mixed-language clip from the hot-words
study's battery, set ``SRT4U_TEST_EXPECT_SWITCHES`` to the number of
language runs minus one and the rescued insert must appear in the
transcript (covered by the WER/reference check when the reference
contains it).
"""

import os
import re

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("SRT4U_TEST_REAL_COHERE") != "1",
    reason="real Cohere runtime required (SRT4U_TEST_REAL_COHERE=1)",
)


def _reference_words(path: str) -> list:
    text = open(path, encoding="utf-8").read()
    if path.lower().endswith((".srt", ".vtt")):
        lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.isdigit() or "-->" in stripped:
                continue
            if stripped.upper() == "WEBVTT":
                continue
            lines.append(stripped)
        text = " ".join(lines)
    return _normalize(text)


def _normalize(text: str) -> list:
    cleaned = re.sub(r"[^\w\sáéíóúñü]", " ", text.lower(), flags=re.UNICODE)
    return cleaned.split()


def _wer(reference: list, hypothesis: list) -> float:
    """Word error rate via Levenshtein distance over word sequences."""
    if not reference:
        return 0.0 if not hypothesis else 1.0
    previous = list(range(len(hypothesis) + 1))
    for i, ref_word in enumerate(reference, 1):
        current = [i]
        for j, hyp_word in enumerate(hypothesis, 1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (0 if ref_word == hyp_word else 1),
                )
            )
        previous = current
    return previous[-1] / len(reference)


def test_real_cohere_transcribes_media(tmp_path):
    from application.services.transcription_service import TranscriptionService

    media = os.environ.get("SRT4U_TEST_MEDIA", "")
    assert media and os.path.isfile(media), "set SRT4U_TEST_MEDIA to a local file"
    reference = os.environ.get("SRT4U_TEST_REFERENCE", "")
    assert reference and os.path.isfile(reference), (
        "set SRT4U_TEST_REFERENCE to a verified subtitle or text file"
    )
    language = os.environ.get("SRT4U_TEST_LANGUAGE", "auto")
    device = os.environ.get("SRT4U_TEST_DEVICE", "auto")
    result = TranscriptionService().transcribe_file(
        media,
        provider_name="cohere",
        language=language,
        device=device,
    )
    assert result.success
    assert result.segments, "no segments transcribed"
    assert result.metadata.get("backend"), "the run must declare its backend"
    if language == "auto":
        expected_switches = os.environ.get("SRT4U_TEST_EXPECT_SWITCHES", "")
        if expected_switches:
            assert result.metadata["language_switches"] == int(expected_switches), (
                result.metadata
            )
        else:
            # Monolingual corpus clip: the router must not invent splits.
            assert result.metadata["language_switches"] == 0, result.metadata
            assert all(
                segment.language == result.language for segment in result.segments
            )
    expected_backend = os.environ.get("SRT4U_TEST_EXPECT_BACKEND", "")
    if expected_backend:
        assert result.metadata["backend"] == expected_backend, result.metadata
        assert result.metadata["backend_mismatch"] is False
    hypothesis = _normalize(" ".join(segment.text for segment in result.segments))
    rate = _wer(_reference_words(reference), hypothesis)
    max_wer = float(os.environ.get("SRT4U_TEST_MAX_WER", "0.08"))
    print(
        f"\nbackend={result.metadata['backend']} segments={len(result.segments)} "
        f"wer={rate:.4f} (max {max_wer})"
    )
    assert rate <= max_wer
