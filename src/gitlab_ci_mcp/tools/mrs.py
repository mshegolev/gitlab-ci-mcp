"""Merge request tools."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

import gitlab.exceptions as gle
from mcp.server.fastmcp import Context
from pydantic import Field

from gitlab_ci_mcp import formatters, output, pagination
from gitlab_ci_mcp._mcp import ProjectPath, get_ci, mcp, ts
from gitlab_ci_mcp.models import (
    FileChange,
    MRActionResult,
    MRChangesOutput,
    MRDetailOutput,
    MRsListOutput,
    MRSummary,
)

MRState = Literal["opened", "closed", "merged", "locked", "all"]


_DRAFT_PREFIX_RE = re.compile(r"^\s*(?:\[Draft\]|\(Draft\)|Draft:|\[WIP\]|\(WIP\)|WIP:|Draft|WIP)\s*", re.IGNORECASE)


def _title_without_draft_prefix(title: str) -> str | None:
    """Return the title GitLab uses for a Ready MR, or None when unprefixed."""
    ready_title = _DRAFT_PREFIX_RE.sub("", title, count=1)
    if ready_title == title or not ready_title:
        return None
    return ready_title


@mcp.tool(
    name="gitlab_list_merge_requests",
    annotations={
        "title": "List Merge Requests",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_list_merge_requests(
    state: Annotated[MRState, Field(default="opened", description="Filter by MR state.")] = "opened",
    per_page: Annotated[int, Field(default=20, ge=1, le=100, description="Items per page (1–100).")] = 20,
    page: Annotated[int, Field(default=1, ge=1, description="1-based page number.")] = 1,
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> MRsListOutput:
    """List merge requests of a project, optionally filtered by state.

    Examples:
        - "What MRs are open right now" → default (state='opened')
        - "What merged last week" → ``state='merged'`` then filter by ``updated_at`` client-side
        - "Everything regardless of state" → ``state='all'``
        - Don't use when you have an MR IID — use ``gitlab_get_merge_request`` for detail.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        mrs = ci.project.mergerequests.list(state=state, per_page=per_page, page=page, get_all=False)
        summaries: list[MRSummary] = [
            {
                "iid": mr.iid,
                "title": mr.title,
                "state": mr.state,
                "source_branch": mr.source_branch,
                "target_branch": mr.target_branch,
                "author": mr.author.get("username") if mr.author else None,
                "merge_status": getattr(mr, "merge_status", None),
                "created_at": ts(mr.created_at),
                "updated_at": ts(getattr(mr, "updated_at", None)),
                "web_url": mr.web_url,
            }
            for mr in mrs
        ]
        data: MRsListOutput = {
            "project": ci.project_path,
            "state": state,
            "count": len(mrs),
            "pagination": pagination.extract(mrs),
            "merge_requests": summaries,
        }
        return output.ok(data, formatters.mrs_list(data))  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"listing merge requests (state={state})")


