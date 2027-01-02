"""Hot-word dictionaries (P5): admission gate, study gate, surfaces.

The study gate is reproduced here with the study's own artifacts —
the raw decoder hypotheses and the verified references of the hot
lanes, embedded as literals — so the gate the seed passed in the
study keeps passing inside the product, or the seed does not ship.
The real-binary counterparts (scale measurement 10/100/500, pareja
and FLEURS clips) live in tests/test_transcription_cohere_real.py,
opt-in for the laptop session.
"""

import json
import shutil
import unicodedata
import wave
from pathlib import Path

import pytest

from application.services.transcription_hotwords import (
    BIAS_TERM_LIMIT,
    HotwordCorrector,
    HotwordDictionary,
    HotwordRule,
    internal_rules,
    load_dictionary,
    load_user_rules,
    normalize_token,
    save_user_rules,
)
from application.services.transcription_post import PostUnit, PostWord, assemble_units

FFMPEG = shutil.which("ffmpeg")
requires_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not available")


def _words(text: str, language: str, start_ms: int = 0) -> list:
    return [
        PostWord(start_ms + index * 500, start_ms + (index + 1) * 500, token, language)
        for index, token in enumerate(text.split())
    ]


def _correct(text: str, language: str, domains: tuple = ()):
    dictionary = HotwordDictionary(internal_rules())
    corrector = HotwordCorrector(dictionary, domains)
    corrected = corrector.correct_stream(_words(text, language))
    return " ".join(word.text for word in corrected), corrector.fires


def _normalize(text: str) -> list:
    """The study prototype's stream normalization (lowercase, no punctuation)."""
    kept = []
    for char in text.lower():
        kept.append(" " if unicodedata.category(char).startswith("P") else char)
    return "".join(kept).split()


def _edit_distance(ref: list, hyp: list) -> int:
    previous = list(range(len(hyp) + 1))
    for i, ref_word in enumerate(ref, 1):
        current = [i]
        for j, hyp_word in enumerate(hyp, 1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (0 if ref_word == hyp_word else 1),
                )
            )
        previous = current
    return previous[-1]


def test_internal_seed_is_complete_and_well_formed():
    rules = internal_rules()
    assert len(rules) == 22
    assert len({rule.rule_id for rule in rules}) == 22
    assert {rule.language for rule in rules} == {"es", "en"}
    for rule in rules:
        assert rule.source, rule.rule_id
        assert rule.right and all(normalize_token(t) for t in rule.right)
        assert rule.wrong and all(normalize_token(t) for t in rule.wrong)


def _probe_for(rule) -> tuple:
    """Anchor-satisfying context around a rule's wrong form."""
    prefix = list(rule.anchor_before)
    suffix = list(rule.anchor_after)
    if rule.anchor_after_any:
        suffix = list(rule.anchor_after_any[0])
    return prefix, suffix


@pytest.mark.parametrize("rule", internal_rules(), ids=lambda rule: rule.rule_id)
def test_seed_rules_fire_only_as_admitted(rule):
    # Admission battery: fires on its wrong form (with its anchor),
    # never on its right form, never without its anchor.
    if rule.domain is not None:
        pytest.skip("domain-scoped entry: covered by its own battery below")
    prefix, suffix = _probe_for(rule)
    text = " ".join([*prefix, *rule.wrong, *suffix])
    corrected, fires = _correct(text, rule.language)
    assert [fire.rule_id for fire in fires] == [rule.rule_id]
    assert _normalize(corrected) == _normalize(
        " ".join([*prefix, *rule.right, *suffix])
    )
    right_text = " ".join([*prefix, *rule.right, *suffix])
    _corrected_again, fires_on_right = _correct(right_text, rule.language)
    assert fires_on_right == []
    if prefix or suffix:
        bare = " ".join(rule.wrong)
        _bare_out, bare_fires = _correct(bare, rule.language)
        assert bare_fires == []


