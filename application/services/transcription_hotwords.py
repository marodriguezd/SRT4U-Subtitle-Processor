"""Hot-word dictionaries: decoding bias plus a correction layer (P5).

Two layers with precedence (decision 8-A): the bundled internal
dictionary holds only entries admitted under the corpus law — verified
against the reference corpus, recurrent, and clean on their collateral
battery — and grows only through the admission gate in the tests; the
user's own entries live next to the settings, are editable, and win
over the internal layer in their language and domain.

The bias feeds CrispASR's ``--hotwords`` per routed language; the
correction layer runs on the reconciled word stream as the post's
first transformation, keyed by each word's routed language, and logs
every fire so the result shows what changed, where, and by which rule.
Anchored common-word rules (flour, cocer, coser) never bias the
decoder — their precision lives in the anchor — and the gate-C-demoted
"an orlando" rule ships scoped to the dark-souls domain, its recorded
admission condition.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from ..logging_setup import get_logger
from .atomic_write import atomic_write_text
from .transcription_post import PostWord

logger = get_logger("transcription")

USER_DICTIONARY_FILENAME = "hotwords_user.json"

# Interim cap on the bias list per decode; the scale measurement
# (10/100/500, decision 6-A) that fixes it runs in the laptop session.
BIAS_TERM_LIMIT = 100

# The fire log in result metadata is evidence, not a transcript copy.
FIRES_METADATA_LIMIT = 500

LAYER_INTERNAL = "internal"
LAYER_USER = "user"


def normalize_token(text: str) -> str:
    """Case-folded, punctuation-free token: the matcher's alphabet."""
    return "".join(
        char
        for char in text.casefold()
        if not unicodedata.category(char).startswith("P")
    ).strip()


def _norm(tokens: Sequence[str]) -> Tuple[str, ...]:
    return tuple(normalize_token(token) for token in tokens)


@dataclass(frozen=True)
class HotwordRule:
    """One dictionary entry: a bias term or a measured correction."""

    rule_id: str
    language: str
    right: Tuple[str, ...]
    wrong: Tuple[str, ...] = ()
    domain: Optional[str] = None
    rule_class: str = "nonword"
    bias: bool = False
    anchor_before: Tuple[str, ...] = ()
    anchor_after: Tuple[str, ...] = ()
    anchor_after_any: Tuple[Tuple[str, ...], ...] = ()
    source: str = ""
    layer: str = LAYER_INTERNAL

    @property
    def is_term(self) -> bool:
        """A term carries no wrong form: it only biases the decoder."""
        return not self.wrong

    @property
    def phrase(self) -> str:
        return " ".join(self.right)


@dataclass(frozen=True)
class HotwordFire:
    """One correction that fired, with its span on the timeline."""

    rule_id: str
    layer: str
    language: Optional[str]
    wrong: str
    right: str
    start_ms: int
    end_ms: int

    def as_dict(self) -> Dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "layer": self.layer,
            "language": self.language,
            "wrong": self.wrong,
            "right": self.right,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
        }


