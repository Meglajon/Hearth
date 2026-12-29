# AGENTS.md - how code is written in Hearth

Rules for anyone (person or AI agent) changing this repository. Read this before the
first edit. They exist so the code stays organised, clearly labelled and easy to change
as Hearth grows. If a rule gets in the way of doing the right thing, say so in the commit
message rather than quietly breaking it.

## 1. What Hearth is, and where things go

Hearth is a Windows-first desktop toolbox (Python 3.10+, PySide6/Qt). A shell window
hosts self-contained **tools** ("sub-apps") listed in a sidebar. Everything runs locally:
no uploads, no servers.

```
hearth/
  app.py, __main__.py   the shell: window, sidebar, logging, start-up
  core/                 SHARED code used by more than one tool (settings, paths, theme,
                        the SubApp contract, stall watch, wheel guard, background
                        jobs, shortcuts, updates)
  apps/<tool>/          one folder per tool; nothing outside it imports from it
    __init__.py         defines APP (a SubApp subclass); Qt imported lazily
    <logic>.py          the tool's rules and data work - NO Qt imports, unit-tested
    <screen>.py         Qt widgets - thin, they call the logic modules
  apps/printing/workbench/   Workbench, the 3D printer program: a complete program of its
                        own (standard library only, no Qt) that runs beside Hearth. Its
                        `vendor` and `static/lib` folders are other people's code: leave
                        them as they are
  apps/_template/       starting point for a new tool
  selftest.py           drives the real windows against a fake library and mailbox
tests/                  pytest; test_<module>.py per area
```

Where a new piece of code belongs:

| It is used by... | Put it in |
|---|---|
| more than one tool | `hearth/core/<topic>.py` |
| several modules of one tool | that tool's own module for the topic (e.g. `photos/imaging.py`) |
| one screen only | that screen's module, as a private `_name` |

## 2. Shared functions live in one place

* **Search before you write.** Before adding a helper, grep for one that already does it
  (`grep -rn "def .*size\|def .*esc" hearth`). Reuse it, or improve it in place.
* **Never copy a function.** If you need code from another module, import it. If it sits
  somewhere awkward (a private function in a screen), move it to the right shared module
  first, make the old place import it, then use it.
* **Second use moves it.** The moment a helper is needed by a second tool, move it to
  `hearth/core/`. Do it in the same commit as the second use.
* **One name per idea.** One function for "file size as text", one for "HTML-escape",
  one for "Qt key to int". Give shared helpers plain, specific names (`human_size`, not
  `fmt`), and no leading underscore once they are shared.

## 3. Keep logic and screens apart

* Logic modules (`meta`, `filters`, `edit`, `ops`, `dupes`, `montage`, `imaging`,
  `offline`, `faces`, `people`, `face_store`, `classify`, `rules`, `store`, ...) **must
  not import PySide6**. They take plain
  values and return plain values, so they can be tested quickly without a window.
* Screens own widgets, signals and layout only. If a screen method holds a rule
  ("photos taken on bank holidays don't count"), move the rule into a logic module.
* Data flows one way: screen -> logic -> result -> screen. Logic never reaches back
  into a widget.

## 4. Size and shape

* **Files:** aim for under 600 lines; over 800, split by topic in the same change you
  are making (e.g. `photos/view.py` -> `view_edit.py`, `view_books.py`). Never grow a
  file past 1,000 lines without splitting something out.
* **Functions:** one job each, ideally under 40 lines; over 60, split. A function whose
  name needs "and" is two functions.
* **Classes:** a widget class builds its UI in `_build_ui`, connects signals in `_wire`,
  and keeps behaviour in clearly named methods grouped under `# ===== section` comments.
* Prefer small pure functions plus data (dataclasses, tuples, dicts) over deep class
  hierarchies. No new frameworks or patterns without a clear need.

## 5. Labelling: names, docstrings, comments

* **Every module starts with a docstring**: what it is for, and "No GUI here" or "No Qt
  here" for logic modules.
* **Every public function and class has a docstring** saying what it does and returns,
  in one or two plain sentences. Private helpers get one when the name isn't enough.
* **Comments explain why, not what.** `# a hard drive isn't made to seek between a dozen
  files at once` is useful; `# set threads to 3` is not.
* **Names say what things are**: `date_from`, `thumb_cache_path`, `is_bank_holiday`.
  Booleans read as yes/no (`is_`, `has_`, `uses_`). No single letters except loop
  indexes and short lambdas; no abbreviations a newcomer would have to guess.
