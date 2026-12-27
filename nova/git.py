"""Read-only git queries for a session workspace.

Read-only on purpose: `status` and `diff` answer "what did the agent change"
without costing a turn, an approval, or a model call. Committing stays with the
agent and its tools, where the command is visible in the transcript.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: Bounds on what one diff may return. A generated lockfile can be megabytes and
#: nobody reads past the first screen.
MAX_DIFF_BYTES = 200 * 1024
MAX_DIFF_LINES = 5000

GIT_TIMEOUT_SECONDS = 15
GH_TIMEOUT_SECONDS = 30
MAX_PR_COMMENTS = 200
MAX_PR_COMMENT_BODY_CHARS = 8000


class NotARepository(RuntimeError):
    """Raised when the workspace is not inside a git work tree."""

    def __init__(self, workspace: str) -> None:
        super().__init__(f"{workspace} is not a git repository")


class GitUnavailable(RuntimeError):
    """Raised when the git binary cannot be run at all."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"git is not available: {detail}")


class GhUnavailable(RuntimeError):
    """Raised when the gh binary cannot be run at all."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"gh is not available: {detail}")


class PrCommentsUnavailable(RuntimeError):
    """Raised when gh cannot answer for the current branch's pull request."""


async def _run(workspace: str, *args: str) -> tuple[int, str, str]:
    try:
        process = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=workspace,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_environment(),
        )
    except FileNotFoundError as error:
        raise GitUnavailable(str(error)) from error
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=GIT_TIMEOUT_SECONDS
        )
    except TimeoutError as error:
        process.kill()
        await process.wait()
        raise RuntimeError(f"git {args[0]} timed out") from error
    return (
        process.returncode or 0,
        stdout.decode("utf-8", errors="replace"),
        stderr.decode("utf-8", errors="replace"),
    )


def _environment() -> dict[str, str]:
    import os

    environment = os.environ.copy()
    # A credential prompt would hang the request with no terminal to answer it,
    # and a pager would hold the pipe open until the timeout.
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GIT_PAGER"] = "cat"
    return environment


async def _ensure_repository(workspace: str) -> None:
    code, _out, err = await _run(workspace, "rev-parse", "--is-inside-work-tree")
    if code != 0 or "true" not in _out:
        raise NotARepository(err.strip() or workspace)


async def status(workspace: str) -> dict[str, Any]:
    """Branch, upstream distance, and the changed files of a workspace.

    Args:
        workspace: Directory to inspect.

    Returns:
        ``{"branch", "ahead", "behind", "files": [{"path", "status", "staged"}]}``.

    Raises:
        NotARepository: when the directory is not in a git work tree.
        GitUnavailable: when git cannot be executed.
    """
    resolved = str(Path(workspace).expanduser())
    await _ensure_repository(resolved)

    _code, branch_out, _err = await _run(resolved, "rev-parse", "--abbrev-ref", "HEAD")
    branch = branch_out.strip()
    if branch == "HEAD":
        # Detached: there is no branch name to show, and saying "HEAD" reads as one.
        branch = ""

    ahead = behind = 0
    distance_code, distance_out, _ = await _run(
        resolved, "rev-list", "--left-right", "--count", "@{upstream}...HEAD"
    )
    if distance_code == 0:
        parts = distance_out.split()
        if len(parts) == 2:
            behind, ahead = int(parts[0]), int(parts[1])

    return {
        "branch": branch,
        "ahead": ahead,
        "behind": behind,
        "files": await _changed_files(resolved),
    }


async def branch(workspace: str) -> str:
    """Return the current branch name of a workspace.

    Args:
        workspace: Directory to inspect.

    Returns:
        Current branch name, or ``""`` when not in a git work tree or in
        detached HEAD state.

    Raises:
        GitUnavailable: when git cannot be executed.
    """
    resolved = str(Path(workspace).expanduser())
    code, out, _err = await _run(resolved, "branch", "--show-current")
    return out.strip() if code == 0 else ""


