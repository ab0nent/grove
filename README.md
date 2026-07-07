# Grove

A JetBrains-style Git tool window for the terminal, built with
[Textual](https://textual.textualize.io/): a three-pane Log view, Local Changes
with committing and stashing, branch management and remote sync, history
editing, real shell sessions, a file explorer with an auto-saving editor, and
optional local-AI assist — with built-in Zinc Dark, Zinc Light, Dracula, Super Dark, and Material (the default) themes.

**Every git write Grove makes is one of a fixed, guarded set of operations in
six areas: branch management
(checkout / create / delete — locally or, for a remote branch, on the remote
itself / rename / rebase the current branch onto another /
merge a branch into the current one), the
stash, per-file housekeeping of local changes (add to VCS / untrack / add to
.gitignore / delete untracked / rollback), committing local changes, history
editing on the current
branch (cherry-pick / revert / undo last commit / edit message / change date /
squash), and remote sync of the current branch with its upstream (pull / push /
push up to here / force push / fetch–prune). Everything outside those areas is strictly read-only:**
Grove never
otherwise touches your repository, index, or working tree. The git layer enforces this
with a subcommand allowlist (`ReadOnlyViolation` is raised on any attempt to run a
mutating command), so the guarantee is structural, not a convention. Each sanctioned
mutation is its own dedicated method (`switch_branch`, `create_branch`,
`delete_branch`, `delete_remote_branch`, `rename_branch`, `rebase_branch`, `merge_branch`, `stash_push`, `stash_apply`,
`stash_restore_files`, `stash_drop`, `track_files`, `untrack_files`, `ignore_files`,
`delete_files`,
`rollback_files`, `commit_changes`, `commit_hunks`, `cherry_pick`, `revert_commit`, `undo_commit`,
`amend_message`, `amend_date`, `squash_commits`, `pull`, `push`, `push_up_to`, `force_push`, `fetch_prune`) that runs plain git
with no force
flags — with the single, deliberate exception of `force_push` (below) — so git
itself refuses to clobber conflicting uncommitted changes; every method is also
restricted to the file statuses it applies to (add-to-VCS, for example, refuses paths
git already tracks, so it can never stage edits to known files; deletion refuses
tracked paths; commit refuses conflicted paths and empty messages, and always commits
an explicit list of files via `git commit --only`, so there is still no general
staging area). History rewrites are confined to unpushed commits of the
current branch: undo/reword/redate work on HEAD only, squash on the contiguous run
ending at HEAD, rebase replays the current branch's unpushed run onto the chosen
branch, and all of them refuse commits that are already on a remote branch
(pushing is always a plain push — never force — so Grove could not reconcile the
divergence); undo and squash refuse merge commits
too. A conflicting
cherry-pick, revert, rebase, merge, or pull is aborted outright, so the repo is never
left mid-sequence — and Grove then shows a read-only report naming the conflicting
files and the exact terminal commands to redo the operation by hand. Pushing likewise never forces: git refuses a non-fast-forward, so
remote history can't be rewritten from Grove. The one push that removes anything is
`delete_remote_branch` (`git push <remote> --delete <branch>`), which can only ever
delete a single branch whose remote-tracking ref exists — never overwrite or publish.
"Push up to here" (`push_up_to`, `git push <remote> <sha>:refs/heads/<branch>`) is the
only other refspec push: it fast-forwards the branch's own upstream to a commit the
branch already contains (validated with `merge-base`), still with no force flags.
The **one** operation that ever forces is `force_push`, and it is deliberately
guarded: always `git push --force-with-lease --force-if-includes` of the current
branch to its own upstream (never a bare `--force`), it is offered in exactly one
place — after a plain push is rejected as a non-fast-forward — behind a
strongly-worded double confirmation. The lease means git still refuses to
overwrite commits that were published to the upstream since your last fetch (and
`--force-if-includes` closes the gap where a background fetch pulled them in
without your history integrating them), so a lease refusal tells you to fetch
(`f`) and re-inspect rather than clobber someone else's work; the history-rewrite
refusals (amend/squash/undo/rebase on already-pushed commits) are unchanged by it.
The operations git has nothing (or nothing complete) to refuse for — stash
deletion, deleting untracked files, rolling back changes, undoing a commit,
force-deleting an unmerged branch, deleting a remote branch, rebasing, merging,
cherry-picking, reverting, pulling, pushing, force-pushing, and fetch–prune (which only refreshes
remote-tracking refs) —
require confirmation
in the UI (selective unstash adds its
own guard, since `git restore` would overwrite silently); edit message, change date,
squash, new branch, and rename use their input modal as the confirmation.

Three-pane Log view modeled on the IDE's Git panel: a branches tree (Local / Remote / Tags,
grouped by `/` prefixes, filterable, with the current branch surfaced on the HEAD leaf),
a colored commit-lane graph with ref labels and
infinite scroll, and a commit details pane with a JetBrains-style collapsed file tree.
Every date — graph, details, stashes, blame — is shown in the commit author's
timezone (JetBrains-style), not converted to yours.
A Local Changes tab shows uncommitted files with a unified diff viewer; the
checked-out branch is shown in the tab's bottom-right corner (e.g. `on main`),
tracking checkouts made outside Grove too. An optional AI tab connects Grove to a
local [Ollama](https://ollama.com/) model to draft commit messages, summarize commits
and working-tree changes, and suggest branch names (see AI assist below).

## Run

Grove drives the `git` CLI, so git must be installed and on `PATH`; it exits
with a clear message at startup if git is missing or the path is not a repository.

Dependencies are managed with [uv](https://docs.astral.sh/uv/). Install it first
if you don't have it:

```sh
brew install uv                # macOS (Homebrew)
# or: curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then run Grove (uv installs the dependencies on first run):

```sh
uv run grove [path-to-repo]   # defaults to the current directory
uv run grove --version        # print the version (--help lists the options)
```

### Recommended font

Grove is a terminal UI, so the app cannot set its own font at runtime; the
terminal emulator controls text rendering. For the intended JetBrains-style
look, install JetBrains Mono and select it in your terminal profile:

```sh
brew install --cask font-jetbrains-mono
```

Then choose `JetBrains Mono` in Terminal, iTerm2, Ghostty, WezTerm, or the
JetBrains IDE terminal settings before running `uv run grove`.

If you plan to enable the Explorer's `nerd_font_icons` setting (see
[Explorer](#explorer)), install the Nerd Font-patched variant instead — same
typeface, plus the icon glyphs:

```sh
brew install --cask font-jetbrains-mono-nerd-font
```

## Build a standalone binary

`grove.spec` builds a single self-contained executable with
[PyInstaller](https://pyinstaller.org/) — no Python needed on the target
machine, only git:

```sh
uv sync                        # installs pyinstaller (dev dependency)
uv run pyinstaller grove.spec  # → dist/grove
```

An alternative [Nuitka](https://nuitka.net/) build compiles the app to C
instead of bundling the interpreter; its options live as `# nuitka-project:`
comments in `src/grove/__main__.py` (the `grove.spec` equivalent):

```sh
uv run python -m nuitka src/grove/__main__.py  # → build/nuitka/grove-nuitka
```

Both produce equivalent binaries; PyInstaller builds in seconds while Nuitka
takes minutes (compiling C), so PyInstaller is the everyday choice. Either
binary is platform-specific (build on the OS/arch you'll run it on) and
self-extracts on launch, so startup takes a moment longer than `uv run grove`.

The app opens on the Log tab. Keys: `1`/`2`/`3`/`4`/`5`/`6` switch tabs (Local Changes /
Log / Explorer / Terminal / Stash / AI — each tab label carries its number,
JetBrains tool-window style, highlighted in the same color as the footer's
hotkeys, so the keys stay off the footer — every control,
footer keys and buttons and inputs alike, shows a hover
tooltip describing what it does), arrows to navigate, `/` search, `h` file history,
`s` toggle unified/side-by-side diff (with the diff focused; on the file list it stashes),
`n`/`p` jump to the next/previous hunk in any diff view (the Local Changes
panel and the modal diff screens alike — JetBrains' next/previous change),
`a` toggle blame annotations (per-line date,
author, and commit — JetBrains "Annotate"), `?` a help overlay listing every key
that works right now (grouped by panel, respecting the same gates the footer
does — the one place the footer-hidden keys are spelled out), `q` quit (shown on
the right side of the footer; there is no manual refresh key — refresh is
automatic, see below), `ctrl+shift+l` cycles Zinc Dark, Zinc Light, Dracula, Super Dark, and Material and saves the
choice (off the footer too; it's in the command palette). Grove's actions also
appear in Textual's command palette (`ctrl+p`): jump to any tab, cycle the
theme, open help, and quit (routed through the same confirmation prompt, never
an unconfirmed quit). The footer shows only
the keys that would currently do something — everywhere, actions follow the
selected element: on the Local Changes file list they follow the highlighted
file and the marks, so e.g. *Add to VCS* / *Ignore* / *Delete* appear only when
an untracked file is targeted, *Untrack* only for a newly added one, *Rollback*
only for tracked changes, and *Annotate* never for a file with no blame to
show (with no changes at all, the diff/annotate/summarize keys disappear
entirely) — and on a changelist header row the file keys give way to the
changelist keys (*Rename*/*Delete*/*Set active*/*Move to list*); on the branch
tree *Rename* offers itself for local branches only,
*Delete* for local non-current and remote branches,
*Checkout* for any branch that isn't checked out (never tags),
*Rebase*/*Merge* never for tags or the current branch; in the commit graph *Undo*/*Edit
msg*/*Date* appear only with the HEAD commit selected, *Cherry-pick*/*Revert*
never on a merge, *Squash* only when the selected run actually ends at
HEAD, and *Push up to here* only on an unpushed commit of a branch that has an
upstream; the Stash keys hide with no stash selected. While you type in a search or
filter field or the commit message editor, the letter keys are text, so the
footer drops them too.
Quitting always asks for confirmation first: `q`, `Escape` (when nothing
more local consumes it — modals, the commit editor, and the search/filter inputs
use Escape to dismiss or clear themselves first), and the `✕ quit` control in the
top-right corner all open the same stay-or-exit prompt (`Enter` exits, `Esc` stays).
Resting the cursor on a branch (or clicking it) filters the log to that ref;
selecting a commit shows its changed files and metadata; double-click (or `d`) on a file in any files pane
(Commit Details, Stash, History, Compare) opens the matching diff in a modal — close
it with `Esc`, `q`, or the `✕ close` control. In Local Changes, selecting a file shows its diff vs HEAD.
On the Local Changes file list and the Commit Details file tree, `o` opens the
selected file — as it is on disk now — in the Explorer tab's editor (a file no
longer in the working tree, e.g. a deleted change, is refused with a notice).

Grove auto-refreshes: every few seconds it fingerprints HEAD, refs, and the working
tree, and reloads only the panes whose data actually changed — cursor positions and
expanded branch folders are preserved, so external commits show up without any
interaction. While your focus is inside a Terminal shell the poll pauses (no git
pane is on screen, and the fingerprint walks the whole working tree); the first
tick after you leave the shell catches up.

The same poll drives ambient status badges, so you can read repo state without
switching tabs: the Local Changes tab label carries the uncommitted-file count
(`1 Local Changes (3)`), the Stash tab label the stash count (`5 Stash (2)`) —
both omitted when zero — and a dimmed strip beside the `✕ quit` corner shows the
current branch and how far it is ahead (`↑`) or behind (`↓`) its upstream
(`main ↑2 ↓1`), or `detached` on a detached HEAD. The counts come free with the
fingerprint the poll already fetches; only the ahead/behind reads one extra cheap
`rev-list` when the branch or HEAD moves.

Search accepts free text (case-insensitive subject match), a commit hash (6–40 hex
chars), `author:name`, or `code:string` — pickaxe search (`git log -S`) for the
commits that introduced or removed a string. The filter applies as you type
(debounced); Enter applies it immediately and moves focus to the results, Escape
clears it.

Branch management in the tree: `Enter` (or a double click) on a local branch checks
it out (`git switch` — fails safely if uncommitted changes conflict), and on a
remote branch checks out its local counterpart, creating it as a tracking branch
when it doesn't exist yet (`git switch --guess`, JetBrains-style — an existing
local of that name is checked out as-is, and a name that exists on several
remotes is refused as ambiguous; tags are not checkout-able; moving the cursor
only previews a ref's history, never checks anything out); `n` creates a branch from the selected ref (or from HEAD
when the HEAD row is selected) and checks it out, prompting for a name; `m` renames
a local branch (the prompt is prefilled with the old name); `x` deletes the selected
branch after a confirmation prompt — a local branch locally (`git branch -d`; when
the branch is not fully merged, a second confirmation offers force-delete, and the
checked-out branch is refused; if a tracked remote branch still exists, a follow-up
prompt offers to delete it too, JetBrains-style), a remote branch on the remote
itself (`git push <remote> --delete <branch>` — it removes the branch for everyone
using that remote and can't be undone from Grove, so the prompt says so; there is
still no force push, and this is the only push that can ever remove anything);
`r` rebases the current branch onto the selected local or remote branch
after a confirmation prompt (refused if any commit that would be rewritten is
already on a remote; a conflicting rebase is aborted outright rather than leaving
the repo mid-rebase, then reported); `shift+m` merges the selected local or remote branch into the
current branch after a confirmation prompt (`git merge --no-edit` — fast-forwards
when possible; a conflicting merge is aborted outright rather than leaving the repo
mid-merge, then reported);
`u` pulls the current branch from its upstream after a confirmation prompt
(`git pull --no-rebase` — fetch plus merge, whatever `pull.rebase` says, so a
conflicting pull is aborted outright like a merge, then reported); `p` pushes the current branch to
its upstream after a JetBrains-style Outgoing preview — a modal listing the commits
about to be pushed (`@{u}..HEAD`), each commit's changed files, and per-file diffs
(`enter`/`d` on a file), with the branch behind its upstream warned (git would refuse
the resulting non-fast-forward); the preview *is* the confirmation, so `p` there
pushes (plain `git push` — git refuses a non-fast-forward). If the push is rejected
because the branch has diverged, Grove offers a leased force-push
(`git push --force-with-lease --force-if-includes`, never a bare `--force`) behind a
strongly-worded double confirmation; the lease still refuses to overwrite commits
published to the upstream since your last fetch, so on a lease refusal you fetch
(`f`) and re-inspect rather than clobber. When the branch has no upstream yet, the preview is skipped for the
original plain confirmation, whose second confirmation offers to publish it as
`origin/<branch>`. `f` fetches from
origin and prunes deleted remote branches after a confirmation prompt (plain
`git fetch --prune` — it only refreshes remote-tracking refs, never touching your
working tree, index, or local branches, so remotely-deleted branches disappear from
the tree on the next auto-refresh).
The log follows a rename when it was filtered on the old name; if the
branch the log is filtered on disappears (renamed or deleted, in Grove or outside),
the log falls back to HEAD instead of erroring.

In Local Changes, files carry JetBrains-style marks: tracked changes are marked by
default, untracked files are not, and `space` toggles a mark (explicit unmarks
survive refreshes). Per-file housekeeping actions work on the marked files if
any are marked, otherwise the file under the cursor — and each action only touches
files with the status it applies to: `t` adds untracked files to version control
(`git add`, JetBrains "Add to VCS"); `u` untracks newly-added files again
(`git restore --staged` — the file stays on disk and goes back to untracked);
`i` adds untracked files to the repo's root `.gitignore` (each entry is anchored
to the repo root and glob-escaped, so it matches exactly that file; the
`.gitignore` edit itself shows up as a normal local change you can review or
roll back, so there is no confirmation prompt);
`x` deletes untracked files from disk after a confirmation prompt; `z` rolls back
uncommitted changes to tracked files (`git restore` to HEAD, JetBrains "Rollback")
after a confirmation prompt — a rename is fully reverted (original restored, renamed
copy removed). Tracked content is never deleted, and files git already tracks can't
be re-added.

Changelists (JetBrains-style named work buckets) group the changed files, and are
**pure Grove state** — assigning a file to a bucket never runs a git command, so
`git status` is byte-identical before and after. `n` creates a new changelist, `v`
moves the selected file into another one (a small picker, with "New changelist…"
to create-and-move in one step). Once there is more than one bucket, each shows as
a header row above its (indented) files — a `▾` chevron marks it as a container,
with a `marked/total` count and an `(active)` tag, so headers can't be mistaken for
files (which keep the `●`/`◐` mark); on a header,
`enter` makes that bucket active — only changes that appear *afterwards* fall into
it; existing files stay in the bucket they are already shown in (switching active
never sweeps files around), `m` renames it,
`x` deletes it (its files fall back to the active bucket — nothing on disk is
touched), and `space` marks or unmarks the whole group at once. With more than one
changelist the headers stay visible even when there are no changes, so you can still
see and manage your changelists; with a single changelist there are no headers — the
file list looks exactly as before, and empty when the tree is clean. Marks
stay the commit mechanism: a changelist only groups and lets you mark a bucket in
one keystroke; the commit still takes exactly the marked files. Assignments persist
per repo in a small state file under `$XDG_CONFIG_HOME/grove/state/` (never inside
the repo), and a file that leaves the working tree drops its bucket membership.

Commit: whenever there are changes, a commit section appears below the file list —
a message editor with Commit and Commit and Push buttons (and a Generate button
that drafts the message with AI when AI is enabled; `ctrl+g` does the same). A
legend between the file list and the editor explains the status colors (modified /
added / deleted / renamed / typechange / untracked / conflict) and the marks: `●` a
whole file, `◐` only some of its hunks (marked files go into the commit or stash;
unmarked files are skipped). `c` jumps into the editor, `ctrl+s`
commits, `escape` returns to the file list. The commit takes exactly the marked
files — since tracked changes are marked by default, that is "everything except
untracked" until you adjust the marks; untracked files are committed only when
explicitly marked (added and committed in one step), and with nothing marked the
commit refuses. Only the chosen files end up in the commit (`git commit --only`);
conflicted files are refused. The new commit shows up in the Log tab immediately.
Commit and Push runs the same commit, then the usual push confirmation prompt.

Hunk-level commit (JetBrains' partial commit): in the diff panel, `space` marks or
unmarks the hunk at the top of the view for a tracked file — a whole-file `●`
starts with every hunk marked, and unmarking some turns the file `◐` (only those
hunks will be committed); unmarking every hunk drops the file from the commit,
marking every hunk again makes it whole. Committing a `◐` file commits just its
marked hunks and leaves the rest as an ongoing working-tree change. This never
opens the real index or introduces a staging area: the partial tree is built in a
throwaway temp index for that one commit only (see the write contract below). If
the file changed since the hunks were marked, the commit refuses cleanly and asks
you to re-select.

Commit checks (optional pre-commit gate): you can configure a list of shell
commands to run before Grove commits — e.g. a test run and a linter. Add a
`commit_checks` array to the repo's state file
(`$XDG_CONFIG_HOME/grove/state/<hash>.json`, the same file changelists persist
in — there is no settings UI for it, like the Explorer's `nerd_font_icons`):

```json
{ "commit_checks": ["uv run pytest -q", "uv run ruff check"] }
```

When you commit (or Commit and Push), each command runs in turn in the repo root
— they are **your own commands, run exactly like the Terminal tab's shell, never
through Grove's git layer**. A modal shows each check's ✓/✗; if they all pass it
closes and the commit proceeds automatically. If any fails, the modal stays open
with the failing command's output and two choices: *Commit anyway* (enter) to
commit despite the failure, or *Cancel* (escape) to abandon the commit (which
also kills a still-running check). With no `commit_checks` configured, commits are
unaffected.

Stash: in Local Changes, `s` stashes the marked files (or everything, untracked
included, if none are marked) after prompting for an optional message (with AI
enabled, `ctrl+g` in the prompt drafts one from the diff, see AI assist) — with the
default marks that means tracked changes; mark untracked files to sweep them in. In the Stash tab, `u` on the stash list applies the
stash (keeping it), `p` pops it (apply + drop), and `x` deletes it after a
confirmation prompt (the stashed changes are discarded); `space` marks files in the
files pane (jumping focus there if needed) and `u` then restores just the marked
files from the stash into the working tree (the stash entry is untouched, and
files with uncommitted local changes are refused rather than overwritten).
Files that were untracked when the stash was made are listed too, marked `?`
(git stores them on a separate parent commit); their diff shows the whole file
as added.

History editing: in the Log tab's commit graph, `n` creates a branch at the selected
commit and checks it out (JetBrains' "New Branch from here…" — the same name prompt
and `git switch --create` as the branch tree's `n`), `p` cherry-picks the selected commit
onto the current branch and `r` reverts it with a new inverse commit (both ask for
confirmation first and refuse merge commits; a conflicting pick/revert is aborted
rather than leaving the repo mid-sequence, then reported). The remaining keys rewrite history and therefore only work on unpushed
commits of the current branch: `z` undoes the HEAD commit after a confirmation prompt
(its changes return to Local Changes as uncommitted edits — nothing is lost), `e`
edits the HEAD commit's message in a multi-line editor (`ctrl+s` saves), `t` changes
the HEAD commit's date and time (author and committer dates both, interpreted in the
commit's own timezone — confirming the prefilled value keeps the same instant), and `s` squashes
the commits from HEAD down to the selected one into a single commit, prompting for a
message prefilled with the combined messages (the working tree and index are
untouched; the squash keeps HEAD's author). Commits that are already on a remote
branch are refused.

`shift+p` on any unpushed commit pushes the current branch's commits *up to and
including* that one to its upstream (JetBrains' "Push up to here") — the same
Outgoing preview as a full push, scoped to `@{u}..<commit>`, is the confirmation.
It is a plain push with no force flags: git refuses a non-fast-forward exactly
like a normal push, and it can only ever fast-forward the branch's own upstream
to a commit the branch already contains. The key is offered only on a commit that
is not yet on the upstream (and never on a detached HEAD or a branch with no
upstream).

Press `d` on a branch or tag in the tree to compare it with HEAD: a modal shows the
commits that exist only on that ref and the only-in-HEAD count. The files pane
follows the highlighted commit; press `f` to switch it to all files that differ
across the whole range (merge-base `A...B` semantics, like a PR view). Enter on a
file opens the matching diff — the commit's diff or the range diff.

## Terminal

`4` opens the Terminal tab: real shell sessions (your `$SHELL`, started in the
repository root) in subtabs, like the IDE's terminal tool window. Opening the
tab with no sessions running starts one. While the shell is focused, every key
belongs to the shell — `1`–`6`, `q`, and friends are typed into it, not handled
by Grove (the footer reflects that) — except two: `ctrl+t` opens another
session, and `ctrl+o` jumps out to the session tab strip, where the usual keys
work again: `n` new session, `m` rename, `x` close (after a confirmation — it
terminates the shell and anything still running in it), `Enter` back into the
shell, and arrows to switch between sessions. A session closes its own tab when
its shell exits (`exit` or `ctrl+d`). Anything you run in a session is your own
shell command — it does not go through Grove's git layer or its read-only
guarantee, exactly as in any terminal outside Grove; repository changes you
make there show up in the other tabs via auto-refresh within a few seconds.
Quitting Grove terminates all sessions (after the usual quit confirmation —
which now also covers `ctrl+q`).

## Explorer

`3` opens the Explorer tab: the project's work tree as a file tree on the left
(the `.git` directory is hidden) and editor subtabs on the right, like an
IDE's editor tabs. A single click in the tree only selects — nothing opens.
`Enter` on a file or a double click opens it in its own subtab (an
already-open file just activates its subtab, never a duplicate) and steps
into the editor to start editing. While
editing, printable keys type into the file (so the tab and quit keys are just
characters, exactly like the commit-message editor). Edits save themselves a
moment after you stop typing (a `●` appears on the subtab and a `● modified`
badge in the border during the brief in-between state), and any pending save
is flushed when you leave the editor with `Escape` (focus returns to the
tree, the file stays open), close a subtab, or quit — so nothing is ever
silently dropped, and closing subtabs never needs a confirmation. `ctrl+s`
still saves immediately, though auto-save makes it redundant (it's kept for
muscle memory and stays off the footer). The tree and the editor both carry
JetBrains-style VCS markers: file names in the tree are tinted with the same
colors as the Local Changes legend (modified, added, renamed, untracked, …),
and a one-cell gutter beside the code marks each changed line — a green bar
for added lines, an accent-colored bar for modified ones, and a red edge
marker where lines were deleted. The markers compare the file on disk with
HEAD, so they refresh with each auto-save and clear when you commit or roll
back; an untracked file simply shows none. The buffer itself follows the
worktree the same way: when the file changes on disk under a clean buffer —
you roll it back in Local Changes, check out another branch, or edit it
outside Grove — the open editor reloads it in place, keeping your cursor and
scroll position; a buffer with an unsaved edit is never clobbered (your
pending edit wins, and auto-save writes it back). `ctrl+b` toggles per-line git blame
annotations beside the code — date, author, and commit, JetBrains'
Annotate, same as `a` on the diff panels (any pending edit is saved first,
and the gutter refreshes after each auto-save so it keeps lining up with
the buffer; lines not committed yet are marked as such, and an untracked
file has no history to annotate, so the toggle refuses with a
notification). For markdown files, `ctrl+r` cycles the view between the
text editor, editor and rendered preview side by side, and preview alone —
the same three layouts as JetBrains' markdown editor control (the key only
appears on markdown files; the current layout shows in the panel border).
The preview re-renders a moment after you stop typing, riding the
auto-save, and its links work: web links open in the browser, links to
files in the repository open in their own subtab, and anchors scroll the
preview. Closing: `ctrl+w` closes the current
subtab from inside the editor; from the subtab strip (click it, or arrow
along it to preview open files) `x` closes the selected subtab, `shift+x`
closes all, `l` locates the active file — selects it in the project tree,
expanding folders as needed, like the IDE's Select Opened File — and `Enter`
steps into the editor; the `⌖ locate` / `✕ close` / `✕✕ close all` controls
above the strip do the same with the mouse, and every subtab also carries
its own `✕` — click it to close exactly that file, IDE-style, without
switching away from the tab you are on. The editor shows
line numbers, syntax-highlights common languages by file extension, and
preserves the file's newline style; binary, non-UTF-8, and very large files
are refused with a notification.

Tree icons follow the file type — 🐍 Python, 📝 Markdown, 🔧 config files,
🙈 git files, 📖 READMEs, and so on — and a provably empty folder is marked
with a dim `(empty)` suffix, so a collapsed folder tells you whether expanding
it will show anything. The icons are emoji by default, which render in any
terminal. With a [Nerd Font](https://www.nerdfonts.com/)-patched font you can
get devicon-style glyphs with per-type colors instead, like `eza --icons` or
an IDE's project tree — there, empty folders also get outline glyphs. To
enable them:

1. Install a Nerd Font-patched font — for the recommended typeface:

   ```sh
   brew install --cask font-jetbrains-mono-nerd-font
   ```

2. Select it in your terminal profile (e.g. `JetBrainsMono Nerd Font` — it is
   a separate font family, not a variant of the plain `JetBrains Mono`).
   Without a Nerd Font in the terminal the glyphs render as empty boxes,
   which is why emoji stay the default.

3. Set `"nerd_font_icons": true` in `~/.config/grove/config.json` (or
   `$XDG_CONFIG_HOME/grove/config.json`). The flag is read at startup and has
   no UI toggle, so restart Grove afterwards.

Search works at three levels. On the tree, `/` focuses a filter above it
that narrows the tree to files whose name contains the typed text
(case-insensitive): folders with no match disappear, the rest expand on
their own to show what they matched, and the panel title counts the
matches; `Escape` clears the filter, and again returns to the tree. `f` on
the tree opens Find in Files — project-wide text search that updates as
you type, with a match-case toggle and a file-extension filter (`py, md` —
empty searches every text file). Matching lines are listed with every
occurrence highlighted, `↑`/`↓` select a result even while you're still
typing, and `Enter` opens the match in an editor subtab with the
occurrence selected (searches skip `.git` and whatever the editor couldn't
open anyway — binary, non-UTF-8, oversized — and stop after 500 matching
lines). Inside an editor, `ctrl+f` opens a find bar for the current file
with the same match-case toggle: matches select as you type, `Enter` or
`↓` jumps to the next and `↑` to the previous, wrapping around with a
`3/17` counter (the `▲ prev` / `▼ next` controls do the same with the
mouse), and `Escape` closes the bar and returns to the editor.

The tree manages files too: `n` creates a file in the selected directory
(subdirectories in the typed name are created as needed, and the new file
opens in its own subtab right away), `d` creates a folder the same way (git only
tracks files, so it stays out of Local Changes until it has one), `m` renames
the selected file or directory
(the prompt is prefilled; open files follow their new paths, pending edits
included), and `x` deletes the selected file — or empty directory — after a
confirmation prompt (a tracked file can be restored with Rollback in Local
Changes; untracked content is lost, which is what the confirmation is for);
deleting an open file closes its subtab.
Everything stays inside the repository: names that would escape the work tree
or reach into `.git` are refused, and the repo root itself can't be renamed or
deleted.

Like the Terminal tab, all of this is your own doing — Grove only writes back
exactly what you typed, nothing goes through its git layer, and every save,
create, rename, or delete is an ordinary working-tree change that shows up in
Local Changes via auto-refresh, where it can be reviewed, committed, or rolled
back like any other local change. The tree itself auto-refreshes too, so files
created or deleted outside Grove appear without any interaction.

## AI assist (optional)

Grove can use a local [Ollama](https://ollama.com/) model to draft text. It is
off by default and never mutates the repo — it only *reads* diffs and *drafts* text
into prompts you still review and confirm.

Setup: install Ollama, then pull a small code model (the default):

```sh
ollama pull gemma4
```

Then open the AI tab (`6`), tick **Use Ollama**, and set the address (press Enter in
the field or the **Apply** button beside it). The model is a dropdown listing the
models the server reports as pulled — Grove asks Ollama for them on every health
check, and picking one applies immediately; if the configured model isn't pulled it
stays selectable, flagged "not pulled". The tab also links to the Ollama docs
(install, and pulling/running a model) — the links open in your browser. Grove
health-checks the endpoint automatically and shows the status; the settings persist
to `~/.config/grove/config.json` (or `$XDG_CONFIG_HOME/grove/config.json`). The AI
features only activate when the tab is enabled *and* the health check passes —
otherwise the keys below report that AI is off.

- **Commit message** — in the commit section under the Local Changes file list, the
  `[AI] Generate message` button (or `ctrl+g`) drafts a message from the diff of the
  marked files and fills the editor.
- **Commit summary** — in the Log tab, `g` on the selected commit (from the commit
  graph or the details pane) shows a one/two-sentence summary in an `[AI] Summary`
  card below the commit details (cached per commit; its ✕ control closes it).
- **Working-tree summary** — in Local Changes, `g` summarizes all uncommitted changes
  in an `[AI] Summary` card below the commit section, just like the Log tab's.
- **Stash summary** — in the Stash tab, `g` summarizes the selected stash (including
  files untracked at stash time) in an `[AI] Summary` card below its file list
  (cached per stash).
- **Stash message** — in the stash modal, `ctrl+g` drafts the stash message from the
  diff of the files about to be stashed; you still edit and confirm it.
- **Branch name** — in the New Branch / Rename modal, type a short description and press
  `ctrl+g` to turn it into a kebab-case branch name.

While a request is in flight, a one-line progress strip — an `[AI]`-labelled
indeterminate bar — appears near the affected control (under the Local Changes file
list, inside a summary card, or inside the branch-name or stash modal) and disappears
when the response lands.

Privacy: diffs are sent to the configured address. With the default local address they
never leave your machine; pointing it at a remote host means your diffs are sent there.

## Development

```sh
uv sync
uv run pytest
uv run ruff check src tests
```

Layout: `src/grove/git/` is the pure git layer (async CLI wrapper + parsers + lane-graph
algorithm, no Textual imports); `src/grove/ai/` is the pure AI layer (async Ollama HTTP
client, also no Textual imports); `src/grove/term/` is the pure terminal layer (pty shell
sessions emulated with [pyte](https://github.com/selectel/pyte), also no Textual imports);
`src/grove/config.py` persists user settings; `src/grove/ui/` holds the built-in
theme definitions and shared color constants; and
`src/grove/widgets/` and `src/grove/views/` are the UI.

## Roadmap

- M1 (done): read-only Log view — branch tree, commit graph, commit details
- M2 (done): search/filter by text, hash, author; "in N branches"
- M3 (done): Local Changes tab — status list + unified diff viewer

- Post-M3: per-file diff from Commit Details, auto-refresh, file history (`git log
  --follow`), syntax highlighting + intraline word-diff in diffs,
  unified/side-by-side toggle, blame annotations toggle, pickaxe search (`code:`),
  branch compare (`d`), read-only Stash tab, ahead/behind (`↑`/`↓`) badges on local
  branches vs their upstream, current-branch surfacing, re-truncation on resize,
  capped graph width for very wide histories

- Post-M3 (continued): branch checkout (`Enter`), stash/unstash (`space`+`s` to stash
  selected files, `u`/`p` to apply/pop, per-file restore from a stash, `x` to
  delete a stash with confirmation), per-file local-changes housekeeping (`t` add
  to VCS, `u` untrack, `x` delete untracked, `z` rollback), committing (an embedded
  commit section with Commit / Commit and Push; tracked changes marked by default,
  message required),
  history editing in the Log tab (`p` cherry-pick, `r` revert, `z` undo commit,
  `e` edit message, `t` change date, `s` squash — rewrites confined to unpushed
  commits at the tip of the current branch), branch management in the tree (`n` new
  branch from the selected ref — in the commit graph, from the selected commit —
  `m` rename, `x` delete with confirmation, `r` rebase
  the current branch onto the selected one, `shift+m` merge the selected branch into
  the current one), remote sync of the current branch (`u` pull, `p` push, `f`
  fetch–prune — plain push/pull/fetch only, with confirmation; publishing a branch
  with no upstream takes a second confirmation), Terminal tab (shell sessions in
  subtabs — new/rename/close, pty + pyte emulation), Explorer tab (work-tree file
  tree + auto-saving editor subtabs with syntax highlighting; new/rename/delete
  files and folders; VCS status colors in the tree and changed-line markers in
  the editor; blame gutter, markdown preview, tree filter / Find in Files /
  in-file find), AI assist via a local Ollama model (commit-message drafting,
  commit / working-tree / stash summaries, branch-name suggestions — opt-in,
  configured on its own tab), built-in themes (`ctrl+shift+l`, persisted)

Grove's git write surface is deliberately frozen at those six areas — branch
management (checkout / create / delete / rename / rebase the
current branch onto another / merge into it), the stash lifecycle, per-file local-changes
housekeeping, committing, history editing on the current branch, and remote sync of
the current branch with its upstream (plain pull and push, "push up to here", a
leased `force_push` offered only after a rejected non-fast-forward push, and
fetch–prune — no bare `--force`, no tag pushes, no remote management). Everything outside them
stays read-only by design — no general staging (index manipulation) or other
mutating actions will be added. (The Terminal and Explorer tabs are outside this
guarantee entirely: the shell is your own, Grove never types into it, and the
editor only writes back exactly what you typed — neither goes through Grove's
git layer.)
Possible future polish: CI status column.


