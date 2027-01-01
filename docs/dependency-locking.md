# Dependency locking and SBOM

How SRT4U keeps its Python dependencies reproducible, and which file is the
source of truth for each use.

## The two files

| File | Source of truth for | Contents |
| --- | --- | --- |
| `pyproject.toml` | **Constraints** (what is allowed) | Version ranges for the base stack, the `api` / `transcription` / `dev` extras, and the `build` dependency group. |
| `uv.lock` | **Reproducible installs** (what is actually installed) | Exact versions + SHA-256 hashes for every package on every supported platform and Python version, for the base stack, all extras, and the build group. Used by the `test` job and the three build jobs. |

uv is the only Python toolchain (the uv standard, adopted 2026-12-14):
there is no `requirements.txt` and no pip anywhere. The compat jobs,
which deliberately test the declared ranges instead of the lock, read
those ranges straight from `pyproject.toml` and resolve them with
`uv pip install` into a uv-created venv.

## Tooling: why uv, not pip-compile

The lockfile is `uv.lock`, generated with [uv](https://docs.astral.sh/uv/)
(`uv lock`; CI pins uv 0.13.16, the locally verified release). pip-compile was evaluated and
rejected: it resolves for the **host platform only**, so a lock generated on
Linux would pin Linux-only wheel hashes and break the Windows/macOS builds
that install from it. `uv lock` produces one **universal** lock with the
hashes for all platforms (Windows/macOS/Linux, x86_64/arm64) and the
supported Python range (the floor is >=3.14), and it reads the extras and
dependency groups straight from `pyproject.toml` — no extra `requirements.in`
files.

## Regenerating the lock

After **any** change to `pyproject.toml` dependencies, extras, or the build
group (resolve any conflict by regenerating, never by hand-editing
`uv.lock`):

```bash
uv lock --python 3.14   # resolution target matches CI (Python 3.14)
uv lock --check         # fails when the lock is stale
```

`uv sync --locked` in CI fails the job when the lock is stale, so a forgotten
regeneration can never ship. Never hand-edit `uv.lock`.

Local installs from the lock:

```bash
uv sync --locked --extra api --extra dev   # test environment (base + api + dev)
uv sync --locked --no-dev --group build    # build environment (base + PyInstaller + Pillow)
```

Verified 2026-12-09: a fresh `uv sync --locked --extra api --extra dev`
installed exactly the locked versions (PyQt6 6.11.0, deep-translator 1.11.4,
fastapi 0.146.0, uvicorn 0.56.0, python-multipart 0.0.34, httpx 0.29.0,
pytest 9.2.0, pytest-cov 7.1.0, ruff 0.17.6). The `transcription` extra is
resolved in the lock but was only verified at resolution level, not installed
(heavy native wheels: ctranslate2, onnxruntime). *(Superseded 2027-01-01 by
P1b: the `transcription` extra no longer exists — the faster-whisper stack
was removed, Cohere's runtime is a downloaded companion binary rather than
a Python dependency, and the lock no longer resolves ctranslate2 or
onnxruntime.)*

## Build tools: PyInstaller and Pillow

PyInstaller and Pillow are **build-only tools**, not runtime dependencies, so
they live in the `[dependency-groups] build` group in `pyproject.toml`,
pinned (`pyinstaller==6.22.3`, `pillow==12.0.0`) and hash-locked in `uv.lock`.
The three build jobs install them with
`uv sync --locked --no-dev --group build` and run PyInstaller from the synced
venv (`uv run --no-sync --frozen pyinstaller …`); no build job installs an
unpinned tool anymore.

Pillow stays at 12.0.0 for now. Pillow 13 requires Python >=3.11 and the
project floor has risen to >=3.14, so the old blocker is gone; the pin
simply stays at the locked, verified 12.0.0 until it is deliberately
raised and the lock regenerated.

## SBOM (CycloneDX, per release)

The `release` job generates `sbom.cdx.json` (CycloneDX 1.5) from the lockfile
and publishes it as a release asset next to the binaries, covered by
`checksums.txt`:

```bash
uv export --locked --format cyclonedx1.5 --no-dev --preview-features sbom-export --quiet --output-file release-dist/sbom.cdx.json
```

Scope: the **runtime dependencies shipped inside the three binaries** (base
stack only — no dev/build extras, no optional `api`/`transcription` extras).
Each component carries its package URL and the SHA-256 hashes of its
distributions, taken from `uv.lock`, so the SBOM versions are exactly the
ones the builds installed. The job validates the SBOM parses as CycloneDX
before publishing. The export is a uv preview feature (`sbom-export`); it
stays stable because CI pins uv to 0.13.13 — bump the pin and the lock
together if the feature graduates or changes.

`cyclonedx-bom` (`cyclonedx-py`) was evaluated as an alternative generator
and rejected: its requirements-file input drops the hashes and adds a bogus
`unknown` component, while `uv export` keeps the per-distribution hashes.