# The internal seed: the study's rules v2 (admission gate in the
# tests); rights carry canonical case, matching normalizes both sides.
_INTERNAL_JSON = """
{
 "rules": [
  {"id": "en-anor-anorondo", "lang": "en", "class": "nonword", "bias": true,
   "wrong": ["anorondo"], "right": ["Anor", "Londo"],
   "source": "pareja de Miguel (voz real): 'Anor Londo' -> 'anorondo' x2"},
  {"id": "en-anor-anner", "lang": "en", "class": "anchored", "bias": true,
   "wrong": ["anner", "londo"], "right": ["Anor", "Londo"],
   "source": "hot lane en-01 (sintetico)"},
  {"id": "en-anor-anurlondo", "lang": "en", "class": "nonword", "bias": true,
   "wrong": ["anurlondo"], "right": ["Anor", "Londo"],
   "source": "insert baseline ins_en (sintetico): 'Anurlondo'"},
  {"id": "en-carpanedo-carpanito", "lang": "en", "class": "nonword", "bias": true,
   "wrong": ["carpanito"], "right": ["Carpanedo"],
   "source": "hot lane en-01 (sintetico)"},
  {"id": "en-carpanedo-carpendido", "lang": "en", "class": "nonword", "bias": true,
   "wrong": ["carpendido"], "right": ["Carpanedo"],
   "source": "insert baseline ins_en (sintetico): 'Carpendido'"},
  {"id": "en-oravec-orivak", "lang": "en", "class": "nonword", "bias": true,
   "wrong": ["orivak"], "right": ["Oravec"],
   "source": "hot lane en-01 (sintetico)"},
  {"id": "en-pohutukawa", "lang": "en", "class": "nonword", "bias": true,
   "wrong": ["pohidukawa"], "right": ["Pohutukawa"],
   "source": "hot lane en-01 (sintetico)"},
  {"id": "en-zubizarreta-zubizarida", "lang": "en", "class": "nonword", "bias": true,
   "wrong": ["zubizarida"], "right": ["Zubizarreta"],
   "source": "hot lane en-01 (sintetico)"},
  {"id": "en-zubizarreta-zurizarreta", "lang": "en", "class": "nonword", "bias": true,
   "wrong": ["zurizarreta"], "right": ["Zubizarreta"],
   "source": "mixed lane p5/mix_en (sintetico): ES insert heard by EN matrix runs"},
  {"id": "en-flour-flower", "lang": "en", "class": "anchored", "bias": false,
   "wrong": ["flower"], "right": ["flour"],
   "anchor_after": ["for", "the", "flower"],
   "source": "hot lane en-04 (sintetico): repeated-word pattern as anchor"},
  {"id": "en-anor-orlando", "lang": "en", "class": "anchored", "bias": true,
   "domain": "dark-souls",
   "wrong": ["an", "orlando"], "right": ["Anor", "Londo"],
   "source": "pareja de Miguel (voz real): 'Anor Londo' -> 'an orlando' x1. Demoted by gate C (false positive on control c-en-3); admitted only domain-scoped, where 'Orlando' never appears legitimately."},
  {"id": "es-ikea-zubizarreta", "lang": "es", "class": "anchored", "bias": true,
   "wrong": ["ikea", "zubizarreta"], "right": ["Iker", "Zubizarreta"],
   "source": "hot lane es-01 (sintetico): 'Iker Zubizarreta' -> 'Ikea Zubizarreta'"},
  {"id": "es-mayalen-etxebarria", "lang": "es", "class": "anchored", "bias": true,
   "wrong": ["mayal", "en", "echevarria"], "right": ["Maialen", "Etxebarria"],
   "source": "hot lane es-01 (sintetico): full garbled form observed"},
  {"id": "es-oravec-orabeque", "lang": "es", "class": "nonword", "bias": true,
   "wrong": ["orabeque"], "right": ["Oravec"],
   "source": "hot lane es-01 (sintetico)"},
  {"id": "es-oravec-orabec", "lang": "es", "class": "nonword", "bias": true,
   "wrong": ["orabec"], "right": ["Oravec"],
   "source": "corpus real FLEURS ES (real_cohere_es w1)"},
  {"id": "es-pohutukawa-butucava", "lang": "es", "class": "nonword", "bias": true,
   "wrong": ["butucava"], "right": ["Pohutukawa"],
   "source": "hot lane es-01 (sintetico)"},
  {"id": "es-pohutukawa-pautucawa", "lang": "es", "class": "nonword", "bias": true,
   "wrong": ["pautucawa"], "right": ["Pohutukawa"],
   "source": "corpus real FLEURS ES (real_cohere_es w1)"},
  {"id": "es-guggenheim-burgenin", "lang": "es", "class": "nonword", "bias": true,
   "wrong": ["burgenin"], "right": ["Guggenheim"],
   "source": "hot lane es-01 (sintetico)"},
  {"id": "es-carpanedo-carpaneo", "lang": "es", "class": "nonword", "bias": true,
   "wrong": ["carpaneo"], "right": ["Carpanedo"],
   "source": "corpus real FLEURS ES (real_cohere_es w1)"},
  {"id": "es-duvall-senor-dubai", "lang": "es", "class": "anchored", "bias": true,
   "wrong": ["dubái"], "right": ["Duvall"], "anchor_before": ["señor"],
   "source": "hot lane es-01 (sintetico): 'El señor Duvall' -> 'El señor Dubái'; the anchor 'señor' immediately before is required"},
  {"id": "es-cocer-coser", "lang": "es", "class": "anchored", "bias": false,
   "wrong": ["coser"], "right": ["cocer"],
   "anchor_after_any": [["las", "patatas"], ["el", "arroz"], ["la", "pasta"],
     ["las", "verduras"], ["las", "lentejas"], ["los", "garbanzos"],
     ["el", "pollo"], ["el", "pescado"], ["los", "huevos"]],
   "source": "hot lane es-04 (sintetico): closed food-noun list as anchor"},
  {"id": "es-coser-cocer", "lang": "es", "class": "anchored", "bias": false,
   "wrong": ["cocer"], "right": ["coser"],
   "anchor_after_any": [["el", "botón"], ["la", "camisa"], ["el", "vestido"],
     ["la", "falda"], ["el", "pantalón"], ["la", "tela"], ["la", "manga"]],
   "source": "hot lane es-04 (sintetico): closed garment-noun list as anchor"}
 ]
}
"""