@mcp.tool(
    name="gitlab_get_merge_request",
    annotations={
        "title": "Get Merge Request",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_get_merge_request(
    mr_iid: Annotated[int, Field(description="Merge request IID (project-local number shown as '!42').", gt=0)],
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> MRDetailOutput:
    """Get full information about a merge request by internal ID (``iid``).

    Includes state, branches, author, assignees, reviewers, labels, conflict
    status, description and timestamps.

    Examples:
        - "Show me the description and state of !42" → ``mr_iid=42``
        - Don't use to see changed files — use ``gitlab_get_merge_request_changes``.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        mr = ci.project.mergerequests.get(mr_iid)
        data: MRDetailOutput = {
            "iid": mr.iid,
            "title": mr.title,
            "description": mr.description,
            "state": mr.state,
            "source_branch": mr.source_branch,
            "target_branch": mr.target_branch,
            "author": mr.author.get("username") if mr.author else None,
            "assignees": [a.get("username") for a in (getattr(mr, "assignees", None) or [])],
            "reviewers": [r.get("username") for r in (getattr(mr, "reviewers", None) or [])],
            "labels": getattr(mr, "labels", []),
            "merge_status": getattr(mr, "merge_status", None),
            "detailed_merge_status": getattr(mr, "detailed_merge_status", None),
            "has_conflicts": getattr(mr, "has_conflicts", None),
            "changes_count": getattr(mr, "changes_count", None),
            "created_at": ts(mr.created_at),
            "updated_at": ts(getattr(mr, "updated_at", None)),
            "merged_at": ts(getattr(mr, "merged_at", None)),
            "web_url": mr.web_url,
        }
        return output.ok(data, formatters.mr_detail(data))  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"getting MR !{mr_iid}")


@mcp.tool(
    name="gitlab_get_merge_request_changes",
    annotations={
        "title": "Get Merge Request Changes",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_get_merge_request_changes(
    mr_iid: Annotated[int, Field(description="Merge request IID.", gt=0)],
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> MRChangesOutput:
    """List changed files in a merge request with truncated diffs (2KB per file).

    Useful for code-review-style queries ("what changed in !42?"). Diffs beyond
    2KB are truncated — fetch the raw file via ``gitlab_get_file`` for full
    content.

    Examples:
        - "What did MR !42 change" → ``mr_iid=42``
        - If you need full content of a changed file, use ``gitlab_get_file``
          with the MR's source branch.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        mr = ci.project.mergerequests.get(mr_iid)
        changes = mr.changes()
        raw_changes = changes.get("changes", [])
        api_total = changes.get("count") or changes.get("changes_count")
        overflow = changes.get("overflow")
        truncated = changes.get("truncated")
        api_truncated = (
            overflow is True
            or str(overflow).lower() in {"true", "1"}
            or truncated is True
            or str(truncated).lower() in {"true", "1"}
            or (isinstance(api_total, str) and api_total.endswith("+"))
        )
        files: list[FileChange] = [
            {
                "old_path": change.get("old_path"),
                "new_path": change.get("new_path"),
                "new_file": change.get("new_file"),
                "renamed_file": change.get("renamed_file"),
                "deleted_file": change.get("deleted_file"),
                "diff": change.get("diff", "")[:2000],
                "diff_truncated": len(change.get("diff", "")) > 2000,
            }
            for change in raw_changes
        ]
        data: MRChangesOutput = {
            "mr_iid": mr_iid,
            "title": changes.get("title"),
            "files_count": len(files),
            "files": files,
            "api_truncated": api_truncated,
            "api_overflow": api_truncated,
            "api_total_count": api_total,
            "total_count": api_total if isinstance(api_total, int) else len(files),
        }
        return output.ok(data, formatters.mr_changes(data))  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"getting changes of MR !{mr_iid}")


@mcp.tool(
    name="gitlab_create_merge_request",
    annotations={
        "title": "Create Merge Request",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_create_merge_request(
    source_branch: Annotated[str, Field(description="Source branch.", min_length=1, max_length=255)],
    target_branch: Annotated[
        str, Field(default="master", description="Target branch (default 'master').", min_length=1, max_length=255)
    ] = "master",
    title: Annotated[
        str | None, Field(default=None, description="MR title. Auto-generated if omitted.", max_length=255)
    ] = None,
    description: Annotated[str | None, Field(default=None, description="MR description (markdown supported).")] = None,
    labels: Annotated[list[str] | None, Field(default=None, description="Labels to apply.")] = None,
    remove_source_branch: Annotated[bool, Field(default=True, description="Delete source branch after merge.")] = True,
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> MRActionResult:
    """Create a merge request from ``source_branch`` into ``target_branch``.

    **Not idempotent**: creates a new MR each call. Check existing MRs first
    via ``gitlab_list_merge_requests`` if you want to avoid duplicates.

    Examples:
        - "Open an MR from feature/login to master" → ``source_branch='feature/login'``
        - "Open a WIP MR with a label" → ``title='Draft: ...'``, ``labels=['wip']``
        - Don't use to merge an already-open MR — use ``gitlab_merge_mr``.
    """
    try:
        ci = get_ci(project_path, ctx=ctx)
        mr_data: dict[str, Any] = {
            "source_branch": source_branch,
            "target_branch": target_branch,
            "title": title or f"Merge {source_branch} into {target_branch}",
            "remove_source_branch": remove_source_branch,
        }
        if description:
            mr_data["description"] = description
        if labels:
            mr_data["labels"] = labels

        mr = ci.project.mergerequests.create(mr_data)
        data: MRActionResult = {
            "iid": mr.iid,
            "title": mr.title,
            "state": mr.state,
            "source_branch": mr.source_branch,
            "target_branch": mr.target_branch,
            "merge_status": getattr(mr, "merge_status", None),
            "web_url": mr.web_url,
            "status": "created",
        }
        md = f"✔ MR [!{mr.iid}]({mr.web_url}) created: `{source_branch}` → `{target_branch}` — {mr.state}"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"creating MR from {source_branch} into {target_branch}")


@mcp.tool(
    name="gitlab_mark_mr_ready",
    annotations={
        "title": "Mark Merge Request Ready",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_mark_mr_ready(
    mr_iid: Annotated[int, Field(description="Merge request IID to mark ready.", gt=0)],
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> MRActionResult:
    """Mark a Draft/WIP merge request as Ready for review.

    This only changes the MR's Draft/WIP state; it never merges the MR or
    changes its source or target branch. A ready MR is returned unchanged so
    callers can safely repeat the operation.
    """
    mr = None
    try:
        ci = get_ci(project_path, ctx=ctx)
        mr = ci.project.mergerequests.get(mr_iid)
        draft = getattr(mr, "draft", None)
        ready_title = _title_without_draft_prefix(mr.title)
        if draft is False or (draft is None and ready_title is None):
            data: MRActionResult = {
                "iid": mr.iid, "title": mr.title, "state": mr.state,
                "draft": False if draft is False else None,
                "status": "already_ready", "web_url": mr.web_url,
            }
            return output.ok(data, f"ℹ MR [!{mr.iid}]({mr.web_url}) is already ready")  # type: ignore[return-value]

        if ready_title is None:
            data = {
                "iid": mr.iid, "title": mr.title, "state": mr.state,
                "draft": draft, "status": "cannot_mark_ready", "web_url": mr.web_url,
                "hint": "MR is Draft but its title has no recognized leading Draft/WIP prefix; rename it manually.",
            }
            return output.ok(data, f"⚠ MR [!{mr.iid}]({mr.web_url}) has no recognized Draft/WIP title prefix")  # type: ignore[return-value]

        # GitLab's documented MR update API removes Draft/WIP state when the
        # leading title prefix is removed. Preserve the remaining title.
        mr.title = ready_title
        mr.save()
        refreshed = ci.project.mergerequests.get(mr_iid)
        refreshed_draft = getattr(refreshed, "draft", None)
        readback_ready = refreshed_draft is False or (
            refreshed_draft is None and _title_without_draft_prefix(refreshed.title) is None
        )
        data = {
            "iid": refreshed.iid, "title": refreshed.title, "state": refreshed.state,
            "draft": refreshed_draft,
            "status": "ready" if readback_ready else "readback_unconfirmed",
            "web_url": refreshed.web_url,
        }
        md = f"✔ MR [!{refreshed.iid}]({refreshed.web_url}) marked ready" if readback_ready else (
            f"⚠ MR [!{refreshed.iid}]({refreshed.web_url}) title updated, but readback did not confirm Ready state"
        )
        return output.ok(data, md)  # type: ignore[return-value]
    except gle.GitlabError as exc:
        if mr is not None:
            data = {
                "iid": mr.iid, "title": mr.title, "state": mr.state,
                "draft": getattr(mr, "draft", None), "status": "cannot_mark_ready",
                "http_status": getattr(exc, "response_code", None), "web_url": mr.web_url,
                "hint": "GitLab refused the Ready transition; check MR permissions and current state.",
            }
            return output.ok(data, f"⚠ MR [!{mr.iid}]({mr.web_url}) could not be marked ready")  # type: ignore[return-value]
        output.fail(exc, f"marking MR !{mr_iid} ready")
    except Exception as exc:
        output.fail(exc, f"marking MR !{mr_iid} ready")


@mcp.tool(
    name="gitlab_merge_mr",
    annotations={
        "title": "Merge an MR",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    structured_output=True,
)
def gitlab_merge_mr(
    mr_iid: Annotated[int, Field(description="Merge request IID to merge.", gt=0)],
    project_path: ProjectPath = None,
    ctx: Context | None = None,
) -> MRActionResult:
    """Perform the actual merge if GitLab reports the MR can be merged.

    **Destructive**: writes to the target branch. Checks ``merge_status`` first
    and returns ``status='cannot_merge'`` if conflicts exist or pipelines are
    required. GitLab HTTP 405 is returned as a structured mergeability refusal
    with refreshed ``detailed_merge_status`` when available.

    Examples:
        - "Merge !42" → ``mr_iid=42``
        - Don't call without checking ``gitlab_get_merge_request`` first when you suspect conflicts.
    """
    mr = None
    try:
        ci = get_ci(project_path, ctx=ctx)
        mr = ci.project.mergerequests.get(mr_iid)
        if getattr(mr, "merge_status", "") != "can_be_merged":
            data: MRActionResult = {
                "iid": mr.iid,
                "merge_status": getattr(mr, "merge_status", None),
                "detailed_merge_status": getattr(mr, "detailed_merge_status", None),
                "has_conflicts": getattr(mr, "has_conflicts", None),
                "status": "cannot_merge",
                "web_url": mr.web_url,
                "hint": (
                    "Resolve conflicts, wait for required pipelines to pass, or approve "
                    "according to project merge rules, then call again."
                ),
            }
            md = f"⚠ MR [!{mr.iid}]({mr.web_url}) cannot be merged — {data['merge_status']}"
            return output.ok(data, md)  # type: ignore[return-value]
        mr.merge()
        data = {"iid": mr.iid, "status": "merged", "web_url": mr.web_url}
        md = f"✔ MR [!{mr.iid}]({mr.web_url}) merged"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        if isinstance(exc, gle.GitlabError) and getattr(exc, "response_code", None) == 405 and mr is not None:
            # GitLab defines 405 from the merge endpoint as a mergeability refusal.
            # Refresh merge status once so the caller can see the current gate.
            refresh_status = "requested"
            try:
                latest = ci.project.mergerequests.get(mr_iid, with_merge_status_recheck=True)
                mr = latest
            except Exception:
                refresh_status = "unavailable"
            detailed_status = getattr(mr, "detailed_merge_status", None)
            merge_status = getattr(mr, "merge_status", None)
            data = {
                "iid": mr.iid,
                "status": "cannot_merge",
                "http_status": 405,
                "merge_status": merge_status,
                "detailed_merge_status": detailed_status,
                "merge_status_refresh": refresh_status,
                "has_conflicts": getattr(mr, "has_conflicts", None),
                "web_url": mr.web_url,
                "hint": (
                    f"GitLab refused the merge (HTTP 405). Current detailed_merge_status="
                    f"{detailed_status or 'unavailable'}; check this MR's pipeline, approvals, conflicts, "
                    "and project merge rules, then refresh its status before retrying."
                ),
            }
            md = (
                f"⚠ MR [!{mr.iid}]({mr.web_url}) cannot be merged — HTTP 405; "
                f"detailed_merge_status=`{detailed_status or 'unavailable'}`; recheck=`{refresh_status}`"
            )
            return output.ok(data, md)  # type: ignore[return-value]
        output.fail(exc, f"merging MR !{mr_iid}")