def test_demoted_orlando_rule_is_domain_scoped():
    # Gate C demoted "an orlando" (false positive on the control
    # sentence); it ships only inside the dark-souls domain.
    text = "we will see how big an orlando really is"
    _out, fires = _correct(text, "en")
    assert fires == []
    corrected, fires = _correct(text, "en", domains=("dark-souls",))
    assert [fire.rule_id for fire in fires] == ["en-anor-orlando"]
    assert _normalize(corrected) == _normalize(
        "we will see how big anor londo really is"
    )
    control = "An Orlando vacation in spring is what they had always wanted."
    _out, control_fires = _correct(control, "en")
    assert control_fires == []


# The study's precision controls: correct text where the risky forms
# appear legitimately. Zero fires, zero changes, in both languages.
CONTROLS = [
    (
        "en",
        "We flew to Orlando for the flower festival and bought fresh flour at the market.",
    ),
    ("en", "The flour for the bread was on the table next to the flower vase."),
    ("en", "An Orlando vacation in spring is what they had always wanted."),
    ("en", "Ikea opened a new store near the airport last year."),
    ("en", "The professor opened the lecture in Edinburgh as usual."),
    (
        "es",
        "El vuelo a Dubái salió con dos horas de retraso y el señor de Dubái nos esperó en el aeropuerto.",
    ),
    ("es", "Compré una estantería en Ikea y una mesa nueva para el salón."),
    ("es", "Voy a coser el botón de la camisa antes de salir de casa."),
    ("es", "Hay que cocer el arroz durante veinte minutos a fuego lento."),
    (
        "es",
        "El haya es un árbol común en los bosques del norte y espero que haya sitio para todos.",
    ),
    ("es", "La señora Echevarría llegó con el señor Carpintero y hablaron del tiempo."),
]


@pytest.mark.parametrize("language,text", CONTROLS)
def test_controls_produce_zero_fires(language, text):
    corrected, fires = _correct(text, language)
    assert fires == []
    assert _normalize(corrected) == _normalize(text)


