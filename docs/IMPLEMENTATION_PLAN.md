# Grove Improvement Plan — JetBrains Workflow Parity

This document is the step-by-step implementation plan derived from the product review
comparing Grove with the JetBrains Git tool window. It is written to be executed **one
step at a time**, each step delegated to an implementation agent as a self-contained
task. Do not start a step before the previous one is merged and green.

Each step section contains: **Goal**, **Files**, **Implementation** (precise
instructions with real APIs from the current codebase), **Tests**, **Docs**, and
**Acceptance criteria**.

---

## Progress tracker

**This is the source of truth for what has been done.** Sessions are started fresh
between steps, so before doing ANY work on this plan: read this tracker first, find
the first unchecked step, and work on that step only.

After finishing a step (merged, suite green): tick its box, fill in the date, the
commit sha or PR number, and note any deviation from the plan (a changed design
decision, a renamed method, a descoped piece). If a step's implementation diverged
from its section below, ALSO update that section so the plan never lies to the next
session. If nothing deviated, write "as planned".

- [x] **Step 1 — Deflake the stash test**
  - done: 2026-07-06 · commit/PR: 56cfc3c (branch `fix/stash-test-flake`) · notes: as
    planned — `if not self.is_mounted: return` after the await in both
    `refresh_stashes` and `_show_files`; no test changes needed. Stash test files
    passed 10/10 in a loop; full suite green.
- [x] **Step 2 — Help overlay + command palette**
  - done: 2026-07-06 · commit/PR: branch `feat/help-overlay` · notes: mostly as
    planned. `HelpScreen(ModalScreen[None])` snapshots `active_bindings` before the
    push, drops disabled entries, and groups by namespace class name (friendly-name
    map + CamelCase humanizer fallback). Deviation: renders one `rich.table.Table`
    grid **per group in its own `Static`** rather than a single `rich.console.Group`
    in one `Static` — a Rich `Group` failed to paint (`'Group' object has no
    attribute 'render_strips'`) under Textual 8.2, while individual Tables render
    fine (as elsewhere in the app). `?` = `question_mark`, added to `GroveApp.BINDINGS`
    (footer-shown) and to the terminal-focus `check_action` gate. `get_system_commands`
    yields the six tab switches + Cycle theme + Help + a confirmed Quit, filtering
    Textual's unconfirmed `Quit` out of the inherited defaults. 5 new tests in
    `tests/test_help.py`; full suite 360 green, ruff clean.
