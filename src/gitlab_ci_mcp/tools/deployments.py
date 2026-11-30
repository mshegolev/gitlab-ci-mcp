"""Read-only deployment history for GitLab projects."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server.fastmcp import Context
from pydantic import Field

from gitlab_ci_mcp import output
from gitlab_ci_mcp._mcp import get_ci, mcp
from gitlab_ci_mcp.models import DeploymentsListOutput

_MAX_LIMIT = 100
_MAX_TEXT = 512
_MAX_URL = 2_048
_DEPLOYMENT_STATUSES = {"created", "running", "success", "failed", "canceled", "skipped", "blocked"}


def _text(value: Any, maximum: int = _MAX_TEXT) -> str | None:
    return value[:maximum] if isinstance(value, str) else None


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _timestamp(value: Any) -> str | None:
    return value[:64] if isinstance(value, str) else None


def _normalize(row: dict[str, Any]) -> dict[str, Any]:
    env = row.get("environment") if isinstance(row.get("environment"), dict) else None
    job = row.get("deployable") if isinstance(row.get("deployable"), dict) else None
    pipeline = job.get("pipeline") if job and isinstance(job.get("pipeline"), dict) else None
    pipeline_id = _number(pipeline.get("id")) if pipeline else None
    job_id = _number(job.get("id")) if job else None
    return {
        "id": _number(row.get("id")) or 0,
        "status": _text(row.get("status"), 64) or "unknown",
        "ref": _text(row.get("ref")),
        "sha": _text(row.get("sha"), 128),
        "created_at": _timestamp(row.get("created_at")),
        "updated_at": _timestamp(row.get("updated_at")),
        "environment": {
            "id": _number(env.get("id")),
            "name": _text(env.get("name")),
            "external_url": _text(env.get("external_url"), _MAX_URL),
        } if env else None,
        "job": {
            "id": job_id,
            "name": _text(job.get("name")) if job else None,
            "status": _text(job.get("status"), 64) if job else None,
            "started_at": _timestamp(job.get("started_at")) if job else None,
            "finished_at": _timestamp(job.get("finished_at")) if job else None,
            "web_url": _text(job.get("web_url"), _MAX_URL) if job else None,
            "evidence": "available" if job_id is not None else "unknown",
        },
        "pipeline": {
            "id": pipeline_id,
            "status": _text(pipeline.get("status"), 64) if pipeline else None,
            "ref": _text(pipeline.get("ref")) if pipeline else None,
            "sha": _text(pipeline.get("sha"), 128) if pipeline else None,
            "web_url": _text(pipeline.get("web_url"), _MAX_URL) if pipeline else None,
            "evidence": "available" if pipeline_id is not None else "unknown",
        },
    }


@mcp.tool(
    name="gitlab_list_deployments",
    annotations={"title": "List GitLab Deployments", "readOnlyHint": True,
                 "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    structured_output=True,
)
def gitlab_list_deployments(
    project_path: Annotated[str, Field(description="GitLab project path.", min_length=1)],
    environment: Annotated[
        str | None,
        Field(default=None, max_length=255, description="Optional environment name filter."),
    ] = None,
    status: Annotated[
        Literal["created", "running", "success", "failed", "canceled", "skipped", "blocked"] | None,
        Field(default=None, description="Optional deployment status filter."),
    ] = None,
    limit: Annotated[int, Field(default=20, ge=1, le=100, description="Maximum deployments to return (1–100).")]=20,
    ctx: Context | None = None,
) -> DeploymentsListOutput:
    """List recent project deployment records and available job/pipeline links."""
    try:
        if environment is not None and not environment.strip():
            raise ValueError("environment must not be empty when provided")
        if status is not None and status not in _DEPLOYMENT_STATUSES:
            raise ValueError("unsupported deployment status")
        ci = get_ci(project_path, ctx=ctx)
        rows = ci.list_deployments(environment=environment, status=status, limit=limit)
        deployments = [_normalize(row) for row in rows[:limit]]
        data: DeploymentsListOutput = {
            "project": project_path,
            "count": len(deployments),
            "limit": limit,
            "environment_filter": environment,
            "status_filter": status,
            "deployments": deployments,
            # A full page may have more rows; the API's pagination headers aren't exposed by http_get.
            "truncated": len(rows) >= limit,
        }
        md = f"# Deployments for {project_path}: {len(deployments)} returned"
        if data["truncated"]:
            md += f" (limit {limit} reached; more may exist)"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"listing deployments for {project_path}")
