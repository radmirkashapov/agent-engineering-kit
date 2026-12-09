from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.process import CommandResult
from agent_engineering_kit.component_state import Lifecycle, write_state
from agent_engineering_kit.security_tools import SecurityToolManager, _sha256


def test_windows_bumblebee_default_disabled_never_probes_or_installs_wsl(tmp_path, monkeypatch):
    import agent_engineering_kit.security_tools as module
    calls = []
    manager, _ = _scan_manager(tmp_path, lambda args, **_: calls.append(args))
    desired = [pair for pair in manager.desired() if pair[0]["id"] == "bumblebee"]
    monkeypatch.setattr(manager, "desired", lambda: desired)
    monkeypatch.setattr(module.platform, "system", lambda: "Windows")
    assert manager.install().ok
    assert calls == []
    assert manager.status()[0]["status"] == "DISABLED"
    assert manager.doctor().ok


@pytest.mark.parametrize("scanner_code", [0, 1])
def test_disabled_inventory_preserves_other_scans_and_reports_skipped(tmp_path, scanner_code):
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        return CommandResult(tuple(args), scanner_code, "", "")

    manager, _ = _scan_manager(tmp_path, runner)
    (manager.repository / "kit-settings.env").write_text("KIT_BUMBLEBEE_ENABLED=false\n")
    target, skill = tmp_path / "project", tmp_path / "skill"
    target.mkdir()
    skill.mkdir()
    ok, report = manager.scan(target, skill_roots=[skill])
    assert ok is (scanner_code == 0)
    assert report["status"] == ("PASS" if scanner_code == 0 else "FAIL")
    assert report["checks"][0]["status"] == "SKIPPED"
    assert [Path(args[0]).name for args in calls] == ["skillspector"]
    ok, report = manager.scan(target, skill_roots=[])
    assert ok and report["status"] == "SKIPPED"


def test_windows_opt_in_fails_helpfully_when_wsl_is_not_installed(tmp_path, monkeypatch):
    import agent_engineering_kit.security_tools as module
    calls = []
    manager, _ = _scan_manager(tmp_path, lambda args, **_: calls.append(args))
    desired = [pair for pair in manager.desired() if pair[0]["id"] == "bumblebee"]
    monkeypatch.setattr(manager, "desired", lambda: desired)
    monkeypatch.setattr(module.platform, "system", lambda: "Windows")
    monkeypatch.setattr(module.shutil, "which", lambda _: None)
    (manager.repository / "kit-settings.env").write_text("KIT_BUMBLEBEE_ENABLED=true\n")
    result = manager.install()
    assert not result.ok and "WSL2" in " ".join(d.message for d in result.diagnostics)
    assert calls == []


def test_windows_opt_in_installs_verifies_and_scans_via_existing_wsl2(tmp_path, monkeypatch):
    import agent_engineering_kit.security_tools as module
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        if Path(args[0]).name == "skillspector":
            return CommandResult(tuple(args), 0, "1.0.0", "")
        assert args[:2] == ["wsl.exe", "--exec"]
        inner = args[2:]
        output = ""
        if inner == ["uname", "-r"]:
            output = "6.6-microsoft-standard-WSL2\n"
        elif inner == ["go", "version"]:
            output = "go version go1.25.0 linux/amd64\n"
        elif inner[:3] == ["wslpath", "-a", "-u"]:
            output = "/mapped" + inner[3] + "\n"
        elif inner[0] == "env":
            assert inner[1].startswith("GOBIN=/mapped")
            assert inner[2:4] == ["go", "install"]
            binary = manager.tool_root("bumblebee") / "bin/bumblebee"
            binary.write_bytes(b"verified-linux-binary")
        elif inner[:3] == ["go", "version", "-m"]:
            output = "mod example.invalid/bumblebee 1.0.0 h1:fixture\n"
        else:
            assert inner[0].endswith("/bin/bumblebee")
            assert inner[1:5] == ["scan", "--profile", "project", "--root"]
            assert inner[-1].startswith("/mapped")
        return CommandResult(tuple(args), 0, output, "")

    manager, _ = _scan_manager(tmp_path / "directory with spaces", runner)
    desired = manager.desired()
    desired[0][0]["installation"] = {"type": "go-install", "module": "example.invalid/bumblebee@{version}"}
    monkeypatch.setattr(manager, "desired", lambda: desired)
    monkeypatch.setattr(module.platform, "system", lambda: "Windows")
    monkeypatch.setattr(module.shutil, "which", lambda _: "wsl.exe")
    (manager.repository / "kit-settings.env").write_text("KIT_BUMBLEBEE_ENABLED=true\n")
    assert manager.install().ok
    assert manager.status()[0]["status"] == "ACTIVE"
    target = tmp_path / "project with spaces"
    target.mkdir()
    ok, report = manager.scan(target, skill_roots=[])
    assert ok and report["status"] == "PASS"
    assert any("GOBIN=" in arg for args in calls for arg in args)
    assert not any("--install" in args for args in calls)


