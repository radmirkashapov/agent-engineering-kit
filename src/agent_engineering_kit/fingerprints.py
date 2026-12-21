"""Отпечатки локальных входов без сохранения содержимого и значений credentials."""

from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path

from .process import run_command


def add_path(digest, path: Path, *, metadata=False, follow=False, seen=None):
    seen = set() if seen is None else seen
    digest.update(str(path).encode("utf-8", errors="surrogateescape"))
    try:
        info = path.lstat()
        digest.update(str(info.st_mode).encode())
        if path.is_symlink():
            digest.update(str(path.readlink()).encode("utf-8", errors="surrogateescape"))
            target = path.resolve()
            if follow and target not in seen:
                seen.add(target)
                add_path(digest, target, metadata=metadata, follow=True, seen=seen)
            else:
                digest.update(str(target.exists()).encode())
        elif path.is_dir():
            for child in sorted(path.iterdir()):
                if child.name not in {".git", "__pycache__"}:
                    add_path(digest, child, metadata=metadata, follow=follow, seen=seen)
        elif not stat.S_ISREG(info.st_mode):
            digest.update(b"special-file")
        elif metadata:
            digest.update(f"{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}".encode())
        else:
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
    except FileNotFoundError:
        digest.update(b"missing")


def project_controls(project, paths):
    from .project_memory import ProjectMemoryManager
    digest = hashlib.sha256()
    digest.update(json.dumps(getattr(project, "manifest", {}), sort_keys=True).encode())
    for path in (paths.repository / "kit-settings.env", paths.repository / "mcp/registry.yaml",
                 paths.repository / "locks/mcp.lock.yaml", paths.overrides / "global",
                 paths.overrides / "projects" / project.identifier,
                 paths.projects / project.identifier / "bindings.yaml", paths.state / "agent-kit-status.json"):
        add_path(digest, path)
    for name in ("codebase-memory", "serena"):
        add_path(digest, paths.state / "components/mcp" / (name + ".json"))
    # Тот же resolver, что при индексации: учитывает появление executable
    # в PATH и внешние пути, даже если прежний результат был SKIPPED.
    executables = ProjectMemoryManager(paths.repository, paths)._resolve_executables(project)
    for name, executable in sorted(executables.items()):
        digest.update(name.encode())
        add_path(digest, executable, metadata=True, follow=True)
    return digest.hexdigest()


def workspace_fingerprint(project, paths):
    """Git проверяет index; содержимое читается только для изменённых файлов."""
    from .bindings import repository_paths
    digest = hashlib.sha256(project_controls(project, paths).encode())
    for root in repository_paths(project, paths).values():
        head = run_command(["git", "-C", str(root), "rev-parse", "HEAD"])
        status = run_command(["git", "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all"], encoding="utf-8")
        if not status.ok:
            return None  # Неизвестное состояние не считается уже проиндексированным.
        digest.update(str(root.resolve()).encode())
        digest.update(head.stdout.encode())
        digest.update(status.stdout.encode())
        records = iter(status.stdout.split("\0"))
        for record in records:
            if len(record) < 4:
                continue
            names = [record[3:]]
            if "R" in record[:2] or "C" in record[:2]:
                names.append(next(records, ""))
            for name in names:
                if name:
                    add_path(digest, root / name)
    return digest.hexdigest()