async def _changed_files(workspace: str) -> list[dict[str, Any]]:
    """Parse `git status --porcelain` into staged/unstaged entries."""
    _code, out, _err = await _run(workspace, "status", "--porcelain", "-z")
    # -z separates records with NUL; a rename carries the old path as its own
    # record, which is why the loop consumes two entries in that case.
    records = [record for record in out.split("\0") if record]
    files: list[dict[str, Any]] = []
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if len(record) < 3:
            continue
        code = record[:2]
        path = record[3:]
        if code[0] in ("R", "C") and index < len(records):
            index += 1
        files.append(
            {
                "path": path,
                "status": code.strip() or "??",
                "staged": code[0] not in (" ", "?"),
            }
        )
    return files


async def diff(
    workspace: str,
    *,
    paths: list[str] | None = None,
    staged: bool = False,
) -> dict[str, Any]:
    """Unified diff of the workspace against HEAD.

    Args:
        workspace: Directory to inspect.
        paths: Limit the diff to these paths.
        staged: Diff the index instead of the working tree.

    Returns:
        ``{"diff", "truncated"}``; untracked files never appear in a diff, so the
        caller should read ``status`` for them.

    Raises:
        NotARepository: when the directory is not in a git work tree.
        GitUnavailable: when git cannot be executed.
    """
    resolved = str(Path(workspace).expanduser())
    await _ensure_repository(resolved)

    # `git diff` alone shows unstaged work only, so a change the agent staged
    # would vanish from the panel. Diffing against HEAD shows both; a repository
    # with no commits yet has no HEAD, so that case falls back to the index.
    args = ["diff", "--no-color", "--no-ext-diff"]
    args.append("--cached" if staged else "HEAD")
    if paths:
        args.extend(["--", *paths])
    code, out, err = await _run(resolved, *args)
    if code != 0 and not staged and "unknown revision" in err:
        code, out, err = await _run(
            resolved,
            "diff",
            "--no-color",
            "--no-ext-diff",
            *(("--", *paths) if paths else ()),
        )
    if code != 0:
        raise RuntimeError(err.strip() or "git diff failed")
    return _truncate(out)


def _truncate(text: str) -> dict[str, Any]:
    encoded = text.encode("utf-8")
    if len(encoded) <= MAX_DIFF_BYTES:
        lines = text.splitlines(keepends=True)
        if len(lines) <= MAX_DIFF_LINES:
            return {"diff": text, "truncated": False}
        return {"diff": "".join(lines[:MAX_DIFF_LINES]), "truncated": True}
    clipped = encoded[:MAX_DIFF_BYTES].decode("utf-8", errors="ignore")
    return {"diff": clipped, "truncated": True}


async def commit(workspace: str, paths: list[str], message: str) -> dict[str, Any]:
    """Stage exactly *paths* and commit them with *message*.

    Args:
        workspace: Repository to commit in.
        paths: Files to commit. Outside-workspace paths are refused rather than
            filtered, because a silently shrunk commit is worse than a failure.
        message: Commit message; must be non-empty.

    Returns:
        ``{"commit", "message", "files"}`` where ``commit`` is the short hash.

    Raises:
        NotARepository: when the directory is not in a git work tree.
        GitUnavailable: when git cannot be executed.
        ValueError: when *paths* is empty or names a path outside the workspace.
        RuntimeError: when git refuses (nothing staged, hook rejected, ...).
    """
    if not message.strip():
        raise ValueError("Commit message is empty")
    if not paths:
        raise ValueError("No files to commit")

    resolved = str(Path(workspace).expanduser())
    await _ensure_repository(resolved)
    root = Path(resolved).resolve()
    for path in paths:
        candidate = Path(path).expanduser()
        # A relative path means "inside the workspace", the same rule the file
        # tools follow; resolving it against the server's cwd would check a
        # different file than the one git will stage.
        target = candidate if candidate.is_absolute() else root / candidate
        if not target.resolve().is_relative_to(root):
            raise ValueError(f"{path} is outside the workspace")

    # -A on an explicit pathspec stages deletions and new files at those paths
    # without touching anything else the user has in the tree.
    code, _out, err = await _run(resolved, "add", "-A", "--", *paths)
    if code != 0:
        raise RuntimeError(err.strip() or "git add failed")

    code, _out, err = await _run(resolved, "commit", "-m", message)
    if code != 0:
        raise RuntimeError(err.strip() or "git commit failed")

    _code, head, _err = await _run(resolved, "rev-parse", "--short", "HEAD")
    return {"commit": head.strip(), "message": message, "files": len(paths)}


