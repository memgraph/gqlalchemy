# How to contribute to GQLAlchemy?

## Code of Conduct

Everyone participating in this project is governed by the [Code of
Conduct](https://github.com/memgraph/memgraph/blob/master/CODE_OF_CONDUCT.md).
By participating, you are expected to uphold this code. Please report
unacceptable behavior to <tech@memgraph.com>.

## Reporting Bugs

This section guides you through submitting a bug report for **GQLAlchemy**.
Following these guidelines helps maintainers and the community understand your
report, reproduce the behavior, and find related reports.

Before creating a bug report, please check out [GitHub
Issues](https://github.com/memgraph/gqlalchemy/issues), as you might find out
that you don't need to create one. When you are creating a bug report, please
**include as many details** as possible. Fill out [the required
template](https://github.com/memgraph/gqlalchemy/blob/main/.github/ISSUE_TEMPLATE/bug_report.md),
so we can get all the needed information to resolve the issue.

> **Note:** If you find a **Closed** issue that seems like it is the same thing
> that you're experiencing, open a new issue and include a link to the original
> issue in the body of your new one.

## The codebase and branches

The base branch of the project is **`main`**. All changes, bug fixes and new
features alike, go to `main` through pull requests. There are no release
branches: releases are made from `main`. You can track what goes into each
release through [GitHub
Milestones](https://github.com/memgraph/gqlalchemy/milestones?state=open).

## Contributing new features or bug fixes

Please send a GitHub [Pull
Request](https://github.com/memgraph/gqlalchemy/pulls) against `main` with a
clear list of what you've done. Make sure all of your commits are atomic (one
feature per commit).

For setting up the project, starting Memgraph for the tests and running them,
see [AGENTS.md](AGENTS.md).

The **Build and Test** workflow runs on every pull request that isn't a draft
and on every push to `main`. In order for a pull request to be
merged, it needs an approving review from a code owner and the tests need to
pass.

## Releases

Maintainers release new versions from `main` in two steps, both run manually
from the GitHub Actions tab:

1. **Prepare Release** (`.github/workflows/prepare-release.yml`), with the new
   version as input. It runs the Linux tests on `main`, then creates a
   `prepare-release/v<version>` branch that sets the version in
   `pyproject.toml`, adds the pull requests merged since the last release to
   `docs/changelog.md`, checks that the docs build, and opens a pull request
   against `main`. Review the version and changelog, then merge it. The API
   reference is generated from the docstrings when the docs are built, so there
   is nothing to regenerate.
2. **Release** (`.github/workflows/release.yml`), run against `main` after the
   prepare-release pull request is merged. It reads the version from
   `pyproject.toml`, builds the packages with uv and publishes them (to Test
   PyPI by default; uncheck the `test` input to publish to
   [PyPI](https://pypi.org/project/GQLAlchemy/)), creates the `v<version>`
   tag, builds the docs with Zensical and deploys them to GitHub Pages, and creates the [GitHub
   release](https://github.com/memgraph/gqlalchemy/releases). The `dry_run`
   input skips the tag, docs and GitHub release.

## Contact 

If you need help with contributing to the GQLAlchemy project, join our [Discord server](https://discord.gg/memgraph). 