# The study's hot lanes, verbatim: raw hypotheses and references.
# The gate numbers are the study's recorded gate reports.
HOT_EN_HYPS = {
    "hw_en_01": "Professor Carpanito introduced Dr. Orivak at the conference in Edinburgh on Tuesday. The road from Anner Londo leads to the Duke's Archives, past Sen's Fortress, and the Painted World of Ariamis. Mr. Pohidukawa traveled from Wellington to Dunedin to visit his cousin in Christchurch. The Mendizabal family celebrated the baptism of their daughter in the Cathedral of Burgos. Lady Zubizarida opened the exhibition at the Guggenheim Museum before noon.",
    "hw_en_02": "The quantization scheme stores 8 bit weights inside a single tensor on the device. The decoder uses beam search with a temperature of zero and a low entropy threshold. Graphics processing units accelerate the matrix multiplication inside every transformer block. The electroencephalography revealed an uncharacteristically long entry in the medical record. The internationalization team checked the localization of every string in the application. Anti disestablishmentarianism bored the committee, but the pseudoscientific claim annoyed the engineers.",
    "hw_en_03": "On the twenty third of March 1987, the committee counted 42,000 votes. The budget rose by 2.5% to three million seven hundred thousand dollars. The train leaves at seventeen forty five from Platform 9 and arrives six hours later. Of the 96 assistants, 43 arrived before 8 in the morning. The ticket costs €29.95, taxes included.",
    "hw_en_04": "Their house is over there, and they're very proud of it. I need to write the right answer before the night falls on the city. The Flower for the Flower Festival arrived on Tuesday morning. He threw the ball through the window twice in one week. The restaurant in Sevilla served jamon and tapas to all the tourists. She moved to Malaga last year and learned to dance flamenco. You are welcome to sit here and hear the whole story.",
}
HOT_EN_REFS = {
    "hw_en_01": "Professor Carpanedo introduced Doctor Oravec at the conference in Edinburgh on Tuesday. The road from Anor Londo leads to the Duke's Archives, past Sen's Fortress and the painted world of Ariamis. Mister Pohutukawa travelled from Wellington to Dunedin to visit his cousin in Christchurch. The Mendizabal family celebrated the baptism of their daughter in the cathedral of Burgos. Lady Zubizarreta opened the exhibition at the Guggenheim museum before noon.",
    "hw_en_02": "The quantization scheme stores eight bit weights inside a single tensor on the device. The decoder uses beam search with a temperature of zero and a low entropy threshold. Graphics processing units accelerate the matrix multiplication inside every transformer block. The electroencephalography revealed an uncharacteristically long entry in the medical record. The internationalization team checked the localization of every string in the application. Antidisestablishmentarianism bored the committee, but the pseudoscientific claim annoyed the engineers.",
    "hw_en_03": "On the twenty third of March nineteen eighty seven the committee counted forty two thousand votes. The budget rose by two point five percent to three million seven hundred thousand dollars. The train leaves at seventeen forty five from platform nine and arrives six hours later. Of the ninety six assistants, forty three arrived before eight in the morning. The ticket costs twenty nine euros and ninety five cents, taxes included.",
    "hw_en_04": "Their house is over there, and they're very proud of it. I need to write the right answer before the night falls on the city. The flour for the flower festival arrived on Tuesday morning. He threw the ball through the window twice in one week. The restaurant in Sevilla served jamón and tapas to all the tourists. She moved to Málaga last year and learned to dance flamenco. You are welcome to sit here and hear the whole story.",
}
HOT_ES_HYPS = {
    "hw_es_01": "La doctora Carpanedo presentó el estudio en la Universidad de Salamanca junto a Ikea Zubizarreta y Mayal en Echevarria. El señor Dubái y la señora Butucava visitaron después el Museo Burgenin de Bilbao. El tren que salió de Villanueva de la Serena hacia Zafra llegó a Mérida con 20 minutos de retraso. En el acto participaron también la alcaldesa de Plasencia y el cronista Orabeque, llegado desde Praga. La familia Mendizábal celebró el bautizo de su hija en la catedral de Burgos.",
    "hw_es_02": "La cuantización a 8 bits reduce la memoria del modelo sin perder precisión en la inferencia. El backend de Vulcan aprovecha la unidad de procesamiento gráfico para multiplicar las matrices del transformador. El decodificador usa búsqueda en AF con temperatura cero y un umbral de entropía bajo. El otro rinolaringólogo desaconsejó la administración continuada de paracetamol. La internacionalización del programa exige una localización cuidadosa de cada cadena de texto. El electroencefalograma mostró una actividad anticonstitucionalmente rítmica durante la noche.",
    "hw_es_03": "El 3 de mayo de 1987 se contaron 2.040 votos en la provincia. El presupuesto asciende a 3.750.000 euros, con un interés del 2,5%. La reunión será el 22 de diciembre a las 17.30 en la planta 14. De los 96 asistentes, 43 llegaron antes de las 8. El trayecto dura 6 horas y 45 minutos y cuesta 29,95 euros.",
    "hw_es_04": "No sé si haya tiempo de que alguien haya la respuesta en el libro de registro. El tubo de ensayo se rompió y tuvo que repetir el experimento entero. Voy a coser el botón de la camisa y luego a coser las patatas para la cena. El caza furtivo huyó de la casa del guarda antes del amanecer. El ramework de aprendizaje automático necesita más memoria de vídeo para el entrenamiento. Descargué el repositorio, legí tube y compilé el kernel sin un solo error. El streaming en directo empieza a las 8 en el canal de YouTube.",
}
HOT_ES_REFS = {
    "hw_es_01": "La doctora Carpanedo presentó el estudio en la Universidad de Salamanca junto a Iker Zubizarreta y Maialen Etxebarria. El señor Duvall y la señora Pohutukawa visitaron después el museo Guggenheim de Bilbao. El tren que salió de Villanueva de la Serena hacia Zafra llegó a Mérida con veinte minutos de retraso. En el acto participaron también la alcaldesa de Plasencia y el cronista Oravec, llegado desde Praga. La familia Mendizábal celebró el bautizo de su hija en la catedral de Burgos.",
    "hw_es_02": "La cuantización a ocho bits reduce la memoria del modelo sin perder precisión en la inferencia. El backend de Vulkan aprovecha la unidad de procesamiento gráfico para multiplicar las matrices del transformador. El decodificador usa búsqueda en haz con temperatura cero y un umbral de entropía bajo. El otorrinolaringólogo desaconsejó la administración continuada de paracetamol. La internacionalización del programa exige una localización cuidadosa de cada cadena de texto. El electroencefalograma mostró una actividad anticonstitucionalmente rítmica durante la noche.",
    "hw_es_03": "El tres de mayo de mil novecientos ochenta y siete se contaron dos mil cuarenta votos en la provincia. El presupuesto asciende a tres millones setecientos cincuenta mil euros, con un interés del dos coma cinco por ciento. La reunión será el veintidós de diciembre a las diecisiete treinta en la planta catorce. De los noventa y seis asistentes, cuarenta y tres llegaron antes de las ocho. El trayecto dura seis horas y cuarenta y cinco minutos y cuesta veintinueve euros con noventa y cinco céntimos.",
    "hw_es_04": "No sé si haya tiempo de que alguien halla la respuesta en el libro de registro. El tubo de ensayo se rompió y tuvo que repetir el experimento entero. Voy a coser el botón de la camisa y luego a cocer las patatas para la cena. El caza furtivo huyó de la casa del guarda antes del amanecer. El framework de aprendizaje automático necesita más memoria de vídeo para el entrenamiento. Descargué el repositorio de GitHub y compilé el kernel sin un solo error. El streaming en directo empieza a las ocho en el canal de YouTube.",
}


