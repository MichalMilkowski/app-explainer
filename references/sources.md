# Where explanations come from

| `source` | Use when the reason is… | Where to look |
|---|---|---|
| `docs` | written in the README, docs/, ADRs, CHANGELOG, code comments or docstrings | the repo |
| `conversation` | discussed in the current Claude conversation | this chat, `CLAUDE.md`, memory |
| `session` | stated in a past Claude Code session the user chose to include | `<src>/sessions.md` from `mine_sessions.py extract` |
| `history` | visible in git (a commit message, a reverted approach) | `git log --stat`, `git log -S'<symbol>'`, `git show` |
| `code` | evident from the code itself (e.g. "the store is passed in, so tests can replace it") | the code |
| `inferred` | your own reasoning about why someone would do this | — shown as "likely reason (inferred)" |

Prefer the strongest source available. When sources disagree (for example, a session planned X but the code does Y), say so in the step. For the `creator` audience, make it a `note`.

## Past Claude Code sessions (opt-in, always asked)

1. Run `python3 scripts/mine_sessions.py list <app>` and **show the user the numbered list**: id, dates, prompts, files edited, first prompt.
2. Ask which to include. The default is none. Never extract sessions the user didn't pick.
3. Run `python3 scripts/mine_sessions.py extract <app> <id> [<id>…] -o <src>/sessions.md`. This includes user prompts, Claude's text replies, and which files each turn edited. It never includes tool outputs.
4. Mine `sessions.md` for:
   - the request behind each feature, which goes in `details.history`
   - options discussed and dropped, which go in `alternatives` with `source: "session"`
   - bugs found and fixed along the way, which make good "why" material
   - drift between what was asked and what was built
5. Quote prompts only briefly. Paraphrase anything personal. Never copy secrets, tokens or personal data into the walkthrough, even if a session contains them.

## Git history (when the repo has one)

- `git log --reverse --stat` shows the order things were really built in. Use it as a hint for the story, but teach in dependency order.
- `git log -S'<name>' --oneline` shows when a symbol appeared or vanished. Vanished approaches are good alternatives with `source: "history"`.

## Privacy and safety

- `inventory.py` never reads `.env`, keys, credential files or similar. Steps that create config use placeholders (`API_KEY=your-key-here`). Put the real `.env` in `meta.exclude`, and say in a step where the real values come from.
- Checkpoints run on a temp copy, with HOME isolated by default. Don't write checkpoints that call paid external APIs or change real services.
- The output stays local. Don't publish it unless the user asks.
