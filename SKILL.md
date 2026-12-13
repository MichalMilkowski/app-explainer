---
name: app-explainer
description: Turn an existing app (its code, its docs, this conversation and, if the user opts in, past Claude Code sessions) into an interactive offline HTML walkthrough that rebuilds the app from an empty folder in small click-Next steps. It covers the big picture, project setup, each script built up line by line, tests, a second pass that extends features, and configuration. Each step explains why it was done, its goal, where it is used later and which alternatives were rejected. The page includes an Architecture tab (folders, files, classes, functions and their dependencies, with explanations on hover), hover-to-explain on every earlier line of code, and checkpoints that are actually run. Use when the user asks to explain how an app was built, make a from-scratch tutorial or walkthrough of a repo, onboard someone to a codebase step by step, or understand what an AI built and why.
---

# App explainer

Produces `<app>/walkthrough/index.html`: one offline page. The reader clicks **Next** and one small step appears: a 1–3 sentence main message, the code change in an editor view (added lines green, removed lines red), and a details panel explaining *why*, the *goal*, *used later by*, *alternatives not chosen* and *new concepts*. Hovering any earlier line of code shows the step that wrote it. The **Architecture** tab draws folders, files, classes and functions with their imports and calls, and explains each one on hover. The **Glossary** tab collects every concept.

You write **data only** (JSON steps and explanations). The page is a fixed template (`assets/viewer.html`), and scripts do the checking and building:

| Script | Does |
|---|---|
| `scripts/inventory.py <app> -o inv.json` | Lists files, imports, classes, functions and calls for any language (Python via `ast`; others via patterns, marked `heuristic`). Never reads secret-like files. |
| `scripts/mine_sessions.py list <app>` / `extract <app> ID… -o notes.md` | Lists past Claude Code sessions for the app, and condenses the chosen ones. |
| `scripts/replay.py <src> --run` | Applies every step to an empty folder, requires the final result to equal the repo byte for byte, runs checkpoint commands, and lints. Writes `replay-report.json`. |
| `scripts/build.py <src>` | Re-scans the app, merges `architecture.json`, works out the step that introduces every node, and writes the HTML. It refuses to build if replay failed. |

`<src>` is `<app>/walkthrough/src/`. Paths to scripts are relative to this skill's folder. Run them with `python3` (standard library only).

A complete worked example is in `examples/tasks-app/`. Its sources are in `walkthrough/src/` and the built page is `walkthrough/index.html`. **Read one chapter of its steps before writing your own.**

## Workflow

### 1. Ask first (one AskUserQuestion round, plus the session list)

1. **Audience**, which changes the depth and tone of every step (details in `references/pedagogy.md`):
   - `beginner`: explains everything from scratch, including what a function, package or terminal is.
   - `newdev`: an experienced developer new to *this* app. Skip language basics and focus on this app's design and conventions.
   - `creator`: the person who made the app with an AI and wants to understand what the AI built and why. Every step names the session and prompt that led to it (`details.history`).
2. **Past sessions: always ask, always list.** Run `mine_sessions.py list <app>` and show the user the numbered list (date, number of prompts, files edited, first prompt). Ask which sessions to include, if any. The default is none. If none are found, say so. Only `extract` the sessions the user chose. The `creator` audience depends on sessions, so recommend including them for that audience.
3. **Scope**: confirm the folders and files to include or exclude when the repo is large (more than about 40 code files) or has vendored or generated code.
4. **Checkpoints are run.** Tell the user which commands the checkpoints will execute (taken from the project's own README, Makefile or package scripts) before running them. They run on a temp copy with `HOME` pointed to a temp folder.

### 2. Understand the app

- `python3 scripts/inventory.py <app> -o <src>/inventory.json`
- Read the README, docs, ADRs and CHANGELOG, `CLAUDE.md`, and the relevant parts of this conversation, then the code in dependency order. If the user chose sessions, `extract` them to `<src>/sessions.md` and read it.
- Write `<src>/analysis.md` covering: what the app does, for whom, its components, the data flow, why each tool or library is used, the build order of files (leaves first), and the features that belong in the second pass. Note where each "why" came from (see `references/sources.md`).

### 3. Outline

Write `<src>/outline.json` (chapters `{n, title, goal}`) and `<src>/meta.json`, using `references/chapter-templates.md`. For apps with more than about 30 files, show the outline to the user before writing steps.

### 4. Plan how each file grows, then write the steps

Before writing any JSON, decide for each file: its **first, simplest version** (skeleton), the **increments** in order, and which increments wait for the **second pass**. Every intermediate version must make sense on its own and run when a checkpoint follows it. The last increment must produce the exact real file.

Write `steps/NN-name.json` one chapter at a time, following `references/step-schema.md` and `references/pedagogy.md`. Key rules:
- One idea per step. The message is at most 3 short sentences. A code change is at most about 15–20 added lines, unless you set `allow_large` with a reason.
- Put a `concept` step before code that needs a new idea (for the beginner audience).
- Fill in `why`, `goal` and `used_later` on every code step. Every step that makes a choice gets `decision: true` and `alternatives`.
- Tag every `why` and alternative with a `source`. Use `inferred` when the docs, sessions or conversation don't say. The page shows it as "likely reason". Never present a guess as a documented decision.
- Add `checkpoint`s where the app can first run, after each major feature, after tests, and at the end.
- Generated, binary or very long boilerplate files: use one step with `{"op": "copy"}` and explain what the file is and what produces it. Lockfiles may go in `meta.not_built` instead.

**Run `replay.py <src>` after every chapter** (without `--run` it's instant). Fix errors as they appear: an anchor matched 0 or 2 times, or a file that differs from the repo (the report shows a diff).

### 5. Verify

`python3 scripts/replay.py <src> --run` must print `OK`. Fix failing checkpoints by changing the steps, never by changing the app. If the app itself is broken, stop and tell the user. Address lint warnings or justify them.

### 6. Architecture explanations

Write `<src>/architecture.json` (format in `references/step-schema.md`):
- `summary.overview / folders / files / symbols`: how to read each level.
- An explanation for **every** folder, code file, class and function, and the important methods. `build.py` lists the ones missing.
- Explanations for the important edges (`"from -> to"` keys).
- Review every `heuristic` edge in `inventory.json` (look for false matches such as local variables that share a method's name). Remove wrong ones with `remove_edges` and add missing ones with `add_edges`.

### 7. Build and hand over

`python3 scripts/build.py <src>` writes `<app>/walkthrough/index.html`. Tell the user:
- the `file://` path to open
- the number of steps and chapters
- the replay result, including checkpoints passed out of the total
- how many "why" entries are `inferred`
- any architecture nodes still without an explanation

Suggest adding `walkthrough/` to `.gitignore` if they don't want it committed. Do not publish the page anywhere unless the user asks.

## Files

- `references/step-schema.md`: every field and op, plus the `meta.json` and `architecture.json` formats
- `references/pedagogy.md`: writing rules, the three audiences, good and bad examples
- `references/chapter-templates.md`: default chapters and variants for a CLI, web API, frontend, library or data pipeline
- `references/sources.md`: reading docs, conversation and sessions; source tags; privacy
- `assets/viewer.html`: the page template. Don't edit it per app.
- `examples/tasks-app/`: a complete demo with 63 steps, 4 checkpoints and the architecture explanations.