def _gate(hyps: dict, refs: dict, language: str):
    dictionary = HotwordDictionary(internal_rules())
    corrector = HotwordCorrector(dictionary)
    errors_before = errors_after = ref_words = 0
    for clip, ref_text in refs.items():
        ref = _normalize(ref_text)
        hyp = _normalize(hyps[clip])
        corrected = corrector.correct_stream(_words(hyps[clip], language))
        corr = _normalize(" ".join(word.text for word in corrected))
        errors_before += _edit_distance(ref, hyp)
        errors_after += _edit_distance(ref, corr)
        ref_words += len(ref)
    wer_before = round(100.0 * errors_before / ref_words, 3)
    wer_after = round(100.0 * errors_after / ref_words, 3)
    return wer_before, wer_after, [fire.rule_id for fire in corrector.fires]


def test_study_gate_reproduced_inside_the_product():
    wer_before, wer_after, fires = _gate(HOT_EN_HYPS, HOT_EN_REFS, "en")
    assert (wer_before, wer_after) == (12.458, 10.438)
    assert sorted(fires) == sorted(
        [
            "en-carpanedo-carpanito",
            "en-oravec-orivak",
            "en-anor-anner",
            "en-pohutukawa",
            "en-zubizarreta-zubizarida",
            "en-flour-flower",
        ]
    )
    wer_before, wer_after, fires = _gate(HOT_ES_HYPS, HOT_ES_REFS, "es")
    assert (wer_before, wer_after) == (17.836, 15.205)
    assert sorted(fires) == sorted(
        [
            "es-ikea-zubizarreta",
            "es-mayalen-etxebarria",
            "es-duvall-senor-dubai",
            "es-pohutukawa-butucava",
            "es-guggenheim-burgenin",
            "es-oravec-orabeque",
            "es-cocer-coser",
        ]
    )


