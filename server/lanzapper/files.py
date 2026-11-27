"""Safe local media folder browser and same-folder episode navigation."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mkv",
        ".mp4",
        ".avi",
        ".mov",
        ".webm",
        ".flv",
        ".ts",
        ".m2ts",
        ".wmv",
        ".rmvb",
    }
)

_NATURAL_CHUNK_RE = re.compile(r"(\d+)")


def natural_sort_key(name: str) -> list[int | str]:
    """Sort key ordering embedded numbers numerically (e.g. EP2 before EP10)."""
    parts = _NATURAL_CHUNK_RE.split(name)
    return [int(part) if part.isdigit() else part.casefold() for part in parts]


def is_video_file(path: Path | str) -> bool:
    """Return True if path has a supported video file extension."""
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def get_adjacent_episode(current_path: str, direction: int = 1) -> str | None:
    """Return the previous (`-1`) or next (`+1`) video file in the same folder.

    Uses natural sorting so `EP2.mkv` precedes `EP10.mkv`. Returns `None` if
    the file does not exist, has no sibling in that direction, or is at the boundary.
    """
    if not current_path or direction == 0:
        return None

    step = 1 if direction > 0 else -1
    target = Path(current_path)
    parent = target.parent
    if not parent.exists() or not parent.is_dir():
        return None

    try:
        resolved_target = target.resolve(strict=False)
    except OSError:
        resolved_target = target

    siblings: list[Path] = []
    try:
        for entry in parent.iterdir():
            try:
                if entry.is_file() and is_video_file(entry):
                    siblings.append(entry)
            except OSError:
                continue
    except OSError:
        return None

    siblings.sort(key=lambda p: natural_sort_key(p.name))
    if not siblings:
        return None

    target_norm = os.path.normcase(str(resolved_target))
    target_name_norm = os.path.normcase(target.name)

    idx: int | None = None
    for i, candidate in enumerate(siblings):
        try:
            cand_norm = os.path.normcase(str(candidate.resolve(strict=False)))
        except OSError:
            cand_norm = os.path.normcase(str(candidate))
        if cand_norm == target_norm or os.path.normcase(candidate.name) == target_name_norm:
            idx = i
            break

    if idx is None:
        return None

    next_idx = idx + step
    if 0 <= next_idx < len(siblings):
        return str(siblings[next_idx].resolve(strict=False))
    return None


class MediaFileBrowser:
    """Sandboxed local media browser confined strictly to configured root folders."""

    def __init__(self, media_dirs: list[str] | None = None) -> None:
        self._roots: list[Path] = []
        self.set_media_dirs(media_dirs or [])

    def set_media_dirs(self, media_dirs: list[str]) -> None:
        """Update allowed media roots, resolving and deduplicating paths."""
        roots: list[Path] = []
        seen: set[str] = set()
        for raw in media_dirs:
            if not raw or not str(raw).strip():
                continue
            try:
                resolved = Path(raw).expanduser().resolve(strict=False)
            except OSError:
                continue
            key = os.path.normcase(str(resolved))
            if key not in seen:
                seen.add(key)
                roots.append(resolved)
        self._roots = roots

    @property
    def roots(self) -> list[Path]:
        """Return configured root paths."""
        return list(self._roots)

    def get_roots(self) -> list[dict[str, str]]:
        """Return existing configured roots as `{name, path}` dicts."""
        result: list[dict[str, str]] = []
        for root in self._roots:
            if root.exists() and root.is_dir():
                label = root.name or str(root)
                result.append({"name": label, "path": str(root)})
        return result

    def _find_containing_root(self, candidate: Path) -> Path | None:
        try:
            resolved = candidate.expanduser().resolve(strict=False)
        except OSError:
            return None
        for root in self._roots:
            try:
                if resolved.is_relative_to(root):
                    return root
            except ValueError:
                continue
        return None

    def is_within_roots(self, path: str | Path) -> bool:
        """Return True iff `path` resolves inside one of the configured media roots."""
        if not path or "\x00" in str(path):
            return False
        return self._find_containing_root(Path(path)) is not None

    def validate_video_path(self, path: str) -> Path:
        """Validate that `path` is a video file located within allowed media roots."""
        if not path or "\x00" in path:
            raise PermissionError("Invalid file path")
        resolved = Path(path).expanduser().resolve(strict=False)
        if not self._find_containing_root(resolved):
            raise PermissionError("Access denied: path is outside configured media directories")
        if not is_video_file(resolved):
            raise PermissionError("Access denied: unsupported file extension")
        if not resolved.exists() or not resolved.is_file():
            raise FileNotFoundError(f"Media file not found: {resolved}")
        return resolved

    def _build_breadcrumbs(self, current: Path, root: Path) -> list[dict[str, str]]:
        crumbs: list[dict[str, str]] = [{"name": root.name or str(root), "path": str(root)}]
        try:
            rel = current.relative_to(root)
        except ValueError:
            return crumbs
        acc = root
        for part in rel.parts:
            acc = acc / part
            crumbs.append({"name": part, "path": str(acc)})
        return crumbs

    def list_directory(self, path: str | None = None) -> dict[str, Any]:
        """List subdirectories and video files under `path` (or first root if omitted)."""
        existing_roots = self.get_roots()
        if not existing_roots:
            return {
                "path": "",
                "currentPath": "",
                "parent": None,
                "parentPath": None,
                "roots": [],
                "breadcrumbs": [],
                "entries": [],
            }

        if path is None or not str(path).strip():
            target = Path(existing_roots[0]["path"]).resolve(strict=False)
        else:
            if "\x00" in path:
                raise PermissionError("Invalid path")
            target = Path(path).expanduser().resolve(strict=False)

        containing_root = self._find_containing_root(target)
        if containing_root is None:
            raise PermissionError("Access denied: path escapes configured media directories")

        if not target.exists() or not target.is_dir():
            raise FileNotFoundError(f"Directory not found: {target}")

        dirs: list[dict[str, Any]] = []
        files: list[dict[str, Any]] = []

        try:
            with os.scandir(target) as iterator:
                for entry in iterator:
                    name = entry.name
                    if name.startswith(".") or name in {"$RECYCLE.BIN", "System Volume Information"}:
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        if is_dir:
                            entry_path = Path(entry.path).resolve(strict=False)
                            if not self._find_containing_root(entry_path):
                                continue
                            stat_res = entry.stat(follow_symlinks=False)
                            dirs.append(
                                {
                                    "name": name,
                                    "path": str(entry_path),
                                    "isDir": True,
                                    "size": 0,
                                    "ext": "",
                                    "modified": float(stat_res.st_mtime),
                                }
                            )
                        elif entry.is_file(follow_symlinks=True):
                            ext = Path(name).suffix.lower()
                            if ext not in VIDEO_EXTENSIONS:
                                continue
                            entry_path = Path(entry.path).resolve(strict=False)
                            if not self._find_containing_root(entry_path):
                                continue
                            stat_res = entry.stat(follow_symlinks=True)
                            files.append(
                                {
                                    "name": name,
                                    "path": str(entry_path),
                                    "isDir": False,
                                    "size": int(stat_res.st_size),
                                    "ext": ext,
                                    "modified": float(stat_res.st_mtime),
                                }
                            )
                    except OSError:
                        continue
        except PermissionError:
            raise
        except OSError as exc:
            raise FileNotFoundError(str(exc)) from exc

        dirs.sort(key=lambda item: natural_sort_key(item["name"]))
        files.sort(key=lambda item: natural_sort_key(item["name"]))

        parent_str: str | None = None
        if target != containing_root and self._find_containing_root(target.parent) is not None:
            parent_str = str(target.parent)

        current_str = str(target)
        return {
            "path": current_str,
            "currentPath": current_str,
            "parent": parent_str,
            "parentPath": parent_str,
            "roots": existing_roots,
            "breadcrumbs": self._build_breadcrumbs(target, containing_root),
            "entries": dirs + files,
        }
