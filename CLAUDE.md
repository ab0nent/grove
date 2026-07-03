# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Grove is a JetBrains-style Git tool window for the terminal, built with Textual (Python 3.12+, managed with uv). It is a personal side project.

When a change adds, removes, or alters user-visible behavior (features, keys, layout) or architecture, update README.md and this file in the same change — don't let them drift.

**Grove is read-only by design, with sanctioned exceptions in four areas: branch checkout, the stash lifecycle, per-file housekeeping of local changes (add to VCS / untrack / delete untracked / rollback), and committing local changes.** It must never otherwise mutate a repository, index, or working tree — no general staging (index manipulation), pushing, rebasing, or similar features will be added. This is enforced structurally: every git call goes through `GitService._run` (`src/grove/git/service.py`), which raises `ReadOnlyViolation` for any subcommand not on the `READONLY_COMMANDS` allowlist (with extra guards for `branch` and `stash`, which have mutating forms). Each sanctioned mutation bypasses the allowlist via `_exec` in its own explicit, documented method: `switch_branch` (plain `git switch`, no force flags), `stash_push`, `stash_apply` (apply or pop), `stash_restore_files` (per-file unstash via `git restore --source`, which refuses paths with uncommitted changes since git would clobber them silently), `stash_drop` (delete a stash — git can't refuse this one, so the UI requires confirmation via `ConfirmModal` before calling it), `track_files` (`git add` restricted to currently-untracked paths — it validates against `status` and refuses anything git already tracks, so it can never stage edits to known files), `untrack_files` (`git restore --staged` restricted to newly-added `A` paths — the inverse of `track_files`; files stay on disk), `delete_files` (delete untracked files from disk — restricted to `?` paths so tracked content is safe; destructive, so the UI confirms via `ConfirmModal`), `rollback_files` (`git restore --source=HEAD --staged --worktree` restricted to `M`/`D`/`T`/`R` paths — discards uncommitted changes, so the UI confirms via `ConfirmModal`; a rename is fully reverted: original restored, renamed copy removed), and `commit_changes` (`git commit --only` with an explicit pathspec and a required `--message` — it validates every path against `status`, refuses conflicted `U` paths and empty messages, and `git add`s untracked paths first, best-effort unstaging them again if the commit then fails; the explicit file list means Grove still has no general staging area, and a commit creates history without destroying anything, so the message prompt in `CommitModal` is the only confirmation; in the UI, untracked `?` files are committed only when explicitly space-marked — the no-marks commit-everything fallback skips them). Each one either lets git refuse rather than force, or — where git has nothing to refuse (`stash_drop`, `delete_files`, `rollback_files`) — requires UI confirmation. Never add mutating subcommands to `READONLY_COMMANDS` or widen `_run`; any future sanctioned mutation must be its own explicit, documented method like these.

## Commands

```sh
uv sync                                  # install deps
uv run grove [path-to-repo]              # run the app (defaults to cwd)
uv run pytest                            # run all tests
uv run pytest tests/test_graph.py        # run one test file
uv run pytest tests/test_app.py -k name  # run one test by name
uv run ruff check src tests             # lint (line-length 100)
```

## Architecture

Two layers with a hard boundary:

- `src/grove/git/` — pure git layer: **no Textual imports allowed**. Contains `GitService` (async subprocess wrapper around the git CLI — never libgit2/bindings), parsers (`log.py`, `refs.py`, `status.py`, `stash.py`, `blame.py`), dataclass models (`models.py`), and the lane-graph algorithm (`graph.py`).
- `src/grove/widgets/` and `src/grove/views/` — the Textual UI. `views/` are the three tab panes (Local Changes / Log / Stash); `widgets/` are panels, modals, the shared diff renderer (`diff_render.py`, used by both the diff panel and modal diff screens), and `GroveFooter` (`footer.py`) — the Footer subclass used by the app and every modal, which pushes the tab-switch keys (`1`/`2`/`3`) and the quit key to the right edge of the footer, next to the command-palette key. There is no manual refresh key — auto-refresh covers it (`GroveApp.refresh_all` remains as the internal reload-everything called after checkout). There are no copy-to-clipboard actions anywhere; don't add `y`-style copy bindings back.

`GroveApp` (`src/grove/app.py`) wires it together: tabs (Local Changes is the startup tab — `on_mount` calls `action_show_tab` so its file list gets focus, and `CommitGraphPanel` must not grab focus on load or the hidden Log pane would flip the active tab), global bindings, CSS, and auto-refresh — a 3-second poll calls `GitService.fingerprint()` (HEAD+refs vs status+stashes) and reloads only the panes whose fingerprint changed, preserving cursor/expansion state. The Changes pane also reloads on repo-state changes (not just worktree changes) because the Local Changes tab shows the current branch in the diff panel's bottom-right border subtitle (`on <branch>`), which must track external checkouts even when status is unchanged.

The commit graph is chunk-loaded (300 commits per `git log` call, `--topo-order`); `GraphBuilder` keeps lane state across chunks so the graph stays continuous during infinite scroll.

## Testing

Tests are headless: git-layer tests build throwaway repos via the `repo` fixture in `tests/conftest.py` (the fixture's `git()` helper may mutate — it sets up test repos, it doesn't go through `GitService`); UI tests drive `GroveApp` end-to-end with Textual's test pilot (`app.run_test()`), polling for async population rather than asserting immediately.

## Textual gotchas (learned the hard way)

- Never name a widget method `_render` — it overrides `Widget._render()` and breaks painting with a TypeError.
- Setting `TabbedContent.active` programmatically gets reverted by `TabPane.Focused` if a widget in the old (now hidden) pane keeps focus — move focus into the target pane in the same action (see `GroveApp.action_show_tab`).
- Panel key bindings only fire when focus is inside that panel — never `focus()` another widget as a side effect of selection.
- Modal screens must embed their own `Footer`; the app footer is covered while a modal is open, so keys become undiscoverable otherwise.
- Overriding a private event handler (e.g. `_on_click`) does NOT replace the base class's: Textual dispatches the handler of every class in the MRO. To suppress the base behavior, call `event.prevent_default()` inside the override (see `FilesTable._on_click`).