async def _run_gh(workspace: str, *args: str) -> tuple[int, str, str]:
    """Run gh read-only in *workspace* with no prompt able to block the pipe."""
    environment = _environment()
    environment["GH_PROMPT_DISABLED"] = "1"
    try:
        process = await asyncio.create_subprocess_exec(
            "gh",
            *args,
            cwd=workspace,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
        )
    except FileNotFoundError as error:
        raise GhUnavailable(str(error)) from error
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=GH_TIMEOUT_SECONDS
        )
    except TimeoutError as error:
        process.kill()
        await process.wait()
        raise PrCommentsUnavailable(f"gh {args[0]} timed out") from error
    return (
        process.returncode or 0,
        stdout.decode("utf-8", errors="replace"),
        stderr.decode("utf-8", errors="replace"),
    )


def _first_line(text: str) -> str:
    """First non-empty line of gh stderr; it must never echo environment data."""
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _truncate_body(body: str) -> tuple[str, bool]:
    if len(body) <= MAX_PR_COMMENT_BODY_CHARS:
        return body, False
    return body[:MAX_PR_COMMENT_BODY_CHARS] + "\n[truncated]", True


def _login_of(value: Any) -> str:
    if isinstance(value, dict):
        login = value.get("login") or value.get("name")
        if login:
            return str(login)
    return "unknown"


def _pr_comment(
    *,
    author: str,
    kind: str,
    body: Any,
    url: Any,
    created_at: Any,
    state: Any = None,
    path: Any = None,
    line: Any = None,
) -> tuple[dict[str, Any], bool]:
    text, truncated = _truncate_body(body if isinstance(body, str) else "")
    comment: dict[str, Any] = {
        "author": author,
        "kind": kind,
        "body": text,
        "url": url if isinstance(url, str) else "",
        "created_at": created_at if isinstance(created_at, str) else "",
    }
    if state:
        comment["state"] = str(state)
    if path:
        comment["path"] = str(path)
    if line is not None:
        comment["line"] = line
    return comment, truncated