* **Constants** are `UPPER_CASE` at the top of the module, with a comment on any number
  that isn't obvious (`THUMB_SIZE = 400  # long edge of cached thumbnails, in pixels`).
* **Type hints** on every function signature; `from __future__ import annotations` at
  the top of every module that has code.

## 6. Words the user sees

* Plain, friendly British English: "Recycle Bin", "colour", "photo book". No jargon,
  no stack traces, no "Error 0x...".
* Say what happened and what to do: "Couldn't save the picture: the drive is full."
* Exceptions meant for the user are worded for the user (see `EditError` in
  `photos/edit.py`); anything else is logged and shown as a short message.
* Buttons name their key when there is one: "Keep (K)". Tooltips explain anything that
  isn't obvious from the label.
* Update `README.md` in the same commit as any change the user would notice.

## 7. Never fail silently, never lose a file

* **Errors:** every slot and button handler that does real work catches exceptions,
  logs them with `log.exception(...)` (they go to `%APPDATA%\Hearth\hearth.log`) and
  tells the user. Qt swallows exceptions raised in slots, and with `pythonw` nobody
  sees them: an uncaught error looks like "nothing happened".
* **User files are precious.** Nothing is deleted except through `ops.trash` (Recycle
  Bin, or a fallback folder). Before changing a file, keep the original
  (`edit.keep_original`). Write to a temporary file, then `os.replace` it over the old one.
* Read a file fully into memory before replacing it on Windows; an open handle blocks the
  replace.
* Mail changes the mailbox **only when the user asks** (send, archive, move to the Bin,
  read/unread, star). Syncing and reading stay read-only (`readonly=True`, `BODY.PEEK`).
  Never delete email permanently: "Delete" means Gmail's Bin.
* Never upload, phone home or add telemetry.

## 8. Speed and threads

* The window must never freeze. Anything that might take over ~50 ms (reading photos,
  hashing, network, big folders, external drives) runs on a worker (`QThreadPool`,
  `QThread`) or in small chunks (`run_chunked`).
* Workers never touch widgets; they emit signals carrying plain data.
* Results can arrive late. Tag work with a token or generation number and drop stale
  results (see `ScanThread` tokens and `ThumbStore._gen`).
* Assume slow storage: photo libraries live on USB hard drives. Read only what you need
  (embedded previews, `draft()` decoding) and cache on the local disk.

## 9. Settings, paths and data

* Settings go through `ctx.settings.get/set` (scoped per tool). Files a tool keeps go in
  `ctx.data_dir`. Paths come from `hearth/core/paths.py`; never hard-code `C:\...` or a
  user name.
* Saved formats (settings keys, catalog tables, cache layout) must keep working for
  existing users: add, don't rename; migrate old data when you must change it.

## 10. Tests: every change proves itself

* Run the whole suite before every commit: `.venv\Scripts\python -m pytest tests`
  (Mac/Linux: `.venv/bin/python -m pytest tests`). It must pass.
* **Every bug fix comes with a test that fails without the fix.** Every new logic
  function gets tests for its normal case and its edge cases.
* Logic is tested directly. Qt behaviour is tested with the offscreen platform (see
  `tests/test_photos_ui.py`). Use `tmp_path` and the fake library in
  `photos/sample.py`; never read the real user folders.
* For changes to screens, also run the self-test (`Run self-test.bat`) and look at the
  screenshots it writes.

## 11. Installers and dependencies

* New libraries go in `requirements.txt` with a comment saying why, and only when the
  standard library or an existing dependency can't do the job.
* `Install Hearth.bat` must keep working on a brand-new Windows PC. Batch files keep
  Windows (CRLF) line endings (`.gitattributes` enforces this). Test installer changes
  on Windows before calling them done.

## 12. Versions and commits

* User-visible changes bump `__version__` in `hearth/__init__.py`: patch (1.6.2 ->
  1.6.3) for fixes and small additions, minor (1.6 -> 1.7) for a new feature.
* Commit message: `Hearth X.Y.Z: <plain summary of what the user gets>`, then a short
  body listing the changes and why.
* One topic per commit. Don't reformat or rename code you aren't otherwise changing.
* Never commit `.venv/`, caches, logs, `selftest_output/`, passwords or personal photos.

## Checklist before you finish

- [ ] Searched for an existing helper; no copied code; shared code is in `core/` or the
      tool's shared module
- [ ] Logic modules still import no Qt
- [ ] New and changed functions have type hints and docstrings
- [ ] No file grew past 800 lines without a split
- [ ] Errors are caught, logged and shown in plain words; no user file can be lost
- [ ] Tests added or updated; the whole suite passes
- [ ] README and version updated for anything the user will notice
