# Progress

## Latest Session

**Date:** 2026-11-28T09:18:07Z
**Verify:** PASS
**Detail:** Windows verification passed all 265 tests, including the local named-pipe integration test for TASK-002.

### Handoff

TASK-002 adds a persistent game and app blocking switch in Parent settings and on the lock screen. The Windows service verifies the parent password for lock-screen changes. The Windows integration test exercises the pipe under the test account. The installed LocalSystem service and Tk screens still need a manual smoke test. [PR #12](https://github.com/thanhquang2003/baby-pc-control/pull/12).

Tag `v1` is the two-account version (commit 3c69a50). The v2 tag is d7934a1 and includes BUG-001.
- Now covered on Windows by CI (windows-latest): the whole pytest suite incl. DPAPI, and the PyInstaller build of the 3 exes. Still never run by a human: the .ps1 installer's prebuilt path, the Tk screens beyond what the owner tried, and the tag-triggered release upload (tag e.g. v2.2.0 to exercise it).
- Untested on Windows (older note): everything touching win32 — `service.py`, `kiosk.py` / `admin.py` Tk UI, DPAPI in `secure_store.py`, registry marker in `config.py`, `scripts/*.ps1` (setup/remove/install/uninstall/build), `CAI_DAT.bat`, `GO_CAI_DAT.bat`, PyInstaller build. No PowerShell on the dev Mac, so the .ps1 files got static checks only (`tests/test_installer_files.py`).
- Installer messages are Vietnamese without diacritics on purpose (the .ps1 files are ASCII; Windows PowerShell 5.1 reads BOM-less files as ANSI). The GUIs use proper Vietnamese. Option: add a UTF-8 BOM and switch to diacritics.
- Known limits: encryption stops casual edits only; a determined admin can delete data+key (kiosk then locks, parent recovers via admin tool). Counting still happens in the kiosk, not the service. Kiosk and admin tool now share usage.dat safely (token + merge in UsageTracker).
- Idea: GitHub Actions on windows-latest to build a release zip with prebuilt exes, so parents skip the Python/PyInstaller step.
- Vocabulary lists in `babycontrol/exercises.py` are small (~16-18 words per grade band).

---

## History

- 2026-11-17 — PASS — Delivered FEAT-013 for app and website blocking and FEAT-012 for Windows CI and release builds.

- 2026-11-16: project initialized with lean-ai-harness; v1 built (TASK-001, FEAT-001..006).
- 2026-11-17: v1 tagged; v2 shipped (FEAT-007..009, PRs #1-#3).