def _parse_json_pages(text: str) -> list[Any]:
    """Parse one JSON value, or the concatenated pages `--paginate` emits."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        items: list[Any] = []
        decoder = json.JSONDecoder()
        index = 0
        while index < len(text):
            while index < len(text) and text[index].isspace():
                index += 1
            if index >= len(text):
                break
            page, index = decoder.raw_decode(text, index)
            if isinstance(page, list):
                items.extend(page)
            else:
                items.append(page)
        return items
    return parsed if isinstance(parsed, list) else [parsed]


async def _review_comments(
    workspace: str, number: Any
) -> tuple[list[dict[str, Any]], str, bool]:
    """Line comments via the REST API; a failure degrades instead of failing."""
    try:
        code, out, err = await _run_gh(
            workspace, "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"
        )
        if code != 0:
            raise PrCommentsUnavailable(_first_line(err) or "gh repo view failed")
        repo = out.strip()
        if "/" not in repo:
            raise PrCommentsUnavailable("gh repo view returned no repository")
        code, out, err = await _run_gh(
            workspace,
            "api",
            f"repos/{repo}/pulls/{number}/comments",
            "--paginate",
        )
        if code != 0:
            raise PrCommentsUnavailable(_first_line(err) or "gh api failed")
        items = _parse_json_pages(out)
    except (GhUnavailable, PrCommentsUnavailable, json.JSONDecodeError) as error:
        return [], _first_line(str(error)) or "could not load review comments", False

    comments: list[dict[str, Any]] = []
    truncated = False
    for item in items:
        if not isinstance(item, dict):
            continue
        line = item.get("line")
        if line is None:
            line = item.get("original_line")
        comment, was_truncated = _pr_comment(
            author=_login_of(item.get("user")),
            kind="comment",
            body=item.get("body"),
            url=item.get("html_url") or item.get("url"),
            created_at=item.get("created_at"),
            path=item.get("path"),
            line=line,
        )
        truncated = truncated or was_truncated
        comments.append(comment)
    return comments, "", truncated


async def pr_comments(workspace: str) -> dict[str, Any]:
    """Review and discussion comments of the current branch's pull request.

    Args:
        workspace: Directory to inspect; gh resolves the branch from here.

    Returns:
        ``{"number", "title", "url", "state", "comments", "truncated",
        "review_comments_error"}`` with comments in ``created_at`` order
        (missing timestamps last, insertion order kept).

    Raises:
        NotARepository: when the directory is not in a git work tree.
        GhUnavailable: when gh cannot be executed.
        GitUnavailable: when git cannot be executed.
        PrCommentsUnavailable: when gh finds no PR for the branch or its
            output cannot be read.
    """
    resolved = str(Path(workspace).expanduser())
    if shutil.which("gh") is None:
        raise GhUnavailable("gh was not found in PATH")
    await _ensure_repository(resolved)

    code, out, err = await _run_gh(
        resolved,
        "pr",
        "view",
        "--json",
        "number,title,url,state,reviews,comments",
    )
    if code != 0:
        raise PrCommentsUnavailable(
            _first_line(err) or "no pull request found for current branch"
        )
    try:
        pr = json.loads(out)
    except json.JSONDecodeError as error:
        raise PrCommentsUnavailable("could not parse gh pr view output") from error
    if not isinstance(pr, dict):
        raise PrCommentsUnavailable("could not parse gh pr view output")

    comments: list[dict[str, Any]] = []
    truncated = False
    for review in pr.get("reviews") or []:
        if not isinstance(review, dict):
            continue
        comment, was_truncated = _pr_comment(
            author=_login_of(review.get("author")),
            kind="review",
            body=review.get("body"),
            url=review.get("url"),
            created_at=review.get("submittedAt") or review.get("createdAt"),
            state=review.get("state"),
        )
        truncated = truncated or was_truncated
        comments.append(comment)
    for item in pr.get("comments") or []:
        if not isinstance(item, dict):
            continue
        comment, was_truncated = _pr_comment(
            author=_login_of(item.get("author")),
            kind="comment",
            body=item.get("body"),
            url=item.get("url"),
            created_at=item.get("createdAt") or item.get("created_at"),
        )
        truncated = truncated or was_truncated
        comments.append(comment)

    line_comments, review_error, comments_truncated = await _review_comments(
        resolved, pr.get("number")
    )
    comments.extend(line_comments)
    truncated = truncated or comments_truncated

    # Stable sort: undated entries share one key and keep their merge order.
    comments.sort(key=lambda c: (not c["created_at"], c["created_at"]))
    if len(comments) > MAX_PR_COMMENTS:
        comments = comments[:MAX_PR_COMMENTS]
        truncated = True

    return {
        "number": pr.get("number"),
        "title": pr.get("title") if isinstance(pr.get("title"), str) else "",
        "url": pr.get("url") if isinstance(pr.get("url"), str) else "",
        "state": pr.get("state") if isinstance(pr.get("state"), str) else "",
        "comments": comments,
        "truncated": truncated,
        "review_comments_error": review_error,
    }