def test_bias_is_per_language_and_names_only():
    dictionary = HotwordDictionary(internal_rules())
    es_terms = dictionary.bias_terms("es")
    en_terms = dictionary.bias_terms("en")
    assert "Iker Zubizarreta" in es_terms
    assert "Duvall" in es_terms
    assert "Anor Londo" in en_terms
    assert "Anor Londo" not in es_terms
    assert "Duvall" not in en_terms
    # Anchored common-word rules never bias: their precision is the anchor.
    assert "flour" not in en_terms
    assert "cocer" not in es_terms
    assert "coser" not in es_terms
    # Auto mode takes the union, deduplicated across languages.
    union = dictionary.bias_terms(None)
    assert set(union) == set(es_terms) | set(en_terms)
    assert len(union) == len(set(union))
    assert dictionary.bias_string("fr") is None


def test_bias_list_is_capped_with_domain_priority():
    # Scale gate mechanism (6-A): one decode never exceeds the cap,
    # and the selected domain's entries lead the list.
    rules = [
        HotwordRule(
            rule_id="user-domain",
            language="en",
            right=("Domainterm",),
            domain="dark-souls",
            rule_class="term",
            bias=True,
            layer="user",
        )
    ]
    rules += [
        HotwordRule(
            rule_id=f"user-term-{index}",
            language="en",
            right=(f"Fillterm{index}",),
            rule_class="term",
            bias=True,
            layer="user",
        )
        for index in range(500)
    ]
    dictionary = HotwordDictionary(rules)
    terms = dictionary.bias_terms("en", domains=("dark-souls",))
    assert len(terms) == BIAS_TERM_LIMIT
    assert terms[0] == "Domainterm"
    assert len(set(terms)) == len(terms)
    small = HotwordDictionary(rules[:11])
    assert len(small.bias_terms("en", domains=("dark-souls",))) == 11
    # Without the domain selected, its entry leaves the list entirely.
    unscoped = dictionary.bias_terms("en")
    assert "Domainterm" not in unscoped
    assert len(unscoped) == BIAS_TERM_LIMIT


def test_user_layer_shadows_internal_and_records_its_fires(tmp_path):
    config_dir = str(tmp_path)
    user_rule = HotwordRule(
        rule_id="user-orabec",
        language="es",
        right=("Orabek",),
        wrong=("orabec",),
        rule_class="nonword",
        source="user",
        layer="user",
    )
    term = HotwordRule(
        rule_id="user-hawkshaw",
        language="en",
        right=("Hawkshaw",),
        rule_class="term",
        bias=True,
        source="user",
        layer="user",
    )
    save_user_rules(config_dir, [user_rule, term])
    assert load_user_rules(config_dir) == [user_rule, term]
    dictionary = load_dictionary(_ConfigServiceStub(config_dir))
    corrector = HotwordCorrector(dictionary)
    out = corrector.correct_stream(_words("el cronista orabec llegó", "es"))
    corrected = " ".join(word.text for word in out)
    fires = corrector.fires
    # The user's right form wins over the internal rule for "orabec".
    assert corrected == "el cronista Orabek llegó"
    assert len(fires) == 1
    assert fires[0].layer == "user"
    assert fires[0].rule_id == "user-orabec"
    assert dictionary.bias_terms("en")[0] == "Hawkshaw"


class _ConfigServiceStub:
    def __init__(self, config_dir: str) -> None:
        self.config_dir = config_dir


def test_user_dictionary_survives_a_broken_file(tmp_path):
    path = Path(tmp_path) / "hotwords_user.json"
    path.write_text("{not json", encoding="utf-8")
    assert load_user_rules(str(tmp_path)) == []
    dictionary = load_dictionary(_ConfigServiceStub(str(tmp_path)))
    assert dictionary.correction_rules("es")


