---
title: 'Make MR merge failures actionable'
type: 'bugfix'
ticket: ''
created: '2026-12-01'
status: 'built'
baseline_revision: '3e5a3e6af53245a5c6312268a1760a4ce2aa12e1'
route: 'oneshot'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `gitlab_merge_mr` is already registered, but a GitLab HTTP 405 is surfaced as a generic tool failure, leaving callers unable to distinguish an unavailable MCP interface from GitLab refusing the merge.

**Approach:** Keep GitLab's documented merge request API method unchanged. Expose the current detailed mergeability state and translate HTTP 405 into a structured `cannot_merge` result with a specific next step, without bypassing GitLab checks.

</frozen-after-approval>

## Code Map

- `src/gitlab_ci_mcp/tools/mrs.py` -- merge preflight and `mr.merge()` call; catches all failures generically today.
- `src/gitlab_ci_mcp/models.py` -- typed MR detail/action schemas.
- `src/gitlab_ci_mcp/formatters.py` -- MR detail markdown rendering.
- `tests/test_tools_mocked.py` -- mocked GitLab API tests using `responses`; add HTTP 405 and detailed-status coverage.

## Tasks & Acceptance

**Execution:**
- [x] `src/gitlab_ci_mcp/tools/mrs.py`, `src/gitlab_ci_mcp/models.py`, `src/gitlab_ci_mcp/formatters.py` -- include `detailed_merge_status`; return a structured refusal on HTTP 405 after requesting a fresh status check; preserve existing merge endpoint and checks.
- [x] `tests/test_tools_mocked.py` -- cover detailed status read and HTTP 405 refusal shape, proving no raw credentials or unrelated API calls are emitted.

**Acceptance Criteria:**
- Given GitLab returns HTTP 405 from the documented merge endpoint, when `gitlab_merge_mr` is called, then MCP returns `cannot_merge` with HTTP status, latest available mergeability details, and actionable guidance.
- Given a normal MR detail response includes `detailed_merge_status`, when it is read, then structured output and markdown expose that value.
- The tool never retries via another HTTP verb and never bypasses GitLab merge rules.

## Implementation Notes

Oneshot: investigation found python-gitlab already sends the documented `PUT .../merge`; GitLab documents HTTP 405 as “the merge request cannot merge.” The defect is loss of actionable mergeability context, not a missing tool registration or wrong HTTP method.

Implementation: expose `detailed_merge_status` in MR read/action results. On HTTP 405, request a merge-status recheck and return `cannot_merge`, HTTP status, current available merge state, refresh outcome, and checks to inspect. The recheck outcome is labeled `requested`, not confirmed-complete, because GitLab may compute it asynchronously. No alternate HTTP method or gate bypass was added.

Verification: full suite `168 passed` on Python 3.14; focused merge tests `2 passed`; Ruff clean; `git diff --check` clean. Python 3.12 execution was attempted but the offline cache lacks the PyYAML 6.0.4 wheel. Quick review reported no findings.

## Verification

**Commands:**
- `uv run --offline --extra dev pytest -q tests/test_tools_mocked.py` -- expected: focused mocked merge API cases pass.
- `uv run --offline --python 3.14 --extra dev pytest -q` -- expected: full suite passes.
- `uv run --offline --extra dev ruff check src/gitlab_ci_mcp/tools/mrs.py src/gitlab_ci_mcp/models.py src/gitlab_ci_mcp/formatters.py tests/test_tools_mocked.py` -- expected: no lint findings.
- `git diff --check` -- expected: clean.