- [x] **Step 3 — Push preview (Outgoing screen)**
  - done: 2026-07-06 · commit/PR: branch `feat/push-outgoing-preview` (rebased onto
    `main` after Steps 1 & 2) · notes: as planned. Git layer added read-only
    `upstream_of_head`, `outgoing_commits` (`@{u}..HEAD` reusing existing `log` range
    support — no new format needed), and a public `divergence` wrapper over
    `_divergence` (returns `None` when a ref can't resolve). New
    `OutgoingScreen(ModalScreen[bool])` modeled on `CompareScreen` (reuses
    `modal_close`, `render_file`, `FilesTable`, `CommitDiffScreen`): commit list +
    per-commit files + per-file diff, a behind-warning line, `p` confirms (dismiss
    `True`) / escape cancels, `p` gated off when nothing is outgoing.
    `BranchTreePanel.action_push` now resolves the upstream in a new `_begin_push`
    worker → `OutgoingScreen` when an upstream exists, else the unchanged plain
    `ConfirmModal`→publish flow; `push` itself untouched. Commit-and-Push inherits
    it via `action_push`. Updated `test_push_confirm_flow` and
    `test_commit_and_push_opens_push_confirmation` for the new screen; added 4
    git-layer + 1 UI-cancel tests. Also updated the `p` push tooltip to mention the
    preview. Full suite 364 green, ruff clean.
- [x] **Step 4 — Read-only conflict report**
  - done: 2026-07-06 · commit/PR: branch `feat/conflict-report` · notes: mostly as
    planned. `ConflictError(GitError)` carries `operation`, `paths`, **and a `target`**
    (deviation — the plan listed only `operation`/`paths`): the git-layer method knows
    the branch/commit involved, so setting `target` there lets `ConflictReportModal`
    build the manual recipe with real values without threading it through the generic
    `_mutate`. A shared `GitService._conflicted_paths` helper reads the `U` paths
    (under `suppress(GitError)`) before the abort. New `ConflictReportModal(ModalScreen[None])`
    reuses `modal_close()` from `compare_screen` and renders a single `Static` (Text)
    with the conflicting files + a per-operation manual-command recipe (`_MANUAL` table)
    + a Terminal-tab hint. Call sites: `branch_tree.py` `_pull`/`_mutate` (via a shared
    `_report_conflict` helper) and `commit_graph.py` `_mutate` catch `ConflictError`
    before `GitError`. Existing `pytest.raises(GitError)` conflict tests still pass
    (ConflictError is a GitError subclass). 7 new tests in `tests/test_conflicts.py`
    (5 git-layer per-op + 1 non-conflict-stays-plain-GitError + 1 UI). Full suite 372
    green, ruff clean.
- [x] **Step 5 — Status badges**
  - done: 2026-07-06 · commit/PR: branch `feat/status-badges` · notes: as planned.
    Git layer added `fingerprint_counts()` returning `(repo_state, worktree_state,
    dirty, stashes)` — `dirty` via the existing `parse_status` (matching the Local
    Changes list's generated-file filtering), `stashes` a line count — and
    `fingerprint()` is now its tuple-only wrapper (the git-layer test keeps using it).
    `_poll_check` reads counts inline and calls `_update_badges`; branch name
    (`current_branch`) + ahead/behind (`divergence`) re-read only on baseline/repo
    changes, cached on the app. `_refresh_badges` worker covers mount + `refresh_all`.
    Tab labels rewritten via `get_tab(...).label = _tab_title(...)`. **Deviation:** the
    `#repo-status` strip and the existing `✕ quit` corner share one `dock: right`
    overlay `#corner-controls` Horizontal — docking each independently overlapped them
    on the overlay layer (the far-right pin), which broke the quit-corner click test;
    the container lays them out side by side. 5 new tests in `tests/test_badges.py`
    (1 git-layer counts + dirty/stash label + ahead strip + detached). Full suite 377
    green, ruff clean.
- [x] **Step 6 — Hunk-level commit**
  - [x] 6a — git layer (`hunk_patch`, `commit_hunks`) · done: 2026-07-06 ·
    commit/PR: branch `feat/hunk-commit-git` · notes: mostly as planned. New pure
    `src/grove/git/patch.py` (`split_file_diff` + `hunk_patch`) slices selected
    hunks verbatim from raw `git diff` text. `commit_hunks(selections, full_paths,
    message)` builds the tree in a throwaway `GIT_INDEX_FILE` temp index
    (`read-tree HEAD` → per-file `hunk_patch` + `apply --cached` → `add` whole
    files → `write-tree` → `commit-tree -p HEAD`). **Deviation:** final move is
    `git reset --mixed`, **not** `--soft` as the plan specified — with a partial
    commit the new tree differs from the real index, so `--soft` leaves the
    committed hunk showing as a spurious *staged reversal* (`MM` in status,
    verified empirically); `--mixed` realigns the real index with the new HEAD
    (exactly like `undo_commit`), keeping `git diff --cached` empty and the
    unselected hunks as the file's remaining working-tree diff. 10 new tests in
    `tests/test_hunk_commit.py` (3 `hunk_patch` incl. no-newline-EOF + apply
    `--check`; 7 `commit_hunks` incl. one-hunk-leaves-rest with real-index-untouched
    assertion, full+selection mix, and all refusals: empty message/selection,
    untracked-in-selections, stale index, conflicted path). CLAUDE.md contract
    paragraph updated; README deferred to 6b (no UI/key yet). Full suite 387 green,
    ruff clean.
  - [x] 6b — UI (hunk marks in DiffPanel, commit wiring) · done: 2026-07-07 ·
    commit/PR: branch `feat/hunk-commit-ui` · notes: mostly as planned. `DiffPanel`
    gained a `space` binding (`action_mark_hunk`, gated in `check_action` on a
    tracked/non-`U`/non-binary diff with hunks) that toggles the hunk at the top of
    the view — it preserves scroll across the re-render (`_render_diff` scrolls home,
    so `action_mark_hunk` restores `scroll_y`) — flags marked hunks with a `●` on the
    header (`DiffRenderer` gained `marked`/`mark_style`; the ● sits on the header's
    own background), and posts `DiffPanel.HunkSelectionChanged(path, marked, total)`.
    `ChangesView` forwards it to `ChangesListPanel.set_hunk_selection`, which owns the
    authoritative `self._hunk_marks: dict[str, set[int]]`. **Deviation from the plan's
    ownership sketch:** rather than a separate diff-fingerprint tracker, marking/
    unmarking is *normalized against `total` at toggle time* — a genuine partial
    (`0 < marked < total`) is the only state stored in `_hunk_marks` (renders `◐`,
    keeps the file in `_selected`); marking every hunk falls back to a whole-file `●`
    (key popped), unmarking every hunk drops the file from the commit (like unchecking
    it). So the presence of a `_hunk_marks` key *is* "partial", and commit routing
    needs no per-path hunk-count state. `_apply_status` still drops a path's marks when
    it leaves the list or changes status (the conservative reset), and a file-list
    `space` clears any partial (whole-file toggle overrides). `hunk_intent` feeds the
    diff panel each file's `selected`/`partial` on load (a whole-file `●` shows every
    hunk marked). Commit wiring in `on_commit_panel_commit_requested` splits committable
    targets into `commit_hunks(selections, full_paths)` when any file has partial marks,
    else the unchanged `commit_changes`; `_after_commit` (shared by `_commit`/
    `_commit_partial`) clears `_hunk_marks`. Legend gained the `◐` entry. 4 new tests
    (`tests/test_hunk_commit_ui.py`: partial-marker render, set_hunk_selection
    normalization, mark-one-hunk-and-commit end-to-end incl. real-index-empty +
    working-tree-keeps-the-rest; plus a `DiffRenderer` marked-header test in
    `tests/test_diff_render.py`, and updated the hunk-offset test for the new mark
    prefix). README + CLAUDE.md updated. Full suite 391 green, ruff clean.
- [x] **Step 7 — Local-only changelists**
  - done: 2026-07-07 · commit/PR: branch `feat/local-changelists` · notes: mostly as
    planned. New pure `src/grove/state.py` (`GroveState`, modeled on `config.py`):
    `changelists: dict[name, list[path]]` + `active_changelist`, persisted per repo at
    `$XDG_CONFIG_HOME/grove/state/<sha1>.json`, tolerant `load`/`save` with a
    `_normalize` that enforces the invariants (≥1 bucket, active exists, a path in at
    most one bucket). New `ChangelistPickerModal` (`changelist_modal.py`) for `v`.
    `ChangesListPanel` gained changelist state, a `("header"|"file", value)` row model
    (`self._rows`), and keys `n`/`v`/`m`/`enter`, with `x` dispatching to
    changelist-delete on a header. **Deviation from the plan's "renders group header
    rows above their files":** headers are shown **only when there is more than one
    changelist** — with the single default `Changes` bucket the DataTable holds only
    file rows, byte-identical to the pre-changelist layout. This was chosen so the whole
    existing UI suite (which asserts `row_count == file count` and maps `cursor_row`
    straight to `_changes[row]`) stays valid unchanged, and single-list stays minimal;
    `n`/`v` work in single-list mode and creating a bucket makes headers appear. Also
    **descoped the optional commit-message prefill** with the active changelist name
    (the plan marked it optional; the default "Changes" isn't a useful message and
    prefilling text the user must delete is intrusive). `enter` on a header is a
    priority binding (beats the DataTable's own `select_cursor`, falls through on file
    rows); file-mutation keys gate off on a header row. Marks stay the commit mechanism
    (commit routing reads `_selected`, grouping-independent); `space` on a header marks
    the whole bucket. Header/file rows are rendered distinctly (a follow-up after the
    first cut looked too alike in-app): headers open with a `▾` chevron and a
    `marked/total` count (`_header_text`), file rows are indented under them
    (`_FILE_INDENT`, multi-list only) and keep the `●`/`◐` mark — no background color
    relied on, so both stay legible on the `$primary` cursor row. Bugfix after review:
    setting a bucket active swept *every* unassigned file into it (membership was
    computed live off `active`); `GroveState.pin_all` now pins existing files to the
    old active bucket before `set_active`, so switching active only steers where later
    changes land. 18 new tests in `tests/test_changelists.py` (9 pure-state incl.
    round-trip/normalize/prune/pin_all + 8 UI incl. headers-appear, distinct-rendering,
    switching-active-keeps-files-put, assignment-survives-refresh,
    group-commit-only-those-files, delete-falls-files-back, footer-gates-by-row-kind, and
    git-status-byte-identical). README + CLAUDE.md updated. Full suite 406 green, ruff
    clean.
- [x] **Step 8 — Commit checks**
  - done: 2026-07-07 · commit/PR: branch `feat/commit-checks` · notes: as planned.
    `GroveState` gained `commit_checks: list[str]` (Step 7's per-repo state JSON,
    file-only config, `_normalize` drops non-str/blank entries). New
    `ChecksModal(ModalScreen[bool])` (`checks_modal.py`, embeds `GroveFooter`) runs
    each command sequentially via `asyncio.create_subprocess_shell(cwd=repo_root,
    stdout/err→PIPE merged, start_new_session=True)` in an exclusive worker,
    writing a `✓`/`✗` line per check into a `RichLog` and the failing command's
    captured output. All pass → `dismiss(True)`; any fail → shows `Commit anyway`
    (enter, gated off in `check_action` until `_failed`) / `Cancel` (escape, kills
    the process group via `os.killpg`) buttons. `on_commit_panel_commit_requested`
    resolves targets, then either pushes `ChecksModal` (callback → new
    `_start_commit` helper on pass) or calls `_start_commit` directly when
    unconfigured; `_start_commit` does the unchanged partial-vs-whole split. Never
    through `GitService` (Terminal-tab precedent). 7 new tests in
    `tests/test_commit_checks.py` (3 pure-state: default-empty/roundtrip/normalize;
    4 UI: passing-proceeds, no-modal-when-unconfigured, failing-cancel-blocks-and-
    shows-output, failing-commit-anyway-lands). README + CLAUDE.md updated.
    Full suite 417 green, ruff clean.
- [x] **Step 9 — Push up to here**
  - done: 2026-07-07 · commit/PR: branch `feat/push-up-to-here` · notes: mostly as
    planned. Git layer added `push_up_to(sha)` (sanctioned mutation, bypasses the
    allowlist via `_exec`), refusing a detached HEAD and a branch with no upstream,
    validating ancestry, resolving `<remote>/<branch>` from `git rev-parse
    --abbrev-ref @{u}`, and running `git push <remote> <full-sha>:refs/heads/<branch>`
    — no force flags. `outgoing_commits` gained an optional `tip` param (default
    `HEAD`) so the preview can be scoped to `@{u}..<sha>`. **Deviation:** the ancestry
    check uses `merge-base <sha> HEAD == <sha>` equality (through the read-only
    `_run`) rather than the plan's `git merge-base --is-ancestor`, because
    `--is-ancestor` carries its yes/no result only in the exit code (empty stdout
    either way, indistinguishable through `_run`) — the equality form yields a clear
    "not an ancestor" refusal message. `merge-base` added to `READONLY_COMMANDS`.
    UI: `CommitGraphPanel` gained `Binding("P", ...)` (key_display `shift+p`), a
    `_refresh_push_state` worker (kicked from `_reload`) caching `_has_upstream` and
    the unpushed `_outgoing_shas` set, a `check_action` gate (upstream exists +
    commit in `@{u}..HEAD`), and `_begin_push_up_to` which reuses Step 3's
    `OutgoingScreen(..., up_to=sha)` as the confirmation → `_mutate(push_up_to)`.
    `OutgoingScreen` gained an `up_to` kwarg (scopes the preview and titles it "Push
    <branch> up to <short> → <upstream>"). 7 new tests in `tests/test_sync_ops.py`
    (5 git-layer: pushes-only-up-to-selected, refuses detached/no-upstream/
    non-ancestor/non-fast-forward; 2 UI: end-to-end flow + gated-off-on-pushed-commit).
    README + CLAUDE.md contract updated. Full suite 425 green, ruff clean.
- [x] **Step 10 — Force push (with lease)**
  - done: 2026-07-07 · commit/PR: branch `feat/force-push-lease` · notes: as planned.
    Git layer added `force_push()` (sanctioned mutation, bypasses the allowlist via
    `_exec`): refuses a detached HEAD and a branch with no upstream, then runs
    `git push --force-with-lease --force-if-includes` — no bare `--force`, no
    repository/refspec args, so it only ever updates the current branch's own
    upstream. Module docstring's remote-sync list gained `force_push`. UI: no standing
    key — `BranchTreePanel._push` detects a non-fast-forward rejection
    (`_is_non_fast_forward`: stderr matches `non-fast-forward`/`fetch first`/`[rejected]`)
    and calls `_offer_force_push`, a two-`ConfirmModal` flow (first names the overwrite,
    second spells out upstream commits discarded for everyone) → `_do_force_push`, which
    appends a "fetch (f) and re-inspect" hint to the error notification on a lease
    refusal (stderr matches `stale info`/`rejected`/`force-if-includes`). History-rewrite
    refusals unchanged. 6 new tests in `tests/test_sync_ops.py` (4 git-layer:
    overwrites-diverged-remote, lease-refuses-when-remote-moved-since-fetch,
    refuses-detached/no-upstream; 2 UI: double-confirm end-to-end + cancel-at-first-modal;
    shared `_diverged_from_origin` helper). CLAUDE.md contract + README safety story
    updated (the "no force-push" absolutes become "the single leased `force_push`").
    Full suite 431 green, ruff clean.
- [ ] **Step 11 — Conflict resolution**
  - [ ] 11a — keep-conflicts + resolve primitives · done: — · commit/PR: — · notes: —
  - [ ] 11b — continue/abort lifecycle UI · done: — · commit/PR: — · notes: —
  - [ ] 11c — rebase support · done: — · commit/PR: — · notes: —
- [ ] **Step 12 — Full staging parity**
  - [ ] 12a — git-layer staging methods · done: — · commit/PR: — · notes: —
  - [ ] 12b — two-section UI + commit path · done: — · commit/PR: — · notes: —
  - [ ] 12c — hunk-level stage/unstage · done: — · commit/PR: — · notes: —

---

## Global rules for every step (paste into every delegated task)

These come from `CLAUDE.md` and from the codebase's established patterns. They are
non-negotiable for the implementing agent:

1. **The write contract.** Every git mutation is an explicit, documented method on
   `GitService` (`src/grove/git/service.py`) that bypasses the read-only allowlist via
   `_exec`. Reads go through `_run`, which raises `ReadOnlyViolation` for any
   subcommand not in `READONLY_COMMANDS`. Never add a mutating subcommand to
   `READONLY_COMMANDS`; never widen `_run`. A step that adds a new mutation adds a new
   explicit method with a docstring explaining exactly what it can and cannot do, plus
   validation that lets git refuse rather than force, **or** UI confirmation via
   `ConfirmModal` where git has nothing to refuse.
2. **Docs move with the code.** Any step that adds/changes user-visible behavior or
   the write contract updates `README.md` and `CLAUDE.md` **in the same change** —
   including the long contract paragraph in CLAUDE.md when the sanctioned-write set
   grows.
3. **Layer boundary.** `src/grove/git/`, `src/grove/ai/`, `src/grove/term/` must not
   import Textual. New pure logic (patch assembly, state files) goes in a pure module.
4. **`ConfirmModal` API** (`src/grove/widgets/confirm_modal.py`):
   `ConfirmModal(summary: str, *, title: str = "Confirm")`, a `ModalScreen[bool]` —
   enter dismisses `True`, escape `False`. Push with a callback taking `bool | None`.
5. **Modals embed their own `GroveFooter`** (the app footer is covered while a modal
   is open).
6. **Bindings**: every `Binding` carries a full-sentence `tooltip`. Keys are unified
   app-wide (`x` remove, `n` create, `m` rename, `d` diff, `h` history, `o` open in
   Explorer, `space` mark, `/` search, `z` undo, `enter` primary action) — never give
   these a different meaning. A shifted letter is bound as the capital character
   (`"P"`) with `key_display="shift+p"`. Keys that can't currently act are gated off
   in `check_action`, and any state a gate depends on must call
   `self.screen.refresh_bindings()` when it changes.
7. **Workers touching widgets after an `await`** must guard against teardown: either
   `if not self.is_mounted: return` after the await, or `try/except NoMatches` around
   `query_one` (existing examples: `branch_tree.py:188`, `explorer_view.py:330`).
8. **Errors** surface as `self.notify(error.stderr.strip() or str(error),
   severity="error", title="<op>")`. `GitError` carries `args_used`, `returncode`,
   `stderr`.
9. **Tests** are headless. Git-layer tests use the `repo` fixture + `git()` helper in
   `tests/conftest.py` (hermetic env). UI tests drive `GroveApp` with
   `app.run_test(size=(160, 48))` and poll with the `_wait_for(pilot, predicate)`
   helper (see `tests/test_branch_ops.py:259`) — never assert immediately after an
   async action. Run `uv run pytest` and `uv run ruff check src tests` before
   declaring done.
10. **Refresh**: after a successful mutation call `self.app.refresh_all()`. The
    3-second fingerprint poll (`GroveApp._poll_check`, `app.py:431`) handles external
    changes.

---

## Step order

| # | Step | Touches write contract? |
|---|------|------------------------|
| 1 | Deflake the stash test (worker/unmount race) | No |
| 2 | Help overlay + command palette | No |
| 3 | Push preview (Outgoing screen) | No |
| 4 | Read-only conflict report | No (reads only; error type change) |
| 5 | Status badges (dirty / stash / ahead-behind) | No |
| 6 | Hunk-level commit | **Yes** — new `commit_hunks` |
| 7 | Local-only changelists | No (Grove state only) |
| 8 | Commit checks | No (user's own commands) |
| 9 | Push up to here | **Yes** — new `push_up_to` |
| 10 | Force push (with lease) | **Yes** — new `force_push` |
| 11 | Conflict resolution | **Yes** — resolve/continue/abort group |
| 12 | Full staging parity (opt-in staging mode) | **Yes** — staging group |

Steps 1–5 do not expand the write surface at all. Steps 6–12 each amend the
CLAUDE.md/README contract in the same change, following the existing pattern
(explicit method, validation, confirmation).

---

## Step 1 — Deflake the stash test

**Goal.** `tests/test_stash_actions.py::test_stash_selected_then_unstash_end_to_end`
fails intermittently (passes in isolation) with
`NoMatches: No nodes match '#stash-files-header' on StashView()` raised from
`StashView._update_files_header` (`src/grove/views/stash_view.py:123`), reached from
the `_show_files` worker. The worker resumes after an `await self.git.stash_files(...)`
while the view is being torn down (test exit / refresh churn), and its `query_one`
calls are unguarded.

**Files.** `src/grove/views/stash_view.py`, possibly `tests/test_stash_actions.py`.

**Implementation.**
- In `_show_files` (line ~101) and `refresh_stashes` (line ~70): after each `await`,
  bail out early with `if not self.is_mounted: return` before any `query_one`. Keep
  the existing `if self._current is not entry: return` stale-worker guard.
- Alternatively (or additionally) wrap the `query_one` calls in
  `try/except NoMatches: return` — match the existing guard style at
  `branch_tree.py:188` (`load_refs`, which guards for exactly this reason: teardown
  pruning children while git runs). Import `NoMatches` from `textual.css.query`.
- Do **not** change test timing to paper over it; fix the race.

**Tests.** Run the stash test files in a loop to confirm stability:
`for i in $(seq 10); do uv run pytest tests/test_stash_actions.py tests/test_stash_badges.py -q || break; done`.
Then the full suite once.

**Acceptance.** Full suite green; the loop above passes 10/10; no behavior change.

---

## Step 2 — Help overlay + command palette

**Goal.** In-app discoverability: a `?` overlay listing the key bindings that are
active *right now* (respecting the existing `check_action` gates), and Grove actions
exposed in Textual's built-in command palette.

**Files.** New `src/grove/widgets/help_screen.py`; `src/grove/app.py`;
new `tests/test_help.py`.

**Implementation.**
- **Help overlay.** New `HelpScreen(ModalScreen)` in `widgets/help_screen.py`.
  - Content: the active bindings of the screen *underneath*. Capture them **before**
    pushing the modal (pushing changes `app.screen`): in the app action, snapshot
    `self.screen.active_bindings` — a mapping of key → (namespace, binding, enabled) —
    and pass the snapshot into the `HelpScreen` constructor.
  - Render as a scrollable list grouped by the owning widget (the namespace), one row
    per binding: `key_display or key`, `description`, and the binding's `tooltip`
    (every Grove binding has one). Skip disabled entries. Include the app-level
    footer-hidden bindings (`1`–`6` tabs, `ctrl+shift+l` theme) so the overlay is the
    one place that documents them. **Implemented (deviation):** one `rich.table.Table`
    grid per group, each in its own `Static` inside a `VerticalScroll` — a single
    `rich.console.Group` in one `Static` failed to paint under Textual 8.2
    (`'Group' object has no attribute 'render_strips'`).
  - The modal embeds `GroveFooter` and binds `escape`/`?` → dismiss, each with a
    tooltip.
- **App binding.** On `GroveApp.BINDINGS` add
  `Binding("question_mark", "help", "Help", key_display="?", tooltip="Show every key that works right now, grouped by panel.")`.
  Notes: the key name for `?` in Textual is `question_mark`. A focused `Input`/
  `TextArea` consumes printable keys, and the Terminal widget claims the whole
  keyboard in `on_key` — so `?` naturally won't fire while typing; no extra gating
  needed. `action_help` no-ops while another screen is stacked
  (`len(self.screen_stack) > 1`), same guard as `action_confirm_quit`.
- **Command palette.** Override `GroveApp.get_system_commands(screen)` to yield
  `SystemCommand`s (import from `textual.app`) for: switch to each of the six tabs,
  toggle theme, open help, quit (routed to `action_confirm_quit`, never the built-in
  quit). Keep the default commands by also yielding
  `yield from super().get_system_commands(screen)`.

**Tests** (`tests/test_help.py`, UI-test pattern):
- Press `?` → `_wait_for` a `HelpScreen`; assert the rendered content mentions a known
  binding (e.g. "Quit") and a tab key.
- Press `escape` → screen dismissed.
- Focus the Log tab's search input (press `2`, then `/`) and press `?` → no
  `HelpScreen` (the input consumed the key).

**Docs.** README: mention `?` help and the command palette. CLAUDE.md: add `?` to the
app bindings description.

**Acceptance.** `?` shows a grouped, gate-respecting key list; palette entries switch
tabs; suite green.

---

## Step 3 — Push preview (Outgoing screen)

**Goal.** Replace the plain-text push confirmation with a JetBrains-style Outgoing
view: the commits about to be pushed (`@{u}..HEAD`), their changed files with a diff
preview, ahead/behind counts and the target branch — then the same plain `git push`.

**Files.** `src/grove/git/service.py` (read-only helpers only),
`src/grove/widgets/branch_tree.py`, new `src/grove/widgets/outgoing_screen.py`,
`tests/test_sync_ops.py`.

**Implementation.**
- **Git layer (reads only, through `_run`).** Add:
  - `upstream_of_head(self) -> str | None` — `git rev-parse --abbrev-ref --symbolic-full-name @{u}`
    (returns `None` on the "no upstream" error; verify `rev-parse` is in
    `READONLY_COMMANDS` and add it there if missing — it is a pure read).
  - `outgoing_commits(self) -> list[Commit]` — reuse the existing log machinery
    (`GitService.log`, `git/log.py` parser) over the range `@{u}..HEAD`. If `log()`
    doesn't take an arbitrary range yet, add a range parameter rather than a new
    format.
  - Ahead/behind already exists: `_divergence(local, remote)` (service.py:948,
    `rev-list --left-right --count`). Expose a small public wrapper if needed.
- **UI.** New `OutgoingScreen(ModalScreen[bool])`, modeled on the existing
  `RangeDiffScreen`/`CompareScreen` in `widgets/compare_screen.py` (reuse
  `render_file`, `FilesTable`, `DiffRenderer`, the `modal_close()` ✕ control, and the
  hunk-nav `n`/`p` splice pattern):
  - Header: `Push <branch> → <upstream>  (<n> outgoing commits, ↓<behind> behind)`.
    If behind > 0, show a plain warning line: the push will be refused by git as a
    non-fast-forward.
  - Left: commit list (subject, short sha, date). Right: the selected commit's files;
    `enter`/`d` on a file opens its diff (reuse the compare-screen file-diff flow).
  - Footer: `enter` **on the confirm control / `p` Push** confirms (dismiss `True`),
    `escape` cancels. Keep a visible "Push" affordance; the modal is the confirmation,
    so no second ConfirmModal.
- **Wiring.** In `BranchTreePanel.action_push` (branch_tree.py:633): resolve the
  upstream first. If there **is** an upstream, load the outgoing data (worker) and
  push `OutgoingScreen` instead of the current `ConfirmModal`; on `True` call the
  existing `_push(current)` unchanged. If there is **no** upstream, keep the current
  behavior exactly (plain ConfirmModal, then the existing "Publish branch" second
  modal in `_push`). Zero outgoing commits with an upstream: show the screen anyway
  with an "Everything up to date" empty state (still allows cancel; disable confirm).
  The Commit-and-Push flow already funnels into this same action via
  `CommitPanel.CommitRequested` — verify the handler (in `changes_view.py` /
  `changes_list.py`) routes through `action_push` / the same screen, and adjust if it
  pushed its own modal.
- `GitService.push` itself is untouched — still a plain push.

**Tests.**
- Extend `tests/test_sync_ops.py` (it already builds an `origin` remote): with one
  unpushed commit, press `p` on the branch tree → `_wait_for` an `OutgoingScreen`;
  assert the commit subject is rendered; confirm → remote ref updated (reuse the
  `rev()` helper).
- Cancel path: escape → no push happened.
- No-upstream path unchanged: publish flow still shows two ConfirmModals.
- Git-layer test for `outgoing_commits` returning the unpushed run in order.

**Docs.** README push section; CLAUDE.md: describe the OutgoingScreen as the push
confirmation (the write itself unchanged).

**Acceptance.** Push shows commits/files/diff before confirming; plain push semantics
untouched; suite green.

---

## Step 4 — Read-only conflict report

**Goal.** When merge / rebase / pull / cherry-pick / revert hits a conflict, Grove
still aborts — but instead of a one-line stderr toast, it shows *which files would
conflict*, what operation was attempted, and the exact terminal commands to redo it
manually (the Terminal tab is one key away). This is also the foundation Step 11
builds on.

**Files.** `src/grove/git/service.py`, new `src/grove/widgets/conflict_modal.py`,
`src/grove/widgets/branch_tree.py`, `src/grove/widgets/commit_graph.py`,
`tests/test_conflicts.py` (new).

**Implementation.**
- **Git layer.** Add `class ConflictError(GitError)` carrying `operation: str`,
  `paths: list[str]`, **and `target: str`** (implemented — the branch/commit the
  operation targeted, empty for `pull`; set in the git layer so the modal can build
  the manual recipe with real values). In each of `rebase_branch` (service.py:214), `merge_branch`
  (:248), `pull` (:270), `cherry_pick` (:585), `revert_commit` (:601), the current
  `except GitError:` block aborts and re-raises. Change it to:
  1. read `conflicted = [c.path for c in await self.status() if c.status == "U"]`
     (a read through `_run`, taken **before** the abort — `status()` is
     service.py:817, `U` parsing already exists in `git/status.py`);
  2. run the existing abort under `contextlib.suppress(GitError)` (unchanged);
  3. raise `ConflictError(...)` (preserving the original `args_used`/`returncode`/
     `stderr`) when `conflicted` is non-empty, else re-raise the original `GitError`.
  Wrap the status read itself in `suppress(GitError)` so a failure there degrades to
  the plain GitError path, never blocks the abort.
- **UI.** New `ConflictReportModal(ModalScreen[None])` (GroveFooter, escape/enter
  close, ✕ control per the `modal_close()` pattern): title
  `"<Operation> conflicted — aborted"`, the conflicted file list, and a copyable
  "do it manually" block, e.g. for merge:
  `git merge <branch>` / resolve markers / `git add <files>` / `git commit`, with a
  closing hint `Open the Terminal tab (4) to run these.` Per-operation command text
  lives in one small table in the modal module.
- **Call sites.** In `branch_tree.py` `_pull` (:622) and `_mutate` (:704), and
  `commit_graph.py` `_mutate` (:651): add `except ConflictError` **before**
  `except GitError`, pushing the modal instead of `notify`. All other GitErrors keep
  the notify path.

**Tests** (`tests/test_conflicts.py`):
- Fixture on top of `repo`: two branches editing the same line of the same file.
- Git-layer: `merge_branch` raises `ConflictError` with the file in `.paths`, and the
  repo is left clean afterwards (no `U` in `status()`, no `MERGE_HEAD`).
- Same shape for `pull` (against a diverged origin), `cherry_pick`, `revert_commit`,
  `rebase_branch`.
- UI: merge via the branch tree (`M`) → `_wait_for(ConflictReportModal)`; assert the
  file name is rendered; escape closes; repo clean.

**Docs.** CLAUDE.md conflict-abort sentences gain "and reports the conflicting files
in a read-only modal"; README.

**Acceptance.** Conflicts still always abort; the user now sees which files and how to
proceed manually; suite green.

---

## Step 5 — Status badges

**Goal.** Ambient repo state without switching tabs: dirty-file count on the Local
Changes tab label, stash count on the Stash tab label, and a right-docked status strip
`<branch> ↑ahead ↓behind` beside the ✕ quit corner.

**Files.** `src/grove/app.py`, `tests/test_badges.py` (new; note
`tests/test_stash_badges.py` already exists for the stash view's internals — don't
collide).

**Implementation.**
- **Counting without new git calls.** `GroveApp._poll_check` (app.py:431) already
  fetches `fingerprint()` = `(repo_state, worktree_state)` where `worktree_state` is
  the raw `status --porcelain=v2 -z --untracked-files=all` output concatenated with
  `stash list --format=%H`. Rather than re-parsing that blob, have `fingerprint()`
  (or a sibling `fingerprint_counts()`) additionally return the two counts it already
  has in hand — parse with the existing `parse_status` and a line count. Keep the
  fingerprint's return shape backward-compatible or update its two call sites.
- **Ahead/behind.** On `repo_changed`, one extra read:
  `_divergence("HEAD", "@{u}")` (service.py:948) guarded for no-upstream/detached
  (return `None` → hide the arrows). This is a single cheap `rev-list --count`.
- **Tab labels.** Labels are set once at compose via `_tab_title` (app.py:469). Add
  `GroveApp._update_badges(dirty: int, stashes: int, divergence)` that rewrites the
  two labels via `self.query_one(TabbedContent).get_tab("tab-local-changes").label = ...`
  using the same `Content.from_markup` style: `[bold $primary]1[/] Local Changes (3)`
  — count omitted when zero. Same for `tab-stash`.
- **Status strip.** A `#repo-status` Static docked right on the overlay layer, next to
  the existing ✕ quit corner (copy that widget's pattern in `app.py` — `dock: right`,
  overlay layer over the tab row): `main ↑2 ↓1`, dimmed when in sync, `detached` on a
  detached HEAD. Give it a tooltip ("Current branch and how far it is ahead/behind
  its upstream; updates every few seconds."). Branch name comes from the data the
  poll already refreshes; if not directly at hand, `git rev-parse --abbrev-ref HEAD`
  read is fine.
- Call `_update_badges` from `_poll_check` (on any change), from `refresh_all`, and
  once on mount.

**Tests** (`tests/test_badges.py`):
- Dirty repo → tab label contains `(2)`; commit everything externally via the `git()`
  helper → after `_wait_for` on the next poll (or calling `app._poll_check`
  directly), the count disappears.
- Stash created externally → stash tab shows `(1)`.
- With an origin one commit behind → strip shows `↑1`.

**Acceptance.** Badges track the poll with no per-tick extra git process beyond the
one divergence read on repo changes; suite green.

---

## Step 6 — Hunk-level commit

**Goal.** JetBrains' biggest workflow win: mark individual hunks in the Local Changes
diff and commit only those, leaving the rest in the working tree. Implemented
**without ever touching the user's real index or working tree**, using a temporary
index file — the same `commit-tree` + `reset --soft` mechanism `squash_commits`
already uses (service.py:670).

This is the largest step. Delegate it as two tasks: **6a** git layer + pure patch
helper, **6b** UI.

**Files.** 6a: `src/grove/git/service.py`, new pure helper in `src/grove/git/`
(e.g. `patch.py`), `tests/test_hunk_commit.py`. 6b: `src/grove/widgets/diff_view.py`,
`src/grove/widgets/diff_render.py`, `src/grove/widgets/changes_list.py`,
`src/grove/views/changes_view.py`, `tests/test_hunk_commit_ui.py`.

**Implementation — 6a (git layer).**
- **Pure patch assembly** (`git/patch.py`, no Textual imports): the diff parser
  (`git/diff.py`) already produces `FileDiff` with `.hunks`. Add
  `hunk_patch(diff_text: str, path: str, hunk_indices: set[int]) -> str` that
  reassembles a valid unified patch containing the original file headers
  (`diff --git`, `---`, `+++`) plus only the selected hunks **verbatim from the raw
  diff text** (slice the raw text by hunk-header offsets rather than re-serializing
  parsed structures — byte-exact hunks are what `git apply` needs, including
  `\ No newline at end of file` markers). Selected hunks keep their original `@@`
  line numbers; since the base is HEAD and unselected hunks are simply absent,
  `git apply --cached` accepts them as-is (same-file hunks apply independently
  against the HEAD blob). Unit-test this claim explicitly.
- **`commit_hunks(self, selections: Mapping[str, Sequence[int]], full_paths: Sequence[str], message: str) -> None`**
  — a new explicit sanctioned mutation, documented like its peers:
  - Validate: non-empty message; every path in `selections`/`full_paths` present in
    `status()`; refuse conflicted `U` paths; refuse untracked `?` paths in
    `selections` (an untracked file has no hunks — it must be committed whole via
    `full_paths`); refuse an empty overall selection.
  - Build the tree in a **temporary index** so the user's real index is never opened:
    every command below runs via `_exec` with `env={"GIT_INDEX_FILE": <tmpfile>}`
    (extend `_exec` to accept an optional `env` mapping merged over `os.environ` —
    `squash_commits` already passes env to `commit-tree`, follow that mechanism):
    1. `git read-tree HEAD` — seed the temp index from HEAD.
    2. For hunk selections: regenerate the current raw diff per file
       (`git diff --no-color HEAD -- <path>`, a read), build the partial patch with
       `hunk_patch`, then `git apply --cached <tmp-patch-file>` (against the temp
       index). If the working diff changed since the UI captured hunk indices, the
       apply fails cleanly — surface that GitError ("file changed, re-select hunks").
    3. For `full_paths` (whole files, incl. untracked): `git add -- <paths>` against
       the temp index — this stages the full working-tree content of just those
       files.
    4. `git write-tree` → tree sha; refuse if it equals `HEAD^{tree}` (empty commit).
    5. `git commit-tree <tree> -p HEAD -m <message>` (committer/author = the user's
       config; this is a *new* commit, not a rewrite — no author preservation needed).
    6. `git reset --soft <new_sha>` — moves the branch ref exactly like
       `squash_commits`; index and working tree untouched. Detached HEAD: allow, same
       as `commit_changes` (reset --soft moves HEAD).
  - Cleanup the temp index/patch files in a `finally`.
  - After the commit, the remaining (unselected) hunks are still in the working tree
    and show up as the file's remaining diff — that's the whole point; assert it in
    tests.
- **Route whole-file commits through the existing `commit_changes`** unchanged;
  `commit_hunks` is used only when at least one file has a partial selection.

**Implementation — 6b (UI).**
- **Hunk marks in `DiffPanel`** (`diff_view.py`, a `RichLog`): the renderer already
  records `hunk_offsets`. Add a `space` binding ("Mark hunk", gated in `check_action`
  on hunks existing *and* the shown change being hunk-markable: tracked, non-`U`,
  non-binary): toggles the hunk whose offset region contains the current scroll
  position (the same "current hunk" notion `_scroll_to_hunk` uses). Marked state
  renders as the `●` mark (the Local Changes convention) on the hunk header line —
  re-render via the existing `_render_diff` with a `marked: set[int]`/`mark_style`
  passed to `DiffRenderer` (the ● sits on the header's own background). **As built,**
  `action_mark_hunk` restores `scroll_y` after the re-render, since `_render_diff`
  scrolls home. The diff panel posts `DiffPanel.HunkSelectionChanged(path, marked,
  total)` on each toggle; `ChangesView` forwards it to
  `ChangesListPanel.set_hunk_selection`, and passes each file's intent (`hunk_intent`)
  back into `DiffPanel.show_change(..., selected=, partial=)` on load so a whole-file
  `●` starts with every hunk marked.
- **State ownership.** `ChangesListPanel` keeps `self._hunk_marks: dict[str, set[int]]`
  keyed by path (authoritative; `DiffPanel._marked` mirrors it for the shown file).
  **As built,** a toggle is normalized against the file's hunk `total` at the moment
  it happens (`set_hunk_selection`), so `_hunk_marks` holds an entry *only* for a
  genuine partial (`0 < marked < total`): the presence of a key means "partial" and
  commit routing needs no separate hunk-count fingerprint. Marking every hunk pops the
  key (whole-file `●`); unmarking every hunk pops it and drops the file from
  `_selected` (out of the commit). `_apply_status` still drops a path's marks whenever
  it leaves the list or changes status (the conservative reset — a stale selection
  must never silently commit the wrong hunk; `commit_hunks`' apply failure is the
  backstop), and the file-list `space` clears a path's partial marks (a whole-file
  toggle overrides them). A partial-selection file shows `◐` instead of `●` in the
  file list so the commit scope is visible at a glance; the `#changes-legend` documents
  both marks.
- **Commit wiring.** The `CommitRequested` handler: if every involved file is either
  fully marked or untracked-marked → existing `commit_changes`. If any file has a
  partial hunk selection → `commit_hunks(selections, full_paths, message)`. Commit
  and Push then continues into the Step-3 push flow unchanged.
- Tooltips on the new binding and legend entry; `refresh_bindings()` after mark
  toggles and re-renders.

**Tests.**
- `hunk_patch` unit tests: two-hunk file → patch with hunk 1 only applies cleanly via
  `git apply --cached --check`; no-newline-at-EOF file round-trips.
- `commit_hunks`: repo with a file containing two separated edits → commit hunk 0
  only → `git show HEAD` contains edit 1 but not edit 2; `status()` still lists the
  file as `M`; the user's real index untouched (`git diff --cached` empty
  before-and-after apart from HEAD moving — verify with `git status --porcelain`).
  Refusals: empty message, `U` path, untracked path in selections, stale patch.
- UI: mark one hunk with `space` in the diff panel, commit → history has it,
  working tree keeps the other hunk.

**Docs.** The CLAUDE.md contract paragraph gains `commit_hunks` in the committing
area, with the temp-index design spelled out (real index never opened; `reset --soft`
precedent from squash). README gains the feature + keys. State explicitly that this
does **not** introduce a staging area: there is still no persistent index state in
Grove — the temp index lives only for the duration of one commit.

**Acceptance.** Partial commits work end-to-end; `git diff --cached` in the user's
repo is never affected; all refusal paths tested; suite green.

---

## Step 7 — Local-only changelists

**Goal.** Named work buckets over the existing mark model (`feature`, `cleanup`,
`wip`), JetBrains-style — pure Grove state, no git mutation of any kind.

**Files.** New `src/grove/state.py` (pure, modeled on `config.py`),
`src/grove/widgets/changes_list.py`, `src/grove/views/changes_view.py`,
`tests/test_changelists.py`.

**Implementation.**
- **State module.** `GroveState` dataclass persisted per-repo at
  `$XDG_CONFIG_HOME/grove/state/<sha1-of-resolved-repo-path>.json` (config-dir
  sibling of `config.json`; never write inside the repo or `.git`). Fields:
  `changelists: dict[str, list[str]]` (name → paths) and `active_changelist: str`.
  Same tolerant `load()`/`save()` shape as `GroveConfig` (config.py:41/54). Default:
  one list named `Changes`, active.
- **UI.** `ChangesListPanel` renders group header rows (name + file count + `(active)`
  tag) above their files; files not assigned anywhere fall into the active list.
  **As built (deviation):** headers are rendered **only when there is more than one
  changelist** — with the single default `Changes` bucket the DataTable holds only
  file rows, byte-identical to the pre-changelist layout (the whole existing UI suite
  asserts `row_count == file count` and maps `cursor_row` straight to `_changes[row]`).
  The panel keeps a `self._rows: list[("header"|"file", value)]` model; header row keys
  carry a `_HEADER_PREFIX` sentinel so they never collide with a path key.
  Keys, respecting the unified table: `n` new changelist (`FileNameModal` name prompt,
  gated on there being changes so it works even in single-list mode) and, on a
  **file** row, `v` "Move to changelist" (`ChangelistPickerModal` — an OptionList of
  names + a "New changelist…" sentinel chaining into `FileNameModal`); on a **header**
  row `m` rename, `x` delete (files fall back to the active list; deleting the last
  list recreates the default; `ConfirmModal` only if the list is non-empty), `enter`
  set active (a **priority** binding, so it beats the DataTable's own hidden
  `enter`/`select_cursor` on a header and falls through to it on a file row). All gated
  in `check_action` by row kind, with `refresh_bindings()` from the highlight handler;
  the file-mutation keys (`t`/`u`/`i`/`z`/file-`x`) gate off on a header row so the
  context is unambiguous.
  A header row opens with a `▾` chevron and shows its selection as a `marked/total`
  count; file rows are indented under their header (`_FILE_INDENT`, multi-list only)
  and keep the `●`/`◐` file mark — so headers and files are never confused, and the
  chevron/indent stay legible on the `$primary` cursor row (no background color relied
  on).
- **Commit scope.** Marks stay the commit mechanism (commit routing reads `_selected`,
  independent of grouping); convenience: `space` on a header row marks/unmarks the
  whole group. The commit
  message prefill with the active changelist's name was **descoped** — the plan marked
  it optional, and prefilling text the user must delete (the default "Changes" isn't a
  useful message) is intrusive.
- Persist on every mutation; prune paths that left `status()` on refresh (files
  keep their assignment across refreshes while they remain changed).
- **Hunks (from Step 6):** out of scope here — changelists hold whole files.
  Re-evaluate "changelists of hunks" only after both steps have soaked.

**Tests.** State round-trip; assignment survives a UI refresh; commit of a marked
group commits exactly those files; delete falls files back; legend/footer gates.

**Docs.** README + CLAUDE.md (new state file, keys, explicit "no git mutation").

**Acceptance.** Grouping/committing by bucket works; `git status` before/after
assigning files is byte-identical; suite green.

---

## Step 8 — Commit checks

**Goal.** Optional pre-commit checks (e.g. `uv run pytest -q`, `uv run ruff check`)
run before Grove commits, with results shown and an explicit "commit anyway" escape
hatch. The commands are the user's own, run like the Terminal tab's shell — never
through `GitService`.

**Files.** `src/grove/state.py` (extend Step 7's per-repo state:
`commit_checks: list[str]`), `src/grove/widgets/commit_panel.py`,
`src/grove/views/changes_view.py`, new `src/grove/widgets/checks_modal.py`,
`tests/test_commit_checks.py`.

**Implementation.**
- Configuration is file-only at first (like `nerd_font_icons`): the user edits the
  state JSON; document the key. No settings UI in this step.
- On `CommitRequested` with checks configured: before running the commit, open
  `ChecksModal` and run each command sequentially via
  `asyncio.create_subprocess_shell(cmd, cwd=repo_root, stdout/err=PIPE)` in a worker,
  streaming a per-check ✓/✗ line plus captured output for failures into the modal
  (a `RichLog`). All pass → dismiss and continue into the normal commit path
  automatically. Any fail → modal stays with two buttons/keys: `Commit anyway`
  (proceeds) and `Cancel` (escape). The modal embeds GroveFooter; a `Cancel` during a
  running check kills the process group.
- The Commit-and-Push flow runs checks once, before the commit.
- Never run checks implicitly on anything except an explicit commit press.

**Tests.** Configure `["true"]` → commit proceeds; `["false"]` → modal reports the
failure, escape cancels (no commit), re-run with "commit anyway" → commit lands.
Output capture shown for the failing command (use `sh -c 'echo boom; exit 1'`).

**Docs.** README ("Commit checks" section with the JSON key), CLAUDE.md (explicitly:
user-configured commands, outside `GitService`, the Terminal-tab precedent).

**Acceptance.** Checks gate the commit with a visible report and explicit override;
zero effect when unconfigured; suite green.

---

## Step 9 — Push up to here

**Goal.** Push only the commits up to (and including) a selected commit of the
current branch — JetBrains' "Push up to here". This is the first sanctioned refspec
push beyond `--delete`, so the contract text changes deliberately.

**Files.** `src/grove/git/service.py`, `src/grove/widgets/commit_graph.py`,
`tests/test_sync_ops.py` (extend), CLAUDE.md/README.

**Implementation.**
- **Git layer.** `push_up_to(self, sha: str) -> None` — explicit sanctioned mutation:
  - Refuse a detached HEAD (reuse the `push` guard) and a branch with no upstream
    (this flow never publishes; plain `push` owns that).
  - Validate `sha` is an ancestor of HEAD (a commit on the current branch's
    history). **Implemented (deviation):** `git merge-base <sha> HEAD == <sha>`
    equality through the read-only `_run` — the plan's `git merge-base
    --is-ancestor <sha> HEAD` carries its yes/no result only in the exit code
    (empty stdout either way, indistinguishable through `_run`), so the equality
    form is used instead to yield a clear "not an ancestor" refusal. `merge-base`
    added to `READONLY_COMMANDS`.
  - Resolve the upstream's remote and branch from
    `git rev-parse --abbrev-ref @{u}` → `<remote>/<branch>`.
  - Run `git push <remote> <sha>:refs/heads/<branch>` — **no force flags ever**; git
    itself refuses a non-fast-forward, exactly like plain push. The fully-qualified
    `refs/heads/` target means it can only ever update that one branch ref.
- **UI.** `CommitGraphPanel`: new binding `Binding("P", "push_up_to", "Push up to here", key_display="shift+p", tooltip="Push the current branch's commits up to and including this one to its upstream (asks to confirm; a plain push — git refuses a non-fast-forward).")`
  (capital letter per the shift-key gotcha; `p` is taken by cherry-pick here).
  `check_action` gate: a commit is selected, HEAD is not detached, an upstream
  exists, the selected commit is unpushed (the panel already computes remote-ness
  for the history keys — reuse; refresh via the existing highlight-handler
  `refresh_bindings()` calls). Confirmation: reuse Step 3's `OutgoingScreen` scoped
  to `@{u}..<sha>` (title "Push up to <short-sha>"); on confirm call `push_up_to`.
  Errors via the standard notify; success → `refresh_all()`.

**Tests.** Origin fixture with 3 unpushed commits: `push_up_to(middle)` → remote
branch == middle sha, local HEAD unchanged, newest commit still unpushed. Refusals:
detached HEAD, no upstream, sha not an ancestor (a sha from another branch), diverged
remote (non-fast-forward → GitError from git). UI: `P` gated off on a pushed commit;
flow end-to-end on the middle commit.

**Docs.** CLAUDE.md contract: remote-sync area gains `push_up_to` with its
validations; the "no refspec pushes beyond `--delete`" clause is rewritten to name
the two sanctioned refspec forms (delete, and single-branch `sha:refs/heads/<branch>`
fast-forward). README feature + key.

**Acceptance.** Partial push works; force remains impossible; refusal matrix tested;
suite green.

---

## Step 10 — Force push (with lease)

**Goal.** A deliberately-guarded force push for the current branch — **always**
`--force-with-lease --force-if-includes`, never bare `--force`, behind a
strongly-worded double confirmation (the force-delete-unmerged-branch pattern).

**Files.** `src/grove/git/service.py`, `src/grove/widgets/branch_tree.py`,
`tests/test_sync_ops.py`, CLAUDE.md/README.

**Implementation.**
- **Git layer.** `force_push(self) -> None` — explicit sanctioned mutation:
  - Refuse a detached HEAD and a branch with no upstream.
  - Run `git push --force-with-lease --force-if-includes` (no other args — current
    branch to its upstream only). The lease makes git refuse when the remote moved
    past what our remote-tracking ref last saw; `--force-if-includes` additionally
    refuses when the remote-tracking ref was updated by a background fetch without
    our history integrating it. Document both in the docstring: this can still
    discard remote commits **that we have already seen** — that's the point — but it
    cannot clobber work fetched-but-unreviewed or never-fetched.
- **UI.** Do **not** add a standing footer key. Offer it exactly one way: when
  `_push` (branch_tree.py:654) fails and stderr matches a non-fast-forward
  (`"non-fast-forward"` / `"fetch first"` / `"[rejected]"`), push a first
  `ConfirmModal` explaining the divergence and offering
  `Force push <branch>? This OVERWRITES the remote branch with your local history.`
  On confirm, a second `ConfirmModal`:
  `Really force-push? Commits on <upstream> that are not in your local branch will be discarded for everyone.`
  Only then call `force_push()`. Errors (including a lease refusal) via notify — a
  lease refusal's message should tell the user to fetch (Grove's `f` fetch-prune) and
  re-inspect before trying again.
- **Interaction with history rewrites:** the `_assert_unpushed` refusals on
  amend/squash/undo/rebase stay exactly as they are in this step. Loosening them is a
  separate future decision, not part of this change.

**Tests.** Diverged origin fixture (remote has a commit we don't): plain push fails →
UI offers the two modals → confirm both → remote now equals local (the remote commit
gone). Lease safety: after our last fetch, move the remote again out-of-band →
`force_push` raises (git lease refusal), remote untouched. Cancel paths at both
modals. `force_push` refusals: detached HEAD, no upstream.

**Docs.** This is the largest contract amendment so far: CLAUDE.md's "no force-push"
absolutes become "no force flags **except** the single `force_push` method
(`--force-with-lease --force-if-includes`, current branch only, double-confirmed,
offered only after a rejected plain push)". Update README's safety story to match —
honestly, including what the lease does and doesn't protect.

**Acceptance.** Bare `--force` appears nowhere; force is unreachable except via the
rejected-push flow + two confirmations; lease refusal path tested; suite green.

---

## Step 11 — Conflict resolution

**Goal.** Grow Step 4's report into actual resolution: on a conflict the user may
choose **Resolve** instead of the automatic abort — Grove then exposes per-file
"accept ours / accept theirs / edit in Explorer", mark-resolved, and
continue / abort of the pending operation. Rebase is deliberately last.

Delegate as three tasks: **11a** merge-shaped operations stay-in-conflict + resolve
primitives; **11b** continue/abort UI lifecycle; **11c** rebase.

**Files.** `src/grove/git/service.py`, `src/grove/widgets/conflict_modal.py` (Step 4),
`src/grove/widgets/changes_list.py`, `src/grove/views/changes_view.py`,
`src/grove/app.py`, `tests/test_conflicts.py`, CLAUDE.md/README.

**Implementation — 11a.**
- Add `keep_conflicts: bool = False` keyword to `merge_branch`, `pull`,
  `cherry_pick`, `revert_commit`. With `False` behavior is exactly today's
  (Step 4's abort + `ConflictError`). With `True`, on conflict: collect the `U`
  paths, **skip the abort**, and raise `ConflictError` flagged `pending=True`. The
  repo is now legitimately mid-operation — the first time Grove ever allows that, so
  the contract text must describe the full lifecycle and its exits.
- New sanctioned resolution methods, all restricted to `U` paths validated against
  `status()` (the `track_files` restriction pattern):
  - `resolve_ours(paths)` / `resolve_theirs(paths)` —
    `git checkout --ours|--theirs -- <paths>` then `git add -- <paths>`.
  - `mark_resolved(paths)` — `git add -- <paths>` (after a manual edit).
  These are the sanctioned index writes that a conflicted state requires; they can
  never touch a non-conflicted path.
- Detection reads (through `_run`): `merge_in_progress()` etc. via
  `git rev-parse -q --verify MERGE_HEAD | CHERRY_PICK_HEAD | REVERT_HEAD`
  (`ok_returncodes=(0,1)`).
- **11b — lifecycle.** `merge_continue()` → `git merge --continue --no-edit`;
  `cherry_pick_continue()` / `revert_continue()` → `git cherry-pick|revert --continue`
  (set `GIT_EDITOR=true` via `_exec` env so no editor ever opens);
  `merge_abort()` / `cherry_pick_abort()` / `revert_abort()` as explicit methods.
  UI: Step 4's modal gains a **Resolve** button when the operation supports it →
  re-runs with `keep_conflicts=True`, then switches to Local Changes. There, `U`
  files (already rendered by the status parser) get gated keys: a resolve action
  opening a 3-choice picker (ours / theirs / open in Explorer to edit markers — `o`
  already opens files) and mark-resolved once edited. A persistent banner in
  `ChangesView` while an operation is pending: `Merging <branch> — N conflicts left`
  with `Continue` (gated on zero `U` paths; `ConfirmModal`) and `Abort`
  (`ConfirmModal`). The auto-refresh poll keeps the banner honest via the detection
  reads (cheap `rev-parse` on worktree changes). Commit of ordinary files is refused
  while conflicts remain (`commit_changes` already refuses `U` paths — extend the
  refusal to any commit while `MERGE_HEAD` exists, since that commit would conclude
  the merge with a wrong message/parents).
- **11c — rebase** (only after 11a/11b soak): `rebase_branch(keep_conflicts=True)`,
  `rebase_continue()` / `rebase_abort()`, banner shows the stopped commit
  (`rebase-merge/` state files are read via `git status --porcelain=v2` which already
  reports it, or `rev-parse --git-path`). Same per-file resolution primitives apply.
  The unpushed-run validation stays: a rebase that would rewrite pushed commits is
  refused before it starts, exactly as today.

**Tests.** For each op: conflict → Resolve → `status()` shows `U`; `resolve_ours`
picks our content, file leaves `U`; `continue` completes with the right tree and
message; `abort` restores the pre-op state bit-for-bit (compare `rev-parse HEAD` +
clean status). Refusals: resolve methods on non-`U` paths; `merge_continue` with
conflicts remaining (git refuses — assert the error surfaces); ordinary commit
blocked mid-merge. UI: end-to-end merge-conflict → resolve ours → continue.

**Docs.** The largest CLAUDE.md rewrite of the plan: the "aborted outright / never
left mid-sequence" sentences are replaced by the full pending-operation lifecycle,
its sanctioned methods, and the guarantee that resolution writes are restricted to
conflicted paths. README gains a "Resolving conflicts" section.

**Acceptance.** Default behavior (no Resolve chosen) is byte-identical to Step 4;
every pending state has exactly two exits (continue, abort) and both are tested;
suite green.

---

## Step 12 — Full staging parity (opt-in staging mode)

**Goal.** JetBrains' Git Staging Area equivalent: an explicit, opt-in mode where
Local Changes splits into **Staged** / **Unstaged** / **Untracked** sections and the
user manipulates the real index — stage/unstage files and hunks — with commit taking
the staged set. Off by default; the classic mark-based mode remains the default and
is unchanged.

Delegate as: **12a** git-layer staging methods, **12b** the two-section UI + commit
path, **12c** hunk-level stage/unstage (reuses Step 6's `hunk_patch`).

**Files.** `src/grove/git/service.py`, `src/grove/git/status.py` (expose the
index/worktree split), `src/grove/config.py` (`staging_mode: bool = False`),
`src/grove/widgets/changes_list.py`, `src/grove/views/changes_view.py`,
`src/grove/widgets/commit_panel.py`, `tests/test_staging.py`, CLAUDE.md/README.

**Implementation.**
- **Status split (read).** `parse_status` currently collapses the porcelain-v2 XY
  pair via `_combined` (status.py:8). Add a richer parse (keep the existing one for
  all current callers) that preserves both sides, so the UI can place a file in
  Staged (index side ≠ `.`), Unstaged (worktree side ≠ `.`), or both.
- **12a — sanctioned staging methods** (each explicit + documented; all validated
  against `status()`):
  - `stage_files(paths)` — `git add -- <paths>` for any changed/untracked path
    (this deliberately supersedes `track_files`' untracked-only restriction **in
    staging mode only**; `track_files` itself is untouched for classic mode).
  - `unstage_files(paths)` — `git restore --staged -- <paths>` for any staged path
    (supersedes `untrack_files`' `A`-only restriction the same way).
  - `stage_hunk(path, hunk_indices)` — raw diff of the **unstaged** side
    (`git diff -- <path>`), `hunk_patch`, `git apply --cached <patch>` against the
    **real** index (this mode's entire point).
  - `unstage_hunk(path, hunk_indices)` — staged-side diff (`git diff --cached`),
    `git apply --cached --reverse <patch>`.
  - `commit_staged(message)` — plain `git commit --message <msg>` (no `--only`, no
    pathspec): commits exactly the index. Refuse empty message and an index equal to
    HEAD.
  None of these touch the working tree; a failed `apply --cached` leaves the index
  as it was (git applies atomically per invocation).
- **12b — UI.** Gate everything on `config.staging_mode` (config-file flag first,
  like `nerd_font_icons`; a settings checkbox can come later). In staging mode
  `ChangesListPanel` renders the three sections; `space` becomes stage/unstage-toggle
  for the file under the cursor (the mark model is not used in this mode — the index
  *is* the mark), section headers stage/unstage all; the commit panel's Commit runs
  `commit_staged` and is gated on a non-empty staged section. The `t`/`u`/`i`/`x`/`z`
  per-file keys keep their meanings where they still apply; `check_action` gates per
  section. Classic mode renders and behaves byte-identically to today.
- **12c — hunks.** In staging mode the diff panel's `space` (Step 6's binding)
  stages/unstages the current hunk immediately via `stage_hunk`/`unstage_hunk`
  (JetBrains-style instant index update), replacing Step 6's deferred-marks flow —
  which remains the classic-mode behavior, still commit-time and temp-index only.
- **Interaction warnings to encode in code + docs:** `commit_changes`'
  best-effort-unstage fallback and `rollback_files`' `--staged --worktree` restore
  already manipulate index state for their paths — audit each classic-mode method's
  docstring against a user who flips the flag with a dirty index; on flipping to
  classic mode with a non-empty index, show a one-time notification that Grove will
  read status as combined again.

**Tests.** Stage/unstage file and hunk round-trips asserting `git diff --cached`
contents exactly; `commit_staged` commits the index and only the index (unstaged
edits survive); refusals (empty index, empty message); UI section placement for a
file modified in both index and worktree; classic-mode snapshot test proving zero
behavioral drift with the flag off.

**Docs.** Full rewrite of the "no general staging" contract language: staging mode is
now a sanctioned, opt-in index-manipulation surface with an enumerated method set;
classic mode keeps the old guarantees verbatim. README gains a "Staging mode"
section with the config key.

**Acceptance.** Flag off → provably unchanged behavior; flag on → full
stage/unstage/commit-staged parity incl. hunks; suite green.

---

## Delegation checklist (per step)

When handing a step to the implementation agent, give it:

1. This file's **Global rules** section, verbatim.
2. The step's section, verbatim.
3. The instruction to read `CLAUDE.md` in full before writing code, and to update
   `CLAUDE.md` + `README.md` in the same change when the step says so.
4. The instruction to run `uv run pytest` and `uv run ruff check src tests` and
   report the real output.
5. One step per branch/PR; no drive-by refactors outside the step's file list.
