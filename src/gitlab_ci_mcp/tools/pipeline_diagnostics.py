"""Read-only diagnosis for pipeline jobs and downstream trigger jobs."""

from __future__ import annotations

from typing import Annotated

from mcp.server.fastmcp import Context
from pydantic import Field

from gitlab_ci_mcp import output
from gitlab_ci_mcp._mcp import get_ci, mcp
from gitlab_ci_mcp.models import PipelineDiagnosticsOutput


@mcp.tool(
    name="gitlab_get_pipeline_diagnostics",
    annotations={
        "title": "Diagnose GitLab Pipeline Jobs",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_get_pipeline_diagnostics(
    project_path: Annotated[str, Field(description="GitLab project path (e.g. 'my-org/my-repo').", min_length=1)],
    pipeline_id: Annotated[int, Field(description="Numeric pipeline ID.", gt=0)],
    max_jobs: Annotated[
        int,
        Field(default=50, ge=1, le=100, description="Maximum job attempts and trigger jobs to return (1–100)."),
    ] = 50,
    ctx: Context | None = None,
) -> PipelineDiagnosticsOutput:
    """Return bounded job attempts, allowed-failure states, runner waits and downstream evidence.

    Retries are included and grouped by job name and stage. GitLab's returned
    downstream pipeline status is kept separate from the trigger job status;
    absent or inaccessible downstream details are marked ``unknown``.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        data: PipelineDiagnosticsOutput = ci.get_pipeline_diagnostics(pipeline_id, max_jobs)
        jobs = data["jobs"]
        downstream = data["downstream_pipelines"]
        md = (
            f"# Pipeline [{data['pipeline']['id']}]({data['pipeline']['web_url']}) — {data['pipeline']['status']}"
            f"\n\nJob attempts: {len(jobs)}"
            f" · downstream pipelines: {len(downstream)} ({data['downstream_evidence']} evidence)."
        )
        if data["jobs_truncated"]:
            md += f"\nJob list reached the limit of {max_jobs}; more jobs may exist."
        if data["downstream_truncated"]:
            md += f"\nTrigger-job list reached the limit of {max_jobs}; more triggers may exist."
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"diagnosing pipeline {pipeline_id}")
