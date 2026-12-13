# Writing the steps

## The core rules

1. **One idea per step.** If the message needs "and also", split the step.
2. **Main message: at most 3 short sentences**, in plain language, saying what happens and the effect. Code-level details go in `details.how_it_works`.
3. **Small code changes**: one logical unit, at most about 20 added lines (the linter warns above 20). A new function with a long body becomes a signature step plus a body step, or a simple version now and an extension later.
4. **Grow, don't reveal.** Start each file with its simplest working version. Add features when the story needs them. Save robustness (validation, error handling, configuration, performance, safety) for the second pass. Final behaviour only has to be reached at the end.
5. **Dependency order.** Build files that depend on nothing first (data types, config), then the parts that use them, and the entry point last. A step must never use something not yet built, except deliberately, with a `note`.
6. **Run early, run often.** Put the first checkpoint right after the walking skeleton, then one after each chapter that changes behaviour.
7. **Every choice explained.** Library, data structure, file split, naming, pattern: mark it `decision: true` and give 1–3 real alternatives, each with a concrete reason it was not used. "Not needed" is not a reason; "adds a package to install for 4 commands" is.
8. **Link forward and back.** `used_later` on the step that introduces something points to where it pays off. The page also shows "Builds on" on that later step automatically.
9. **Concept before code** for the beginner audience. Explain a new term in `details.concepts` the first time it appears. Only repeat it if many chapters have passed.
10. **Honesty.** Every `why` and alternative has a `source`. Use `inferred` unless the docs, a session, the conversation, git history or the code itself says so.

## The three audiences

| | beginner | newdev | creator |
|---|---|---|---|
| Explains | everything: terminal, package, class, import, JSON, git | this app's design, conventions, unusual libraries | what the AI built, in which session, why it chose this |
| Concept steps | many | rare (only domain concepts) | only where the creator likely doesn't know the term |
| Big-picture chapter | long, with a gradually built diagram | short: architecture and data flow | short, and also "what you asked for vs. what was built" |
| `details.history` | optional | optional | **required** on every code step: session id, date, the prompt or decision. Write "no session record" when unknown. |
| Alternatives | simple and practical | trade-offs an engineer would weigh | include options the AI or user tried and dropped (from sessions) |
| Tone | friendly, no jargon without explanation | concise, technical | "you asked… so Claude…", neutral and factual |

For `creator`, add a step or `note` wherever the code differs from what the sessions say was planned (a drift) or where the AI made a choice the user never discussed. These are the most valuable things to surface.

## Good and bad messages

Bad: "Now we implement the load method which uses json.load and a list comprehension with argument unpacking to construct Task instances, handling the missing-file case." (one long sentence, all mechanics)

Good: "Add load(). If the file does not exist yet we return an empty list; otherwise we read the JSON and turn each item into a Task." (The mechanics go in `how_it_works` and `concepts`.)

Bad why: "For better code quality." Good why: "Without the check the app crashes on its very first run, before any file exists."

Bad alternative: "SQLite — not chosen." Good: "SQLite — a real database is safer with many users, but we have one user and a short list, and the data stops being readable in a text editor."

## Chapter flow inside a file

1. A `create` step with the skeleton: imports, the class or function signature, the smallest body.
2. One step per method or feature, each `edit`.
3. Optionally a `run` step when the file makes something new possible.
4. Later, in the second pass, return to the file. Start the message with "Back in X…" or "Returning to X…" so the reader knows where they are.

## Size guide

About one step per 5–10 lines of final code, plus 6–10 big-picture steps, 3–8 setup steps, and 2–4 recap steps. A 1,000-line app gives roughly 150–200 steps. For larger apps, cover the core in full and collapse repetitive parts: a "create 6 similar route files" step with `copy` ops, after building one of them step by step.
