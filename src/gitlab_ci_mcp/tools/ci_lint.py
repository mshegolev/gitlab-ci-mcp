"""Read-only GitLab CI lint and pipeline-creation simulation."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.fastmcp import Context
from pydantic import Field

from gitlab_ci_mcp import output
from gitlab_ci_mcp._mcp import get_ci, mcp
from gitlab_ci_mcp.models import CiLintJobSummary, CiLintOutput

_MAX_JOBS = 100
_MAX_MESSAGES = 16
_MAX_MESSAGE_CHARS = 1_000
_MAX_JOB_NAME_CHARS = 512


def _messages(value: Any, field: str) -> tuple[list[str], bool]:
    if value is None:
        return [], False
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"GitLab CI lint response has an invalid {field} field")
    messages = [item[:_MAX_MESSAGE_CHARS] for item in value[:_MAX_MESSAGES]]
    truncated = len(value) > _MAX_MESSAGES or any(len(item) > _MAX_MESSAGE_CHARS for item in value)
    return messages, truncated


def _jobs(value: Any) -> tuple[list[CiLintJobSummary], int, bool]:
    if value is None:
        return [], 0, False
    if not isinstance(value, list):
        raise ValueError("GitLab CI lint response has an invalid jobs field")
    jobs: list[CiLintJobSummary] = []
    for item in value[:_MAX_JOBS]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError("GitLab CI lint response contains an invalid job entry")
        jobs.append(
            {
                "name": item["name"][:_MAX_JOB_NAME_CHARS],
                "stage": item.get("stage", "")[:128] if isinstance(item.get("stage"), str) else None,
                "when": item.get("when", "")[:64] if isinstance(item.get("when"), str) else None,
                "allow_failure": item.get("allow_failure") if isinstance(item.get("allow_failure"), bool) else None,
            }
        )
    return jobs, len(value), len(value) > _MAX_JOBS


@mcp.tool(
    name="gitlab_lint_ci_config",
    annotations={
        "title": "Lint GitLab CI Configuration",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_lint_ci_config(
    project_path: Annotated[str, Field(description="GitLab project path (e.g. 'my-org/my-repo').", min_length=1)],
    content: Annotated[
        str | None,
        Field(default=None, max_length=100_000, description="Optional candidate .gitlab-ci.yml content to validate."),
    ] = None,
    content_ref: Annotated[
        str | None,
        Field(default=None, max_length=255, description="Repository branch, tag, or SHA for existing config."),
    ] = None,
    simulate: Annotated[
        bool,
        Field(default=False, description="Simulate pipeline creation; GitLab does not run scripts or deploy."),
    ] = False,
    dry_run_ref: Annotated[
        str | None,
        Field(default=None, max_length=255, description="Branch or tag context for pipeline creation simulation."),
    ] = None,
    ctx: Context | None = None,
) -> CiLintOutput:
    """Lint candidate YAML or the project's current config, optionally simulating job creation.

    The call uses GitLab's project-scoped CI Lint API, so project variables and
    local includes are resolved by GitLab. Simulation only creates a proposed
    job list; it does not execute scripts, trigger a pipeline, or deploy.
    Returned jobs omit scripts and the merged YAML to avoid echoing arbitrary
    configuration literals.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        response = ci.lint_ci_config(content, content_ref, simulate, dry_run_ref)
        if not isinstance(response, dict) or not isinstance(response.get("valid"), bool):
            raise ValueError("GitLab CI lint response is missing a boolean valid field")
        errors, errors_truncated = _messages(response.get("errors"), "errors")
        warnings, warnings_truncated = _messages(response.get("warnings"), "warnings")
        jobs, jobs_count, jobs_truncated = _jobs(response.get("jobs"))
        data: CiLintOutput = {
            "project": project_path,
            "config_source": "candidate" if content is not None else "repository",
            "valid": response["valid"],
            "simulated": simulate,
            "errors": errors,
            "warnings": warnings,
            "jobs_count": jobs_count,
            "jobs": jobs,
            "errors_truncated": errors_truncated,
            "warnings_truncated": warnings_truncated,
            "jobs_truncated": jobs_truncated,
            "status_note": (
                "Pipeline creation was simulated; no scripts ran and no deployment occurred."
                if simulate
                else "Static CI configuration validation only; no pipeline was created."
            ),
        }
        validity = "valid" if data["valid"] else "invalid"
        md = f"# CI configuration — {validity}\n\nProject: `{project_path}` · source: {data['config_source']}"
        md += f"\nErrors: {len(errors)} · warnings: {len(warnings)} · proposed jobs: {jobs_count}."
        md += f"\n\n{data['status_note']}"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, "linting CI configuration")
