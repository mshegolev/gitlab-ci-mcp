"""Pipeline, job, and health tools."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult
from pydantic import Field

from gitlab_ci_mcp import formatters, output, pagination
from gitlab_ci_mcp._mcp import ProjectPath, get_ci, mcp, ts
from gitlab_ci_mcp.ci_manager import MAX_JOB_ARTIFACT_LIST_BYTES
from gitlab_ci_mcp.errors import ArtifactOperationError
from gitlab_ci_mcp.models import (
    HealthOutput,
    JobArtifactReadOutput,
    JobArtifactsListOutput,
    JobLogOutput,
    JobsListOutput,
    ManualJobActionResult,
    PipelineActionResult,
    PipelineDetailOutput,
    PipelinesListOutput,
    PipelineSummary,
)

_MAX_JOB_LOG_BYTES = 2_000_000
_MAX_JOB_LOG_OUTPUT_BYTES = 256_000
_MAX_GREP_MATCHES = 1_000
_REGEX_TIMEOUT_SECONDS = 1.0


def _regex_match_indexes(
    pattern: str,
    lines: list[str],
    timeout: float = _REGEX_TIMEOUT_SECONDS,
    max_matches: int = _MAX_GREP_MATCHES,
) -> tuple[list[int], bool]:
    """Run untrusted regex work in a killable subprocess with a hard deadline."""
    worker = (
        "import json,re,sys; p=json.load(sys.stdin); r=re.compile(p['pattern']); "
        "m=[]; "
        "\nfor i,line in enumerate(p['lines']):\n"
        " if r.search(line):\n"
        "  m.append(i)\n"
        "  if len(m)>p['max_matches']: break\n"
        "json.dump(m,sys.stdout)"
    )
    payload = json.dumps({"pattern": pattern, "lines": lines, "max_matches": max_matches})
    try:
        completed = subprocess.run(
            [sys.executable, "-c", worker],
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"grep_pattern timed out after {timeout:g} seconds") from exc
    indexes = json.loads(completed.stdout)
    truncated = len(indexes) > max_matches
    return indexes[:max_matches], truncated


def _bounded_log_output(lines: list[str], max_bytes: int = _MAX_JOB_LOG_OUTPUT_BYTES) -> tuple[str, bool]:
    raw = "\n".join(lines).encode("utf-8")
    if len(raw) <= max_bytes:
        return raw.decode("utf-8"), False
    marker = b"\n[output truncated; showing tail]"
    budget = max(0, max_bytes - len(marker))
    tail = raw[-budget:] if budget else b""
    return tail.decode("utf-8", errors="replace") + marker.decode(), True


PipelineStatus = Literal[
    "created",
    "waiting_for_resource",
    "preparing",
    "pending",
    "running",
    "success",
    "failed",
    "canceled",
    "skipped",
    "manual",
    "scheduled",
]
PipelineSource = Literal[
    "push",
    "web",
    "trigger",
    "schedule",
    "api",
    "external",
    "pipeline",
    "chat",
    "webide",
    "merge_request_event",
    "external_pull_request_event",
    "parent_pipeline",
    "ondemand_dast_scan",
    "ondemand_dast_validation",
]


@mcp.tool(
    name="gitlab_list_pipelines",
    annotations={
        "title": "List GitLab Pipelines",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_list_pipelines(
    ref: Annotated[
        str | None,
        Field(default=None, description="Filter by branch or tag name (e.g. 'master').", max_length=255),
    ] = None,
    status: Annotated[PipelineStatus | None, Field(default=None, description="Filter by pipeline status.")] = None,
    source: Annotated[
        PipelineSource | None, Field(default=None, description="Filter by pipeline trigger source.")
    ] = None,
    per_page: Annotated[int, Field(default=20, ge=1, le=100, description="Items per page (1–100).")] = 20,
    page: Annotated[int, Field(default=1, ge=1, description="1-based page number.")] = 1,
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> PipelinesListOutput:
    """List recent pipelines of a project, newest first.

    Use for triage ("show failed pipelines on master"), release readiness checks,
    or feeding pipeline IDs into follow-up calls. Read-only and idempotent.

    Returns ``PipelinesListOutput``: ``project``, ``count``, ``pagination`` and
    ``pipelines[]`` (each ``PipelineSummary``). The tool result additionally
    carries a markdown table in its text content.

    Examples:
        - "Show failed pipelines on master" → ``status='failed'``, ``ref='master'``
        - "Last nightly schedule runs" → ``source='schedule'``
        - "Second page of pipelines" → ``page=2``
        - Don't use when you have a specific pipeline ID — use ``gitlab_get_pipeline`` instead.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        kwargs: dict[str, Any] = {"per_page": per_page, "page": page, "get_all": False}
        if ref:
            kwargs["ref"] = ref
        if status:
            kwargs["status"] = status
        if source:
            kwargs["source"] = source
        pipelines = ci.project.pipelines.list(**kwargs)
        summaries: list[PipelineSummary] = [
            {
                "id": p.id,
                "status": p.status,
                "ref": p.ref,
                "source": getattr(p, "source", None),
                "created_at": ts(p.created_at),
                "duration": getattr(p, "duration", None),
                "web_url": p.web_url,
            }
            for p in pipelines
        ]
        data: PipelinesListOutput = {
            "project": ci.project_path,
            "count": len(pipelines),
            "pagination": pagination.extract(pipelines),
            "pipelines": summaries,
        }
        return output.ok(data, formatters.pipelines_list(data))  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, "listing pipelines")


