"""Обновление памяти после Git-событий без отмены пользовательского коммита."""

import hashlib
import json
import subprocess
import sys
import os
import time
import uuid
from pathlib import Path

from .io import atomic_write, write_if_changed
from .errors import AgentKitError
from .process_lease import ProcessLease
from .fingerprints import workspace_fingerprint
from .process import run_command


MARKER = '# agent-engineering-kit:memory'


def install_memory_hooks(root: Path):
    result = run_command(['git', '-C', str(root), 'rev-parse', '--git-path', 'hooks'], encoding="utf-8")
    if not result.ok:
        return []
    directory = Path(result.stdout.strip())
    if not directory.is_absolute():
        directory = root / directory
    generated = []
    for name in ('post-commit', 'post-checkout', 'post-merge'):
        target = directory / name
        if target.exists() and MARKER not in target.read_text(encoding='utf-8', errors='replace'):
            # Чужой hook не изменяем: session preflight остаётся резервным путём.
            continue
        write_if_changed(target, '#!/bin/sh\n' + MARKER + '\nagent-kit project memory-event >/dev/null 2>&1 || true\n')
        target.chmod(target.stat().st_mode | 0o111)
        generated.append(target)
    return generated


def _pending(project, paths):
    key = hashlib.sha256(str(project.root).encode()).hexdigest()[:16]
    return paths.projects / project.identifier / "state" / f"memory-pending-{key}.json"


def _result(target):
    return target.with_name(target.stem.replace("memory-pending-", "memory-result-") + ".json")


def _read(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _enabled(project, paths):
    from .settings_env import read_settings
    from .agent_kit_state import read_status
    return read_status(paths).enabled and read_settings(paths.repository, paths.overrides, project.identifier).get("KIT_MEMORY_AUTO_UPDATE", True)


def enqueue(project, paths, *, check_changes=False):
    try:
        return _enqueue(project, paths, check_changes=check_changes)
    except (OSError, AgentKitError):
        message = "Не удалось поставить обновление памяти в очередь; следующая синхронизация повторит попытку"
        try:
            atomic_write(_result(_pending(project, paths)), json.dumps({"status": "FAIL", "error": message}, ensure_ascii=False))
        except OSError:
            pass
        return message


def _enqueue(project, paths, *, check_changes=False):
    """Обновить одно событие; владение передаётся до запуска, без PID-race."""
    from .project_skills import _repository_lock
    if not _enabled(project, paths):
        return
    target = _pending(project, paths)
    try:
        fingerprint = workspace_fingerprint(project, paths) if check_changes else None
    except (OSError, ValueError, RuntimeError):
        fingerprint = None
    with _repository_lock(paths.locks / "memory-queue.lock"):
        previous = _read(_result(target))
        if (fingerprint and previous.get("fingerprint") == fingerprint
                and previous.get("status") in {"PASS", "SKIPPED"}
                and not target.exists() and not target.with_suffix(".running").exists()):
            return
        atomic_write(target, json.dumps({"root": str(project.root), "project_id": project.identifier,
                                        "event": uuid.uuid4().hex, "fingerprint": fingerprint}))
        lease = ProcessLease.acquire(paths.locks / "memory-worker.lock")
        if lease is None:
            return
        environment = {**os.environ, "AGENT_KIT_DATA_HOME": str(paths.data), "AGENT_KIT_REPOSITORY": str(paths.repository)}
        try:
            subprocess.Popen([sys.executable, "-m", "agent_engineering_kit.memory_events", str(project.root),
                              "--lease", str(lease.handle)], env=environment,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, **lease.spawn_options())
        except OSError:
            atomic_write(_result(target), json.dumps({"status": "FAIL", "error": "Не удалось запустить обновление индексов"}))
            return "Не удалось запустить обновление памяти; следующая синхронизация повторит попытку"
        finally:
            lease.close()


def _load_project(event, target, paths, fallback):
    from .projects import find_project
    from .bindings import load_attached_project
    root = Path(event.get("root") or fallback)
    project = find_project(root)
    identifier = event.get("project_id") or target.parent.parent.name
    if project is None or project.identifier != identifier:
        project = load_attached_project(identifier, paths)
    return project if project is not None and project.identifier == identifier else None


def refresh(root: Path, *, inherited=None):
    from .paths import resolve_paths
    from .project_memory import ProjectMemoryManager
    from .project_skills import _repository_lock
    from .agent_kit_state import read_status
    paths = resolve_paths()
    lease = ProcessLease.inherited(inherited) if inherited is not None else ProcessLease.acquire(paths.locks / "memory-worker.lock")
    if lease is None:
        return
    failed = set()
    try:
        while True:
            # Короткая пауза объединяет commit/checkout/merge; постоянно живущего
            # процесса нет: пустая очередь закрывает lease под queue-lock.
            time.sleep(0.2)
            with _repository_lock(paths.locks / "memory-queue.lock"):
                pending = sorted((set(paths.projects.glob("*/state/memory-pending-*.json")) |
                                  {path.with_suffix(".json") for path in paths.projects.glob("*/state/memory-pending-*.running")}) - failed)
                if not pending or not read_status(paths).enabled:
                    lease.close()
                    return
            for target in pending:
                claimed = target.with_suffix(".running")
                with _repository_lock(paths.locks / "memory-queue.lock"):
                    if target.is_file():
                        os.replace(target, claimed)
                    elif not claimed.is_file():
                        continue
                    event = _read(claimed)
                fingerprint = None
                try:
                    project = _load_project(event, target, paths, root)
                    if project is None or not _enabled(project, paths):
                        report = {"status": "SKIPPED"}
                    else:
                        # Legacy-события сохраняют свой fingerprint; новые события
                        # получают актуальное состояние после объединения очереди.
                        try:
                            fingerprint = (workspace_fingerprint(project, paths) if event.get("event")
                                           else event.get("fingerprint"))
                        except (OSError, ValueError, RuntimeError):
                            fingerprint = None
                        previous = _read(_result(target))
                        if (fingerprint and previous.get("fingerprint") == fingerprint
                                and previous.get("status") in {"PASS", "SKIPPED"}):
                            report = previous
                        else:
                            report = ProjectMemoryManager(paths.repository, paths).index(project, mode="refresh")
                except Exception:
                    report = {"status": "FAIL", "error": "Не удалось обновить индексы проекта"}
                with _repository_lock(paths.locks / "memory-queue.lock"):
                    atomic_write(_result(target), json.dumps({**report, "fingerprint": fingerprint}, ensure_ascii=False))
                    if report.get("status") == "FAIL":
                        failed.add(target)  # Событие остаётся для следующей попытки, без цикла повторов.
                    else:
                        claimed.unlink(missing_ok=True)
    finally:
        lease.close()


if __name__ == "__main__":
    refresh(Path(sys.argv[1]), inherited=int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[2] == "--lease" else None)