def _scan_manager(tmp_path: Path, runner) -> tuple[SecurityToolManager, Path]:
    repository = tmp_path / "kit"
    (repository / "catalog").mkdir(parents=True)
    (repository / "locks").mkdir()
    revision = "c" * 40
    tools = [
        {"id": "bumblebee", "command": "bumblebee"},
        {"id": "skillspector", "command": "skillspector"},
    ]
    catalog = {
        "version": 1,
        "security": [
            {
                **tool,
                "required": True,
                "platforms": ["darwin", "linux", "windows"],
                "installation": {"type": "uv-tool", "requirement": "unused"},
            }
            for tool in tools
        ],
    }
    locks = {
        "version": 1,
        "components": [
            {"id": tool["id"], "version": "1.0.0", "revision": revision}
            for tool in tools
        ],
    }
    (repository / "catalog/security.yaml").write_text(yaml.safe_dump(catalog), encoding="utf-8")
    (repository / "locks/security.lock.yaml").write_text(yaml.safe_dump(locks), encoding="utf-8")
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    for tool in tools:
        executable = paths.installations / "security" / tool["id"] / "bin" / tool["command"]
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.write_bytes(tool["id"].encode())
        write_state(
            paths,
            "security",
            tool["id"],
            Lifecycle.ACTIVE,
            revision=revision,
            executable_sha256=_sha256(executable),
        )
    return SecurityToolManager(repository, paths, runner=runner), data


