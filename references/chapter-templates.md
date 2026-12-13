# Chapter templates

## Default

1. **The big picture**: the problem, the users, an example session or screen, then a diagram built one component and one arrow per step. Then the tools and why each was chosen, and the final folder layout (`tree`).
2. **Setting up the project**: folder and `git init`, runtime version, manifest (pyproject, package.json, Cargo.toml…), `.gitignore`, formatter and linter config, folder skeleton. Explain each config line the first time.
3. **A walking skeleton**: the thinnest version that runs end to end, ending with a checkpoint.
4. **…N. One chapter per component**, in dependency order, each growing its file(s) from the skeleton to near-final.
5. **Tests**: why, the framework, fixtures, one test per rule, and a checkpoint running the suite.
6. **Second pass**: validation, error handling, configuration, environment variables, performance, security and safety, logging. Return to the earlier files.
7. **Configuration, packaging and deployment**: env files (placeholders only), Docker, CI workflows, install or publish. Include only what exists in the repo.
8. **Recap**: the diagram with file names, a one-line job for each file, a pointer to the Architecture tab, and ideas for extending the app.

## Variants

**Web API / backend**: the big picture shows client → router → handlers → services → database. The skeleton is one health endpoint plus a checkpoint (`curl` against a server started in the checkpoint script, or the framework's test client). Then models/schema → persistence (migrations as `copy` steps when generated) → one resource end to end → the remaining resources, briefly → auth (second pass) → error handling and validation → tests → config and Docker.

**Frontend app (React/Vue/Svelte…)**: the big picture shows pages → components → state → API. Setup includes the scaffolding tool. The files it generates are one `command` step plus `copy` ops, explained by group. The skeleton is one page rendering static data. Then components from leaf to page → state → data fetching → routing → styling (brief) → tests. Checkpoints use the build or test command (`npm run build`, `npm test -- --run`), with `meta.checkpoints.link: ["node_modules"]`.

**Library / SDK**: the big picture shows the public API surface and an example of a caller's code. The skeleton is the smallest public function plus a test. Then core types → internal modules → public API → errors → docs and examples → packaging and publishing config.

**Data pipeline / ML**: the big picture is the dataflow (sources → transforms → outputs). The skeleton runs on a tiny sample file. Then loading → cleaning → feature or transform steps → outputs and reports → scheduling and config → tests on fixtures. Keep checkpoints fast by using sample data.

**CLI**: see `examples/tasks-app`.

## Monorepos and big apps

Ask which package or area matters. Build that one fully and summarise the others in big-picture steps. The parts not built go in `meta.exclude`, so replay compares only the included scope.
