# Provenance

Vendored 2026-12-20 by the maintainer's order: this set is part of
the project (see the "Project skill set" section in AGENTS.md), not
an external extra. Licences were verified against each source
repository at vendoring time, and every vendored file is
byte-identical to the pinned revision.

| Skills | Source | Revision | Licence |
|---|---|---|---|
| uv-package-manager, python-testing-patterns, python-code-style, python-anti-patterns, python-error-handling, python-type-safety | https://github.com/wshobson/agents | ec7a90c03fcb6a453bf79e14de611b23d04c1c53 | MIT (LICENSE.wshobson-agents) |
| pyqt, pyqt-core, pyqt-widgets, pyqt-dialogs, pyqt-styling, pyqt-testing, pyqt-threading, pyqt-multimedia | https://github.com/codeatcode/oss-ai-skills | 05b15840228d8b85e6a05b9177adf69465449dfc | GPL-3.0 (LICENSE.codeatcode-skills) |

Selection notes (audit of skills.sh and the source repositories,
2026-12-20): the set keeps only what fits this app's real stack —
Python 3.14 with uv, a PyQt6 Widgets interface, pytest, and a
PyInstaller release. Deliberately excluded:

- The Qt Company's own set (TheQtCompanyRnD/agent-skills, BSD-3-Clause
  option in its dual licence): QML- and C++-centric; this app builds
  Widgets in Python, and its design authority is the house Verdigris
  system, not a generic design guide.
- pyqt6-ui-development-rules (oimiragieo/agent-studio, GPL-3.0): its
  rules duplicate the pyqt set above and this repo's manual, and the
  skill is coupled to its home framework (a mandatory memory protocol
  and framework-specific frontmatter), so it does not vendor cleanly.
- The rest of wshobson/agents' python-development plugin: async,
  background-job, observability, resilience and configuration skills
  target web services (this app is a synchronous Qt desktop program);
  python-packaging targets PyPI publishing (this app ships PyInstaller
  binaries); python-project-structure would compete with the layout
  this repo's manual already fixes; python-type-safety prescribes a
  strict mypy/pyright gate this project did not run at first
  vendoring — it was added to the set on 2026-12-20, the same day
  the maintainer adopted a type checker for this project.
- fastapi-templates (same plugin family): scaffolding for new async
  FastAPI projects; this app's API already exists, is small, and is
  loopback-only by design (AGENTS.md section 9).

Candidate without a verifiable licence: the most-installed FastAPI
testing skill on skills.sh (fastapi-pytest-async-client) is published
from a website source with no repository licence to verify, so it
stays out; it is the first candidate to re-check if a licensed
repository appears.

Update by re-vendoring from upstream and bumping the revision here;
do not edit a vendored skill in place — local adaptations belong in
AGENTS.md or in a project-owned skill under a different name.