def _tokens(value: object) -> Tuple[str, ...]:
    """Token list from a JSON list of strings or one spaced string."""
    if isinstance(value, str):
        return tuple(value.split())
    if isinstance(value, list):
        return tuple(str(item) for item in value if str(item).strip())
    return ()


def _rule_from_payload(
    payload: object, layer: str, fallback_id: str
) -> Optional[HotwordRule]:
    """Build a rule from a JSON entry; ``None`` when it cannot apply."""
    if not isinstance(payload, dict):
        return None
    language = str(payload.get("lang", "")).strip().casefold()
    right = _tokens(payload.get("right"))
    if not language or not right:
        return None
    wrong = _tokens(payload.get("wrong"))
    if any(not normalize_token(token) for token in (*wrong, *right)):
        return None
    domain = str(payload.get("domain") or "").strip().casefold() or None
    anchor_any = tuple(
        _tokens(option) for option in payload.get("anchor_after_any", [])
    )
    return HotwordRule(
        rule_id=str(payload.get("id") or fallback_id),
        language=language,
        right=right,
        wrong=wrong,
        domain=domain,
        rule_class=str(payload.get("class") or ("term" if not wrong else "nonword")),
        bias=bool(payload.get("bias", not wrong)),
        anchor_before=_tokens(payload.get("anchor_before")),
        anchor_after=_tokens(payload.get("anchor_after")),
        anchor_after_any=tuple(option for option in anchor_any if option),
        source=str(payload.get("source") or ""),
        layer=layer,
    )


def rule_to_payload(rule: HotwordRule) -> Dict[str, object]:
    """The JSON entry for one rule, the user file's stored shape."""
    payload: Dict[str, object] = {
        "id": rule.rule_id,
        "lang": rule.language,
        "right": list(rule.right),
    }
    if rule.wrong:
        payload["wrong"] = list(rule.wrong)
    if rule.domain:
        payload["domain"] = rule.domain
    if rule.rule_class:
        payload["class"] = rule.rule_class
    payload["bias"] = rule.bias
    if rule.anchor_before:
        payload["anchor_before"] = list(rule.anchor_before)
    if rule.anchor_after:
        payload["anchor_after"] = list(rule.anchor_after)
    if rule.anchor_after_any:
        payload["anchor_after_any"] = [list(option) for option in rule.anchor_after_any]
    if rule.source:
        payload["source"] = rule.source
    return payload


def internal_rules() -> List[HotwordRule]:
    """The bundled verified dictionary, in study order."""
    payload = json.loads(_INTERNAL_JSON)
    rules = []
    for index, entry in enumerate(payload.get("rules", []), 1):
        rule = _rule_from_payload(entry, LAYER_INTERNAL, f"internal-{index}")
        if rule is not None:
            rules.append(rule)
    return rules


def user_dictionary_path(config_dir: str) -> Path:
    return Path(config_dir) / USER_DICTIONARY_FILENAME


def load_user_rules(config_dir: Optional[str]) -> List[HotwordRule]:
    """The user's entries; a missing or broken file means none.

    A hand-edited file must never break transcription, so parse
    failures degrade to an empty layer with a logged warning.
    """
    if not config_dir:
        return []
    path = user_dictionary_path(config_dir)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except OSError, json.JSONDecodeError:
        logger.warning("Could not read the user hot-word dictionary; ignoring it")
        return []
    entries = payload.get("entries", []) if isinstance(payload, dict) else []
    rules = []
    for index, entry in enumerate(entries, 1):
        rule = _rule_from_payload(entry, LAYER_USER, f"user-{index}")
        if rule is not None:
            rules.append(rule)
    return rules


