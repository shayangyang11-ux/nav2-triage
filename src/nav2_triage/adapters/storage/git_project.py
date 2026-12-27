"""Read selected blobs from a trusted local Git checkout. Never check out, fetch or diff."""

import os
import re
import shutil
import subprocess
from pathlib import Path

from nav2_triage.application.parameter_input import MAX_BYTES
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Revision

_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def _revision(ref: str) -> str:
    if _OID.fullmatch(ref) or ref == "HEAD":
        return ref
    if (
        not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,199}", ref)
        or ".." in ref
        or "//" in ref
        or ref.endswith(("/", "."))
        or (ref.startswith("refs/") and not ref.startswith(("refs/heads/", "refs/tags/")))
    ):
        raise InputError(
            "invalid_revision", "Use HEAD, a branch, refs/tags/name or a full commit ID"
        )
    return ref if ref.startswith("refs/") else "refs/heads/" + ref


def _git(root: Path, *args: str) -> bytes:
    git = shutil.which("git")
    if not git:
        raise InputError("missing_git", "Install Git to use local project comparisons")
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "TEMP",
            "TMP",
            "WINDIR",
            "PATHEXT",
        }
    }
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_OPTIONAL_LOCKS="0",
        GIT_ALLOW_PROTOCOL="",
        GIT_NO_LAZY_FETCH="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_LITERAL_PATHSPECS="1",
        GIT_NO_REPLACE_OBJECTS="1",
    )
    try:
        return subprocess.run(
            [git, "--no-pager", "-C", str(root), "-c", "core.fsmonitor=false", *args],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=5,
        ).stdout
    except (subprocess.SubprocessError, OSError) as exc:
        raise InputError("git_read", "Unable to read the selected local Git revision") from exc


class LocalGit:
    def snapshot(self, root: Path, ref: str, paths: tuple[str, ...]) -> Revision:
        if str(root).startswith(("//", "\\\\")) or not (root / ".git").is_dir():
            raise InputError(
                "invalid_repository", "Select a local project root with a .git directory"
            )
        root = root.resolve()
        rev = _revision(ref)
        commit = (
            _git(root, "rev-parse", "--verify", "--end-of-options", rev + "^{commit}")
            .strip()
            .decode("ascii")
        )
        if not _OID.fullmatch(commit) or (_OID.fullmatch(ref) and ref != commit):
            raise InputError("invalid_revision", "Expected a commit object")
        # List exact literal names and sizes first. Read by immutable blob ID, without filters.
        tree = _git(root, "ls-tree", "--full-tree", "-l", "-z", commit, "--", *paths)
        files: dict[str, bytes] = {}
        for row in tree.split(b"\0"):
            if not row:
                continue
            info, raw_path = row.split(b"\t", 1)
            mode, kind, blob, size = info.decode("ascii").split()
            name = raw_path.decode("utf8")
            if (
                mode not in ("100644", "100755")
                or kind != "blob"
                or not _OID.fullmatch(blob)
                or name not in paths
                or name in files
            ):
                raise InputError("invalid_git_file", "Expected one ordinary file per selected path")
            length = int(size)
            if not 0 <= length <= MAX_BYTES:
                raise InputError("git_budget", "Selected Git file exceeds 256 KiB")
            data = _git(root, "cat-file", "blob", blob)
            if len(data) != length:
                raise InputError("git_read", "Unexpected blob length")
            files[name] = data
        return Revision(commit, files)