@mcp.tool(
    name="gitlab_get_pipeline",
    annotations={
        "title": "Get GitLab Pipeline",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_get_pipeline(
    pipeline_id: Annotated[int, Field(description="Numeric pipeline ID (not ``iid``).", gt=0)],
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> PipelineDetailOutput:
    """Get a single pipeline with full timing details.

    Useful right after ``gitlab_list_pipelines`` — lists only return summaries.
    Returns status, ref, source, durations (queued/total), and started/finished timestamps.

    Examples:
        - "Why was pipeline 123 slow" → check ``queued_duration`` and ``duration`` fields
        - "Is pipeline 456 still running" → look at ``status``
        - Don't use to see individual jobs — use ``gitlab_get_pipeline_jobs``.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        p = ci.project.pipelines.get(pipeline_id)
        data: PipelineDetailOutput = {
            "id": p.id,
            "status": p.status,
            "ref": p.ref,
            "source": getattr(p, "source", None),
            "created_at": ts(p.created_at),
            "updated_at": ts(getattr(p, "updated_at", None)),
            "started_at": ts(getattr(p, "started_at", None)),
            "finished_at": ts(getattr(p, "finished_at", None)),
            "duration": getattr(p, "duration", None),
            "queued_duration": getattr(p, "queued_duration", None),
            "web_url": p.web_url,
        }
        return output.ok(data, formatters.pipeline_detail(data))  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"getting pipeline {pipeline_id}")


@mcp.tool(
    name="gitlab_get_pipeline_jobs",
    annotations={
        "title": "List Pipeline Jobs",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_get_pipeline_jobs(
    pipeline_id: Annotated[int, Field(description="Numeric pipeline ID.", gt=0)],
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> JobsListOutput:
    """List jobs of a pipeline with stage, status, duration and web URL.

    Use after noticing a failed pipeline to drill down into which specific job
    broke and fetch its log via ``gitlab_get_job_log``.

    Examples:
        - "What jobs are in pipeline 123" → ``pipeline_id=123``
        - "Which job failed in pipeline 456" → filter result by ``status='failed'`` client-side
        - Don't use for overall pipeline status — use ``gitlab_get_pipeline`` instead.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        jobs = ci.get_pipeline_jobs(pipeline_id)
        data: JobsListOutput = {"pipeline_id": pipeline_id, "jobs_count": len(jobs), "jobs": jobs}
        return output.ok(data, formatters.pipeline_jobs(data))  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"listing jobs of pipeline {pipeline_id}")


@mcp.tool(
    name="gitlab_play_manual_job",
    annotations={
        "title": "Play Manual GitLab Job",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_play_manual_job(
    job_id: Annotated[int, Field(description="Numeric job ID from gitlab_get_pipeline_jobs.", gt=0)],
    project_path: Annotated[str, Field(description="GitLab project path (e.g. 'my-org/my-repo').", min_length=1)],
    ctx: Context | None = None,
) -> ManualJobActionResult:
    """Start one explicitly selected manual job.

    The job is fetched first and must still have status ``manual``. This tool
    never guesses a job from a pipeline and refuses already-running or finished
    jobs, so a stale job ID cannot silently trigger another operation.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        result = ci.play_manual_job(job_id)
        data: ManualJobActionResult = {
            "job_id": result.job_id,
            "name": result.name,
            "stage": result.stage,
            "status": result.status,
            "web_url": result.web_url,
            "status_note": "manual job started — poll gitlab_get_pipeline_jobs for progress",
        }
        md = f"▶ Job [{result.name}]({result.web_url}) [{result.job_id}] started — {result.status}"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"playing manual job {job_id}")


@mcp.tool(
    name="gitlab_get_job_log",
    annotations={
        "title": "Get Job Log",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
async def gitlab_get_job_log(
    job_id: Annotated[int, Field(description="Numeric job ID (from ``gitlab_get_pipeline_jobs``).", gt=0)],
    byte_offset: Annotated[
        int | None,
        Field(
            default=None,
            ge=0,
            description="Read this byte offset from the start of the trace; selects byte-window mode.",
        ),
    ] = None,
    byte_limit: Annotated[
        int | None,
        Field(default=None, ge=1, le=512_000, description="Maximum bytes for byte-window mode (1–512000)."),
    ] = None,
    tail: Annotated[
        int,
        Field(default=100, ge=1, le=5000, description="Return only the last N lines (1–5000, default 100)."),
    ] = 100,
    grep_pattern: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Optional regex — when set, returns only lines matching the pattern (with ``grep_context`` "
                "surrounding lines) instead of the tail. Great for finding errors in huge logs without "
                "downloading everything. Invalid regex falls back to literal substring match."
            ),
            max_length=500,
        ),
    ] = None,
    grep_context: Annotated[
        int,
        Field(default=3, ge=0, le=20, description="Surrounding lines to include around each grep match (0–20)."),
    ] = 3,
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> JobLogOutput:
    """Fetch the trace/log of a job, with optional regex filter.

    Two modes:

    * Default: return the last ``tail`` lines (token-efficient, good for
      "why did this just fail?").
    * With ``grep_pattern``: return only matching lines with
      ``grep_context`` surrounding lines on each side — ideal for finding
      "ERROR" / "Traceback" in megabyte-scale CI logs without pulling the
      whole trace into context.
    * With ``byte_offset``: return one range window and the next offset when
      more bytes remain. This mode cannot be combined with grep or a non-default tail.

    Examples:
        - "Why did job 789 fail" → default tail=100, look at the end of the log
        - "Show me the first stage output of job 789" → ``tail=5000`` and scan for stage separator
        - "Find every Traceback in job 789" → ``grep_pattern='Traceback'``, ``grep_context=5``
        - "All ERROR lines from job 789" → ``grep_pattern='ERROR|FAIL'``
    """
    try:
        if byte_offset is not None or byte_limit is not None:
            if byte_offset is None:
                raise ValueError("byte_offset is required when byte_limit is provided")
            if grep_pattern is not None or tail != 100:
                raise ValueError("byte-window mode cannot be combined with grep_pattern or a non-default tail")
            selected_limit = 64_000 if byte_limit is None else byte_limit
            if selected_limit > 512_000:
                raise ValueError("byte_limit must not exceed 512000")
            if ctx:
                await ctx.info(f"Fetching bytes {byte_offset}–{byte_offset + selected_limit} of job {job_id}")
            ci = await asyncio.to_thread(get_ci, project_path, ctx=ctx)
            window = await asyncio.to_thread(
                ci.get_job_log_window,
                job_id,
                byte_offset=byte_offset,
                byte_limit=selected_limit,
            )
            next_offset = window["next_offset"]
            instruction = (
                f"Read the next window with byte_offset={next_offset} and byte_limit={selected_limit}."
                if next_offset is not None
                else None
            )
            data: JobLogOutput = {
                "job_id": job_id,
                "log": window["content"],
                "byte_range_start": window["start"],
                "byte_range_end": window["end"],
                "total_bytes": window["total_bytes"],
                "truncated": window["truncated"],
                "next_offset": next_offset,
                "system_instruction": instruction,
                "bytes_read": window["end"] - window["start"],
                "output_truncated": False,
            }
            md = (
                f"Job {job_id} log bytes {window['start']}–{window['end']} of "
                f"{window['total_bytes'] if window['total_bytes'] is not None else 'unknown'}"
            )
            if instruction:
                md += f". {instruction}"
            return output.ok(data, md)  # type: ignore[return-value]

        if ctx:
            hint = f"grep={grep_pattern!r}" if grep_pattern else f"tail={tail}"
            await ctx.info(f"Fetching log of job {job_id} ({hint})")
        ci = await asyncio.to_thread(get_ci, project_path, ctx=ctx)
        log, source_truncated, bytes_read, total = await asyncio.to_thread(
            ci.get_job_log_bounded, job_id, _MAX_JOB_LOG_BYTES
        )
        lines = log.splitlines()

        matched_count: int | None = None
        matches_truncated = False
        output_truncated = source_truncated
        if grep_pattern:
            try:
                re.compile(grep_pattern)
                matches, matches_truncated = await asyncio.to_thread(_regex_match_indexes, grep_pattern, lines)
            except re.error:
                needle = grep_pattern
                matches = []
                for i, line in enumerate(lines):
                    if needle in line:
                        matches.append(i)
                        if len(matches) > _MAX_GREP_MATCHES:
                            break
                matches_truncated = len(matches) > _MAX_GREP_MATCHES
            matched_count = len(matches)
            keep: set[int] = set()
            for i in matches:
                for j in range(max(0, i - grep_context), min(total, i + grep_context + 1)):
                    keep.add(j)
            lines = [lines[i] for i in sorted(keep)]
        elif tail and tail < total:
            lines = lines[-tail:]

        log_output, response_truncated = _bounded_log_output(lines)
        output_truncated = output_truncated or matches_truncated or response_truncated

        data: JobLogOutput = {
            "job_id": job_id,
            "total_lines": total,
            "showing_last": len(lines),
            "log": log_output,
        }
        if grep_pattern:
            data["grep_pattern"] = grep_pattern
            data["grep_matches"] = matched_count or 0
        data["truncated"] = source_truncated
        data["bytes_read"] = bytes_read
        data["matches_truncated"] = matches_truncated
        data["output_truncated"] = output_truncated
        return output.ok(data, formatters.job_log(data))  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"getting log of job {job_id}")


@mcp.tool(
    name="gitlab_list_job_artifacts",
    annotations={
        "title": "List Job Artifacts",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
async def gitlab_list_job_artifacts(
    job_id: Annotated[int, Field(description="Positive numeric GitLab job ID.", gt=0)],
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> JobArtifactsListOutput:
    """List relative paths, types, and sizes of files in one job's artifacts archive."""
    try:
        if ctx:
            await ctx.info(f"Listing artifacts for job {job_id}")
        ci = await asyncio.to_thread(get_ci, project_path, ctx=ctx)
        listing = await asyncio.to_thread(ci.list_job_artifacts, job_id)
        entries = listing["artifacts"]
        data: JobArtifactsListOutput = {
            "project": ci.project_path,
            "job_id": job_id,
            "count": len(entries),
            "artifacts": entries,
            "source": listing["source"],
            "unsafe_entries_omitted": listing["unsafe_entries_omitted"],
        }
        markdown = formatters.job_artifacts(data)
        encoded_response = json.dumps(
            {"structuredContent": data, "content": [{"type": "text", "text": markdown}]},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded_response) > MAX_JOB_ARTIFACT_LIST_BYTES:
            raise ArtifactOperationError(
                f"Artifact response for job {job_id} exceeds the {MAX_JOB_ARTIFACT_LIST_BYTES}-byte listing limit."
            )
        return output.ok(data, markdown)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"listing artifacts for job {job_id}")


@mcp.tool(
    name="gitlab_get_job_artifact",
    annotations={
        "title": "Get Job Artifact",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
async def gitlab_get_job_artifact(
    job_id: Annotated[int, Field(description="Positive numeric GitLab job ID.", gt=0)],
    artifact_path: Annotated[
        str,
        Field(description="Safe relative file path inside the job artifacts archive.", min_length=1, max_length=1024),
    ],
    max_bytes: Annotated[
        int,
        Field(default=1_000_000, ge=1, le=2_000_000, description="Maximum UTF-8 response bytes (1–2,000,000)."),
    ] = 1_000_000,
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> JobArtifactReadOutput:
    """Read one UTF-8 text file from a job archive with a bounded response."""
    try:
        if ctx:
            await ctx.info(f"Reading artifact {artifact_path!r} from job {job_id}")
        ci = await asyncio.to_thread(get_ci, project_path, ctx=ctx)
        result = await asyncio.to_thread(ci.get_job_artifact, job_id, artifact_path, max_bytes)
        data: JobArtifactReadOutput = {
            "project": ci.project_path,
            "job_id": job_id,
            "artifact_path": artifact_path,
            **result,
        }
        return output.ok(data, formatters.job_artifact(data))  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"reading artifact {artifact_path!r} from job {job_id}")


@mcp.tool(
    name="gitlab_trigger_pipeline",
    annotations={
        "title": "Trigger Pipeline",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_trigger_pipeline(
    ref: Annotated[
        str, Field(default="master", description="Branch or tag to run the pipeline on.", min_length=1, max_length=255)
    ] = "master",
    variables: Annotated[
        dict[str, str] | None,
        Field(default=None, description="Optional CI variables to pass to the pipeline (``{key: value}``)."),
    ] = None,
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> PipelineActionResult:
    """Create a new pipeline on the given ref, optionally with CI variables.

    **Not idempotent**: each call creates a new pipeline. Consumes minutes on
    your runners — avoid calling in loops.

    Examples:
        - "Run the pipeline on master" → default (``ref='master'``)
        - "Run the pipeline on feature/x with DEBUG=1" → ``ref='feature/x'``, ``variables={'DEBUG': '1'}``
        - Don't call to retry — use ``gitlab_retry_pipeline`` which keeps the same pipeline ID.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        result = ci.trigger_pipeline(ref=ref, variables=variables)
        data: PipelineActionResult = {
            "pipeline_id": result.pipeline_id,
            "status": result.status,
            "ref": result.ref,
            "web_url": result.web_url,
            "created_at": result.created_at,
            "status_note": "pipeline created — poll gitlab_get_pipeline for progress",
        }
        md = f"✔ Pipeline [{data['pipeline_id']}]({data['web_url']}) created on `{data['ref']}` — {data['status']}"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"triggering pipeline on {ref}")


@mcp.tool(
    name="gitlab_retry_pipeline",
    annotations={
        "title": "Retry Failed Jobs of Pipeline",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_retry_pipeline(
    pipeline_id: Annotated[int, Field(description="Pipeline ID to retry failed jobs for.", gt=0)],
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> PipelineActionResult:
    """Retry all failed jobs of an existing pipeline.

    Creates new job runs (new history entries). Safe to call when the pipeline
    has at least one failed/canceled job; has no effect if everything already
    passed.

    Examples:
        - "Retry the failed jobs in pipeline 123" → ``pipeline_id=123``
        - Don't use to rerun a successful pipeline — use ``gitlab_trigger_pipeline`` instead.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        pipeline = ci.project.pipelines.get(pipeline_id)
        pipeline.retry()
        pipeline.refresh()
        data: PipelineActionResult = {
            "pipeline_id": pipeline.id,
            "status": pipeline.status,
            "web_url": pipeline.web_url,
        }
        md = f"↻ Pipeline [{pipeline.id}]({pipeline.web_url}) retried — {pipeline.status}"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"retrying pipeline {pipeline_id}")


@mcp.tool(
    name="gitlab_cancel_pipeline",
    annotations={
        "title": "Cancel Running Pipeline",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_cancel_pipeline(
    pipeline_id: Annotated[int, Field(description="Pipeline ID to cancel.", gt=0)],
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> PipelineActionResult:
    """Cancel a running pipeline. In-flight jobs will be interrupted.

    Destructive for *in-progress* work. Cancelling an already-finished pipeline
    is a no-op.

    Examples:
        - "Pipeline 123 is stuck, cancel it" → ``pipeline_id=123``
        - Don't use on finished pipelines — no effect; use ``gitlab_retry_pipeline``
          if you want to rerun it.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        pipeline = ci.project.pipelines.get(pipeline_id)
        pipeline.cancel()
        pipeline.refresh()
        data: PipelineActionResult = {
            "pipeline_id": pipeline.id,
            "status": pipeline.status,
            "web_url": pipeline.web_url,
        }
        md = f"✘ Pipeline [{pipeline.id}]({pipeline.web_url}) cancelled — {pipeline.status}"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"cancelling pipeline {pipeline_id}")


@mcp.tool(
    name="gitlab_pipeline_health",
    annotations={
        "title": "Pipeline Health Report",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
async def gitlab_pipeline_health(
    ref: Annotated[
        str, Field(default="master", description="Branch to analyse.", min_length=1, max_length=255)
    ] = "master",
    source: Annotated[
        PipelineSource,
        Field(default="schedule", description="Pipeline source to include (typically 'schedule' or 'push')."),
    ] = "schedule",
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> HealthOutput:
    """Aggregate success rate over 7 and 30 days with a trend indicator.

    Great for stand-ups and on-call hand-offs. Returns success rate %, totals,
    last-10 statuses and a trend (``up``/``down``/``flat``).

    Emits progress via the MCP Context (``info`` log + ``report_progress``) —
    useful in IDEs that show per-tool progress bars.

    Examples:
        - "How stable is master" → default (``ref='master'``, ``source='schedule'``)
        - "Push-driven pipeline health" → ``source='push'``
        - Don't use for a single pipeline — use ``gitlab_get_pipeline``.
    """
    from gitlab_ci_mcp.pipeline_health import PipelineHealthCollector

    try:
        if ctx:
            await ctx.info(f"Fetching 30 days of '{source}' pipelines on {ref}")
            await ctx.report_progress(0.1, total=1.0, message="connecting")
        ci = await asyncio.to_thread(get_ci, project_path, ctx=ctx)
        if ctx:
            await ctx.report_progress(0.3, total=1.0, message="loading pipelines")
        report = await asyncio.to_thread(PipelineHealthCollector(ci).collect, ref, source)
        if ctx:
            await ctx.report_progress(1.0, total=1.0, message="done")
        data: HealthOutput = {
            "project": ci.project_path,
            "ref": ref,
            "source": source,
            "rate_7d": round(report.rate_7d, 1) if report.rate_7d is not None else None,
            "rate_30d": round(report.rate_30d, 1) if report.rate_30d is not None else None,
            "trend": report.trend,
            "total_7d": report.total_7d,
            "completed_7d": report.completed_7d,
            "success_7d": report.success_7d,
            "failed_7d": report.failed_7d,
            "total_30d": report.total_30d,
            "completed_30d": report.completed_30d,
            "success_30d": report.success_30d,
            "failed_30d": report.failed_30d,
            "last_10_statuses": report.last_10_statuses,
            "generated_at": report.generated_at,
            "status": report.status,
            "invalid_timestamps": report.invalid_timestamps,
            "insufficient_data": report.insufficient_data,
            "rate_basis": report.rate_basis,
        }
        return output.ok(data, formatters.pipeline_health(data))  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"computing pipeline health for {ref}")


# Re-export CallToolResult so tests and callers can ``isinstance``-check.
__all__ = ["CallToolResult"]