def save_user_rules(config_dir: str, rules: Sequence[HotwordRule]) -> None:
    """Rewrite the user dictionary atomically from the given entries."""
    payload = {"entries": [rule_to_payload(rule) for rule in rules]}
    atomic_write_text(
        str(user_dictionary_path(config_dir)),
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
        permissions=0o600,
    )


def load_dictionary(config_service: Optional[object] = None) -> "HotwordDictionary":
    """User layer first (it wins), then the internal verified layer."""
    config_dir = getattr(config_service, "config_dir", None)
    if config_dir is None:
        from .config_service import ConfigService

        config_dir = ConfigService().config_dir
    return HotwordDictionary([*load_user_rules(config_dir), *internal_rules()])


class HotwordDictionary:
    """Both layers as one store; user entries come first throughout."""

    def __init__(self, rules: Sequence[HotwordRule]) -> None:
        self._rules = tuple(rules)

    @property
    def rules(self) -> Tuple[HotwordRule, ...]:
        return self._rules

    def _in_scope(self, rule: HotwordRule, domains: Tuple[str, ...]) -> bool:
        return rule.domain is None or rule.domain in domains

    def correction_rules(
        self, language: str, domains: Sequence[str] = ()
    ) -> List[HotwordRule]:
        """Active correction rules for one language, user layer first."""
        selected = tuple(domains)
        return [
            rule
            for rule in self._rules
            if not rule.is_term
            and rule.language == language
            and self._in_scope(rule, selected)
        ]

    def bias_terms(
        self, language: Optional[str], domains: Sequence[str] = ()
    ) -> List[str]:
        """The ordered, capped bias list for one decode.

        Priority: entries for a selected domain first, then the user
        layer, then the internal one; a fixed language restricts the
        list to it, while auto mode takes the union — the engine
        commits to one language per chunk internally, and precision
        lives in the per-language correction layer.
        """
        selected = tuple(domains)
        candidates = []
        for index, rule in enumerate(self._rules):
            if not (rule.is_term or rule.bias):
                continue
            if language is not None and rule.language != language:
                continue
            if not self._in_scope(rule, selected):
                continue
            candidates.append(
                (
                    0 if rule.domain is not None else 1,
                    0 if rule.layer == LAYER_USER else 1,
                    index,
                    rule,
                )
            )
        candidates.sort(key=lambda item: item[:3])
        terms: List[str] = []
        seen = set()
        for *_priority, rule in candidates:
            key = normalize_token(rule.phrase)
            if key in seen:
                continue
            seen.add(key)
            terms.append(rule.phrase)
            if len(terms) >= BIAS_TERM_LIMIT:
                break
        return terms

    def bias_string(
        self, language: Optional[str], domains: Sequence[str] = ()
    ) -> Optional[str]:
        """The comma-joined ``--hotwords`` value, or None when empty."""
        terms = self.bias_terms(language, domains)
        return ",".join(terms) if terms else None


@dataclass(frozen=True)
class _PreparedRule:
    """A rule with its match forms normalized once per correction."""

    rule: HotwordRule
    wrong: Tuple[str, ...]
    right: Tuple[str, ...]
    anchor_before: Tuple[str, ...]
    anchor_after: Tuple[str, ...]
    anchor_after_any: Tuple[Tuple[str, ...], ...]


