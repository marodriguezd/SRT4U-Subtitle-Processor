"""Local Marian (opus-mt) translation provider running on CTranslate2.

Marian is the chain's default route (Local First): the models are
CTranslate2 conversions of Helsinki-NLP opus-mt checkpoints, one per
language pair, pinned by Hugging Face revision and per-file SHA-256 and
downloaded on first use after telling the user — the Cohere pattern.
``ctranslate2`` and ``sentencepiece`` live in the ``translation`` extra
and are imported lazily, so the application runs without them until
Marian is actually selected.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from ..logging_setup import get_logger
from .translation_providers import (
    ProviderConfigurationError,
    ProviderNetworkError,
    ProviderRegistry,
    ProviderResponse,
    ProviderResponseError,
    ProviderUnknownError,
    TranslationProvider,
)

logger = get_logger("translation")

# Measured default (M-2, P4): on cue-shaped TED2020 input, unit 3 scored
# chrF 67.32 against 66.36 (unit 2) and 63.93 (unit 1); see docs/providers.md.
DEFAULT_UNIT_SIZE = 3
UNIT_SIZE_MIN = 1
UNIT_SIZE_MAX = 3

# Engine batch, mirroring the translation study's Marian run.
BATCH_SIZE = 32
BEAM_SIZE = 4
MAX_DECODING_LENGTH = 160

_SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*$")
_SKIP_TOKENS = {"<s>", "</s>", "<pad>"}
# Targets written without word spacing: split-back distributes characters.
_UNSPACED_TARGETS = {"zh", "ja"}


@dataclass(frozen=True)
class MarianFile:
    """One pinned file of a converted model (name, SHA-256, size)."""

    name: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class MarianModel:
    """One pinned opus-mt pair: conversion repo, revision and files."""

    source: str
    target: str
    repo: str
    revision: str
    files: Tuple[MarianFile, ...]

    @property
    def pair(self) -> str:
        return f"{self.source}-{self.target}"

    @property
    def model_id(self) -> str:
        return f"opus-mt-{self.source}-{self.target}"

    @property
    def size_bytes(self) -> int:
        return sum(item.size_bytes for item in self.files)

    def url(self, item: MarianFile) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/{self.revision}/{item.name}"


MARIAN_MODELS: Dict[str, MarianModel] = {
    "de-en": MarianModel(
        source="de",
        target="en",
        repo="michaelfeil/ct2fast-opus-mt-de-en",
        revision="15c30dc2a16096cfc56ae2100d921e2b1df25bd6",
        files=(
            MarianFile(
                "model.bin",
                "a45975c94f9741913e39d97b64ae63f0a328b4a7fb946c87b8fe516c2d541498",
                148423101,
            ),
            MarianFile(
                "config.json",
                "0c2f6fa2057c7264d052fb4a62ba3476eeae70487acddfa8e779a53a00cbf44c",
                159,
            ),
            MarianFile(
                "shared_vocabulary.txt",
                "743c10261f7ea38f18422062aaf2f5cb6ad34f39526cfa279148f95b6efd1632",
                538546,
            ),
            MarianFile(
                "source.spm",
                "bbd1f495eea99c8e21ae086d9146e0fa7b096c3dfdd9ba07ab8b631889df5c9b",
                796845,
            ),
            MarianFile(
                "target.spm",
                "678f2a1177d8389f67b66299762dcc4fc567e89b07e212ba91b0c56daecf47ce",
                768489,
            ),
        ),
    ),
    "de-es": MarianModel(
        source="de",
        target="es",
        repo="gaudi/opus-mt-de-es-ctranslate2",
        revision="b0006f3f04f41df6a909467de2adee0166fce6ae",
        files=(
            MarianFile(
                "model.bin",
                "8ded061d9249cf8df4ff3910201964a42a4c57887f77c8a1c5ca88b44aa8ee07",
                151706415,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "dce97d9464cf81b3169a9be6b6ea25ecfbe22d4e95652cb959a08b59af218086",
                1170368,
            ),
            MarianFile(
                "source.spm",
                "4c6cf9cacbfbf82db361e3e07df76172cce7d1ef683d4e7d090349c84246caf0",
                828663,
            ),
            MarianFile(
                "target.spm",
                "d15fb47311fe1d385213350041a25dcb2f2b0ceb7d7102b7853b1405b33fd794",
                818345,
            ),
        ),
    ),
    "de-fr": MarianModel(
        source="de",
        target="fr",
        repo="michaelfeil/ct2fast-opus-mt-de-fr",
        revision="7c082816285d26d7b4a72a8f4b3777115a440499",
        files=(
            MarianFile(
                "model.bin",
                "833ca57ac738b8a90732841bad6ab84647fc72a7be6d88e325bc8a154e989304",
                151554453,
            ),
            MarianFile(
                "config.json",
                "0c2f6fa2057c7264d052fb4a62ba3476eeae70487acddfa8e779a53a00cbf44c",
                159,
            ),
            MarianFile(
                "shared_vocabulary.txt",
                "0fa04c22660aecc25272c4421a61518e20877303ec4421d5fe3e78a223f4a6dc",
                647127,
            ),
            MarianFile(
                "source.spm",
                "965802053f4a59f81d48283bd1160ed49950124891f8f532d98945de4f5e58eb",
                827737,
            ),
            MarianFile(
                "target.spm",
                "e9a9acb44b4f88235ca6cc9f0b4546f942ba34fb1b27937b11386cc8db63ee83",
                812399,
            ),
        ),
    ),
    "de-it": MarianModel(
        source="de",
        target="it",
        repo="gaudi/opus-mt-de-it-ctranslate2",
        revision="6ade7f09833c05299933369dcf651df384c8aace",
        files=(
            MarianFile(
                "model.bin",
                "91304a2c14cb1e951b411da6f031dadaad31d312a495484ccdca6d23bf901d8f",
                150235131,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "bf0db231d717999cf89527ad1069029993820065aec7ec1f85d3355e565981ad",
                1099788,
            ),
            MarianFile(
                "source.spm",
                "32960f04ff0fdd9c51446dabd675948b92074547cb7275551c2f2595d68b2bb0",
                829341,
            ),
            MarianFile(
                "target.spm",
                "96766b8865772f73f02de781eac203a2f5206f2461b4603061ab7c6aa2aa73d7",
                814042,
            ),
        ),
    ),
    "en-de": MarianModel(
        source="en",
        target="de",
        repo="michaelfeil/ct2fast-opus-mt-en-de",
        revision="8ccfcb72178a843301fab5a288dee687e0aa1afc",
        files=(
            MarianFile(
                "model.bin",
                "e19b3ee9697c56978f1fb8f001c5bfb31285547322be9897e8727e2c58308e96",
                148423101,
            ),
            MarianFile(
                "config.json",
                "0c2f6fa2057c7264d052fb4a62ba3476eeae70487acddfa8e779a53a00cbf44c",
                159,
            ),
            MarianFile(
                "shared_vocabulary.txt",
                "743c10261f7ea38f18422062aaf2f5cb6ad34f39526cfa279148f95b6efd1632",
                538546,
            ),
            MarianFile(
                "source.spm",
                "678f2a1177d8389f67b66299762dcc4fc567e89b07e212ba91b0c56daecf47ce",
                768489,
            ),
            MarianFile(
                "target.spm",
                "bbd1f495eea99c8e21ae086d9146e0fa7b096c3dfdd9ba07ab8b631889df5c9b",
                796845,
            ),
        ),
    ),
    "en-es": MarianModel(
        source="en",
        target="es",
        repo="michaelfeil/ct2fast-opus-mt-en-es",
        revision="76ec296588e2234f9b7dfad5254219a0f5ecb7af",
        files=(
            MarianFile(
                "model.bin",
                "36cd9bcb181fc6d5832deeaf770ce183ff4edbbc5e4fe0f86cec92da4379f3b7",
                155502501,
            ),
            MarianFile(
                "config.json",
                "0c2f6fa2057c7264d052fb4a62ba3476eeae70487acddfa8e779a53a00cbf44c",
                159,
            ),
            MarianFile(
                "shared_vocabulary.txt",
                "77aee99211b7b8e569e0fb5b95dac01aba9f31bca2d1380b1fc6050797825ec6",
                666435,
            ),
            MarianFile(
                "source.spm",
                "4dd547c24816a335e7b0b2e63376a8f1b3cbfc671eda5ab808dd44fdadaa8791",
                801636,
            ),
            MarianFile(
                "target.spm",
                "e236ee6d866b635c0142114f8647f39831f9d92534aa2aad75c942f6a78ad0e3",
                825924,
            ),
        ),
    ),
    "en-fr": MarianModel(
        source="en",
        target="fr",
        repo="michaelfeil/ct2fast-opus-mt-en-fr",
        revision="55bcef18761227161433d86b81bbbcd9d813b429",
        files=(
            MarianFile(
                "model.bin",
                "636d926880a6e6e4b773403a5991b50d4dfdfabe49a230e148676a05e99f2bec",
                149872839,
            ),
            MarianFile(
                "config.json",
                "0c2f6fa2057c7264d052fb4a62ba3476eeae70487acddfa8e779a53a00cbf44c",
                159,
            ),
            MarianFile(
                "shared_vocabulary.txt",
                "e87446c025bbe57cc4f9ef90fa6e28ab303a2e31479b7355c2a2d3a6a3a43a0a",
                556777,
            ),
            MarianFile(
                "source.spm",
                "173e9f493a668fe396d599e28d414a201193094e6ffd7a4678e5aab0f6d3d838",
                778395,
            ),
            MarianFile(
                "target.spm",
                "78d0e717c77053f1c4b856d8661d9cb87c64f083a35418c087b9146300e4f585",
                802397,
            ),
        ),
    ),
    "en-it": MarianModel(
        source="en",
        target="it",
        repo="ooeoeo/opus-mt-en-it-ct2-float16",
        revision="b3560fb2a6c18f8d55aa86fbdec728f8dafafedd",
        files=(
            MarianFile(
                "model.bin",
                "db94e7952aca1cb746cefea26ab1cb329e5e0c64cafe56f1708ab23266bc0f4d",
                170927499,
            ),
            MarianFile(
                "config.json",
                "8f6496adfc930cbfecbe8281112197705c488fab47d34b4829b06d7f478909af",
                223,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "7b6e620b328335c4ed0e1d923fa2374f4caf004425008502aab3bf336deecc47",
                1962501,
            ),
            MarianFile(
                "source.spm",
                "2efff2c37e51842c2817a6770280979b5dd803cebbe2928e576d42a888f89537",
                789468,
            ),
            MarianFile(
                "target.spm",
                "ef5b179cd5933782af78595099807b5c0156bd67665e4c3af425c7aec6d02d34",
                813725,
            ),
        ),
    ),
    "en-ru": MarianModel(
        source="en",
        target="ru",
        repo="ooeoeo/opus-mt-en-ru-ct2-float16",
        revision="4b044627da66689ee0e3d28f092c5a56f46af902",
        files=(
            MarianFile(
                "model.bin",
                "8a395f62f51d01f9fb78f6bd317267111e114462caf4144c255ca9624a4d135b",
                152955057,
            ),
            MarianFile(
                "config.json",
                "8f6496adfc930cbfecbe8281112197705c488fab47d34b4829b06d7f478909af",
                223,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "bf1812383ed402163a2ed1b553e175e7db96a54ed68b6c15566018fdf945ed99",
                2300269,
            ),
            MarianFile(
                "source.spm",
                "16bebef1389a0b8ab452772c4e35b9e605e5713f8ac7baa71ca701394eaa086d",
                802781,
            ),
            MarianFile(
                "target.spm",
                "745998e51ba5b058e38b7ac7765c25c43ed5c1c39cc92b27163b9b2e323c9d7c",
                1080169,
            ),
        ),
    ),
    "en-zh": MarianModel(
        source="en",
        target="zh",
        repo="gaudi/opus-mt-en-zh-ctranslate2",
        revision="dcd22168f08b99dd34c62bc2195e31dc2f04e90b",
        files=(
            MarianFile(
                "model.bin",
                "f24c2bb82368f7de0196882de1d8b644d2aa54ae2439c3142f263de8a64ea2a9",
                155502615,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "37314a6abb25ed8f8497498aeeb31fcea98de892bf00ff7c2e8c966b26fe0b82",
                1303887,
            ),
            MarianFile(
                "source.spm",
                "5775ddc9e3ff2fae91554da56468ad35ff56edaba870fea74447bc7234bfdaa8",
                806435,
            ),
            MarianFile(
                "target.spm",
                "81dc94efa84e4025ef38d25d5d07429fe41e3eb29d44003f1db6fe98487b0052",
                804600,
            ),
        ),
    ),
    "es-de": MarianModel(
        source="es",
        target="de",
        repo="gaudi/opus-mt-es-de-ctranslate2",
        revision="419a2bec7d073012c2995df06164dfca1c848054",
        files=(
            MarianFile(
                "model.bin",
                "4300ee555c4e6c637eb518fa1556f136011e735d00f648ab93ce9653465f1d1e",
                151706415,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "dce97d9464cf81b3169a9be6b6ea25ecfbe22d4e95652cb959a08b59af218086",
                1170368,
            ),
            MarianFile(
                "source.spm",
                "d15fb47311fe1d385213350041a25dcb2f2b0ceb7d7102b7853b1405b33fd794",
                818345,
            ),
            MarianFile(
                "target.spm",
                "4c6cf9cacbfbf82db361e3e07df76172cce7d1ef683d4e7d090349c84246caf0",
                828663,
            ),
        ),
    ),
    "es-en": MarianModel(
        source="es",
        target="en",
        repo="michaelfeil/ct2fast-opus-mt-es-en",
        revision="437f5ffc6c8544943c685ea405650e0d17cf6098",
        files=(
            MarianFile(
                "model.bin",
                "3a3b91dcb396ee7b682554e7d9f501909385c48b478a691bfe9bf9e3e32d3656",
                155502501,
            ),
            MarianFile(
                "config.json",
                "0c2f6fa2057c7264d052fb4a62ba3476eeae70487acddfa8e779a53a00cbf44c",
                159,
            ),
            MarianFile(
                "shared_vocabulary.txt",
                "77aee99211b7b8e569e0fb5b95dac01aba9f31bca2d1380b1fc6050797825ec6",
                666435,
            ),
            MarianFile(
                "source.spm",
                "e236ee6d866b635c0142114f8647f39831f9d92534aa2aad75c942f6a78ad0e3",
                825924,
            ),
            MarianFile(
                "target.spm",
                "4dd547c24816a335e7b0b2e63376a8f1b3cbfc671eda5ab808dd44fdadaa8791",
                801636,
            ),
        ),
    ),
    "es-fr": MarianModel(
        source="es",
        target="fr",
        repo="gaudi/opus-mt-es-fr-ctranslate2",
        revision="bf604f53fc615ccd3414322a527463338be549cc",
        files=(
            MarianFile(
                "model.bin",
                "6d2bd7e86f98ec04758375fd34e92ae96935068f0d813b1940fefcfaf6084659",
                165578961,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "a00793eeb660d0b49ef97b3781cf70140ddbdf41fe79014237e5a4800d97c4da",
                1974696,
            ),
            MarianFile(
                "source.spm",
                "0807c7b3dabe387a083700920a4b406c7656db09922bf934c25c2fab24706c4d",
                818689,
            ),
            MarianFile(
                "target.spm",
                "74ffc930c4af87e3bdec6dde479eb36f05152e1a657ec65dfb923baf4b5d27a9",
                811963,
            ),
        ),
    ),
    "es-it": MarianModel(
        source="es",
        target="it",
        repo="gaudi/opus-mt-es-it-ctranslate2",
        revision="45a563d27aac3dbc19a67d77c6a8bedd81f0a410",
        files=(
            MarianFile(
                "model.bin",
                "89ef0625d1cf4cb21e60f50707bf5d0d22360c1ebf7f929c99a36cd8bb0f03b7",
                149377395,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "d775e6f33c31f1c8a41e34785240b53f214be9293c7e9e585bf6db81e4792a97",
                1132274,
            ),
            MarianFile(
                "source.spm",
                "65513650404974598f0fb0a3156a243c12ad57c38fcc3367c2c6aef7ed4d3865",
                818750,
            ),
            MarianFile(
                "target.spm",
                "03264679b2a1831b20d3ef2cc946ac99e3acab74ad965d77c637e8253ea30cd3",
                813114,
            ),
        ),
    ),
    "es-ru": MarianModel(
        source="es",
        target="ru",
        repo="gaudi/opus-mt-es-ru-ctranslate2",
        revision="dc43a27253d871cddd5489c039c41af60a7446a3",
        files=(
            MarianFile(
                "model.bin",
                "4f876855accd08ce9922278abc31dabcaef8f2960df233c447c0b359f58a2743",
                153890769,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "b0c4d6ebdcf8f7d9287c726672dd1d01a782a40a975b70f7b2a5f64d10e8d538",
                2313406,
            ),
            MarianFile(
                "source.spm",
                "b309d8a58c506172b66c39fdd552a89792f3fb256f09e0e9a3dbfc0faefa636f",
                829382,
            ),
            MarianFile(
                "target.spm",
                "581d0ce357f10ff41e4ab32b5771068257470676ec0d555ba73f36e7e7a1c99c",
                1060731,
            ),
        ),
    ),
    "fr-de": MarianModel(
        source="fr",
        target="de",
        repo="michaelfeil/ct2fast-opus-mt-fr-de",
        revision="d96bf21d46ae169a1e095ae5fc9ec2733b1ba0d8",
        files=(
            MarianFile(
                "model.bin",
                "e6f0a51c725c93f7ba3bb3c2ca302efe38c28b972a2c095d5dc579748ba500d4",
                151554453,
            ),
            MarianFile(
                "config.json",
                "0c2f6fa2057c7264d052fb4a62ba3476eeae70487acddfa8e779a53a00cbf44c",
                159,
            ),
            MarianFile(
                "shared_vocabulary.txt",
                "0fa04c22660aecc25272c4421a61518e20877303ec4421d5fe3e78a223f4a6dc",
                647127,
            ),
            MarianFile(
                "source.spm",
                "e9a9acb44b4f88235ca6cc9f0b4546f942ba34fb1b27937b11386cc8db63ee83",
                812399,
            ),
            MarianFile(
                "target.spm",
                "965802053f4a59f81d48283bd1160ed49950124891f8f532d98945de4f5e58eb",
                827737,
            ),
        ),
    ),
    "fr-en": MarianModel(
        source="fr",
        target="en",
        repo="michaelfeil/ct2fast-opus-mt-fr-en",
        revision="cb3b2d680bf35591a508d8479e2c99c44e281ef3",
        files=(
            MarianFile(
                "model.bin",
                "c32de81be5de6b9a5d03298173c724f02249371fb7ed6b6fd1ee7501578fe7fc",
                149872839,
            ),
            MarianFile(
                "config.json",
                "0c2f6fa2057c7264d052fb4a62ba3476eeae70487acddfa8e779a53a00cbf44c",
                159,
            ),
            MarianFile(
                "shared_vocabulary.txt",
                "e87446c025bbe57cc4f9ef90fa6e28ab303a2e31479b7355c2a2d3a6a3a43a0a",
                556777,
            ),
            MarianFile(
                "source.spm",
                "78d0e717c77053f1c4b856d8661d9cb87c64f083a35418c087b9146300e4f585",
                802397,
            ),
            MarianFile(
                "target.spm",
                "173e9f493a668fe396d599e28d414a201193094e6ffd7a4678e5aab0f6d3d838",
                778395,
            ),
        ),
    ),
    "fr-es": MarianModel(
        source="fr",
        target="es",
        repo="gaudi/opus-mt-fr-es-ctranslate2",
        revision="f403c51dcc2b158c304d69773b9546bc6368fa02",
        files=(
            MarianFile(
                "model.bin",
                "bbd9d173ea7a5bd15d2d0e263ec0d0fdc10a0cb257c9fabb891839aa31a09b55",
                165578961,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "a00793eeb660d0b49ef97b3781cf70140ddbdf41fe79014237e5a4800d97c4da",
                1974696,
            ),
            MarianFile(
                "source.spm",
                "74ffc930c4af87e3bdec6dde479eb36f05152e1a657ec65dfb923baf4b5d27a9",
                811963,
            ),
            MarianFile(
                "target.spm",
                "0807c7b3dabe387a083700920a4b406c7656db09922bf934c25c2fab24706c4d",
                818689,
            ),
        ),
    ),
    "fr-ru": MarianModel(
        source="fr",
        target="ru",
        repo="gaudi/opus-mt-fr-ru-ctranslate2",
        revision="76e10e5ef94d08f89f2d051b6a319bfe42535dd7",
        files=(
            MarianFile(
                "model.bin",
                "af2084e575d468712e0cfab6a22497606da7237eb743754eaaec39a2d4dda207",
                154862391,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "02593f28564d1aa3751c7efa590cec0182ae2f3661a0992357b8e43b12e2fc42",
                2348135,
            ),
            MarianFile(
                "source.spm",
                "e852342099cfac79243a4ee0184eeb426814a84bb44b0cdf50516795d696e373",
                820963,
            ),
            MarianFile(
                "target.spm",
                "50a16a6e7a21936d7a5cd1764c61364660353e2cebb2ed78e55b97bd74e85771",
                1063848,
            ),
        ),
    ),
    "it-en": MarianModel(
        source="it",
        target="en",
        repo="gaudi/opus-mt-it-en-ctranslate2",
        revision="658294c1251f54407447d07479166671e80d9fda",
        files=(
            MarianFile(
                "model.bin",
                "02f69ee0aa9534f2ad3f7b10cbc2ad5d6c7b824cb870b3b5d051b959af5e49e4",
                171280443,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "493ed8b6729325acf56272e0fd96fc2e5db6a098e85b5240e08b6288c5d1d1d4",
                1979039,
            ),
            MarianFile(
                "source.spm",
                "1bd307e2756991d470e4b40172147f7889b46a323b1a9a2150e66274825b1f21",
                813709,
            ),
            MarianFile(
                "target.spm",
                "5d0ea845f1daa59c379e797de366607b75594935f7c6d476c933e527bf25e0a8",
                789549,
            ),
        ),
    ),
    "ja-en": MarianModel(
        source="ja",
        target="en",
        repo="gaudi/opus-mt-ja-en-ctranslate2",
        revision="599e1e01d8e539db0eb9270e329bc5969803c20e",
        files=(
            MarianFile(
                "model.bin",
                "fcc505f9a24b43caf3514e5bc3fc1581bbe0b17cbf99d4eff136b7b5af4997e1",
                151106205,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "c6e7f9988e5fe15c59ed331ce2d7c3dd551e70add8efc09f839f5a48168da4d6",
                1208862,
            ),
            MarianFile(
                "source.spm",
                "d0b5c3b10b5959f056ff2c86e2f2356129242ff1fc72d3a4a34d6a8c0eee4e57",
                781853,
            ),
            MarianFile(
                "target.spm",
                "35d89c704e270d441fade716a3931d49c43179400682edcca7f180694982a2f6",
                801883,
            ),
        ),
    ),
    "ko-en": MarianModel(
        source="ko",
        target="en",
        repo="gaudi/opus-mt-ko-en-ctranslate2",
        revision="ef4065ab94ebb50339607271df7746d5dfdb207e",
        files=(
            MarianFile(
                "model.bin",
                "51fbb28b5dcb5788178e2d105d8985d8e7ef915068678381077f19871dfa69f2",
                155502615,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "598510ee69f4cbdaeed42f5a583f0a1260b175199a277ef79b2504ffac1565de",
                1405962,
            ),
            MarianFile(
                "source.spm",
                "c9496f7c2be9aecb84c751ae9f35a875915dde8e3892f652a5c76811ab2a0f49",
                841805,
            ),
            MarianFile(
                "target.spm",
                "f1531ac8576fe64267dfca0dc33950a6e9a2d3fd9e05346558ad7ea5ee0e65bf",
                813126,
            ),
        ),
    ),
    "ru-en": MarianModel(
        source="ru",
        target="en",
        repo="gaudi/opus-mt-ru-en-ctranslate2",
        revision="d5c98dcc59a677e768e00ab6e29fbdea80a53729",
        files=(
            MarianFile(
                "model.bin",
                "40e9ac681e5acba38d376d0c38e546e1a55c56714cdb0111f07a8842dad3680f",
                152955057,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "bf1812383ed402163a2ed1b553e175e7db96a54ed68b6c15566018fdf945ed99",
                2300269,
            ),
            MarianFile(
                "source.spm",
                "745998e51ba5b058e38b7ac7765c25c43ed5c1c39cc92b27163b9b2e323c9d7c",
                1080169,
            ),
            MarianFile(
                "target.spm",
                "16bebef1389a0b8ab452772c4e35b9e605e5713f8ac7baa71ca701394eaa086d",
                802781,
            ),
        ),
    ),
    "zh-en": MarianModel(
        source="zh",
        target="en",
        repo="gaudi/opus-mt-zh-en-ctranslate2",
        revision="05d8fc158397bae0c65b8d46c858b6c18e094c12",
        files=(
            MarianFile(
                "model.bin",
                "a188bc45bce24635a1eb0cc42ad0b43afdad806b86af9beb3065bba11f3b212c",
                155502615,
            ),
            MarianFile(
                "config.json",
                "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46",
                215,
            ),
            MarianFile(
                "shared_vocabulary.json",
                "acbf13516c56af2bb78ebdb770c2e4648fd8232ddd17af75298119cbfa7ee33d",
                1303998,
            ),
            MarianFile(
                "source.spm",
                "e27a3a1b539f4959ec72ea60e453f49156289f95d4e6000b29332efc45616203",
                804677,
            ),
            MarianFile(
                "target.spm",
                "6a881f4717cd7265f53fea54fd3dc689c767c05338fac7a4590f3088cb2d7855",
                806530,
            ),
        ),
    ),
}


def supported_pairs() -> Tuple[str, ...]:
    """Catalogue pair keys (``src-tgt``), sorted for stable messages."""
    return tuple(sorted(MARIAN_MODELS))


def normalize_language(code: str) -> str:
    """Map a product language code to the opus-mt base code."""
    cleaned = (code or "").strip().casefold()
    if cleaned.startswith("zh"):
        return "zh"
    return cleaned.split("-")[0]


def resolve_model(source_language: str, target_language: str) -> MarianModel:
    """Catalogue entry for a pair, or a configuration error naming the gap."""
    source = normalize_language(source_language)
    target = normalize_language(target_language)
    if not source or source == "auto":
        raise ProviderConfigurationError(
            "Marian translates locally and needs a concrete source language; "
            "'auto' detection is not available offline"
        )
    if not target:
        raise ProviderConfigurationError("a target language is required")
    model = MARIAN_MODELS.get(f"{source}-{target}")
    if model is None:
        raise ProviderConfigurationError(
            f"no local Marian model for {source} -> {target}; "
            f"supported pairs: {', '.join(supported_pairs())}"
        )
    return model


def form_units(texts: List[str], unit_size: int) -> List[List[int]]:
    """Group cue indices into translation units of at most ``unit_size``.

    A unit grows only while its joined text does not end a sentence, so a
    unit is one sentence (or sentence fragment) of up to ``unit_size``
    cues; with ``unit_size == 1`` every cue is its own unit.
    """
    units: List[List[int]] = []
    current: List[int] = []
    for index, text in enumerate(texts):
        current.append(index)
        if len(current) >= unit_size or _SENTENCE_END.search(text.strip()):
            units.append(current)
            current = []
    if current:
        units.append(current)
    return units


def distribute_translation(
    translated: str, source_texts: List[str], target_language: str
) -> Optional[List[str]]:
    """Split one unit translation back over its cues, proportionally.

    Shares follow each cue's share of the unit's source length (words, or
    characters for unspaced targets), rounded by largest remainder with
    at least one share unit per cue. Returns None when the translation
    has fewer units than cues, so the caller can fall back to per-cue
    translation instead of leaving a cue empty.
    """
    if len(source_texts) == 1:
        return [translated]
    unspaced = normalize_language(target_language) in _UNSPACED_TARGETS
    if unspaced:
        pieces = list(translated.replace(" ", ""))
        weights = [max(1, len(text.strip())) for text in source_texts]
    else:
        pieces = translated.split()
        weights = [max(1, len(text.split())) for text in source_texts]
    if len(pieces) < len(source_texts):
        return None
    total_weight = sum(weights)
    quotas = [len(pieces) * weight / total_weight for weight in weights]
    counts = [max(1, int(quota)) for quota in quotas]
    # Largest-remainder correction so the counts sum to the piece count.
    order = sorted(
        range(len(quotas)), key=lambda i: quotas[i] - int(quotas[i]), reverse=True
    )
    cursor = 0
    while sum(counts) < len(pieces):
        counts[order[cursor % len(order)]] += 1
        cursor += 1
    while sum(counts) > len(pieces):
        # Trim from the largest share that can spare a piece.
        candidates = [i for i in range(len(counts)) if counts[i] > 1]
        if not candidates:
            return None
        counts[max(candidates, key=lambda i: counts[i])] -= 1
    joiner = "" if unspaced else " "
    result: List[str] = []
    offset = 0
    for count in counts:
        result.append(joiner.join(pieces[offset : offset + count]).strip())
        offset += count
    if any(not text for text in result):
        return None
    return result


def marian_dir(config_service: Optional[object] = None) -> Path:
    """Root for the downloaded models (env-overridable, like Cohere's)."""
    override = os.environ.get("SRT4U_MARIAN_DIR")
    if override:
        return Path(override).expanduser()
    config_dir = getattr(config_service, "config_dir", None)
    if not isinstance(config_dir, str) or not config_dir:
        from .config_service import ConfigService

        config_dir = ConfigService().config_dir
    return Path(config_dir) / "marian"


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _download_pinned(
    url: str,
    dest: Path,
    *,
    sha256: str,
    size_bytes: int,
    item: str,
    progress_callback: Optional[Callable[[str, object], None]],
) -> None:
    """Download to a ``.part`` sibling, verify the pin, then move into place."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "SRT4U"})
    digest = hashlib.sha256()
    downloaded = 0
    last_pct = -1
    try:
        with (
            urllib.request.urlopen(request, timeout=60) as response,
            part.open("wb") as handle,
        ):
            while True:
                block = response.read(1 << 20)
                if not block:
                    break
                handle.write(block)
                digest.update(block)
                downloaded += len(block)
                if progress_callback is not None and size_bytes > 0:
                    pct = int(downloaded * 100 // size_bytes)
                    if pct != last_pct:
                        last_pct = pct
                        progress_callback(
                            "downloading",
                            {
                                "item": item,
                                "downloaded": downloaded,
                                "total": size_bytes,
                                "pct": pct,
                            },
                        )
    except OSError, http.client.HTTPException:
        part.unlink(missing_ok=True)
        raise ProviderNetworkError(
            f"could not download {dest.name}; check the connection and retry"
        ) from None
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise ProviderResponseError(
            f"checksum mismatch for {dest.name}; the download was discarded"
        )
    part.replace(dest)


def _load_runtime() -> Tuple[object, object]:
    """Import the ``translation`` extra lazily; its absence is a config error."""
    try:
        import ctranslate2  # type: ignore[import-untyped]
        import sentencepiece
    except ImportError:
        raise ProviderConfigurationError(
            "the local Marian engine needs the 'translation' extra "
            "(ctranslate2 + sentencepiece); install it with "
            'uv sync --extra translation or pip install "srt4u[translation]"'
        ) from None
    return ctranslate2, sentencepiece


@dataclass
class _LoadedModel:
    """A loaded translator plus its tokenizers and declared device."""

    translator: object
    source_sp: object
    target_sp: object
    device: str
    compute_type: str


_LOADED: Dict[str, _LoadedModel] = {}
_LOADED_LOCK = threading.Lock()


def _device_plan(ctranslate2: object) -> Tuple[str, str]:
    """(device, compute type): CUDA float16 when a device exists, else CPU int8."""
    try:
        count = ctranslate2.get_cuda_device_count()  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        count = 0
    if count and count > 0:
        return "cuda", "float16"
    return "cpu", "int8"


class MarianProvider(TranslationProvider):
    """opus-mt translation on CTranslate2, fully local after first use."""

    name = "marian"
    supports_groups = True

    def __init__(self, config_service: Optional[object] = None) -> None:
        self.config_service = config_service
        self.model: Optional[str] = None
        self.device: Optional[str] = None
        self.compute_type: Optional[str] = None

    def _unit_size(self) -> int:
        raw = None
        if self.config_service is not None:
            raw = self.config_service.get("marian_unit_size", DEFAULT_UNIT_SIZE)  # type: ignore[attr-defined]
        try:
            value = int(raw)  # type: ignore[arg-type]
        except TypeError, ValueError:
            return DEFAULT_UNIT_SIZE
        if UNIT_SIZE_MIN <= value <= UNIT_SIZE_MAX:
            return value
        logger.warning(
            "Ignoring out-of-range marian_unit_size %r; using %d",
            raw,
            DEFAULT_UNIT_SIZE,
        )
        return DEFAULT_UNIT_SIZE

    def _ensure_model(
        self,
        model: MarianModel,
        progress_callback: Optional[Callable[[str, object], None]],
    ) -> Path:
        root = marian_dir(self.config_service) / "models" / model.pair
        marker = root / "install.json"
        expected = {item.name: item.sha256 for item in model.files}
        if marker.is_file():
            try:
                recorded = json.loads(marker.read_text(encoding="utf-8"))
            except OSError, json.JSONDecodeError:
                recorded = None
            files_ok = isinstance(recorded, dict) and recorded.get("files") == expected
            if files_ok:
                for item in model.files:
                    path = root / item.name
                    if not path.is_file() or path.stat().st_size != item.size_bytes:
                        files_ok = False
                        break
                # Size alone does not prove the cached weights are the
                # pinned ones, so acceptance re-hashes (once per load).
                if files_ok and _sha256_of(root / "model.bin") != expected["model.bin"]:
                    files_ok = False
            if files_ok:
                return root
            logger.warning(
                "The cached Marian model %s failed verification; downloading it again",
                model.model_id,
            )
        root.mkdir(parents=True, exist_ok=True)
        logger.info(
            "Downloading the Marian model %s (%.0f MB) on first use",
            model.model_id,
            model.size_bytes / 1_000_000,
        )
        for item in model.files:
            _download_pinned(
                model.url(item),
                root / item.name,
                sha256=item.sha256,
                size_bytes=item.size_bytes,
                item=model.model_id,
                progress_callback=progress_callback,
            )
        marker.write_text(
            json.dumps(
                {"repo": model.repo, "revision": model.revision, "files": expected},
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        return root

    def _load(self, model: MarianModel, root: Path) -> _LoadedModel:
        with _LOADED_LOCK:
            loaded = _LOADED.get(model.pair)
            if loaded is not None:
                return loaded
            ctranslate2, sentencepiece = _load_runtime()
            device, compute_type = _device_plan(ctranslate2)
            try:
                translator = ctranslate2.Translator(  # type: ignore[attr-defined]
                    str(root), device=device, compute_type=compute_type
                )
                source_sp = sentencepiece.SentencePieceProcessor(  # type: ignore[attr-defined]
                    model_file=str(root / "source.spm")
                )
                target_sp = sentencepiece.SentencePieceProcessor(  # type: ignore[attr-defined]
                    model_file=str(root / "target.spm")
                )
            except Exception as exc:  # noqa: BLE001
                raise ProviderResponseError(
                    f"the Marian model {model.model_id} could not be loaded "
                    f"({type(exc).__name__})"
                ) from None
            loaded = _LoadedModel(
                translator=translator,
                source_sp=source_sp,
                target_sp=target_sp,
                device=device,
                compute_type=compute_type,
            )
            _LOADED[model.pair] = loaded
            self.device, self.compute_type = device, compute_type
            logger.info(
                "Marian model %s loaded on %s (%s)",
                model.model_id,
                device,
                compute_type,
            )
            return loaded

    def _translate_units(
        self,
        loaded: _LoadedModel,
        unit_texts: List[str],
        progress_callback: Optional[Callable[[str, object], None]],
    ) -> List[str]:
        """Translate whole units in engine batches, in input order."""
        sources = [
            loaded.source_sp.EncodeAsPieces(text) + ["</s>"]  # type: ignore[attr-defined]
            for text in unit_texts
        ]
        outputs: List[str] = []
        for start in range(0, len(sources), BATCH_SIZE):
            batch = sources[start : start + BATCH_SIZE]
            try:
                results = loaded.translator.translate_batch(  # type: ignore[attr-defined]
                    batch,
                    beam_size=BEAM_SIZE,
                    max_decoding_length=MAX_DECODING_LENGTH,
                )
            except Exception as exc:  # noqa: BLE001
                raise ProviderUnknownError(
                    f"marian: translation failed ({type(exc).__name__})"
                ) from None
            for result in results:
                pieces = [
                    piece for piece in result.hypotheses[0] if piece not in _SKIP_TOKENS
                ]
                outputs.append(loaded.target_sp.DecodePieces(pieces).strip())  # type: ignore[attr-defined]
            if progress_callback is not None:
                progress_callback(
                    "translating",
                    {"done": len(outputs), "total": len(unit_texts)},
                )
        return outputs

    def translate_group(
        self,
        texts: List[str],
        source_language: str,
        target_language: str,
        *,
        progress_callback: Optional[Callable[[str, object], None]] = None,
    ) -> List[str]:
        """Translate cues sentence-unit by sentence-unit (see form_units)."""
        source = normalize_language(source_language)
        target = normalize_language(target_language)
        if not source or source == "auto":
            raise ProviderConfigurationError(
                "Marian translates locally and needs a concrete source language; "
                "'auto' detection is not available offline"
            )
        if source == target:
            return list(texts)
        model = resolve_model(source_language, target_language)
        self.model = model.model_id
        root = self._ensure_model(model, progress_callback)
        loaded = self._load(model, root)
        self.device, self.compute_type = loaded.device, loaded.compute_type
        # Empty cues keep their empty slot and never join a unit, so the
        # split cannot hand them a slice of a neighbour's translation.
        filled = [index for index, text in enumerate(texts) if text.strip()]
        filled_texts = [texts[index] for index in filled]
        units = form_units(filled_texts, self._unit_size())
        joined = [" ".join(filled_texts[i].strip() for i in unit) for unit in units]
        translated = self._translate_units(loaded, joined, progress_callback)
        output: List[str] = [""] * len(texts)
        singles: List[int] = []
        for unit, unit_translation in zip(units, translated, strict=True):
            if not unit_translation:
                raise ProviderResponseError(
                    f"marian returned an empty translation for {model.model_id}"
                )
            parts = distribute_translation(
                unit_translation, [filled_texts[i] for i in unit], target_language
            )
            if parts is None:
                singles.extend(unit)
                continue
            for index, part in zip(unit, parts, strict=True):
                output[filled[index]] = part
        if singles:
            # A unit whose translation could not be split without leaving
            # a cue empty is redone cue by cue, never silently dropped.
            redone = self._translate_units(
                loaded, [filled_texts[i].strip() for i in singles], progress_callback
            )
            for index, text in zip(singles, redone, strict=True):
                if not text:
                    raise ProviderResponseError(
                        f"marian returned an empty translation for {model.model_id}"
                    )
                output[filled[index]] = text
        return output

    def translate(
        self,
        text: str,
        source_language: str,
        target_language: str,
        *,
        context: Optional[str] = None,
    ) -> str:
        return self.translate_group([text], source_language, target_language)[0]

    def translate_detailed(
        self,
        text: str,
        source_language: str,
        target_language: str,
        *,
        context: Optional[str] = None,
    ) -> ProviderResponse:
        return ProviderResponse(
            text=self.translate(
                text, source_language, target_language, context=context
            ),
            model=self.model,
        )


ProviderRegistry.register("marian", MarianProvider)
