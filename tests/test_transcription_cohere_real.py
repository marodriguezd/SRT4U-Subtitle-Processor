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

The P3 post gates live in the long-form test below: point
``SRT4U_TEST_MEDIA``/``SRT4U_TEST_REFERENCE`` at one of the long-form
study's two videos and its reference, set ``SRT4U_TEST_LONGFORM=1`` and
``SRT4U_TEST_MAX_WER`` to the study stitch's WER for that video (0.0482
EN / 0.1778 ES — the routed chain must not come out worse than the
stitch whose seam defect P3 retired). The seam density factor by the
study's own method needs window boundaries the service result does not
carry; in the same session it is computed with the study's analyze.py
adapted to the recorded windows, and its result belongs in the session
notes, not in a faked assertion here.

The P5 hot-words session tests live below too. The scale measurement
(decision 6-A) transcribes one clip with bias lists of 10, 100 and
500 terms — the interim in-product cap is lifted for the measurement,
which is what decides the cap — and fails when the 500-term WER
degrades past ``SRT4U_TEST_SCALE_TOLERANCE`` (default 0.02) over the
10-term WER. The fires gate transcribes a hot-lane or pareja clip and
checks the recorded fires against ``SRT4U_TEST_EXPECT_FIRES``
(comma-separated rule ids).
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


def _cue_word_lists_from_srt(path: str) -> list:
    """Normalized word list per cue of a reference SRT file."""
    cues: list = []
    current: list = []
    for line in open(path, encoding="utf-8").read().splitlines():
        stripped = line.strip()
        if not stripped:
            if current:
                cues.append(current)
                current = []
            continue
        if stripped.isdigit() or "-->" in stripped:
            continue
        current.extend(_normalize(stripped))
    if current:
        cues.append(current)
    return cues


def _boundary_duplicates(cues: list) -> int:
    """Adjacent cue pairs sharing their boundary word (the seam signature)."""
    return sum(
        1
        for first, second in zip(cues, cues[1:], strict=False)
        if first and second and first[-1] == second[0]
    )


def test_real_cohere_longform_post_gates(tmp_path):
    """P3 gates on a long-form study video; see the module docstring."""
    from application.services.transcription_service import TranscriptionService

    if os.environ.get("SRT4U_TEST_LONGFORM") != "1":
        pytest.skip("long-form gates need SRT4U_TEST_LONGFORM=1")
    media = os.environ.get("SRT4U_TEST_MEDIA", "")
    assert media and os.path.isfile(media), "set SRT4U_TEST_MEDIA to a local file"
    reference = os.environ.get("SRT4U_TEST_REFERENCE", "")
    assert reference and os.path.isfile(reference), (
        "set SRT4U_TEST_REFERENCE to the study reference SRT"
    )
    result = TranscriptionService().transcribe_file(
        media,
        provider_name="cohere",
        language=os.environ.get("SRT4U_TEST_LANGUAGE", "auto"),
        device=os.environ.get("SRT4U_TEST_DEVICE", "auto"),
    )
    assert result.success
    assert result.segments, "no segments transcribed"
    assert result.metadata.get("backend"), "the run must declare its backend"
    reference_words = _reference_words(reference)
    hypothesis_words = _normalize(" ".join(segment.text for segment in result.segments))
    rate = _wer(reference_words, hypothesis_words)
    max_wer = float(os.environ.get("SRT4U_TEST_MAX_WER", "0.08"))
    ratio = len(hypothesis_words) / len(reference_words)
    reference_cues = _cue_word_lists_from_srt(reference)
    hypothesis_cues = [_normalize(segment.text) for segment in result.segments]
    reference_dups = _boundary_duplicates(reference_cues)
    hypothesis_dups = _boundary_duplicates(hypothesis_cues)
    print(
        f"\nbackend={result.metadata['backend']} segments={len(result.segments)} "
        f"wer={rate:.4f} (max {max_wer}) word_ratio={ratio:.3f} "
        f"boundary_dups={hypothesis_dups} (reference {reference_dups})"
    )
    assert rate <= max_wer
    # Global word balance: the shipped rule measured 0.984 EN / 1.017 ES
    # on the study material; a duplication regression leaves this band.
    assert 0.95 <= ratio <= 1.05
    # Seam tripwire: boundary-word duplications beyond the reference's
    # own natural rate mean the touches are double-keeping words again.
    assert hypothesis_dups <= reference_dups + 2


