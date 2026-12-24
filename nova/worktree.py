"""Managed git worktrees: create, list and remove Nova-owned checkouts.

Pure git layer (synchronous subprocess, same env hygiene as
:mod:`nova.git`): no session state lives here. Managed worktrees live under
``<base>/<repo-slug>-<shortpath-hash>/<flattened-name>`` on branch
``worktree-<flattened-name>``; ``/`` in a name is a namespace separator and
is flattened to ``+`` for both the directory and the branch.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from nova.settings import WorktreeSettings, nova_home

GIT_TIMEOUT_SECONDS = 30

__all__ = [
    "WorktreeEntry",
    "WorktreeError",
    "WorktreeInfo",
    "branch_name_for",
    "flatten_name",
    "list_worktrees",
    "managed_worktree_path",
    "prepare_worktree",
    "remove_managed_worktree",
    "repo_root_of",
    "repo_slug_and_hash",
    "validate_worktree_name",
    "worktree_ahead_of",
    "worktree_is_clean",
]


class WorktreeError(RuntimeError):
    """A worktree operation failed; the message is safe to show the user."""


@dataclass(frozen=True)
class WorktreeInfo:
    """Result of :func:`prepare_worktree`.

    Attributes:
        path: The worktree directory.
        branch: Branch checked out there.
        created: True when this call created it, False when reused.
        base_ref_used: Ref the branch was created from (``HEAD`` when reused).
    """

    path: Path
    branch: str
    created: bool
    base_ref_used: str


@dataclass(frozen=True)
class WorktreeEntry:
    """One row of ``git worktree list --porcelain``.

    Attributes:
        path: Worktree directory.
        branch: Short branch name, or "" when detached/bare.
        head: Commit sha, or "" for a bare entry.
        bare: True for the bare repository entry.
    """

    path: Path
    branch: str
    head: str
    bare: bool = False


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    return env


def _run_git(
    cwd: Path, *args: str, timeout: int = GIT_TIMEOUT_SECONDS
) -> subprocess.CompletedProcess[str]:
    """Run one git command, raising :class:`WorktreeError` on failure.

    Args:
        cwd: Directory git runs in.
        args: Arguments after ``git``.
        timeout: Seconds before the call is abandoned.

    Returns:
        The completed process with captured stdout/stderr text.

    Raises:
        WorktreeError: When git is missing, times out, or exits non-zero.
    """
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_git_env(),
            check=False,
        )
    except FileNotFoundError as exc:
        raise WorktreeError(f"git is not available: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise WorktreeError(
            f"git {args[0] if args else ''} timed out after {timeout}s"
        ) from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit {result.returncode}"
        raise WorktreeError(f"git {' '.join(args[:2])} failed: {tail}")
    return result


def _git_ok(cwd: Path, *args: str, timeout: int = GIT_TIMEOUT_SECONDS) -> bool:
    """Whether *args* exits 0; transport failures read as False here."""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_git_env(),
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False
    return result.returncode == 0


def repo_root_of(path: Path) -> Path:
    """The repository top level containing *path*.

    Args:
        path: Any directory inside the repository.

    Returns:
        Absolute top-level directory.

    Raises:
        WorktreeError: When *path* is not inside a git work tree.
    """
    candidate = Path(path).expanduser()
    if not candidate.is_dir():
        raise WorktreeError(f"{candidate} is not a directory")
    result = _run_git(candidate, "rev-parse", "--show-toplevel")
    root = Path(result.stdout.strip()).resolve()
    if not root.is_dir():
        raise WorktreeError(f"{candidate} is not a git repository")
    return root


def validate_worktree_name(name: str) -> str:
    """Validate a worktree name and return it unchanged when valid.

    ``/`` separates namespace segments. A segment may not be empty, ``.`` or
    ``..``, start with ``-``, or carry a control character.

    Args:
        name: Candidate name such as ``feat/auth``.

    Returns:
        The name as given (stripped).

    Raises:
        WorktreeError: When the name breaks any rule above.
    """
    cleaned = name.strip()
    if not cleaned:
        raise WorktreeError("worktree name is empty")
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise WorktreeError(f"invalid worktree name {name!r}: control character")
    for segment in cleaned.split("/"):
        if not segment:
            raise WorktreeError(f"invalid worktree name {name!r}: empty segment")
        if segment in (".", ".."):
            raise WorktreeError(f"invalid worktree name {name!r}: {segment!r} segment")
        if segment.startswith("-"):
            raise WorktreeError(
                f"invalid worktree name {name!r}: segment {segment!r} starts with '-'"
            )
        if "\\" in segment:
            raise WorktreeError(f"invalid worktree name {name!r}: backslash")
    return cleaned


def flatten_name(name: str) -> str:
    """Flatten namespace separators: ``feat/auth`` -> ``feat+auth``."""
    return validate_worktree_name(name).replace("/", "+")


def branch_name_for(name: str) -> str:
    """Branch for *name*: ``worktree-<flattened>``."""
    return f"worktree-{flatten_name(name)}"


def repo_slug_and_hash(repo_root: Path) -> str:
    """``<slug>-<hash>`` identifying one repository under the managed base.

    The slug is the directory's base name reduced to ``[a-z0-9-]``; the hash
    is the first 8 hex chars of sha256 over the resolved path, so two
    checkouts with the same folder name never collide.
    """
    resolved = Path(repo_root).expanduser().resolve()
    slug = re.sub(r"[^a-z0-9-]+", "-", resolved.name.lower()).strip("-") or "repo"
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}"


def _base_dir(settings: WorktreeSettings) -> Path:
    if settings.base_dir.strip():
        return Path(settings.base_dir).expanduser()
    return nova_home() / "worktrees"


def managed_worktree_path(
    settings: WorktreeSettings, repo_root: Path, name: str
) -> Path:
    """Managed directory for *name* in *repo_root*."""
    return _base_dir(settings) / repo_slug_and_hash(repo_root) / flatten_name(name)


def _resolve_base_ref(repo_root: Path, settings: WorktreeSettings) -> str:
    """The ref a new branch starts from, per ``worktree.base_ref``."""
    if settings.base_ref == "head":
        return "HEAD"
    has_origin = _git_ok(repo_root, "remote", "get-url", "origin")
    if has_origin:
        # Best-effort: a failed fetch must not block worktree creation.
        try:
            _run_git(repo_root, "fetch", "origin", timeout=GIT_TIMEOUT_SECONDS)
        except WorktreeError:
            pass
        result = subprocess.run(
            ["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=_git_env(),
            check=False,
        )
        remote_head = result.stdout.strip()
        if (
            result.returncode == 0
            and remote_head.startswith("origin/")
            and _git_ok(repo_root, "rev-parse", "--verify", "--quiet", remote_head)
        ):
            return remote_head
    return "HEAD"


def _copy_worktreeinclude(repo_root: Path, dest: Path) -> None:
    """Copy ignored files named by ``<repo>/.worktreeinclude`` into *dest*.

    One pattern per line (``#`` comments and blank lines ignored), matched
    with fnmatch against the repo-relative posix path. Only files git
    ignores (``check-ignore``) and does not track are copied; a failure to
    verify either fact skips the file rather than copying blindly.
    """
    include = repo_root / ".worktreeinclude"
    if not include.is_file():
        return
    patterns = [
        line.strip()
        for line in include.read_text(encoding="utf-8", errors="replace").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not patterns:
        return
    for source in sorted(repo_root.rglob("*")):
        if ".git" in source.relative_to(repo_root).parts:
            continue
        if not source.is_file() or source.is_symlink():
            continue
        rel = source.relative_to(repo_root).as_posix()
        if not any(fnmatch.fnmatchcase(rel, pattern) for pattern in patterns):
            continue
        if _git_ok(repo_root, "ls-files", "--error-unmatch", "--", rel):
            continue
        if not _git_ok(repo_root, "check-ignore", "-q", "--", rel):
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def prepare_worktree(
    repo_root: Path, name: str, settings: WorktreeSettings
) -> WorktreeInfo:
    """Create (or reuse) the managed worktree for *name*.

    Args:
        repo_root: Any directory inside the repository.
        name: Worktree name; ``/`` namespaces flatten to ``+``.
        settings: ``worktree`` config block.

    Returns:
        Info about the worktree; ``created`` is False on reuse.

    Raises:
        WorktreeError: Invalid name, not a git repository, the managed path
            exists but is not this repository's worktree, or git fails.
    """
    cleaned = validate_worktree_name(name)
    root = repo_root_of(Path(repo_root))
    path = managed_worktree_path(settings, root, cleaned)
    branch = branch_name_for(cleaned)

    existing = {str(entry.path.resolve()): entry for entry in list_worktrees(root)}
    if path.exists():
        entry = existing.get(str(path.resolve()))
        if entry is None:
            raise WorktreeError(
                f"{path} exists but is not a worktree of {root}; refusing to reuse it"
            )
        return WorktreeInfo(
            path=path,
            branch=entry.branch or branch,
            created=False,
            base_ref_used="HEAD",
        )

    base_ref = _resolve_base_ref(root, settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    branch_exists = _git_ok(
        root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"
    )
    if branch_exists:
        _run_git(root, "worktree", "add", str(path), branch)
    else:
        _run_git(root, "worktree", "add", "-b", branch, str(path), base_ref)
    _copy_worktreeinclude(root, path)
    return WorktreeInfo(path=path, branch=branch, created=True, base_ref_used=base_ref)


def list_worktrees(repo_root: Path) -> list[WorktreeEntry]:
    """All worktrees of the repository containing *repo_root*.

    Raises:
        WorktreeError: When *repo_root* is not in a git work tree.
    """
    root = repo_root_of(Path(repo_root))
    result = _run_git(root, "worktree", "list", "--porcelain")
    entries: list[WorktreeEntry] = []
    current: dict[str, str] = {}
    bare = False

    def flush() -> None:
        if current.get("worktree"):
            entries.append(
                WorktreeEntry(
                    path=Path(current["worktree"]),
                    branch=current.get("branch", "").removeprefix("refs/heads/"),
                    head=current.get("HEAD", ""),
                    bare=bare,
                )
            )

    for line in result.stdout.splitlines():
        if not line.strip():
            flush()
            current = {}
            bare = False
            continue
        key, _, value = line.partition(" ")
        if key == "bare":
            bare = True
            current["worktree"] = current.get("worktree", "")
        elif key in ("worktree", "HEAD", "branch"):
            current[key] = value.strip()
    flush()
    return entries


def worktree_is_clean(path: Path) -> bool:
    """Whether *path* has no uncommitted changes.

    Raises:
        WorktreeError: When git cannot verify the status.
    """
    result = _run_git(Path(path), "status", "--porcelain")
    return not result.stdout.strip()


def worktree_ahead_of(path: Path, sha: str) -> int:
    """Commits in *path*'s HEAD beyond *sha* (0 when equal or behind).

    Raises:
        WorktreeError: When git cannot verify the history.
    """
    if not sha.strip():
        raise WorktreeError("baseline sha is empty; cannot verify new commits")
    result = _run_git(Path(path), "rev-list", "--count", f"{sha}..HEAD")
    try:
        return int(result.stdout.strip())
    except ValueError as exc:
        raise WorktreeError("cannot verify commits ahead of baseline") from exc


def remove_managed_worktree(
    repo_root: Path,
    name: str,
    *,
    discard: bool,
    expected_baseline_sha: str | None,
) -> None:
    """Remove the managed worktree for *name* and delete its branch.

    Fail-closed unless *discard*: refuses (raising :class:`WorktreeError`)
    when the worktree is dirty, has commits beyond *expected_baseline_sha*,
    the baseline is missing, or git cannot verify either fact. With
    *discard* the removal is forced.

    Args:
        repo_root: Any directory inside the repository.
        name: Worktree name as passed to :func:`prepare_worktree`.
        discard: Force removal, skipping the clean/ahead checks.
        expected_baseline_sha: HEAD when the worktree was entered.

    Raises:
        WorktreeError: Not found, a fail-closed refusal, or git failure.
    """
    cleaned = validate_worktree_name(name)
    root = repo_root_of(Path(repo_root))
    branch = branch_name_for(cleaned)
    entry = next((item for item in list_worktrees(root) if item.branch == branch), None)
    if entry is None:
        raise WorktreeError(f"no managed worktree for {cleaned!r} (branch {branch})")

    if not discard:
        if not expected_baseline_sha:
            raise WorktreeError(
                "no baseline recorded for this worktree; refusing to remove it "
                "(pass discard=true only if you mean to lose its changes)"
            )
        if not worktree_is_clean(entry.path):
            raise WorktreeError(
                f"{entry.path} has uncommitted changes; commit or discard them first"
            )
        if worktree_ahead_of(entry.path, expected_baseline_sha) > 0:
            raise WorktreeError(
                f"{entry.path} has new commits beyond the baseline; "
                "refusing to delete them"
            )
        _run_git(root, "worktree", "remove", str(entry.path))
    else:
        _run_git(root, "worktree", "remove", "--force", str(entry.path))
    if _git_ok(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"):
        _run_git(root, "branch", "-D", branch)
