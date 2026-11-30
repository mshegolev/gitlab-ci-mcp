# Changelog

All notable changes to `gitlab-ci-mcp` are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions use [SemVer](https://semver.org/).

## [0.5.11] — 2026-12-01

### Added
- Add `gitlab_mark_mr_ready` to mark an existing Draft/WIP merge request as
  ready for review, with title preservation, idempotency, and readback.

## [0.5.10] — 2026-12-01

### Fixed
- Merge request HTTP 405 responses now return a structured `cannot_merge`
  result with the latest available detailed merge status and merge-gate guidance.
- Merge request detail output now includes GitLab's `detailed_merge_status`.

## [0.5.9] — 2026-11-30

### Added
- `gitlab_play_manual_job` with an exact `manual` status guard and refreshed job state.
- Project-scoped CI lint and pipeline-creation simulation.
- Bounded pipeline job/downstream diagnostics, test reports, deployment history,
  and byte-window job log reads.

### Changed
- MCP catalog now advertises 32 tools; version metadata is synchronized across
  the Python package and `server.json`.

## [0.5.8] — 2026-11-26

### Added
- Optional `GITLAB_DISABLED_TOOL_GROUPS` configuration to omit selected tool
  groups from MCP discovery while keeping every group enabled by default.
- GitLab compatibility policy listing currently maintained GitLab release
  lines, with tested-version limits documented separately.

### Fixed
- Read schedule variables from the pipeline schedule response. When GitLab
  omits the field, report the schedule ID, detected server version, and
  permission/API compatibility guidance instead of failing on an unsupported
  variables-manager call or reporting an empty set.

## [0.5.7] — 2026-11-25

### Fixed
- Retry incomplete job artifact tree or ZIP responses once from the beginning,
  discard partial results, and return bounded errors for repeated interruptions.
- Bound the complete artifact-list MCP response and normalize timeout, malformed
  archive metadata, corrupt ZIP, and oversized inventory outcomes.

## [0.5.6] — 2026-11-25

### Added
- Read-only `gitlab_list_job_artifacts` and `gitlab_get_job_artifact` tools for
  inspecting one job's artifact archive. Listing uses the GitLab artifacts tree
  endpoint when available and a bounded, in-memory ZIP fallback otherwise;
  file reads return only supported UTF-8 text with explicit size and truncation
  metadata.

## [0.5.5] — 2026-11-03

### Added
- Opt-in Streamable HTTP transport for shared deployments. Every request uses
  the caller's GitLab PAT from `X-GitLab-Token`; stdio remains the default and
  continues to use `GITLAB_TOKEN`.
- Per-user manager/session isolation keyed by GitLab URL, project, and an
  HMAC-only PAT fingerprint, with bounded cache eviction and session cleanup.
- Release workflow runs pytest and Ruff against the exact tag commit before
  publishing through PyPI Trusted Publisher/OIDC.
- Explicit update check: disabled by default and enabled only with
  `MCP_GITLAB_UPDATE_CHECK_ENABLED=true`.

### Fixed
- Pipeline health now distinguishes API failures, incomplete pagination,
  malformed dates, and insufficient comparison data.
- Schedule variable failures and partial writes are reported instead of
  appearing successful.
- Job log regex and output sizes are bounded; MR diff truncation is explicit.
- GitLab tools require explicit project scope unless the legacy fallback is
  explicitly enabled.

## [0.5.4] — 2026-10-30

_Docs-only release: no change under `src/` behaviour._

### Changed
- `docs/claude-code.md`: troubleshooting heading uses a generic `*.example.com` host instead of an internal domain.

## [0.5.3] — 2026-10-29

_Housekeeping release: no change under `src/`; adds CI and tests only._

### Added
- **CI actually runs the tests.** New `.github/workflows/test.yml` (pytest +
  `ruff check` on Python 3.10/3.11/3.12, on every push and PR to `main`). Until
  now the only workflow was `publish.yml`, which builds and uploads on a `v*`
  tag without ever invoking pytest or ruff — which is how 0.5.1 went out green
  while one `mcp` release away from never starting. `ruff format --check` is
  intentionally *not* in the workflow: it flags 5 files of pre-existing drift
  from a newer ruff, and a gate that is red on day one gets disabled on day two.
- **Entry-point smoke tests** (`tests/test_entrypoint.py`, 8 tests). Covers the
  path a real MCP client walks and no other test touched: `console_scripts`
  metadata → `gitlab_ci_mcp.server:main` → `mcp.run()` → stdio → clean exit on
  EOF, plus protocol-level `list_tools()` / `list_resources()` and a check that
  the server builds with no credentials in the environment. Offline; no GitLab,
  no token. Verified mutationally: making `main()` fail at runtime leaves the
  previous 21 tests and `ruff check` green and turns only these red.

### Changed
- `[tool.pytest.ini_options]` in `pyproject.toml` anchors pytest's rootdir at
  the repo, so a stray `pytest.ini` in a parent directory can no longer inject
  its `addopts` and break collection before a test runs.

## [0.5.2] — 2026-08-10

### Fixed
- **Pin `mcp>=1.2,<2`.** `mcp 2.0` removed `mcp.server.fastmcp`, which this
  server imports in six modules. Without an upper bound a clean
  `pip install gitlab-ci-mcp` resolved `mcp 2.0` and the `gitlab-ci-mcp`
  console script died on import with
  `ModuleNotFoundError: No module named 'mcp.server.fastmcp'` — from an MCP
  client this looked like an opaque transport failure, easy to misread as a
  credentials or URL problem. Test collection failed for the same reason.
- `__version__` in `gitlab_ci_mcp/__init__.py` was stuck at `0.5.0` and is now
  back in sync with `pyproject.toml` and `server.json`.

## [0.5.1] — 2026-04-18

### Added
- `mcp-name: io.github.mshegolev/gitlab-ci-mcp` marker in README —
  required for ownership verification when publishing to the official
  [MCP Registry](https://registry.modelcontextprotocol.io/).

## [0.5.0] — 2026-04-17

**Big one.** Every tool is now a fully typed MCP citizen: ``outputSchema``,
``structuredContent``, and the markdown text block you liked are now all
present on every response.

### Added
- **TypedDict output schemas** for all 23 tools (new ``models.py``) —
  FastMCP auto-generates an ``outputSchema`` from the return annotation
  and exposes the typed payload as ``structuredContent`` on every tool
  result.
- **Dual-channel responses via ``CallToolResult``** — the ``content``
  block still carries the compact markdown rendering (context-efficient
  for agents), while ``structuredContent`` carries the full validated
  payload (for clients that can render / process structured data).
- New ``output.py`` with ``ok()`` (builds the ``CallToolResult``) and
  ``fail()`` (raises ``ToolError`` wrapping the actionable error
  message). All 23 tools share this pattern.

### Changed
- **Server split into domain modules**: the 1500-line ``server.py`` is
  now a thin composition point; tools live under ``tools/``
  (``pipelines.py``, ``schedules.py``, ``branches_tags.py``, ``mrs.py``,
  ``repo.py``), MCP resources in ``resources.py``, and shared FastMCP
  instance + lifespan + helpers in ``_mcp.py``.
- Shared helpers ``_get_ci`` / ``_ts`` / ``_is_secret_key`` /
  ``_mask_variables`` renamed without the leading underscore and moved
  to ``_mcp`` (they are no longer single-module private).
- Error path is now uniform: tools raise ``ToolError(errors.handle(…))``
  and FastMCP reports the result as ``isError=True`` — no more
  string-based error returns.

### Removed
- **``response_format`` parameter** (breaking): no longer needed because
  every tool now returns *both* markdown and structured data. Existing
  callers that passed ``response_format='markdown'`` or ``'json'`` must
  drop the argument — markdown remains the text content by default,
  structured data is on ``result.structuredContent``.
- Dead code from ``ci_manager.py``: ``wait_for_pipeline``,
  ``ScheduleCompareResult`` (unused from the MCP path).

### Migration notes (v0.4.x → v0.5.0)
- Tools no longer return plain strings. If you call them programmatically,
  inspect ``result.structuredContent`` for the typed payload and
  ``result.content[0].text`` for the markdown summary.
- Module imports moved: ``from gitlab_ci_mcp.server import mcp`` still
  works, but tool functions now live under ``gitlab_ci_mcp.tools.*``.

## [0.4.2] — 2026-04-17

### Changed
- `warnings.filterwarnings("ignore")` and `urllib3.disable_warnings()` now
  target **only** `urllib3.exceptions.InsecureRequestWarning` so future
  deprecation / runtime warnings from any library still surface.
- `evaluations/questions.xml` — destructive-op questions (trigger / cancel /
  retry / delete / create / merge) reframed as "Which tool should you call
  to …?" to make the routing-only evaluation intent unambiguous. Added a
  top-of-file comment stating harnesses must capture tool names, not execute
  the tools.

## [0.4.1] — 2026-04-17

### Added
- `gitlab_get_job_log` — new `grep_pattern` + `grep_context` parameters for
  regex-filtering large CI logs with surrounding context instead of blindly
  tailing. Falls back to literal substring on invalid regex.
- `errors.handle` — explicit branches for HTTP 429 (rate-limit with wait/retry
  guidance) and 5xx (transient server error, retry hint), applied uniformly
  across Get/Create/Update/Delete exceptions.
- Tests for 429 / 5xx error paths, secret-masking helper, and job-log grep
  parameters.

### Changed
- `gitlab_list_schedules` — expanded secret redaction from `TOKEN`/`PASSWORD`
  to also match `SECRET`, `CREDENTIAL`, `PRIVATE_KEY`, `API_KEY`. Now *masks
  values* (`"***"`) instead of dropping keys, so the agent can still see which
  variables exist on a schedule.
- `evaluations/questions.xml` — added 7 multi-tool composition questions on
  top of the 22 tool-picking ones.

### Fixed
- `tests/test_tools_mocked.py` — removed a leftover `os.environ.pop(v, None)`
  that used the loop variable outside its scope (redundant with
  `monkeypatch.delenv`).

## [0.4.0] — 2026-04-17

### Added
- **Lifespan management** (`asynccontextmanager`) — `python-gitlab` HTTP
  sessions closed cleanly on server shutdown.
- **MCP Context integration** — `gitlab_pipeline_health` and
  `gitlab_get_job_log` are now `async def` and emit `ctx.info` / `ctx.report_progress`
  events, letting clients display progress for the slower operations.
- **MCP Resources** — `gitlab://project/info` (markdown snapshot of the default
  project) and `gitlab://project/ci-config` (raw `.gitlab-ci.yml`).
- Tests for lifespan, async tools' Context parameters, and resource registration.

### Changed
- README: "Design highlights" section extended with Lifespan / Context /
  Resources entries and a "Threading model" subsection documenting why most
  tools remain sync (FastMCP runs them in a worker thread).

## [0.3.1] — 2026-04-17

### Added
- `Examples` section on every remaining tool docstring — all 23 tools now
  include "Use when / Don't use when" guidance for LLM tool-picking.
- `CHANGELOG.md`.
- README section on rate limits and connection reuse.

## [0.3.0] — 2026-04-17

### Added
- **Pagination**: new `gitlab_ci_mcp.pagination` module exposes `page`,
  `per_page`, `total`, `total_pages`, `next_page`, `has_more` on all list
  tools (`list_pipelines`, `list_branches`, `list_tags`,
  `list_merge_requests`, `list_repository_tree`).
- Markdown formatters render a pagination footer with a next-page hint.
- **Docstring `Examples:` sections** on 14 tools covering "Use when / Don't
  use when" — improves agent routing accuracy.
- **Mock tests** (`tests/test_tools_mocked.py`, 7 cases) using the
  `responses` library: happy paths (JSON + markdown), pagination,
  401/404 error paths, missing env, project info markdown shape.
- **Evaluations** (`evaluations/questions.xml`): 22 tool-picking QA pairs
  for agent-level evaluation; plus a minimal runner snippet.

### Changed
- `responses>=0.25` added to dev dependencies.

## [0.2.0] — 2026-04-17

### Added
- Tool annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
  `openWorldHint`) on all 23 tools.
- Pydantic input validation via `typing.Annotated + pydantic.Field` on every
  argument (descriptions, ranges, lengths, Literal enums).
- Dual response format: `response_format='markdown'` (default) or
  `'json'` on read tools.
- New `gitlab_ci_mcp.errors` module — actionable error messages for
  auth / 404 / 403 / 5xx / `ValueError` instead of raw tracebacks.
- New `gitlab_ci_mcp.formatters` module — compact markdown renderings
  for pipelines, jobs, schedules, branches, tags, MRs, diffs, repo tree,
  file content, compare, project info.

### Changed
- FastMCP server name `'gitlab'` → `'gitlab_ci_mcp'` to match
  `{service}_mcp` convention.
- README redesigned with a "Design highlights" section explaining the
  above.

## [0.1.0] — 2026-04-17

### Added
- Initial release. FastMCP server exposing 22 tools over stdio for
  pipelines, schedules, branches, tags, merge requests, repository
  files, and pipeline health. Env-based config, MIT license.