def test_real_cohere_hotwords_fires_gate(tmp_path):
    """P5 fires on a real hot-lane clip; see the module docstring."""
    from application.services.transcription_service import TranscriptionService

    if os.environ.get("SRT4U_TEST_HOTWORDS_GATE") != "1":
        pytest.skip("hot-words gate needs SRT4U_TEST_HOTWORDS_GATE=1")
    media = os.environ.get("SRT4U_TEST_MEDIA", "")
    assert media and os.path.isfile(media), "set SRT4U_TEST_MEDIA to a local file"
    expected = {
        item.strip()
        for item in os.environ.get("SRT4U_TEST_EXPECT_FIRES", "").split(",")
        if item.strip()
    }
    assert expected, "set SRT4U_TEST_EXPECT_FIRES to the expected rule ids"
    result = TranscriptionService().transcribe_file(
        media,
        provider_name="cohere",
        language=os.environ.get("SRT4U_TEST_LANGUAGE", "auto"),
        device=os.environ.get("SRT4U_TEST_DEVICE", "auto"),
    )
    assert result.success
    fired = {fire["rule_id"] for fire in result.metadata["hotword_fires"]}
    print(
        f"\nfires={sorted(fired)} bias_terms={result.metadata['hotwords_bias_terms']}"
    )
    assert expected <= fired, result.metadata["hotword_fires"]


def test_real_cohere_hotwords_scale_measurement(tmp_path, monkeypatch):
    """P5 scale measurement 10/100/500; see the module docstring."""
    import application.services.transcription_hotwords as hotwords
    from application.services.config_service import ConfigService
    from application.services.transcription_hotwords import (
        HotwordDictionary,
        HotwordRule,
        internal_rules,
        save_user_rules,
    )
    from application.services.transcription_service import TranscriptionService

    if os.environ.get("SRT4U_TEST_HOTWORDS_SCALE") != "1":
        pytest.skip("scale measurement needs SRT4U_TEST_HOTWORDS_SCALE=1")
    media = os.environ.get("SRT4U_TEST_MEDIA", "")
    assert media and os.path.isfile(media), "set SRT4U_TEST_MEDIA to a local file"
    reference = os.environ.get("SRT4U_TEST_REFERENCE", "")
    assert reference and os.path.isfile(reference), (
        "set SRT4U_TEST_REFERENCE to a verified subtitle or text file"
    )
    language = os.environ.get("SRT4U_TEST_LANGUAGE", "es")
    device = os.environ.get("SRT4U_TEST_DEVICE", "auto")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config_service = ConfigService()
    filler_language = "es" if language == "auto" else language
    mode = None if language == "auto" else language
    reference_words = _reference_words(reference)
    rates = {}
    for size in (10, 100, 500):
        # The measurement lifts the interim cap: its result decides it.
        monkeypatch.setattr(hotwords, "BIAS_TERM_LIMIT", size)
        current = len(HotwordDictionary(internal_rules()).bias_terms(mode))
        fillers = [
            HotwordRule(
                rule_id=f"scale-{index}",
                language=filler_language,
                right=(f"Scaleterm{index}",),
                rule_class="term",
                bias=True,
                layer="user",
            )
            for index in range(max(0, size - current))
        ]
        save_user_rules(config_service.config_dir, fillers)
        result = TranscriptionService(config_service).transcribe_file(
            media,
            provider_name="cohere",
            language=language,
            device=device,
        )
        assert result.success
        assert result.metadata["hotwords_bias_terms"] == size
        hypothesis = _normalize(" ".join(segment.text for segment in result.segments))
        rates[size] = _wer(reference_words, hypothesis)
        print(f"\nsize={size} wer={rates[size]:.4f}")
    tolerance = float(os.environ.get("SRT4U_TEST_SCALE_TOLERANCE", "0.02"))
    assert rates[500] <= rates[10] + tolerance, rates
