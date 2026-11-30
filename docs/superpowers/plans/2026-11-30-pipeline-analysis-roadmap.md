# GitLab Pipeline Analysis Roadmap Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Deliver roadmap requirements R1–R6, preserve truthful unknown/error outcomes, then publish one package release after the required verification and review gates.

**Architecture:** Add narrowly scoped read-only tools over GitLab's project CI APIs, reusing the configured `GitLabCIManager`, `python-gitlab` session, structured output, pagination, error conversion, and tool-group registration. Keep manual-job execution isolated behind its existing explicit status check. Bound request parameters and returned payloads at both the tool and manager boundaries.

**Tech Stack:** Python 3.10+, FastMCP, Pydantic, python-gitlab, pytest, responses, Ruff, uv, GitHub Actions, PyPI Trusted Publishing.

**Spec:** `docs/requirements/pipeline-analysis-roadmap.md`; R1 details: `docs/requirements/job-artifact-access.md`.

## Global Constraints

- Missing, inaccessible, expired, truncated, and not-requested evidence are distinct outcomes; do not infer root cause from status alone.
- Keep project scoping, caller permissions, bounded payloads, and existing secret-handling behavior.
- Do not execute or mutate GitLab pipelines, deployments, workloads, or live artifacts. `gitlab_play_manual_job` is the explicitly authorized, narrowly scoped job mutation boundary.
- The owner authorized one package release only after R1–R6 are implemented and R1 passes local tests plus a local installation and MCP verification from this worktree folder.
- Complete requirements in R1–R6 order; finish R1's local-install/MCP gate before beginning R2.
- Keep the user's active checkout and branch; do not switch worktrees or overwrite unrelated changes.

## Review Focus

- API responses with missing or inaccessible fields remain explicitly unknown and never look like success.
- Retried jobs and allowed failures remain distinguishable from the final/current job result.
- Large CI lint, test report, deployment, and log responses remain bounded.
- Cross-project downstream pipelines retain their own project identity and link; inaccessible children are reported unknown.
- Log offsets are byte offsets, advance by returned bytes, and handle UTF-8 boundaries without skipping data.

---

### Task 1: R1 artifact-listing gate

**Files:** verify `src/gitlab_ci_mcp/ci_manager.py`, `src/gitlab_ci_mcp/tools/pipelines.py`, `tests/test_job_artifacts.py`; record the gate in the execution ledger.

**Interfaces:** Consumes the released artifact list/read tools and their existing structured contracts. Produces a checkout-installed MCP package exposing both tools over stdio.

- [x] Verify the focused artifact tests and Ruff.
- [x] Install this checkout into an isolated environment.
- [x] Connect over MCP stdio and verify `tools/list` exposes both artifact tools.

### Task 2: R2 CI lint and simulation

**Files:** create `src/gitlab_ci_mcp/tools/ci_lint.py` and `tests/test_ci_lint.py`; modify `ci_manager.py`, `models.py`, tool imports/registration, tool-group membership, smoke/entrypoint tests, and README.

**Interfaces:** Produce `gitlab_lint_ci_config(project_path, content?, content_ref?, simulate?, dry_run_ref?)` using `POST /projects/:id/ci/lint` for candidate content and the context-aware project endpoint for repository configuration. Return validity, bounded errors/warnings, and simulated job summaries; withhold merged YAML and job scripts so the tool does not echo arbitrary config literals. State that simulation does not execute scripts or deploy.

- [x] Test valid/invalid candidates, project-context includes, simulation job results, response bounds, and API errors.
- [x] Run targeted tests, full tests, Ruff, and diff checks.

### Task 3: R3 pipeline job and downstream diagnosis

**Files:** create `src/gitlab_ci_mcp/tools/pipeline_diagnostics.py` and `tests/test_pipeline_diagnostics.py`; modify manager/models/registration/docs.

**Interfaces:** Produce `gitlab_get_pipeline_diagnostics(project_path, pipeline_id, max_jobs)` with pipeline status, bounded job attempts including retried jobs, allow-failure/runner-wait details, bridge jobs, and separately scoped downstream pipeline status. Missing or inaccessible evidence is `unknown`.

- [x] Test failed vs allowed failures, retried history, queue/resource waits, child and cross-project downstream links, and access failures.
- [x] Run targeted tests, full tests, Ruff, and diff checks.

### Task 4: R4 test reports

**Files:** create `src/gitlab_ci_mcp/tools/test_reports.py` and `tests/test_test_reports.py`; modify manager/models/registration/docs.

**Interfaces:** Produce a bounded pipeline test report summary and failed-test detail reader using GitLab's test report and test report summary endpoints; preserve failure output/stack traces with explicit caps and unavailable states.

- [x] Test populated reports, failed cases and stack traces, empty/unavailable reports, API errors, pagination and output caps.
- [x] Run targeted tests, full tests, Ruff, and diff checks.

### Task 5: R5 deployment history

**Files:** create `src/gitlab_ci_mcp/tools/deployments.py` and `tests/test_deployments.py`; modify manager/models/registration/docs.

**Interfaces:** Produce `gitlab_list_deployments(project_path, environment?, status?, limit)` through the read-only deployments API. Return environment, status, ref, SHA, timestamps, and available pipeline/job IDs and URLs; absent correlations remain null/unknown.

- [x] Test filters, bounded pagination, pipeline/job correlations, missing associations, and API errors.
- [x] Run targeted tests, full tests, Ruff, and diff checks.

### Task 6: R6 byte-window job logs

**Files:** modify `src/gitlab_ci_mcp/ci_manager.py`, `src/gitlab_ci_mcp/tools/pipelines.py`, `src/gitlab_ci_mcp/models.py`, `tests/test_hardening.py`, `tests/test_smoke.py`, and README.

**Interfaces:** Extend `gitlab_get_job_log` with `byte_offset` and bounded `byte_limit`, returning start/end offsets, total bytes, truncation, and next-window guidance. Use GitLab's trace API range parameters; preserve the existing tail/grep mode when callers omit offsets.

- [x] Test first/middle/final windows, empty/end offsets, UTF-8 boundary decoding, cap enforcement, and current tail/grep compatibility.
- [x] Run targeted tests, full tests, Ruff, and diff checks.

### Task 7: Whole-branch review, release, and client update instructions

**Files:** version authorities, release documentation, and roadmap gate record as required by the repository's current release workflow.

- [ ] Review the complete branch; fix any critical/important findings with regression tests.
- [ ] Run the full test, lint, build, and installed MCP checks on the final source.
- [ ] Push the reviewed branch, merge the PR, set a new version consistently, and publish only the matching tag through the existing PyPI workflow.
- [ ] Verify the published package/version and report exact MCP client restart/update steps. Do not print secrets or PATs.
