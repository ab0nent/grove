# Contributing to Grove

Thanks for your interest in Grove! It's a free, open-source project and
contributions are welcome.

## Licensing of contributions

Grove is released under the [MIT License](LICENSE.md). **By submitting a
contribution (a pull request, patch, or any other change), you agree that your
contribution is licensed to the project and its users under the same MIT
License**, and you confirm that you have the right to license it that way.

Please make contributions under your **own personal identity** — not a work
email — and only contribute code you are free to license. If your employer has
any claim to your work (for example, an IP-assignment clause in your employment
agreement), make sure a personal side-project contribution is permitted before
you submit it.

We use the [Developer Certificate of Origin](https://developercertificate.org/)
(DCO). Sign off each commit to certify you wrote it or otherwise have the right
to submit it under the MIT License:

```sh
git commit -s        # adds a "Signed-off-by: Name <email>" trailer
```

## Development setup

Dependencies are managed with [uv](https://docs.astral.sh/uv/):

```sh
uv sync                     # install dependencies
uv run grove [path]         # run the app (defaults to cwd)
uv run pytest               # run the tests
uv run ruff check src tests # lint (line length 100)
```

## Guidelines

- **Match the surrounding code** — naming, structure, comment density, and the
  100-column line length.
- **Keep the docs in sync.** When a change adds, removes, or alters user-visible
  behavior (features, keys, layout) or architecture, update `README.md` and
  `CLAUDE.md` in the same change.
- **Respect the read-only git contract.** Grove only ever performs a fixed,
  sanctioned set of git write operations; everything else is strictly
  read-only, enforced in `src/grove/git/service.py`. Do not add mutating git
  subcommands to the allowlist or widen `GitService._run`. Any new sanctioned
  mutation must be its own explicit, documented method. See `CLAUDE.md` for the
  full contract.
- **Add tests** for new behavior; the suite is headless (see `tests/`).
- If you change runtime dependencies, regenerate the third-party attributions:
  `uv run python scripts/gen_third_party_notices.py`.

## Reporting issues

Open an issue describing what you expected, what happened, and how to reproduce
it. For security-sensitive reports, please contact the maintainers privately
rather than opening a public issue.
