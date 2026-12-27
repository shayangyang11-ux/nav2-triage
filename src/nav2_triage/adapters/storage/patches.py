"""Exclusive local patch snapshots. Never overwrite an artifact or follow a package link."""

import os
from hashlib import sha256
from pathlib import Path

from nav2_triage.application.ports import InputError
from nav2_triage.application.repair_patch import Candidate, PatchPreview, PatchStatus, ReviewRecord

_MAX = 2 * 1024 * 1024


def _plain(path: Path) -> bool:
    return not path.is_symlink() and not path.is_junction()


def _read(path: Path, limit: int = _MAX) -> bytes:
    if not _plain(path) or not path.is_file() or path.stat().st_nlink != 1:
        raise InputError("patch_file", "Expected an ordinary isolated artifact")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise InputError("patch_size", "Patch artifact exceeds the workspace limit")
    return data


def _publish(root: Path, files: dict[str, bytes]) -> None:
    if not root.name or root.name in (".", "..") or not root.parent.is_dir():
        raise InputError("patch_parent", "Choose a new directory under an existing local folder")
    if any(len(content) > _MAX for content in files.values()):
        raise InputError("patch_size", "Patch artifact exceeds the workspace limit")
    try:
        root.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise InputError("patch_exists", "Directory already exists. No files replaced") from exc
    # One writer owns the directory. Publish the receipt last. Interrupted writes fail closed.
    for name, content in files.items():
        with (root / name).open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())


class LocalPatches:
    def create(self, root: Path, bundle: Candidate, html: str) -> None:
        _publish(
            root,
            {
                "baseline.py": bundle.baseline,
                "candidate.py": bundle.candidate,
                "change.patch": bundle.diff,
                "review.html": html.encode(),
                "preview.json": bundle.preview.model_dump_json().encode(),
            },
        )

    def read(self, root: Path) -> tuple[Candidate, str, PatchStatus]:
        if str(root).startswith(("//", "\\\\")) or not _plain(root) or not root.is_dir():
            raise InputError("patch_folder", "Select a local patch workspace")
        try:
            raw = _read(root / "preview.json")
            preview = PatchPreview.model_validate_json(raw)
            target = preview.plan.target
            if not target or raw != preview.model_dump_json().encode():
                raise ValueError("Invalid preview")
            baseline = _read(root / "baseline.py", 262144)
            candidate = _read(root / "candidate.py", 262144)
            diff = _read(root / "change.patch", 65536)
            if (
                sha256(baseline).hexdigest() != target.site.file.sha256
                or sha256(candidate).hexdigest() != preview.candidate_sha256
                or sha256(diff).hexdigest() != preview.diff_sha256
            ):
                raise ValueError("File digest mismatch")
            bundle = Candidate(preview, baseline, candidate, diff)
            history: list[ReviewRecord] = []
            for label in ("decision", "withdrawal"):
                stage = root / label
                if not _plain(stage):
                    raise ValueError("Linked stage")
                if not stage.exists():
                    continue
                if not stage.is_dir() or (label == "withdrawal" and not history):
                    raise ValueError("Invalid stage")
                encoded = _read(stage / "record.json", 4096)
                record = ReviewRecord.model_validate_json(encoded)
                if (
                    encoded != record.model_dump_json().encode()
                    or sha256(_read(stage / "active.py", 262144)).hexdigest()
                    != record.active_sha256
                ):
                    raise ValueError("Invalid snapshot")
                history.append(record)
            status = PatchStatus(
                preview=preview,
                review_id=preview.review_id,
                history=tuple(history),
                active_file=("baseline.py", "decision/active.py", "withdrawal/active.py")[
                    len(history)
                ],
            )
            return bundle, _read(root / "review.html").decode(), status
        except (ValueError, RecursionError) as exc:
            raise InputError(
                "patch_integrity", "Unable to verify the isolated files or review history"
            ) from exc

    def append(self, root: Path, record: ReviewRecord, active: bytes) -> None:
        stage = "withdrawal" if record.decision == "withdraw" else "decision"
        _publish(
            root / stage, {"active.py": active, "record.json": record.model_dump_json().encode()}
        )
