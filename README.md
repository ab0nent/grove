<div align="center">

# Grove

**A JetBrains-style Git tool window for the terminal.**

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![Built with Textual](https://img.shields.io/badge/Built%20with-Textual-5A5FD6)
![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Linux-lightgrey)
![License](https://img.shields.io/badge/license-MIT-blue)

<img src="docs/screenshots/log.svg" alt="Grove's Log tab — branch tree, commit graph, and commit details" width="900">

</div>

> [!NOTE]
> Grove is a personal side project. It drives the `git` CLI directly — no libgit2, no bindings.

## Video walkthrough

A four-minute narrated tour of the tabs, a partial commit, a push, and resolving a merge
conflict.

https://github.com/user-attachments/assets/65d49cd1-e130-4bb0-ae29-9b77aad87737

## Overview

Grove is a terminal UI that turns a Git repository into a JetBrains-style tool window:
branches, history, changes, stashes, a file explorer with editors, and a shell — each on
its own tab. It opens on the **Log** tab; switch tabs with `1`–`6` (the number is shown in
each tab's label). `?` lists every key that works right now, `ctrl+p` opens the command
palette, and `ctrl+shift+l` cycles themes. Grove auto-refreshes every few seconds, so
changes made outside it show up on their own.

> [!IMPORTANT]
> Every write Grove makes is one of a fixed, enumerated set of git operations, each
> confirmed (or entered through an explicit prompt). Grove is otherwise strictly
> read-only and never touches your index or working tree on its own.

## Install & run

Grove drives the `git` CLI, so git must be installed and on `PATH`; it exits with a clear
message at startup if git is missing or the path is not a repository. Dependencies are
managed with [uv](https://docs.astral.sh/uv/) — install it first if you don't have it:

```sh
brew install uv                # macOS (Homebrew)
# or: curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then run Grove straight from GitHub, no clone needed (uv installs the dependencies, and
Grove needs Python 3.12+):

```sh
uvx --from git+https://github.com/ab0nent/grove grove [path-to-repo]   # defaults to the current directory
```

> [!WARNING]
> Don't run `uvx grove` or `pip install grove`: Grove isn't published on PyPI, and the
> `grove` package there is an unrelated project that happens to share the name.

Or run it from a clone:

```sh
git clone https://github.com/ab0nent/grove.git
cd grove
uv run grove [path-to-repo]   # defaults to the current directory
uv run grove --version        # print the version (--help lists the options)
```

> [!TIP]
> Grove is a terminal UI and can't set its own font — the terminal emulator controls text
> rendering. For the intended JetBrains-style look, install JetBrains Mono and select it
> in your terminal profile (Terminal, iTerm2, Ghostty, WezTerm, or the JetBrains IDE
> terminal): `brew install --cask font-jetbrains-mono`. To use the Explorer's Nerd Font
> icons, install the patched variant instead: `brew install --cask font-jetbrains-mono-nerd-font`.

## The tabs

### Local Changes

<div align="center">
<img src="docs/screenshots/local-changes.svg" alt="Local Changes tab — file list, status legend, commit box, and diff" width="900">
</div>

Tab `1`. Your uncommitted changes, tinted with per-file VCS status colors, beside a diff
panel. Mark whole files (`space`) or individual hunks (`space` in the diff) and the
embedded commit box commits **exactly** the marked set — **Commit**, or **Commit and Push**.
Group files into named **changelists**, and handle each file inline: add to VCS (`t`),
untrack (`u`), add to `.gitignore` (`i`), delete (`x`), or roll back (`z`). With AI enabled,
`ctrl+g` drafts the commit message. (An opt-in [staging mode](#staging-mode) replaces the
marks with the real git index.)

### Log

<div align="center">
<img src="docs/screenshots/log.svg" alt="Log tab — branch tree, commit graph, and commit details" width="900">
</div>

Tab `2`. A branch tree beside the commit graph, with commit details on the right.
Highlighting a ref previews its history; `enter` checks out a branch. Manage branches
(create / rename / delete — locally or on the remote), **rebase**, **merge**, and sync the
current branch with its upstream — **pull**, **push** (with a JetBrains-style outgoing
preview), **force-push** (guarded: offered in the outgoing preview via `shift+f`, or after
a rejected push — always leased and double-confirmed, with wording that adapts to whether
commits would actually be discarded), and **fetch–prune**. Edit history on the current branch:
**cherry-pick**, **revert**, **squash**, reword, redate, and **undo**. Compare any ref
against HEAD (`d`) and open a file's history (`h`).

### Explorer

<div align="center">
<img src="docs/screenshots/explorer.svg" alt="Explorer tab — file tree beside a syntax-highlighted editor" width="900">
</div>

Tab `3`. The work tree as a file tree (`.git` hidden) beside editor subtabs. Open a file to
edit it; edits auto-save shortly after you stop typing. File names are tinted with VCS
status, a gutter marks changed lines against HEAD, blame annotations toggle on (`ctrl+b`),
and markdown cycles between editor, split, and preview (`ctrl+r`). Filter the tree by name
(`/`), search across files (`f`), and create / rename / delete files and folders. Icons
follow the file type — emoji by default, or Nerd Font glyphs via `"nerd_font_icons": true`
in `~/.config/grove/config.json`. Like the Terminal, nothing here goes through the git
layer: every save, create, rename, or delete is an ordinary working-tree change.

### Terminal

<div align="center">
<img src="docs/screenshots/terminal.svg" alt="Terminal tab — real shell sessions in subtabs" width="900">
</div>

Tab `4`. Real shell sessions (your `$SHELL`, started in the repository root) in subtabs,
like the IDE's terminal tool window. While the shell is focused, every key belongs to it —
`1`–`6`, `q`, and friends are typed into the shell, not handled by Grove — except `ctrl+t`
(new session) and `ctrl+o` (out to the session strip, where `n`/`m`/`x`/`enter` and arrows
work). A session closes its own tab when its shell exits. Anything you run is your own shell
command — it does not go through Grove's git layer, exactly as in any terminal outside
Grove; changes you make show up in the other tabs via auto-refresh.

### Stash

<div align="center">
<img src="docs/screenshots/stash.svg" alt="Stash tab — stash list with per-stash files and diffs" width="900">
</div>

Tab `5`. The stash list with each entry's files and per-file diffs. Push a new stash,
**apply** or **pop** (`u` / `p`), **drop** (`x`), or restore individual files. With AI
enabled, `g` summarizes the selected stash (including files that were untracked at stash
time).

### AI assist (optional)

<div align="center">
<img src="docs/screenshots/ai.svg" alt="AI tab — Ollama settings form with a health check" width="900">
</div>

Tab `6`. Point Grove at a local [Ollama](https://ollama.com/) model to **draft** commit and
stash messages, **suggest** branch names, and **summarize** commits, the working tree, or a
stash. It's off by default and gated on a passing health check; enable it here, set the
address, and pick a pulled model. The AI features live where you'd use them — `ctrl+g` in the
commit box and the branch-name modal, `g` on a commit / the working tree / a stash. It only
ever *reads* diffs and *drafts* text you still review and confirm, so the read-only guarantee
above is unaffected.

> [!WARNING]
> Diffs are sent to the configured address. With the default local address they never leave
> your machine; pointing it at a remote host means your diffs are sent there — Grove warns
> when you apply a non-local address, and refuses anything that isn't an http(s) URL.

## Resolving conflicts

<details>
<summary>Conflict handling and the opt-in resolution flow</summary>

When a merge, pull, cherry-pick, revert, or rebase hits a conflict, Grove aborts it by
default and shows a report of the conflicting files (with the terminal commands to
redo it by hand). From that report you can instead press **`r` Resolve**: Grove
re-runs the operation *keeping* the conflict and drops you on the Local Changes tab,
now legitimately mid-operation — the one time Grove leaves the repo in a
mid-sequence state, and only because you asked.

A banner across the top of Local Changes names the pending operation and how many
conflicts are left. Each conflicted file (status `conflict`, red) offers **`r`
Resolve**, a small picker with four choices:

- **Accept ours** — keep the current branch's version (`git checkout --ours`).
- **Accept theirs** — take the incoming version (`git checkout --theirs`).
- **Edit in Explorer** — open the file to resolve the `<<<<<<<` markers by hand
  (the same as `o`); come back and choose **Mark resolved** when done.
- **Mark resolved** — record your hand-edit as resolved (`git add`).

Every one of these is restricted to conflicted files — Grove can never stage an edit
to a file that isn't in conflict, so there is still no general staging area. Ordinary
commits are refused while a conflict is pending (a plain commit would conclude the
operation with the wrong message and parents).

Once every conflict is resolved the banner's **Continue** button enables: it
concludes the operation (`git merge/cherry-pick/revert/rebase --continue`, after a
confirmation) — for a rebase this resumes replaying the run, so a later commit that
also conflicts simply stops the rebase again for another resolve pass. **Abort**
(also confirmed) throws the whole thing away and restores the exact pre-operation
state. Those are the only two ways out of a pending operation.

</details>

## Staging mode

<details>
<summary>Opt-in JetBrains-style staging area (off by default)</summary>

Grove's default (classic) mode has no staging area: you mark files (and hunks) and
commit takes exactly the marks. **Staging mode** is an opt-in alternative that mirrors
JetBrains' Git *Staging Area* — you manipulate the real git index directly. It is off
by default. Flip it at runtime from the command palette (`ctrl+p` → **Toggle staging
mode**), which rebuilds the Local Changes pane in place and saves the choice, or set it
in the config file (`~/.config/grove/config.json`, or
`$XDG_CONFIG_HOME/grove/config.json`), read at startup:

```json
{ "staging_mode": true }
```

With it on, the Local Changes file list splits into three sections — **Staged**,
**Unstaged**, and **Untracked** — each with a header showing its file count. There are
no `●`/`◐` marks: the index *is* the selection. A file both staged and further edited
in the working tree appears in **both** Staged and Unstaged, and selecting a row shows
that side's diff (the staged snapshot vs HEAD, or the working-tree edits vs the index).

- **`space`** stages the file under the cursor (`git add`) when it is Unstaged or
  Untracked, and unstages it (`git restore --staged`) when it is Staged. `space` on a
  section header stages or unstages the whole section at once.
- **`space` in the diff panel** stages or unstages a *single hunk* immediately: with an
  Unstaged file's diff shown it stages the hunk at the top of the view (`stage_hunk`),
  with a Staged file's diff shown it unstages it (`unstage_hunk`) — a JetBrains-style
  instant index update, no deferred marks. (Untracked files have no hunks to stage
  individually — stage them whole from the file list.)
- **Commit** (the panel below, shown once something is staged) commits *exactly the
  index* (`git commit`) — the staged set, whatever its origin. Commit checks and Commit
  and Push work unchanged.
- The per-file keys keep their meanings where they apply: `t`/`i`/`x` on an untracked
  file (add to VCS / ignore / delete), `z` rollback on a tracked change, `r` resolve on
  a conflict, `h` history and `o` open in Explorer on any file.

Everything here is a **sanctioned, enumerated** index operation (`stage_files`,
`unstage_files`, `stage_hunk`, `unstage_hunk`, `commit_staged`) validated against
status and touching only the index, never the working tree — there is no ambient
"stage anything" capability, and with the flag off none of it is reachable and classic
mode is byte-for-byte unchanged. If you run Grove in classic mode while the index
already has staged content, Grove warns you once that it reads status as combined and
will fold that content into your next commit.

</details>

## Build a standalone binary

`grove.spec` builds a single self-contained executable with
[PyInstaller](https://pyinstaller.org/) — no Python needed on the target machine, only git:

```sh
uv sync                        # installs pyinstaller (dev dependency)
uv run pyinstaller grove.spec  # → dist/grove
```

An alternative [Nuitka](https://nuitka.net/) build compiles the app to C instead of bundling
the interpreter; its options live as `# nuitka-project:` comments in `src/grove/__main__.py`:

```sh
uv run python -m nuitka src/grove/__main__.py  # → build/nuitka/grove-nuitka
```

Both produce equivalent binaries; PyInstaller builds in seconds while Nuitka takes minutes
(compiling C), so PyInstaller is the everyday choice. Either binary is platform-specific
(build on the OS/arch you'll run it on) and self-extracts on launch, so startup takes a
moment longer than `uv run grove`.

## Development

```sh
uv sync
uv run pytest
uv run ruff check src tests
uv run python scripts/screenshots.py   # regenerate the README screenshots
```

Layout: `src/grove/git/` is the pure git layer (async CLI wrapper + parsers + lane-graph
algorithm, no Textual imports); `src/grove/ai/` is the pure AI layer (async Ollama HTTP
client, also no Textual imports); `src/grove/term/` is the pure terminal layer (pty shell
sessions emulated with [pyte](https://github.com/selectel/pyte), also no Textual imports);
`src/grove/config.py` persists user settings; `src/grove/ui/` holds the built-in theme
definitions and shared color constants; and `src/grove/widgets/` and `src/grove/views/` are
the UI.

## Support

Grove is **free** — free to use, modify, and redistribute. If it saves you time and
you'd like to say thanks, donations are welcome and entirely optional (see
[FUNDING](.github/FUNDING.yml)). A donation is a gift, never a payment for support,
features, or any warranty — Grove is provided "as is" under the MIT License.

Contributions are welcome too — see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Grove is released under the [MIT License](LICENSE.md) — free to use, modify, and
redistribute with attribution.

It bundles [pyte](https://github.com/selectel/pyte) (LGPLv3) for its terminal emulation;
that component keeps its own license. When Grove is shipped as a compiled single-file
binary, pyte is bundled into it — as the LGPL requires, the full source is here and the
binary can be rebuilt against a modified pyte via the documented build (`uv sync` then
`uv run pyinstaller grove.spec`).

Full attributions and the verbatim license text of every bundled third-party component
are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), regenerated with
`uv run python scripts/gen_third_party_notices.py`.
