# Evals

- `evals.json`: end-to-end scenarios. Copy the listed files into a fresh folder, run any `setup`, start
  Claude Code there with the skill installed, send the prompt, answer as noted, then check each assertion.
  Run every case with and without the skill, on Haiku, Sonnet and Opus.
- `trigger-queries.json`: prompts that should or should not load the skill (`should_trigger`). Split
  about 60/40 into train and validation (`split`) when tuning the description.
- `files/`: the fixture apps. `py-notes-cli` is deliberately different from the bundled example, so a
  run cannot copy `examples/tasks-app`.

Record each run in `results/<date>-<model>.md`: model, with or without the skill, pass or fail per
assertion, and notes. No results are recorded yet.