def test_security_scan_runs_bumblebee_and_offline_skillspector(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("agent_engineering_kit.security_tools.platform.system", lambda: "Linux")
    calls: list[list[str]] = []

    def runner(args, **kwargs):
        calls.append(list(args))
        if Path(args[0]).name == "skillspector":
            output = Path(args[args.index("--output") + 1])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text('{"recommendation":"SAFE"}\n', encoding="utf-8")
        return CommandResult(tuple(args), 0, '{"kind":"inventory"}\n', "")

    manager, data = _scan_manager(tmp_path, runner)
    target = tmp_path / "project"
    skill = tmp_path / "skill"
    target.mkdir()
    skill.mkdir()

    ok, report = manager.scan(target, skill_roots=[skill])

    assert ok is True
    assert Path(calls[0][0]).name == "bumblebee"
    assert calls[0][1:] == ["scan", "--profile", "project", "--root", str(target)]
    assert Path(calls[1][0]).name == "skillspector"
    assert calls[1][1:4] == ["scan", str(skill), "--no-llm"]
    assert report["status"] == "PASS"
    assert Path(report["report_path"]).is_file()
    assert Path(report["report_path"]).is_relative_to(data / "state/reports/security")


def test_security_scan_fails_when_either_scanner_fails(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("agent_engineering_kit.security_tools.platform.system", lambda: "Linux")
    def runner(args, **kwargs):
        code = 1 if Path(args[0]).name == "skillspector" else 0
        return CommandResult(tuple(args), code, "", "unsafe" if code else "")

    manager, _ = _scan_manager(tmp_path, runner)
    target = tmp_path / "project"
    skill = tmp_path / "skill"
    target.mkdir()
    skill.mkdir()

    ok, report = manager.scan(target, skill_roots=[skill])

    assert ok is False
    assert report["status"] == "FAIL"
    assert report["checks"][1]["status"] == "FAIL"


def test_scanner_crash_is_not_accepted_as_reviewed_findings(tmp_path: Path) -> None:
    repository = tmp_path / "kit"
    (repository / "catalog").mkdir(parents=True)
    (repository / "locks").mkdir()
    revision = "a" * 40
    tools = [
        {"id": "skill-evaluator", "command": "skill-evaluator"},
        {"id": "skillspector", "command": "skillspector"},
        {"id": "semgrep", "command": "semgrep"},
        {"id": "gitleaks", "command": "gitleaks"},
    ]
    catalog = {
        "version": 1,
        "security": [
            {
                **tool,
                "required": True,
                "platforms": ["darwin", "linux", "windows"],
                "installation": {"type": "uv-tool", "requirement": "unused"},
            }
            for tool in tools
        ],
    }
    locks = {"version": 1, "components": [{"id": tool["id"], "version": "1", "revision": revision} for tool in tools]}
    skills = {
        "version": 1,
        "skills": [
            {
                "id": "fixture",
                "source": {"type": "git", "repository": "https://example.invalid/fixture.git"},
                "installation": {"mode": "external"},
                "required": True,
                "capabilities": ["example"],
                "security": {"reviewed_revision": revision, "accepted_finding_codes": ["E1"]},
            },
        ],
    }
    (repository / "catalog/security.yaml").write_text(yaml.safe_dump(catalog), encoding="utf-8")
    (repository / "locks/security.lock.yaml").write_text(yaml.safe_dump(locks), encoding="utf-8")
    (repository / "catalog/skills.yaml").write_text(yaml.safe_dump(skills), encoding="utf-8")
    (repository / "locks/skills.lock.yaml").write_text(
        yaml.safe_dump({"version": 1, "components": [{"id": "fixture", "version": "1", "revision": revision}]}),
        encoding="utf-8",
    )
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    for tool in tools:
        executable = paths.installations / "security" / tool["id"] / "bin" / tool["command"]
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.touch()
        write_state(
            paths,
            "security",
            tool["id"],
            Lifecycle.ACTIVE,
            revision=revision,
            executable_sha256=_sha256(executable),
        )

    skill_root = tmp_path / "candidate"
    (skill_root / "skills/example").mkdir(parents=True)

    def runner(args, **kwargs):
        if list(args[:3]) == ["git", "rev-parse", "HEAD"]:
            return CommandResult(tuple(args), 0, revision + "\n", "")
        if Path(args[0]).name == "gitleaks":
            return CommandResult(tuple(args), 0, "", "")
        return CommandResult(tuple(args), 1, "", "scanner crashed before producing reports")

    ok, evidence = SecurityToolManager(repository, paths, runner=runner).validate_skill(skill_root)

    assert ok is False
    assert evidence[0]["status"] == "FAIL"

    evaluator = paths.installations / "security/skill-evaluator/bin/skill-evaluator"
    evaluator.write_bytes(b"replaced")
    ok, evidence = SecurityToolManager(repository, paths, runner=runner).validate_skill(skill_root)
    assert ok is False
    assert "skill-evaluator" in evidence[0]["missing_or_unverified"]


def test_go_tool_version_uses_embedded_module_metadata(tmp_path: Path) -> None:
    repository = tmp_path / "kit"
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    executable = tmp_path / "gitleaks"
    executable.touch()

    def runner(args, **kwargs):
        assert args == ["go", "version", "-m", str(executable)]
        return CommandResult(tuple(args), 0, f"{executable}: go1.26\n\tmod\texample.invalid/tool\tv8.30.1\th1:test\n", "")

    manager = SecurityToolManager(repository, paths, runner=runner)
    verified, evidence = manager._verify_version(
        {"installation": {"type": "go-install"}},
        executable,
        "v8.30.1",
    )

    assert verified is True
    assert "v8.30.1" in evidence


def test_status_detects_replaced_managed_binary(tmp_path: Path) -> None:
    repository = tmp_path / "kit"
    (repository / "catalog").mkdir(parents=True)
    (repository / "locks").mkdir()
    revision = "b" * 40
    item = {
        "id": "scanner",
        "command": "scanner",
        "required": True,
        "platforms": ["darwin", "linux", "windows"],
        "installation": {"type": "uv-tool", "requirement": "unused"},
    }
    (repository / "catalog/security.yaml").write_text(
        yaml.safe_dump({"version": 1, "security": [item]}), encoding="utf-8"
    )
    (repository / "locks/security.lock.yaml").write_text(
        yaml.safe_dump({"version": 1, "components": [{"id": "scanner", "version": "1.0.0", "revision": revision}]}),
        encoding="utf-8",
    )
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    executable = data / "installations/security/scanner/bin/scanner"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"approved")
    write_state(
        paths,
        "security",
        "scanner",
        Lifecycle.ACTIVE,
        revision=revision,
        executable_sha256=_sha256(executable),
    )
    executable.write_bytes(b"replaced")

    assert SecurityToolManager(repository, paths).status()[0]["status"] == Lifecycle.ERROR.value
