"""Find matching files within one selected directory."""

import os
from pathlib import Path
from typing import Callable


VIDEO_EXTENSIONS = frozenset((
    ".mp4", ".mov", ".mkv", ".avi", ".m4v", ".mts", ".m2ts", ".wmv", ".webm",
    ".mpeg", ".mpg", ".3gp", ".mxf", ".ts", ".3g2", ".vob", ".ogv", ".flv", ".m2v",
))


def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS


def upload_name(path: Path) -> str:
    return path.with_suffix(".mp4").as_posix() if is_video(path) else path.as_posix()


class UploadCancelled(RuntimeError):
    """The user stopped the current upload."""


class NoMatchingFiles(ValueError):
    """There are no files with extensions accepted by the selected destination."""


def select_files(folder: Path, extensions: tuple[str, ...] | None,
                 should_cancel: Callable[[], bool] | None = None) -> list[Path]:
    if not folder.is_dir():
        raise FileNotFoundError(str(folder))
    allowed = None if extensions is None else {ext.lower() for ext in extensions}

    def on_error(error):
        raise error

    files = []
    for root, dirs, names in os.walk(folder, followlinks=False, onerror=on_error):
        if should_cancel and should_cancel():
            raise UploadCancelled("Загрузка прервана пользователем")
        # Do not silently include material outside the chosen folder via symlinks/junctions.
        dirs[:] = sorted(name for name in dirs if not (Path(root) / name).is_symlink()
                         and not getattr(Path(root) / name, "is_junction", lambda: False)())
        for name in sorted(names):
            if should_cancel and should_cancel():
                raise UploadCancelled("Загрузка прервана пользователем")
            file = Path(root) / name
            if (not file.is_symlink() and file.is_file()
                    and (allowed is None or file.suffix.lower() in allowed)):
                files.append(file)
    if not files:
        description = ", ".join(sorted(allowed)) if allowed is not None else "любого формата"
        raise NoMatchingFiles(f"В данной папке не найдены файлы подходящего формата ({description}).")
    return files


def select_explicit_files(paths: tuple[Path, ...], extensions: tuple[str, ...] | None,
                          should_cancel: Callable[[], bool] | None = None) -> list[Path]:
    """Filter only explicitly selected files; never scan neighboring directories."""
    allowed = None if extensions is None else {ext.lower() for ext in extensions}
    selected = []
    destinations = set()
    seen_paths = set()
    for path in paths:
        if should_cancel and should_cancel():
            raise UploadCancelled("Загрузка прервана пользователем")
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(str(path))
        if allowed is not None and path.suffix.lower() not in allowed:
            continue
        canonical = path.resolve()
        if canonical in seen_paths:
            continue
        seen_paths.add(canonical)
        name = path.name.casefold()
        if name in destinations:
            raise ValueError(f"Выбраны разные файлы с одинаковым именем: {path.name}.")
        destinations.add(name)
        selected.append(path)
    if not selected:
        description = ", ".join(sorted(allowed)) if allowed is not None else "любого формата"
        raise NoMatchingFiles(f"Среди выбранных файлов не найдены файлы подходящего формата ({description}).")
    return selected
