# CLAUDE.md

This is the SC4MP server of the SimCity 4 Multiplayer Project: it hosts regions, receives the cities players push, and keeps the region database. Python 3.8.

## This repository

- Almost all of the code is in `sc4mpserver.py`.
- **region.json and savegames are only ever written on the `RegionsManager` thread.** Request handler threads hand work to it and wait for the result. Writing them anywhere else caused a race that lost data, and it must never happen again.
- Write files safely: to a temporary file, flushed to disk, then put in place with one replace. A failed or broken push must leave the region database, the city and its neighbours exactly as they were.
- Pushes come from players, so check what's read from a savegame before it's copied into other cities.
- `core/` is shared with sc4mp-client and must stay **byte-for-byte the same** in both repositories. Change it in both together, in matching PRs.
- Keep older launchers working: anything new they don't send (eg. a header) must have a safe default.
- **Tests:** `python -m unittest discover tests`.

## Rules for every SC4MP repository

These come from the project's owner (kegsmr). Follow them in every change, comment and pull request.

- **Gather context before starting any work.** Read as much as the task needs before changing anything: the code involved and the code
  that calls it, this file, README.md, CONTRIBUTING.md and other documentation, the issue or PR and its discussion, related issues and PRs,
  the git history of the lines you're changing (git log, git blame), and the tests. Changes that span repositories (eg. the launcher,
  the server and the DLL) need the other repositories read too. If something still isn't clear, ask instead of guessing.
- **Never merge or close pull requests**, and don't close issues either. The owner does that.
- **Never change version numbers**, and don't suggest any: not in code, PR titles, branch names, release notes or anywhere else. The owner decides them.
- **Keep changes small and focused.** Change only what the task needs, and follow the code and file structure that's already there.
- **Style:** tabs for indentation. No inline ifs or ternaries (`a if b else c`, `x ? y : z`): write a plain if/else.
- **Comments and docstrings** are in plain, simple language with no jargon. They say *why* the code is there, not *what* it does, so anyone can review it. Split long comments into short lines.
- **Python is 3.8**, the last version that runs on Windows 7. Don't use newer syntax or modules. Don't add an external module without the owner's approval; one that's optional must fail gracefully when it isn't installed (see CONTRIBUTING.md in sc4mp-client).
- **Issues and pull requests:** work starts from an issue. Name the branch and the PR title `<issue number>-<short-slug>` (eg. `451-refresh-in-game`), put "Closes #<issue>" in the PR description, and assign the PR to kegsmr.
- **Bug fixes go to main.** A long-running feature branch gets main merged into it; don't open separate bug-fix PRs against a feature branch.
- **Show that it works:** say how the change was tested, with test output, and screenshots for anything visible.
- **Never put passwords, tokens or other secrets** in code, logs, comments or PRs.

## What kegsmr's reviews keep asking for

These come up again and again in review comments on past PRs. Check your change against them before you open a PR.

- **Keep it simple.** Pick the simplest fix that works. Leave out extra options, helpers and cleanups nobody asked for.
- **Keep bug fixes minimal.** Fix the bug and nothing around it. Don't rewrite or move code that isn't part of the bug.
- **Check how the old code handled it first.** Read the existing code and its git history (git log, git blame) before changing it. Keep the old behaviour unless the task says to change it.
- **Share code, don't copy it.** If the same logic is needed in two places, call one shared function. Look for an existing one before writing a new one.
- **Follow the conventions already there.** Match the naming, file layout, error handling and logging of the code around your change.
- **Keep logs and comments short.** One short line is better than a paragraph. Don't log what the code already makes obvious.
- **Test visible changes on Windows and show screenshots.** For anything a player or server owner can see (windows, buttons, messages), test it on Windows and put screenshots in the PR. If you can't run it on Windows, say so in the PR.