class HotwordCorrector:
    """Applies the active rules to the reconciled word stream.

    Matching mirrors the study prototype: a left-to-right scan where
    the first matching rule wins at each position, ``anchor_before``
    is checked against the already-corrected output tail, and the
    remaining anchors against the input that follows the match.
    """

    def __init__(
        self, dictionary: HotwordDictionary, domains: Sequence[str] = ()
    ) -> None:
        self._dictionary = dictionary
        self._domains = tuple(
            domain.strip().casefold() for domain in domains if domain.strip()
        )
        self.fires: List[HotwordFire] = []
        self._prepared: Dict[str, List[_PreparedRule]] = {}

    @property
    def domains(self) -> Tuple[str, ...]:
        return self._domains

    def _rules_for(self, language: str) -> List[_PreparedRule]:
        if language not in self._prepared:
            self._prepared[language] = [
                _PreparedRule(
                    rule=rule,
                    wrong=_norm(rule.wrong),
                    right=_norm(rule.right),
                    anchor_before=_norm(rule.anchor_before),
                    anchor_after=_norm(rule.anchor_after),
                    anchor_after_any=tuple(
                        _norm(option) for option in rule.anchor_after_any
                    ),
                )
                for rule in self._dictionary.correction_rules(language, self._domains)
            ]
        return self._prepared[language]

    def correct_stream(self, words: List[PostWord]) -> List[PostWord]:
        """Correct each maximal same-language run of the stream."""
        corrected: List[PostWord] = []
        run: List[PostWord] = []
        run_language: Optional[str] = None

        def flush() -> None:
            if run:
                corrected.extend(self._correct_run(run, run_language))
                run.clear()

        for word in words:
            if run and word.language != run_language:
                flush()
            run_language = word.language
            run.append(word)
        flush()
        return corrected

    def _correct_run(
        self, words: List[PostWord], language: Optional[str]
    ) -> List[PostWord]:
        if language is None:
            return list(words)
        prepared = self._rules_for(language)
        if not prepared:
            return list(words)
        tokens = [normalize_token(word.text) for word in words]
        out: List[PostWord] = []
        out_norm: List[str] = []
        index = 0
        while index < len(words):
            match = self._match_at(prepared, tokens, out_norm, index)
            if match is None:
                out.append(words[index])
                out_norm.append(tokens[index])
                index += 1
                continue
            span = len(match.wrong)
            start_ms = words[index].start_ms
            end_ms = words[index + span - 1].end_ms
            replacements = _replacement_words(
                match.rule, words[index], start_ms, end_ms
            )
            out.extend(replacements)
            out_norm.extend(match.right)
            self.fires.append(
                HotwordFire(
                    rule_id=match.rule.rule_id,
                    layer=match.rule.layer,
                    language=language,
                    wrong=" ".join(word.text for word in words[index : index + span]),
                    right=" ".join(word.text for word in replacements),
                    start_ms=start_ms,
                    end_ms=end_ms,
                )
            )
            index += span
        return out

    @staticmethod
    def _match_at(
        prepared: List[_PreparedRule],
        tokens: List[str],
        out_norm: List[str],
        index: int,
    ) -> Optional[_PreparedRule]:
        for candidate in prepared:
            span = len(candidate.wrong)
            if span == 0 or tuple(tokens[index : index + span]) != candidate.wrong:
                continue
            after = index + span
            if candidate.anchor_after and (
                tuple(tokens[after : after + len(candidate.anchor_after)])
                != candidate.anchor_after
            ):
                continue
            if candidate.anchor_after_any and not any(
                tuple(tokens[after : after + len(option)]) == option
                for option in candidate.anchor_after_any
            ):
                continue
            if candidate.anchor_before:
                anchor = candidate.anchor_before
                if len(out_norm) < len(anchor) or (
                    tuple(out_norm[-len(anchor) :]) != anchor
                ):
                    continue
            return candidate
        return None


def _replacement_words(
    rule: HotwordRule, first_word: PostWord, start_ms: int, end_ms: int
) -> List[PostWord]:
    """Canonical right tokens spread over the matched span.

    The span is split in proportion to token length; capitalization of
    the matched first word carries onto the first replacement token.
    """
    texts = list(rule.right)
    if texts and first_word.text[:1].isupper():
        texts[0] = texts[0][:1].upper() + texts[0][1:]
    total = sum(len(text) for text in texts) or 1
    span = max(end_ms - start_ms, 0)
    out: List[PostWord] = []
    cursor = start_ms
    for position, text in enumerate(texts):
        if position == len(texts) - 1:
            next_ms = end_ms
        else:
            next_ms = cursor + round(span * len(text) / total)
            next_ms = min(max(next_ms, cursor), end_ms)
        out.append(
            PostWord(cursor, next_ms, text, first_word.language, first_word.unit)
        )
        cursor = next_ms
    return out