def test_post_applies_correction_before_segmentation():
    words = _words("el señor dubái llegó tarde", "es")
    unit = PostUnit(0, 2500, "es", tuple(words))
    corrector = HotwordCorrector(HotwordDictionary(internal_rules()))
    segments = assemble_units([unit], corrector)
    assert segments and "Duvall" in segments[0].text
    plain = assemble_units([unit])
    assert "dubái" in plain[0].text


def test_post_correction_crosses_a_unit_seam():
    # The correction runs on the reconciled stream, so a confusion
    # split by a window boundary still matches as one span.
    first = PostUnit(0, 500, "en", tuple(_words("anner", "en", 0)))
    second = PostUnit(500, 1000, "en", tuple(_words("londo", "en", 500)))
    corrector = HotwordCorrector(HotwordDictionary(internal_rules()))
    segments = assemble_units([first, second], corrector)
    assert segments and segments[0].text == "Anor Londo"
    assert [fire.rule_id for fire in corrector.fires] == ["en-anor-anner"]


# Provider integration below uses a stub binary that records argv.

STUB_SOURCE = """
import json
import os
import sys


def _vad_stage(args):
    import wave as _wave

    spec = os.environ.get("STUB_VAD_SEGMENTS")
    if spec is None:
        media = args[args.index("-f") + 1]
        with _wave.open(media) as handle:
            duration = handle.getnframes() / handle.getframerate()
        spans = [(0.1, max(0.2, duration - 0.1))]
    else:
        spans = [
            tuple(float(part) for part in item.split("-"))
            for item in spec.split(",")
        ]
    for index, (start, end) in enumerate(spans):
        print(
            "whisper_vad_segments_from_probs: VAD segment %d: "
            "start = %.2f, end = %.2f (duration: %.2f)"
            % (index, start, end, end - start),
            file=sys.stderr,
        )
    print(
        "whisper_vad_segments_from_probs: "
        "Final speech segments after filtering: %d" % len(spans),
        file=sys.stderr,
    )
    return 0


def main():
    args = sys.argv[1:]
    with open(os.environ["STUB_ARGV_LOG"], "a") as handle:
        handle.write(json.dumps(args) + "\\n")
    if "--vad" in args:
        return _vad_stage(args)
    out_prefix = args[args.index("-of") + 1]
    print(
        "crispasr 0.8.61 (git 1c8cfaab, Release) [backends: cpu,cuda]",
        file=sys.stderr,
    )
    print(
        "cohere_v2: encoder 24 x d=768, decoder 4 x d=1024 (8/4 heads), "
        "vocab 16384, 14 languages, backend CPU",
        file=sys.stderr,
    )
    with open(os.environ["STUB_PAYLOAD"]) as handle:
        payload = json.load(handle)
    with open(out_prefix + ".json", "w") as handle:
        json.dump(payload, handle)
    return 0


sys.exit(main())
"""

PAYLOAD = {
    "crispasr": {"backend": "cohere_v2", "model": "stub", "language": "en"},
    "transcription": [
        {
            "timestamps": {"from": "00:00:00,100", "to": "00:00:01,500"},
            "offsets": {"from": 100, "to": 1500},
            "text": "Professor Carpanito spoke",
            "words": [
                {"text": "Professor", "offsets": {"from": 100, "to": 500}},
                {"text": "Carpanito", "offsets": {"from": 500, "to": 1000}},
                {"text": "spoke", "offsets": {"from": 1000, "to": 1500}},
            ],
        }
    ],
}


def _write_wav(path: Path, seconds: float) -> str:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * int(16000 * seconds))
    return str(path)


