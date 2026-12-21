"""Группировка событий и исключительное владение до запуска дочернего процесса."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from agent_engineering_kit import memory_events
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.process_lease import ProcessLease
from agent_engineering_kit.projects import LogicalProject
from conftest import write_yaml

REPOSITORY = Path(__file__).resolve().parents[1]


def wait_until(predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "Timed out waiting for child"
        time.sleep(0.02)


def test_lease_is_transferred_without_a_gap_and_released_after_child_death(tmp_path):
    path = tmp_path / "lease.lock"
    lease = ProcessLease.acquire(path)
    assert lease is not None
    script = (
        "import sys\nfrom agent_engineering_kit.process_lease import ProcessLease\n"
        "lease=ProcessLease.inherited(int(sys.argv[1]))\nprint('ready',flush=True)\ninput()\n"
    )
    child = subprocess.Popen([sys.executable, "-c", script, str(lease.handle)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, **lease.spawn_options())
    lease.close()
    try:
        assert child.stdout.readline().strip() == "ready"
        assert ProcessLease.acquire(path) is None
    finally:
        child.kill()
        child.wait(timeout=10)
    replacement = ProcessLease.acquire(path)
    assert replacement is not None
    replacement.close()


def make_project(tmp_path):
    root = tmp_path / "project with spaces"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    manifest = {"id": "demo", "repositories": [{"id": "root", "path": "."}]}
    write_yaml(root / ".ai-team/project.yaml", manifest)
    (root / "main.py").write_text("original\n")
    data = tmp_path / "data"
    return LogicalProject(root, root / ".ai-team/project.yaml", manifest), KitPaths(REPOSITORY, data, data / "runtime", data / "projects", data / "overrides")


def test_thousand_events_spawn_one_worker_and_keep_edit_during_index(tmp_path, monkeypatch):
    project, paths = make_project(tmp_path)
    control = tmp_path / "control"
    control.mkdir()
    original = subprocess.Popen
    children = []
    script = '''
import sys, time
from pathlib import Path
from agent_engineering_kit import memory_events, project_memory
control=Path(sys.argv[1])
def index(self, project, **kwargs):
    count=int((control/'count').read_text())+1 if (control/'count').exists() else 1
    (control/'count').write_text(str(count))
    (control/'started').touch()
    until=time.monotonic()+15
    while not (control/'release').exists():
        if time.monotonic()>until: raise RuntimeError('test timeout')
        time.sleep(.02)
    return {'status':'PASS'}
project_memory.ProjectMemoryManager.index=index
memory_events.refresh(Path(sys.argv[2]), inherited=int(sys.argv[4]))
'''
    def spawn(args, **kwargs):
        if "agent_engineering_kit.memory_events" in args:
            args = [sys.executable, "-c", script, str(control), *args[3:]]
            child = original(args, **kwargs)
            children.append(child)
            return child
        return original(args, **kwargs)
    monkeypatch.setattr(subprocess, "Popen", spawn)
    memory_events.enqueue(project, paths)
    try:
        wait_until(lambda: (control / "started").exists())
        (project.root / "main.py").write_text("edited while indexing\n")
        for _ in range(1000):
            memory_events.enqueue(project, paths)
        assert len(children) == 1
        (control / "release").touch()
        children[0].wait(timeout=20)
        assert children[0].returncode == 0
        assert (control / "count").read_text() == "2"
        target = memory_events._pending(project, paths)
        assert not target.exists() and not target.with_suffix(".running").exists()
        result = json.loads(memory_events._result(target).read_text())
        assert result["status"] == "PASS"
        memory_events.enqueue(project, paths, check_changes=True)
        assert len(children) == 1, "Unchanged project must not start another worker"
    finally:
        (control / "release").touch()
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)


def test_abandoned_running_event_is_recovered_and_failures_do_not_spin(tmp_path, monkeypatch):
    project, paths = make_project(tmp_path)
    monkeypatch.setenv("AGENT_KIT_DATA_HOME", str(paths.data))
    monkeypatch.setenv("AGENT_KIT_REPOSITORY", str(REPOSITORY))
    target = memory_events._pending(project, paths)
    target.parent.mkdir(parents=True)
    target.with_suffix(".running").write_text(json.dumps({"root": str(project.root), "project_id": project.identifier, "event": "interrupted"}))
    from agent_engineering_kit.project_memory import ProjectMemoryManager
    calls = []
    def fail(*_args, **_kwargs):
        calls.append("index")
        raise RuntimeError("test-only error")
    monkeypatch.setattr(ProjectMemoryManager, "index", fail)
    memory_events.refresh(project.root)
    assert calls == ["index"]
    assert target.with_suffix(".running").exists()
    monkeypatch.setattr(ProjectMemoryManager, "index", lambda *_a, **_kw: {"status": "PASS"})
    memory_events.refresh(project.root)
    assert not target.with_suffix(".running").exists()
    assert json.loads(memory_events._result(target).read_text())["status"] == "PASS"


def test_failed_spawn_keeps_event_for_retry_and_releases_ownership(tmp_path, monkeypatch):
    project, paths = make_project(tmp_path)
    def fail(*_args, **_kwargs):
        raise OSError('test process creation denied')
    monkeypatch.setattr(subprocess, 'Popen', fail)
    assert memory_events.enqueue(project, paths)
    target = memory_events._pending(project, paths)
    assert target.exists()
    assert json.loads(memory_events._result(target).read_text())['status'] == 'FAIL'
    lease = ProcessLease.acquire(paths.locks / 'memory-worker.lock')
    assert lease is not None
    lease.close()


def test_queue_handles_other_projects_after_one_project_fails(tmp_path, monkeypatch):
    project, paths = make_project(tmp_path)
    root = tmp_path / 'other-project'
    root.mkdir()
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    manifest = {'id': 'other', 'repositories': [{'id': 'root', 'path': '.'}]}
    write_yaml(root / '.ai-team/project.yaml', manifest)
    other = LogicalProject(root, root / '.ai-team/project.yaml', manifest)
    for item in (project, other):
        target = memory_events._pending(item, paths)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({'root': str(item.root), 'project_id': item.identifier, 'event': 'queued'}))
    monkeypatch.setenv('AGENT_KIT_DATA_HOME', str(paths.data))
    monkeypatch.setenv('AGENT_KIT_REPOSITORY', str(REPOSITORY))
    from agent_engineering_kit.project_memory import ProjectMemoryManager
    calls = []
    def index(self, item, **kwargs):
        calls.append(item.identifier)
        return {'status': 'FAIL' if item.identifier == 'demo' else 'PASS'}
    monkeypatch.setattr(ProjectMemoryManager, 'index', index)
    memory_events.refresh(project.root)
    assert calls == ['demo', 'other']
    assert memory_events._pending(project, paths).with_suffix('.running').exists()
    assert not memory_events._pending(other, paths).with_suffix('.running').exists()


def test_fingerprint_detects_repeated_edits_with_non_ascii_filenames(tmp_path):
    from agent_engineering_kit.fingerprints import workspace_fingerprint
    project, paths = make_project(tmp_path)
    source = project.root / '\u043c\u043e\u0434\u0443\u043b\u044c.py'
    source.write_text('first\n', encoding='utf-8')
    first = workspace_fingerprint(project, paths)
    source.write_text('second\n', encoding='utf-8')
    assert first and first != workspace_fingerprint(project, paths)
    subprocess.run(['git', '-C', str(project.root), 'add', '.'], check=True)
    staged = workspace_fingerprint(project, paths)
    source.write_text('third\n', encoding='utf-8')
    assert staged and staged != workspace_fingerprint(project, paths)


def test_fingerprint_changes_when_an_indexer_becomes_available(tmp_path, monkeypatch):
    from agent_engineering_kit.fingerprints import workspace_fingerprint
    from agent_engineering_kit.project_memory import ProjectMemoryManager
    project, paths = make_project(tmp_path)
    selected = {}
    monkeypatch.setattr(ProjectMemoryManager, '_resolve_executables', lambda *_: dict(selected))
    skipped = workspace_fingerprint(project, paths)
    executable = tmp_path / 'external-indexer.exe'
    executable.write_bytes(b'indexer-v1')
    selected['codebase-memory'] = executable
    available = workspace_fingerprint(project, paths)
    assert skipped and available and skipped != available
    executable.write_bytes(b'indexer-v2-updated')
    assert workspace_fingerprint(project, paths) != available
