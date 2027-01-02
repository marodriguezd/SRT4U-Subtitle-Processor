# Third-Party Notices

SRT4U Subtitle Processor is licensed under GPL-3.0-only (see `LICENSE`).
It uses, bundles, or is built with the third-party components listed below.
This file is shipped inside every packaged binary (added to the PyInstaller
`--add-data` list next to `LICENSE` in `.github/workflows/build.yml` and in
`build_exe.bat`).

Versions are the ones pinned in `uv.lock` (format version 1, SHA-256
per artifact) as of **2026-12-12**; a later `uv lock` may resolve a
newer version inside the same declared range in `pyproject.toml`, and
the license of each component must be re-checked when a constraint
changes. Each license was verified against the source cited in the
"Verified at" column (the project's official site, its PyPI metadata
for the locked version, or its official repository), not from memory.

## Components

| Component | Version (locked 2026-12-12) | License | Origin | Verified at |
|---|---|---|---|---|
| PyQt6 | 6.12.1 (`PyQt6>=6.6.1,<6.13`) | GPL-3.0-only or Riverbank Commercial License (dual-licensed; SRT4U uses the GPL version, consistent with SRT4U's own GPL-3.0-only license; PyQt6 is *not* available under the LGPL) | https://www.riverbankcomputing.com/software/pyqt/ | Riverbank official PyQt6 documentation ("PyQt6 is dual licensed on all platforms under the Riverbank Commercial License and the GPL v3… PyQt6, unlike most of Qt, is not available under the LGPL") and PyPI metadata for PyQt6 6.12.1 (`license_expression: GPL-3.0-only`) |
| Qt 6 (bundled via the `PyQt6-Qt6` wheel) | 6.12.1 (pulled in by PyQt6 6.12.1) | LGPL-3.0 (open-source modules; some optional Qt modules are GPL-3.0-only or commercial — SRT4U only uses the standard Widgets/Gui/Core modules) | https://www.qt.io/ and https://doc.qt.io/qt-6/licensing.html | The Qt Company's official licensing pages (Qt available under commercial licenses or LGPLv3/GPLv3; Qt documentation's LGPL page: "Qt is available under the GNU Lesser General Public License version 3") and PyPI metadata for PyQt6-Qt6 6.12.1 (`license: LGPL v3`) |
| CrispASR (companion runtime of the Cohere provider; not bundled — downloaded on first use, pinned by version and SHA-256 per platform) | 0.8.61 (git `1c8cfaab`, release assets of the `v0.8.61` tag) | MIT | https://github.com/CrispStrobe/CrispASR | The repository's `LICENSE` file (GitHub API license metadata: `spdx_id: MIT`), verified 2027-01-01 |
| Cohere Transcribe 2.0 Nano weights (GGUF `cohere-transcribe-2-nano-q8_0.gguf`; not bundled — downloaded on first use at a pinned revision with a pinned SHA-256) | Revision `e6ea048e799a67d0d41085ccb48d72f34a6aaecb` of the GGUF repository | Apache-2.0 | https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano and https://huggingface.co/cstr/cohere-transcribe-2.0-nano-GGUF | Hugging Face API model metadata (`cardData.license: apache-2.0`) for the upstream model repository and for the GGUF repository at the pinned revision, verified 2027-01-01 |
| Silero VAD weights (ggml `ggml-silero-v6.3.0.bin`; not bundled, and not downloaded by SRT4U itself — the pinned CrispASR binary downloads it on its own first use, from a URL carrying the full commit below, so the binary's pin determines the artifact's version; SRT4U does not hash it) | v6.3.0, served from commit `baa429e63d02402131ff3ed4369e9b40d4981627` of the GGUF repository | MIT (© Silero Team) | https://huggingface.co/cstr/silero-vad-GGUF and https://github.com/snakers4/silero-vad | The upstream `snakers4/silero-vad` repository's `LICENSE` file (MIT) and the `cstr/silero-vad-GGUF` conversion repository, verified 2027-01-01 |
| NVIDIA CUDA 13 runtime libraries (`libcudart`, `libcublas`, `libcublasLt`; Linux x86_64 only — the CrispASR CUDA tarball ships none, so the pinned PyPI wheels are downloaded on first use alongside the runtime) | `nvidia-cuda-runtime` 13.5.76 and `nvidia-cublas` 13.8.2.12 (manylinux x86_64 wheels, each pinned by SHA-256) | Proprietary (NVIDIA; `LicenseRef-NVIDIA-Proprietary`) | https://pypi.org/project/nvidia-cuda-runtime/ and https://pypi.org/project/nvidia-cublas/ | PyPI metadata for both locked versions (`license_expression: LicenseRef-NVIDIA-Proprietary`), verified 2027-01-01 |
| CTranslate2 (translation runtime of the Marian provider; `[translation]` extra, installed by the packaged builds) | 4.9.5 (`ctranslate2>=4.9.5,<5`) | MIT | https://github.com/OpenNMT/CTranslate2 and https://opennmt.net/CTranslate2/ | PyPI metadata for ctranslate2 4.9.5 (`License: MIT` in the installed distribution metadata), verified 2027-01-01 |
| SentencePiece (tokenizer of the Marian provider; `[translation]` extra, installed by the packaged builds) | 0.2.3 (`sentencepiece>=0.2.3,<0.3`) | Apache-2.0 | https://github.com/google/sentencepiece | PyPI metadata for sentencepiece 0.2.3 (`license_expression: Apache-2.0`), verified 2027-01-01 |
| Marian (Helsinki-NLP opus-mt) weights, one CTranslate2 conversion per language pair (24 pairs; not bundled — each pair downloads on first use at a pinned revision with a pinned SHA-256 per file) | Pinned revisions of the conversion repositories listed in `application/services/translation_marian.py` (`MARIAN_MODELS`) | Apache-2.0 (three upstream repositories — `opus-mt-en-de`, `opus-mt-zh-en`, `opus-mt-ru-en` — additionally declare CC-BY-4.0) | https://huggingface.co/Helsinki-NLP (upstream weights) and the conversion repositories named in the provider catalogue | Hugging Face API model metadata (`cardData.license`) for every upstream `Helsinki-NLP/opus-mt-*` repository in the catalogue and for the conversion repositories, verified 2027-01-01 |
| llama.cpp (companion runtime of the optional Qwen polish layer; not bundled — downloaded the first time the layer is enabled, pinned by release and SHA-256 per platform) | `b13368` (release assets of the `b13368` tag, including the `cudart` packages of the same release) | MIT | https://github.com/ggml-org/llama.cpp | The repository's `LICENSE` file (GitHub API license metadata: `spdx_id: MIT`), verified 2027-01-02 |
| Qwen3.5-4B weights (GGUF `Qwen3.5-4B-Q4_K_M.gguf`; not bundled — downloaded the first time the polish layer is enabled, at a pinned revision with a pinned SHA-256) | Revision `e87f176479d0855a907a41277aca2f8ee7a09523` of the GGUF repository | Apache-2.0 | https://huggingface.co/Qwen/Qwen3.5-4B and https://huggingface.co/unsloth/Qwen3.5-4B-GGUF | Hugging Face API model metadata (`license:apache-2.0` tag) for the GGUF repository at the pinned revision, verified 2027-01-02 |
| FastAPI | 0.166.0 (`fastapi>=0.163.2`, no upper cap, `[api]` extra) | MIT | https://github.com/fastapi/fastapi and https://fastapi.tiangolo.com/ | PyPI metadata for fastapi 0.166.0 (`license_expression: MIT`) |
| uvicorn | 0.56.0 (`uvicorn>=0.30`, `[api]` extra) | BSD-3-Clause | https://github.com/Kludex/uvicorn and https://uvicorn.dev/ | PyPI metadata for uvicorn 0.56.0 (`license_expression: BSD-3-Clause`) |
| python-multipart | 0.0.34 (`python-multipart>=0.0.30`, `[api]` extra) | Apache-2.0 | https://github.com/Kludex/python-multipart | PyPI metadata for python-multipart 0.0.34 (`license_expression: Apache-2.0`) |
| httpx | 0.29.0 (`httpx>=0.27`, `[api]`/`[dev]` extras) | BSD-3-Clause | https://github.com/encode/httpx and https://www.python-httpx.org | PyPI metadata for httpx 0.29.0 (`license_expression: BSD-3-Clause`) |
| PyInstaller (build tool only; not a runtime dependency) | 6.22.3 (pinned `pyinstaller==6.22.3` in the `build` dependency group; CI installs it with `uv sync --locked --no-dev --group build`) | GPL-2.0-or-later with the PyInstaller exception (bundles generated from your own code may be shipped under any license compatible with your dependencies; a few PyInstaller files are Apache-2.0) | https://pyinstaller.org/ and https://github.com/pyinstaller/pyinstaller | Official PyInstaller documentation, "License" page for 6.22.3 (dual scheme: GPL 2.0 with the bundling exception, Apache-2.0 for a few files, per `COPYING.txt`) and its PyPI metadata |
| Pillow (build tool only; converts the icon on macOS, not a runtime dependency) | 13.0.0 (pinned `pillow==13.0.0` in the `build` dependency group; CI installs it with `uv sync --locked --no-dev --group build`) | MIT-CMU | https://github.com/python-pillow/Pillow and https://pillow.readthedocs.io/ | PyPI metadata for Pillow 13.0.0 (`license_expression: MIT-CMU`) |
| Syne (font, bundled in `assets/fonts/Syne.ttf`) | Variable font, weights 400–800, plus static Bold/ExtraBold instances generated from it (retrieved 2026-12-28) | OFL-1.1 (SIL Open Font License 1.1; full text ships as `assets/fonts/Syne-OFL.txt`) | https://gitlab.com/bonjour-monde/fonderie/syne-typeface (Bonjour Monde / Lucas Descroix) | The `google/fonts` repository, `ofl/syne/` (font + `OFL.txt`: "Copyright 2017 The Syne Project Authors"), verified 2026-12-28 |
| Inter (font, bundled in `assets/fonts/Inter.ttf`) | Variable font, optical sizes and weights 100–900, plus static Medium/SemiBold/Bold instances generated from it (retrieved 2026-12-28) | OFL-1.1 (SIL Open Font License 1.1; full text ships as `assets/fonts/Inter-OFL.txt`) | https://github.com/rsms/inter (Rasmus Andersson) | The `google/fonts` repository, `ofl/inter/` (font + `OFL.txt`: "Copyright 2020 The Inter Project Authors"), verified 2026-12-28 |
| FFmpeg (static binary bundled in the packaged builds) | Publisher release `b6.1.1` (FFmpeg 6.1.1), from `eugeneware/ffmpeg-static` | **NOT DETERMINED — see the risk note below** | https://github.com/eugeneware/ffmpeg-static/releases/tag/b6.1.1 and https://ffmpeg.org/ | See below: the upstream repository and release do not state the effective license of the shipped binaries |

## FFmpeg: license NOT DETERMINED (highest-risk component)

The packaged builds bundle a static FFmpeg executable downloaded from the
`b6.1.1` release of `eugeneware/ffmpeg-static` (pinned as `FFMPEG_VERSION`
in `.github/workflows/build.yml`). **The effective license of that binary
could not be determined from the upstream repository or release**, so it
is deliberately recorded here as NOT DETERMINED rather than guessed:

- The `ffmpeg-static` repository itself (its `package.json` and GitHub
  license detection) is declared **GPL-3.0-or-later**, but that declaration
  covers the wrapper/distribution project; it does not by itself state the
  build configuration — and therefore the effective license — of the
  FFmpeg binaries it republishes.
- Per its own README ("Sources of the binaries"), `ffmpeg-static` does not
  build FFmpeg itself: the binaries are downloaded from four different
  third-party builders (Windows: gyan.dev; Linux: johnvansickle.com;
  macOS: evermeet.cx and osxexperts.net). FFmpeg upstream is LGPL-2.1-or-
  later by default and becomes GPL (v2 or v3, depending on the enabled
  components, e.g. libx264) only when built with `--enable-gpl` /
  `--enable-version3`; which flags each of those builders used for the
  exact assets in `b6.1.1` is not documented in the `ffmpeg-static`
  repository or release notes consulted on 2026-12-10.
- **Risk:** this is the single bundled component whose obligations are
  unknown. If the binaries turn out to be GPL builds, distributing them
  requires, among other things, keeping the GPL notices and providing the
  complete corresponding source code (or a written offer for it) for the
  exact FFmpeg 6.1.1 build, including its build scripts and enabled
  libraries. Until the build configuration of each platform asset is
  confirmed with the respective builder, treat the bundled FFmpeg as
  potentially GPL and do not claim it is LGPL.

## Scope notes

- Optional extras change what is installed: the base install contains only
  PyQt6/Qt only; FastAPI, uvicorn, python-multipart and
  httpx arrive with `.[api]`, and CTranslate2 with SentencePiece arrive
  with `.[translation]`. The packaged CI builds install the base stack plus
  the translation extra, plus PyInstaller, and bundle the FFmpeg binary above.
- Transitive dependencies of the components above (for example `starlette`
  and `pydantic` under FastAPI) are not yet listed individually;
  the pinned record of all of them is `uv.lock`, and each release ships a
  CycloneDX SBOM generated from it (see `AGENTS.md` §13).
- This document is a good-faith inventory, not legal advice.