@pytest.fixture()
def argv_stub(tmp_path, monkeypatch):
    stub = tmp_path / "crispasr-stub"
    stub.write_text("#!/usr/bin/env python3\n" + STUB_SOURCE, encoding="utf-8")
    stub.chmod(0o755)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"stub model")
    payload = tmp_path / "payload.json"
    payload.write_text(json.dumps(PAYLOAD), encoding="utf-8")
    argv_log = tmp_path / "argv.log"
    monkeypatch.setenv("SRT4U_COHERE_BIN", str(stub))
    monkeypatch.setenv("SRT4U_COHERE_MODEL", str(model))
    monkeypatch.setenv("SRT4U_COHERE_DIR", str(tmp_path / "cohere-home"))
    monkeypatch.setenv("STUB_PAYLOAD", str(payload))
    monkeypatch.setenv("STUB_ARGV_LOG", str(argv_log))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    return argv_log


def _recorded_argv(argv_log: Path) -> list:
    return [json.loads(line) for line in argv_log.read_text().splitlines()]


@requires_ffmpeg
def test_stub_run_feeds_hotwords_by_language_and_records_fires(argv_stub, tmp_path):
    from application.services.transcription_cohere import MODEL_ID, CohereProvider
    from application.services.transcription_providers import TranscriptionConfig

    media = _write_wav(tmp_path / "clip.wav", 3)
    provider = CohereProvider()
    result = provider.transcribe(
        media,
        TranscriptionConfig(model=MODEL_ID, language="en", device="cpu"),
    )
    assert result.success
    assert result.metadata["hotwords_enabled"] is True
    assert result.metadata["hotword_fire_count"] == 1
    fire = result.metadata["hotword_fires"][0]
    assert fire["rule_id"] == "en-carpanedo-carpanito"
    assert fire["layer"] == "internal"
    assert fire["wrong"] == "Carpanito"
    assert fire["right"] == "Carpanedo"
    assert any("Carpanedo" in segment.text for segment in result.segments)
    biased = [
        args[args.index("--hotwords") + 1]
        for args in _recorded_argv(argv_stub)
        if "--hotwords" in args
    ]
    assert biased, "no decode received the bias list"
    for value in biased:
        assert "Carpanedo" in value
        assert "Anor Londo" in value
        # Fixed English: the Spanish dictionary never reaches the engine.
        assert "Iker Zubizarreta" not in value
        assert "Duvall" not in value
    assert result.metadata["hotwords_bias_terms"] == len(biased[0].split(","))


@requires_ffmpeg
def test_stub_run_without_hotwords_sends_no_bias_and_corrects_nothing(
    argv_stub, tmp_path
):
    from application.services.transcription_cohere import MODEL_ID, CohereProvider
    from application.services.transcription_providers import TranscriptionConfig

    media = _write_wav(tmp_path / "clip.wav", 3)
    provider = CohereProvider()
    result = provider.transcribe(
        media,
        TranscriptionConfig(
            model=MODEL_ID, language="en", device="cpu", hotwords_enabled=False
        ),
    )
    assert result.success
    assert result.metadata["hotword_fire_count"] == 0
    assert result.metadata["hotword_fires"] == []
    assert any("Carpanito" in segment.text for segment in result.segments)
    assert all("--hotwords" not in args for args in _recorded_argv(argv_stub))


@requires_ffmpeg
def test_api_transcribe_exposes_hotword_fires(argv_stub, tmp_path):
    from _waits import _wait_job
    from fastapi.testclient import TestClient

    from application.api.app import create_app
    from application.services.transcription_cohere import MODEL_ID

    app = create_app()
    media = _write_wav(tmp_path / "clip.wav", 3)
    with TestClient(app) as client:
        with open(media, "rb") as handle:
            response = client.post(
                "/api/v1/transcribe",
                files={"file": ("clip.wav", handle, "audio/wav")},
                data={"provider": "cohere", "model": MODEL_ID, "language": "en"},
            )
        assert response.status_code == 202
        job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "completed", job
    result = job["result"]
    assert result["hotword_fire_count"] == 1
    assert result["hotword_fires"][0]["rule_id"] == "en-carpanedo-carpanito"
    assert result["hotword_fires"][0]["wrong"] == "Carpanito"
