from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import agent_engineering_kit.cli as cli_module
import agent_engineering_kit.clients as clients_module
from agent_engineering_kit.cli import _parser, run
from agent_engineering_kit.io import load_yaml
from agent_engineering_kit.process import CommandResult
from agent_engineering_kit.resync import ResyncReport
from conftest import write_yaml


REPOSITORY = Path(__file__).resolve().parents[1]


@pytest.fixture
def isolated_data(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("AGENT_KIT_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_KIT_REPOSITORY", str(REPOSITORY))
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize('required, expected', [(False, 0), (True, 1)])
def test_validate_ci_without_gitleaks_is_optional_unless_explicitly_required(isolated_data, capsys, required, expected):
    arguments = ['validate', '--ci', *(['--require-gitleaks'] if required else [])]
    assert run(arguments) == expected
    output = capsys.readouterr().out
    severity = 'ERROR' if required else 'WARNING'
    assert any(line.startswith(severity) and 'Managed Gitleaks не установлен' in line for line in output.splitlines())
    assert 'Go не требуется' in output
    assert 'требуются Go и uv' not in output
    if not required:
        assert 'Результат: OK с ограничениями' in output


def _write_skill_source(path: Path, *, description: str = "Локальная проверка результата.") -> Path:
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(
        f"""---
version: 1
name: verification
description: {description}
requires:
  model_capabilities: [reasoning]
---

# Локальная проверка
""",
        encoding="utf-8",
    )
    return path


def _write_mcp_source(path: Path) -> Path:
    path.write_text("mode: extend\nvalue:\n  transport: sse\n", encoding="utf-8")
    return path


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.mark.parametrize("resource", ["skills", "mcp"])
@pytest.mark.parametrize("action", ["enable", "disable", "reset"])
def test_mutating_commands_require_explicit_scope(resource: str, action: str) -> None:
    with pytest.raises(SystemExit):
        _parser().parse_args([resource, action, "greeting"])


def test_available_does_not_require_scope() -> None:
    args = _parser().parse_args(["skills", "available"])

    assert args.skills_command == "available"


def test_mcp_oauth_login_reauthenticates_codex_with_declared_gitlab_scopes(
    monkeypatch: pytest.MonkeyPatch,
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[str, ...]] = []
    synchronized: list[tuple[Path, Path, str]] = []

    monkeypatch.setattr(clients_module.shutil, "which", lambda executable: "/usr/bin/codex" if executable == "codex" else None)
    monkeypatch.setattr(
        cli_module,
        "register_native_mcp",
        lambda repository, paths, *, project, access_profile: synchronized.append((repository, paths.data, access_profile)),
    )

    def fake_run_command(args: list[str], **_kwargs: object) -> CommandResult:
        calls.append(tuple(args))
        return CommandResult(tuple(args), 0, "", "")

    monkeypatch.setattr(cli_module, "run_command", fake_run_command)

    assert run(["mcp", "oauth", "login", "gitlab", "--client", "codex"]) == 0

    assert calls == [
        ("/usr/bin/codex", "mcp", "logout", "agent-kit-gitlab"),
        ("/usr/bin/codex", "mcp", "login", "agent-kit-gitlab", "--scopes", "mcp,read_api"),
    ]
    assert synchronized == [(REPOSITORY, isolated_data, "readonly")]
    assert '"status": "AUTHENTICATED"' in capsys.readouterr().out


def test_skill_add_copies_bundle_into_current_kit(isolated_data, monkeypatch, capsys):
    repository = isolated_data / "kit"
    (repository / "schemas").mkdir(parents=True)
    shutil.copyfile(REPOSITORY / "schemas/skill.schema.json", repository / "schemas/skill.schema.json")
    _git(repository, "init", "-qb", "main")
    monkeypatch.setenv("AGENT_KIT_REPOSITORY", str(repository))
    source = _write_skill_source(isolated_data / "verification", description="Verify repository changes before release.")
    (source / "steps").mkdir()
    (source / "steps/check.md").write_text("# Check contracts\n", encoding="utf-8")
    with (source / "SKILL.md").open("a", encoding="utf-8") as skill:
        skill.write("\n[Check contracts](steps/check.md)\n")

    assert run(["skills", "add", "--from", "verification", "--id", "verification"]) == 0

    target = repository / "skills/first-party/verification"
    assert (target / "SKILL.md").read_bytes() == (source / "SKILL.md").read_bytes()
    assert (target / "steps/check.md").read_text(encoding="utf-8") == "# Check contracts\n"
    assert str(target) in capsys.readouterr().out
    assert _git(repository, "diff", "--cached", "--name-only") == ""


def test_project_skills_checkout_add_and_index_use_current_project(skills_project, monkeypatch, capsys):
    parent = skills_project.parent
    monkeypatch.setenv("AGENT_KIT_DATA_HOME", str(parent / "managed"))
    upstream = parent / "skills-upstream"
    upstream.mkdir()
    _git(upstream, "init", "-qb", "project-skills")
    _git(upstream, "commit", "--allow-empty", "-qm", "Initialize project skills")
    manifest_path = skills_project / ".ai-team/project.yaml"
    manifest = load_yaml(manifest_path)
    manifest["skills"]["repository"] = {"url": str(upstream), "default_branch": "project-skills"}
    write_yaml(manifest_path, manifest)
    _git(skills_project, "init", "-qb", "main")
    source = _write_skill_source(parent / "verification")
    (source / "contracts").mkdir()
    (source / "contracts/api.md").write_text("# API contract\n", encoding="utf-8")
    with (source / "SKILL.md").open("a", encoding="utf-8") as skill:
        skill.write("\n[API contract](contracts/api.md)\n")
    checkout = parent / "skills-checkout"
    monkeypatch.chdir(skills_project)

    assert run(["project", "skills", "checkout", "--into", "../skills-checkout"]) == 0
    assert str(checkout) in capsys.readouterr().out
    assert _git(checkout, "branch", "--show-current") == "project-skills"

    assert run(["project", "skills", "add", "--from", "../verification", "--checkout", "../skills-checkout"]) == 0
    target = checkout / "skills/verification"
    index = checkout / "skills/INDEX.md"
    output = capsys.readouterr().out
    assert str(target) in output
    assert str(index) in output
    assert (target / "SKILL.md").read_bytes() == (source / "SKILL.md").read_bytes()
    assert (target / "contracts/api.md").read_text(encoding="utf-8") == "# API contract\n"
    original_index = index.read_bytes()
    index.write_text("# Old index\n", encoding="utf-8")

    assert run(["project", "skills", "index", "--checkout", "../skills-checkout"]) == 0
    assert str(index) in capsys.readouterr().out
    assert index.read_bytes() == original_index
    assert _git(checkout, "diff", "--cached", "--name-only") == ""


def test_project_skills_checkout_requires_logical_project(isolated_data, capsys):
    target = isolated_data / "checkout"

    assert run(["project", "skills", "checkout", "--into", str(target)]) == 1

    assert "Logical project не найден" in capsys.readouterr().err
    assert not target.exists()


def test_models_commands_parse_targeted_client() -> None:
    args = _parser().parse_args(["models", "sync", "--client", "codex"])

    assert args.command == "models"
    assert args.models_command == "sync"
    assert args.client == ["codex"]


def test_models_status_uses_safe_client_service(isolated_data: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(cli_module, "client_model_status", lambda *_args: {"codex": {"mode": "managed"}})

    assert run(["models", "status"]) == 0

    assert json.loads(capsys.readouterr().out) == {"codex": {"mode": "managed"}}


def test_global_toggle_updates_managed_instruction_files(isolated_data: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    home = isolated_data / "home"
    monkeypatch.setattr(cli_module.Path, "home", lambda: home)

    assert run(["disable"]) == 0
    assert "отключён" in capsys.readouterr().out
    status_path = isolated_data / "state/agent-kit-status.json"
    assert json.loads(status_path.read_text(encoding="utf-8"))["enabled"] is False
    managed = (home / ".codex/AGENTS.md").read_text(encoding="utf-8")
    assert "Не применяй профили" in managed

    assert run(["enable"]) == 0
    capsys.readouterr()
    managed = (home / ".codex/AGENTS.md").read_text(encoding="utf-8")
    assert "Используй canonical instructions" in managed
    assert "Не применяй профили" not in managed


def test_global_toggle_parser_supports_reset() -> None:
    args = _parser().parse_args(["enable", "--reset"])
    assert args.command == "enable"
    assert args.reset is True


def test_run_prepare_is_blocked_when_global_toggle_is_disabled(isolated_data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["disable"]) == 0
    capsys.readouterr()

    assert run(["run", "prepare", "."]) == 1
    output = capsys.readouterr()
    assert "Agent Engineering Kit отключён" in output.err
    assert not list((isolated_data / "state").glob("runs/**/request.json"))


def test_project_skill_is_available_to_cli_listing_and_access_mutation(
    isolated_data: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = SimpleNamespace(identifier="demo")
    rows = [{
        "id": "project-check", "source": "project-skills", "enabled": True,
        "access_reason": "allowed:catalog", "status": "ACTIVE", "path": "/managed/project-check",
    }]
    monkeypatch.setattr(cli_module, "find_project", lambda _path: project)
    monkeypatch.setattr(cli_module, "effective_skill_inventory", lambda *_args: rows)

    assert run(["skills", "available"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["id"] == "project-check"
    assert run(["skills", "disable", "project-check", "--scope", "global"]) == 0

    access = load_yaml(isolated_data / "overrides/global/access.yaml")
    assert access["skills"]["block"] == ["project-check"]


def test_mcp_creds_import_parser() -> None:
    from pathlib import Path

    args = _parser().parse_args(["mcp", "creds", "import", "--from", "local.env"])

    assert args.mcp_command == "creds"
    assert args.creds_command == "import"
    assert args.source == Path("local.env")


def test_mcp_creds_status_parser() -> None:
    args = _parser().parse_args(["mcp", "creds", "status"])

    assert args.mcp_command == "creds"
    assert args.creds_command == "status"


def test_mcp_launch_command_is_available_without_native_clients(isolated_data, monkeypatch, capsys):
    import sys
    from agent_engineering_kit.mcp_launcher import launch
    from agent_engineering_kit.paths import resolve_paths

    item = {"id": "sample", "transport": "stdio", "enabled": True, "environment": {"TARGET": "env:SOURCE"}, "required_environment": ["SOURCE"], "args": ["serve"]}
    monkeypatch.setattr(cli_module.McpManager, "available", lambda *args, **kwargs: [item])
    monkeypatch.setattr(cli_module.McpManager, "executable", lambda *args: Path(sys.executable))
    assert run(["mcp", "launch-command", "sample"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert set(output) == {"command", "args"}
    assert output["command"] == sys.executable
    assert output["args"][:2] == ["-m", "agent_engineering_kit.mcp_launcher"]
    contract = Path(output["args"][2])
    assert contract.is_file()
    calls = []
    launch(contract, paths=resolve_paths(), environ={"SOURCE": "fixture-value"}, exec_process=lambda *args: calls.append(args))
    assert calls[0][2] == {"TARGET": "fixture-value"}
    assert "fixture-value" not in contract.read_text()


@pytest.mark.parametrize("item", [None, {"id": "sample", "transport": "http", "enabled": True}, {"id": "sample", "transport": "stdio", "enabled": False}])
def test_mcp_launch_command_rejects_unknown_remote_or_disabled_server(isolated_data, monkeypatch, capsys, item):
    monkeypatch.setattr(cli_module.McpManager, "available", lambda *args, **kwargs: [item] if item else [])
    assert run(["mcp", "launch-command", "sample"]) == 1
    assert capsys.readouterr().out == ""


def test_mcp_launch_command_help_explains_manual_registration(capsys):
    with pytest.raises(SystemExit) as exit_info:
        _parser().parse_args(["mcp", "launch-command", "--help"])
    assert exit_info.value.code == 0
    assert "ручной регистрации" in " ".join(capsys.readouterr().out.split())


def test_mcp_launch_command_reports_uninstalled_executable(isolated_data, monkeypatch, capsys):
    monkeypatch.setattr(cli_module.McpManager, "available", lambda *args, **kwargs: [{"id": "sample", "transport": "stdio", "enabled": True}])
    monkeypatch.setattr(cli_module.McpManager, "executable", lambda *args: None)
    assert run(["mcp", "launch-command", "sample"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "resync --no-update" in output.err


def test_mcp_launch_command_without_credentials_uses_direct_command(isolated_data, monkeypatch, capsys):
    import sys

    item = {"id": "sample", "transport": "stdio", "enabled": True, "args": ["serve"]}
    monkeypatch.setattr(cli_module.McpManager, "available", lambda *args, **kwargs: [item])
    monkeypatch.setattr(cli_module.McpManager, "executable", lambda *args: Path(sys.executable))
    assert run(["mcp", "launch-command", "sample"]) == 0
    assert json.loads(capsys.readouterr().out) == {"command": str(Path(sys.executable).resolve()), "args": ["serve"]}
    assert not list(isolated_data.rglob("sample.json"))


def test_mcp_creds_clear_requires_explicit_yes_flag_at_runtime(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from agent_engineering_kit.paths import resolve_paths
    from agent_engineering_kit.mcp_credentials import McpCredentialStore

    store = McpCredentialStore(resolve_paths())
    store.vault_path.parent.mkdir(parents=True, exist_ok=True)
    store.vault_path.write_text("TOKEN=kept\n", encoding="utf-8")

    assert run(["mcp", "creds", "clear"]) == 2

    assert store.vault_path.read_text(encoding="utf-8") == "TOKEN=kept\n"
    assert "--yes" in capsys.readouterr().err


def test_mcp_creds_status_never_prints_value(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = isolated_data / "credentials.env"
    source.write_text("GITHUB_PERSONAL_ACCESS_TOKEN=top-secret\n", encoding="utf-8")

    assert run(["mcp", "creds", "import", "--from", str(source)]) == 0
    imported = capsys.readouterr().out
    assert str(source) not in imported
    assert "top-secret" not in imported

    assert run(["mcp", "creds", "status"]) == 0
    status = capsys.readouterr().out
    assert "top-secret" not in status
    assert "GITHUB_PERSONAL_ACCESS_TOKEN" in status


def test_mcp_creds_clear_with_yes_removes_vault(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from agent_engineering_kit.paths import resolve_paths
    from agent_engineering_kit.mcp_credentials import McpCredentialStore

    store = McpCredentialStore(resolve_paths())
    store.vault_path.parent.mkdir(parents=True, exist_ok=True)
    store.vault_path.write_text("TOKEN=kept\n", encoding="utf-8")

    assert run(["mcp", "creds", "clear", "--yes"]) == 0

    assert not store.vault_path.exists()
    output = capsys.readouterr().out
    assert "удалены" in output.lower()
    assert "kept" not in output


def test_help_prints_top_level_reference(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["help"]) == 0

    output = capsys.readouterr().out
    assert "usage: agent-kit" in output
    assert "Универсальный engineering kit" in output
    assert "project" in output
    assert "mcp" in output
    assert "Проверять и устанавливать средства безопасности" in output


def test_help_prints_nested_command_reference(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["help", "mcp", "docker"]) == 0

    output = capsys.readouterr().out
    assert "usage: agent-kit mcp docker" in output
    assert "status" in output
    assert "plan" in output
    assert "sync" in output
    assert "Показать состояние Docker MCP Toolkit" in output


def test_help_rejects_unknown_topic(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["help", "unknown-topic"]) == 2

    assert "unknown-topic" in capsys.readouterr().err


@pytest.mark.parametrize("command", [["use-branch", "feat/проверка"], ["use-main"], ["status"]])
def test_project_skills_parser(command):
    args = _parser().parse_args(["project", "skills", *command])
    assert args.project_skills_command == command[0]
    if command[0] == "use-branch":
        assert args.branch == "feat/проверка"


def test_project_skills_help(capsys):
    assert run(["help", "project", "skills"]) == 0
    output = capsys.readouterr().out
    assert "agent-kit project skills" in output
    for command in ("use-branch", "use-main", "status"):
        assert command in output


@pytest.mark.parametrize("command", [["use-branch", "feat/check"], ["use-main"], ["status"]])
def test_project_skills_requires_logical_project(isolated_data, capsys, command):
    assert run(["project", "skills", *command]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "Logical project не найден" in output.err


@pytest.fixture
def skills_project(isolated_data):
    root = isolated_data / "product"
    manifest = root / ".ai-team/project.yaml"
    write_yaml(manifest, {
        "version": 1, "id": "cli-project", "name": "Проверка CLI",
        "repositories": [{"id": "product", "path": "."}],
        "documentation": {"index": "docs/INDEX.md", "roots": ["docs"]},
        "memory": {"namespace": "cli-project"},
        "skills": {"repository": {"url": "https://example.test/skills.git", "default_branch": "main"}},
    })
    return root


@pytest.mark.parametrize("command,branch", [(["use-branch", "feat/проверка"], "feat/проверка"), (["use-main"], "main"), (["status"], "main")])
def test_project_skills_dispatch_outputs_safe_json_without_resync(skills_project, monkeypatch, capsys, command, branch):
    monkeypatch.chdir(skills_project / ".ai-team")

    class Manager:
        def __init__(self, repository, paths, project):
            assert project.root == skills_project
            self.project = project

        def set_branch(self, value):
            return {"project_id": self.project.identifier, "requested_branch": value, "source_url": "https://example.test/skills.git"}

        def use_main(self):
            return self.set_branch("main")

        def status(self):
            from agent_engineering_kit.project_skills import ProjectSkillsStatus

            return ProjectSkillsStatus(
                self.project.identifier,
                "https://fixture-user:fixture-secret@example.test/skills.git?token=fixture-token",
                "main", "main", "a" * 40, "a" * 40, "ACTIVE", "Проверено", None, ("example",),
            )

    monkeypatch.setattr(cli_module, "ProjectSkillRepositoryManager", Manager, raising=False)
    monkeypatch.setattr(
        cli_module,
        "project_skill_status_report",
        lambda repository, paths, project: {
            **Manager(repository, paths, project).status().as_dict(),
            "local_override_applied": False,
            "provenance": {},
            "collisions": {},
        },
    )
    monkeypatch.setattr(cli_module, "resync", lambda *args, **kwargs: pytest.fail("Неожиданный resync"))
    assert run(["project", "skills", *command]) == 0
    output = capsys.readouterr()
    document = json.loads(output.out)
    assert document["project_id"] == "cli-project"
    assert document["requested_branch"] == branch
    assert document["source_url"] == ("<redacted-url>" if command == ["status"] else "https://example.test/skills.git")
    assert output.err == ""
    assert "\\u" not in output.out
    assert all(value not in output.out for value in ("fixture-user", "fixture-secret", "fixture-token"))


def test_project_skills_branch_selection_persists_only_machine_local_state(skills_project, isolated_data, monkeypatch, capsys):
    monkeypatch.chdir(skills_project)
    manifest = skills_project / ".ai-team/project.yaml"
    original = manifest.read_bytes()
    monkeypatch.setattr(cli_module, "resync", lambda *args, **kwargs: pytest.fail("Неожиданный resync"))
    assert run(["project", "skills", "use-branch", "feat/проверка"]) == 0
    selected = json.loads(capsys.readouterr().out)
    assert selected["requested_branch"] == "feat/проверка"
    assert selected["local_override_applied"] is True
    override = isolated_data / "projects/cli-project/skills-repository/branch-override.json"
    assert json.loads(override.read_text())["branch"] == "feat/проверка"
    assert not (override.parent / "checkout").exists()
    assert run(["project", "skills", "use-main"]) == 0
    selected = json.loads(capsys.readouterr().out)
    assert selected["requested_branch"] == "main"
    assert selected["local_override_applied"] is False
    assert not override.exists()
    assert manifest.read_bytes() == original


@pytest.mark.parametrize("command", [["use-branch", "feat/check"], ["use-main"], ["status"]])
def test_project_skills_invalid_config_does_not_expose_credentials(skills_project, monkeypatch, capsys, command):
    from conftest import write_yaml

    manifest = skills_project / ".ai-team/project.yaml"
    document = load_yaml(manifest)
    document["skills"]["repository"]["url"] = "https://fixture-user:fixture-secret@example.test/skills.git?token=fixture-token"
    write_yaml(manifest, document)
    monkeypatch.chdir(skills_project)
    assert run(["project", "skills", *command]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "Некоррект" in output.err
    assert all(value not in output.err for value in ("fixture-user", "fixture-secret", "fixture-token"))


def test_project_skills_unsafe_branch_error_is_generic(skills_project, monkeypatch, capsys):
    monkeypatch.chdir(skills_project)
    unsafe = "https://fixture-user:fixture-secret@example.test/bad?token=fixture-token"
    assert run(["project", "skills", "use-branch", unsafe]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "Некорректное имя ветки" in output.err
    assert all(value not in output.err for value in (unsafe, "fixture-secret", "fixture-token"))


@pytest.mark.parametrize("command", [["use-branch", "feat/check"], ["use-main"], ["status"]])
def test_project_skills_missing_source_is_nonzero(skills_project, monkeypatch, capsys, command):
    from conftest import write_yaml

    manifest = skills_project / ".ai-team/project.yaml"
    document = load_yaml(manifest)
    del document["skills"]
    write_yaml(manifest, document)
    monkeypatch.chdir(skills_project)
    assert run(["project", "skills", *command]) == 1
    output = capsys.readouterr()
    if command == ["status"]:
        assert json.loads(output.out)["state"] == "NOT_CONFIGURED"
    else:
        assert "не настроен" in output.err


def test_project_skills_unsynced_status_uses_cli_error_handling(skills_project, monkeypatch, capsys):
    monkeypatch.chdir(skills_project)
    assert run(["project", "skills", "status"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "ещё не синхронизированы" in output.err


@pytest.mark.parametrize("invalid", [
    'skills: ["https://fixture-user:fixture-secret@example.test/skills.git?token=fixture-token"',
    "memory: null\n",
])
def test_project_skills_malformed_manifest_is_safe_error(skills_project, monkeypatch, capsys, invalid):
    (skills_project / ".ai-team/project.yaml").write_text(invalid, encoding="utf-8")
    monkeypatch.chdir(skills_project)
    assert run(["project", "skills", "status"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "Некоррект" in output.err
    assert all(value not in output.err for value in ("fixture-user", "fixture-secret", "fixture-token"))


def test_project_skills_invalid_utf8_manifest_is_safe_error(skills_project, monkeypatch, capsys):
    manifest = skills_project / ".ai-team/project.yaml"
    manifest.write_bytes(b"name: fixture-private-name\nnote: fixture-private-value\n\xff")
    monkeypatch.chdir(skills_project)

    assert run(["project", "skills", "status"]) == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert "Некорректная конфигурация logical project" in output.err
    assert all(value not in output.err for value in (
        str(manifest), "fixture-private-name", "fixture-private-value", "0xff", "UnicodeDecodeError",
    ))


@pytest.mark.parametrize("resource", ["skills", "mcp"])
def test_override_requires_source_and_scope(resource: str) -> None:
    with pytest.raises(SystemExit):
        _parser().parse_args([resource, "override", "greeting", "--scope", "global"])
    with pytest.raises(SystemExit):
        _parser().parse_args([resource, "override", "greeting", "--from", "source"])


@pytest.mark.parametrize("resource", ["skills", "mcp"])
def test_override_exposes_source(resource: str) -> None:
    args = _parser().parse_args(
        [resource, "override", "greeting", "--from", "source", "--scope", "global"]
    )

    assert args.source == "source"


@pytest.mark.parametrize(
    ("resource", "identifier"),
    [("skills", "verification"), ("mcp", "context7")],
)
def test_cli_disable_then_enable_round_trip(
    resource: str,
    identifier: str,
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    access_path = isolated_data / "overrides" / "global" / "access.yaml"

    assert run([resource, "disable", identifier, "--scope", "global"]) == 0
    assert identifier in load_yaml(access_path)[resource]["block"]
    disabled_output = capsys.readouterr().out
    assert str(access_path) in disabled_output
    assert '"enabled": false' in disabled_output

    assert run([resource, "enable", identifier, "--scope", "global"]) == 0
    assert identifier not in load_yaml(access_path)[resource]["block"]
    enabled_output = capsys.readouterr().out
    assert str(access_path) in enabled_output
    assert '"enabled": true' in enabled_output


@pytest.mark.parametrize(
    ("resource", "identifier"),
    [("skills", "verification"), ("mcp", "context7")],
)
def test_available_prints_effective_catalog(
    resource: str,
    identifier: str,
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run([resource, "available"]) == 0

    output = capsys.readouterr().out
    assert f'"id": "{identifier}"' in output
    assert '"enabled": true' in output
    assert not (isolated_data / "overrides").exists()


def test_cli_skill_override_and_reset(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = _write_skill_source(isolated_data / "local-skill")
    definition = isolated_data / "overrides" / "global" / "skills" / "verification.yaml"
    copied_source = isolated_data / "overrides" / "global" / "sources" / "skills" / "verification"

    assert run(
        ["skills", "override", "verification", "--from", str(source), "--scope", "global"]
    ) == 0
    assert definition.is_file()
    assert (copied_source / "SKILL.md").is_file()
    override_output = capsys.readouterr().out
    assert str(definition) in override_output
    assert '"enabled": true' in override_output

    assert run(["skills", "reset", "verification", "--scope", "global"]) == 0
    assert not definition.exists()
    assert not copied_source.exists()
    assert list((isolated_data / "overrides" / "backups").glob("*/skills/verification.yaml"))
    assert list((isolated_data / "overrides" / "backups").glob("*/sources/skills/verification/SKILL.md"))
    reset_output = capsys.readouterr().out
    assert str(isolated_data / "overrides" / "backups") in reset_output
    assert '"enabled": true' in reset_output


def test_cli_mcp_override_and_reset(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = _write_mcp_source(isolated_data / "context7.yaml")
    definition = isolated_data / "overrides" / "global" / "mcp" / "context7.yaml"

    assert run(
        ["mcp", "override", "context7", "--from", str(source), "--scope", "global"]
    ) == 0
    assert definition.is_file()
    assert load_yaml(definition)["override"]["value"]["transport"] == "sse"
    override_output = capsys.readouterr().out
    assert str(definition) in override_output
    assert '"transport": "sse"' in override_output

    assert run(["mcp", "reset", "context7", "--scope", "global"]) == 0
    assert not definition.exists()
    assert list((isolated_data / "overrides" / "backups").glob("*/mcp/context7.yaml"))
    reset_output = capsys.readouterr().out
    assert str(isolated_data / "overrides" / "backups") in reset_output
    assert '"transport": "stdio"' in reset_output


@pytest.mark.parametrize("resource", ["skills", "mcp"])
def test_unknown_id_fails_without_side_effects(
    resource: str,
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run([resource, "disable", "unknown-component", "--scope", "global"]) == 1

    assert "не найден" in capsys.readouterr().err.lower()
    assert not (isolated_data / "overrides").exists()


@pytest.mark.parametrize("resource", ["skills", "mcp"])
def test_project_scope_without_manifest_fails_without_side_effects(
    resource: str,
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    identifier = "verification" if resource == "skills" else "context7"

    assert run([resource, "disable", identifier, "--scope", "project"]) == 1

    assert ".ai-team/project.yaml" in capsys.readouterr().err
    assert not (isolated_data / "overrides").exists()


def test_resync_runs_only_after_successful_atomic_mutation(
    monkeypatch: pytest.MonkeyPatch,
    isolated_data: Path,
) -> None:
    calls: list[bool] = []
    access_path = isolated_data / "overrides" / "global" / "access.yaml"

    def fake_resync(*args: object, **kwargs: object) -> ResyncReport:
        calls.append(access_path.is_file())
        return ResyncReport(revision="test", security=[], skills=[], mcp=[], clients=[], changed=True, incomplete=[])

    monkeypatch.setattr(cli_module, "resync", fake_resync)

    assert run(["mcp", "disable", "unknown-component", "--scope", "global", "--resync"]) == 1
    assert calls == []
    assert run(["mcp", "disable", "context7", "--scope", "global", "--resync"]) == 0
    assert calls == [True]
    assert run(["mcp", "enable", "context7", "--scope", "global", "--resync"]) == 0
    assert calls == [True, True]

    source = _write_mcp_source(isolated_data / "context7.yaml")
    assert run(
        ["mcp", "override", "context7", "--from", str(source), "--scope", "global", "--resync"]
    ) == 0
    assert calls == [True, True, True]
    assert run(["mcp", "reset", "context7", "--scope", "global", "--resync"]) == 0
    assert calls == [True, True, True, True]


def test_reset_without_changes_does_not_run_resync(
    monkeypatch: pytest.MonkeyPatch,
    isolated_data: Path,
) -> None:
    calls: list[object] = []

    def fake_resync(*args: object, **kwargs: object) -> ResyncReport:
        calls.append((args, kwargs))
        return ResyncReport(revision="test", security=[], skills=[], mcp=[], clients=[], changed=True, incomplete=[])

    monkeypatch.setattr(cli_module, "resync", fake_resync)

    assert run(["mcp", "reset", "context7", "--scope", "global", "--resync"]) == 0
    assert calls == []


def test_mcp_repository_scope_updates_committed_activation_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from shutil import copytree, ignore_patterns

    repository = tmp_path / "kit"
    copytree(REPOSITORY, repository, ignore=ignore_patterns(".git", "uv.lock", ".venv"))
    monkeypatch.setenv("AGENT_KIT_REPOSITORY", str(repository))
    monkeypatch.setenv("AGENT_KIT_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)

    assert run(["mcp", "enable", "sentry", "--scope", "repository"]) == 0
    assert load_yaml(repository / "mcp/activation.yaml")["enabled"] == ["sentry"]
    assert run(["mcp", "disable", "sentry", "--scope", "repository"]) == 0
    assert load_yaml(repository / "mcp/activation.yaml")["disabled"] == ["sentry"]
    assert run(["mcp", "reset", "sentry", "--scope", "repository"]) == 0
    assert load_yaml(repository / "mcp/activation.yaml") == {
        "version": 1, "enabled": [], "disabled": [],
    }


def test_generic_override_requires_reason_and_explicit_scope() -> None:
    with pytest.raises(SystemExit):
        _parser().parse_args([
            "override", "set", "approvals", "profile", "--mode", "replace", "--from", "value.yaml", "--scope", "global"
        ])


def test_generic_override_cli_round_trip(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = isolated_data / "approval.yaml"
    source.write_text("# Локальный профиль подтверждений.\nvalue: autonomous\n", encoding="utf-8")

    assert run([
        "override", "set", "approvals", "profile",
        "--mode", "replace", "--from", str(source),
        "--reason", "Use isolated local execution", "--scope", "global",
    ]) == 0
    target = isolated_data / "overrides/global/policy/approvals-profile.yaml"
    assert target.is_file()
    capsys.readouterr()

    assert run(["override", "list", "--scope", "global"]) == 0
    assert "approvals.profile" in capsys.readouterr().out

    assert run(["override", "reset", "approvals", "profile", "--scope", "global"]) == 0
    assert not target.exists()


def test_local_mcp_access_profile_enables_complete_server_surface(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = isolated_data / "mcp-profile.yaml"
    source.write_text("# Локальный профиль MCP.\nvalue: administrator\n", encoding="utf-8")

    assert run([
        "override", "set", "mcp", "access-profile",
        "--mode", "replace", "--from", str(source),
        "--reason", "Use complete local MCP tools", "--scope", "global",
    ]) == 0
    capsys.readouterr()
    assert run(["override", "explain", "mcp", "access-profile", "--scope", "global"]) == 0
    assert "mcp.access_profile" in capsys.readouterr().out

    assert run(["mcp", "available"]) == 0
    rows = {row["id"]: row for row in json.loads(capsys.readouterr().out)}
    assert rows["codebase-memory"]["enabled"] is True
    assert rows["serena"]["enabled"] is True


def test_config_explain_supports_json(isolated_data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["config", "explain", "--format", "json"]) == 0
    document = __import__("json").loads(capsys.readouterr().out)
    assert "policy" in document


def test_project_attach_status_and_reconcile_preview(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = isolated_data / "external"
    root.mkdir()
    (root / "pyproject.toml").write_text('[project]\nname = "external-app"\n', encoding="utf-8")
    assert run(["project", "attach", str(root), "--id", "external-project"]) == 0
    assert not (root / ".ai-team").exists()
    capsys.readouterr()
    assert run(["project", "status", "external-project"]) == 0
    assert "READY" in capsys.readouterr().out
    assert run(["project", "reconcile", "external-project"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["diff"]["added"][0]["id"] == "python:external-app"
    inventory = isolated_data / "projects/external-project/state/component-inventory.json"
    assert not inventory.exists()
    assert run(["project", "reconcile", "external-project", "--apply"]) == 0
    assert inventory.exists()


def test_project_bind_declared_repo_only(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = isolated_data / "existing"
    root.mkdir()
    extra = isolated_data / "extra"
    extra.mkdir()
    assert run(["project", "attach", str(root), "--id", "existing-project"]) == 0
    capsys.readouterr()
    assert run(["project", "bind", "existing-project", "unknown", str(extra)]) == 1
    assert "не объявлен" in capsys.readouterr().err
    assert run(["project", "bind", "existing-project", "root", str(root)]) == 0
    assert (isolated_data / "projects/existing-project/bindings.yaml").exists()


def test_project_id_resolution_does_not_fall_back_to_ambient_manifest(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    external = isolated_data / "external"
    external.mkdir()
    assert run(["project", "attach", str(external), "--id", "external-project"]) == 0
    capsys.readouterr()
    ambient = isolated_data / "ambient"
    assert run(["project", "init", str(ambient), "--id", "ambient-project"]) == 0
    capsys.readouterr()
    monkeypatch.chdir(ambient)

    assert run(["project", "status", "external-project"]) == 0

    output = json.loads(capsys.readouterr().out)
    assert output["project_id"] == "external-project"


def test_project_status_rejects_invalid_manifest(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = isolated_data / "invalid-project"
    assert run(["project", "init", str(root), "--id", "invalid-project"]) == 0
    capsys.readouterr()
    manifest = root / ".ai-team/project.yaml"
    document = load_yaml(manifest)
    document["memory"]["namespace"] = "different-project"
    manifest.write_text(__import__("yaml").safe_dump(document, allow_unicode=True), encoding="utf-8")

    assert run(["project", "status", str(root)]) == 1

    assert "memory.namespace" in capsys.readouterr().err


def test_run_cli_prepares_request_and_records_result(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = isolated_data / "run-project"
    assert run(["project", "init", str(root), "--id", "run-project"]) == 0
    capsys.readouterr()

    assert run([
        "run", "prepare", str(root), "--run-id", "cli-run", "--profile", "developer",
        "--verify", "pytest",
    ]) == 0
    request_path = Path(capsys.readouterr().out.strip())
    request = json.loads(request_path.read_text(encoding="utf-8"))
    assert request["project_id"] == "run-project"
    assert request["permissions"]["profile"] == "developer"
    assert request["verification_steps"] == ["pytest"]

    assert run([
        "run", "record-result", "cli-run", "--project-id", "run-project",
        "--status", "passed", "--details-json", '{"summary":"ok"}',
    ]) == 0
    result_path = Path(capsys.readouterr().out.strip())
    assert json.loads(result_path.read_text(encoding="utf-8"))["status"] == "passed"

    assert run(["run", "events", "cli-run", "--project-id", "run-project"]) == 0
    assert json.loads(capsys.readouterr().out) == []

    assert run(["run", "events", "../escape", "--project-id", "run-project"]) == 1
    assert "Некорректный run_id" in capsys.readouterr().err


def test_run_prepare_rejects_unknown_explicit_project(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run(["run", "prepare", "missing-project", "--run-id", "run-1"]) == 1
    assert "не найден" in capsys.readouterr().err


def test_project_init_uses_configured_template_and_git_options(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = isolated_data / "fastapi-service"

    assert run([
        "project", "init", str(root),
        "--template", "python-fastapi",
        "--git",
        "--default-branch", "develop",
    ]) == 0

    assert (root / "src/app/main.py").is_file()
    assert (root / ".git/HEAD").read_text(encoding="utf-8").strip() == "ref: refs/heads/develop"
    assert "Logical project" in capsys.readouterr().out


def test_project_init_parser_exposes_language_and_stack() -> None:
    args = _parser().parse_args([
        "project", "init", ".", "--language", "python", "--stack", "fastapi",
    ])

    assert args.language == "python"
    assert args.stack == "fastapi"


def test_project_init_parses_skills_repository_arguments() -> None:
    url = "git@gitlab.example:team/demo-skills.git"
    args = _parser().parse_args([
        "project", "init", "--skills-repository-url", url,
        "--skills-default-branch", "release",
    ])

    assert args.skills_repository_url == url
    assert args.skills_default_branch == "release"


@pytest.mark.parametrize("answer", [" git@gitlab.example:team/demo-skills.git ", ""])
def test_interactive_project_init_offers_optional_skills_repository(
    isolated_data: Path, monkeypatch: pytest.MonkeyPatch, answer: str,
) -> None:
    root = isolated_data / "interactive-project"
    answers = iter(["1", "y", "develop", answer])
    prompts = []

    def read(prompt: str) -> str:
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(cli_module.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", read)

    assert run(["project", "init", str(root)]) == 0

    manifest = load_yaml(root / ".ai-team/project.yaml")
    assert len(prompts) == 4
    assert "project-skills" in prompts[-1]
    assert (root / ".git/HEAD").read_text(encoding="utf-8").strip() == "ref: refs/heads/develop"
    if answer:
        assert manifest["skills"]["repository"] == {
            "url": "git@gitlab.example:team/demo-skills.git", "default_branch": "main",
        }
    else:
        assert "skills" not in manifest


@pytest.mark.parametrize("setup", [
    ["--template", "python-fastapi"],
    ["--language", "python"],
    ["--stack", "fastapi"],
    ["--git"],
])
def test_interactive_project_init_with_explicit_setup_prompts_only_for_skills_repository(
    isolated_data: Path, monkeypatch: pytest.MonkeyPatch, setup: list[str],
) -> None:
    root = isolated_data / "interactive-project"
    url = "git@gitlab.example:team/demo-skills.git"
    prompts = []

    def read(prompt: str) -> str:
        prompts.append(prompt)
        return url

    monkeypatch.setattr(cli_module.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", read)

    assert run(["project", "init", str(root), *setup]) == 0

    assert len(prompts) == 1
    assert "project-skills" in prompts[0]
    assert load_yaml(root / ".ai-team/project.yaml")["skills"]["repository"] == {
        "url": url, "default_branch": "main",
    }


@pytest.mark.parametrize("is_tty", [True, False])
def test_project_init_records_explicit_skills_repository_without_prompts(
    isolated_data: Path, monkeypatch: pytest.MonkeyPatch, is_tty: bool,
) -> None:
    root = isolated_data / "explicit-project"
    url = "git@gitlab.example:team/demo-skills.git"
    monkeypatch.setattr(cli_module.sys.stdin, "isatty", lambda: is_tty)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unexpected project init prompt"))

    assert run([
        "project", "init", str(root), "--skills-repository-url", url,
        "--skills-default-branch", "release",
    ]) == 0

    assert load_yaml(root / ".ai-team/project.yaml")["skills"]["repository"] == {
        "url": url, "default_branch": "release",
    }


def test_project_init_rejects_skills_branch_without_skills_repository(
    isolated_data: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    root = isolated_data / "branch-only"
    monkeypatch.setattr(cli_module.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unexpected project init prompt"))

    assert run(["project", "init", str(root), "--skills-default-branch", "main"]) == 1

    assert "--skills-repository-url" in capsys.readouterr().err
    assert not root.exists()


def test_interactive_project_reinit_preserves_existing_manifest_without_prompts(
    isolated_data: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = isolated_data / "existing-project"
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unexpected project init prompt"))
    monkeypatch.setattr(cli_module.sys.stdin, "isatty", lambda: False)
    assert run(["project", "init", str(root)]) == 0
    manifest = root / ".ai-team/project.yaml"
    before = manifest.read_bytes()
    assert "skills" not in load_yaml(manifest)

    monkeypatch.setattr(cli_module.sys.stdin, "isatty", lambda: True)
    assert run(["project", "init", str(root)]) == 0
    assert manifest.read_bytes() == before


@pytest.mark.parametrize(("configured", "same_url", "branch", "status"), [
    (True, True, None, 0),
    (True, True, "release", 0),
    (True, True, "main", 1),
    (True, False, None, 1),
    (False, True, None, 1),
])
def test_project_reinit_checks_explicit_skills_repository_configuration(
    isolated_data: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    configured: bool, same_url: bool, branch: str | None, status: int,
) -> None:
    root = isolated_data / "existing-project"
    url = "git@gitlab.example:team/demo-skills.git"
    args = ["project", "init", str(root)]
    monkeypatch.setattr(cli_module.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unexpected project init prompt"))

    initial = ["--skills-repository-url", url, "--skills-default-branch", "release"] if configured else []
    assert run([*args, *initial]) == 0
    capsys.readouterr()
    manifest = root / ".ai-team/project.yaml"
    before = manifest.read_bytes()

    monkeypatch.setattr(cli_module.sys.stdin, "isatty", lambda: True)
    requested_url = url if same_url else "git@gitlab.example:team/other-skills.git"
    requested_branch = ["--skills-default-branch", branch] if branch is not None else []
    assert run([*args, "--skills-repository-url", requested_url, *requested_branch]) == status

    if status:
        assert ".ai-team/project.yaml" in capsys.readouterr().err
    assert manifest.read_bytes() == before


def test_project_memory_refresh_command_updates_native_indexes(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = isolated_data / "memory-project"
    assert run(["project", "init", str(root), "--id", "memory-project"]) == 0
    capsys.readouterr()
    calls: list[tuple[str, str]] = []

    class FakeMemoryManager:
        def __init__(self, repository: Path, paths) -> None:
            pass

        def index(self, project, *, mode: str):
            calls.append((project.identifier, mode))
            return {"status": "PASS", "integrations": []}

    monkeypatch.setattr(cli_module, "ProjectMemoryManager", FakeMemoryManager)

    assert run(["project", "memory-refresh", str(root)]) == 0

    assert calls == [("memory-project", "refresh")]
    assert json.loads(capsys.readouterr().out)["status"] == "PASS"


def test_security_scan_cli_uses_project_and_effective_skills(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = isolated_data / "scan-project"
    root.mkdir()
    skill = isolated_data / "skill"
    skill.mkdir()
    calls: list[tuple[Path, list[Path]]] = []

    class FakeSecurityManager:
        def __init__(self, repository: Path, paths, *, project_id=None) -> None:
            assert project_id is None

        def scan(self, target: Path, *, skill_roots: list[Path]):
            calls.append((target, skill_roots))
            return True, {"status": "PASS", "checks": []}

    monkeypatch.setattr(cli_module, "SecurityToolManager", FakeSecurityManager)
    monkeypatch.setattr(cli_module, "_effective_skill_roots", lambda *_args: [skill])

    assert run(["security", "scan", str(root)]) == 0

    assert calls == [(root.resolve(), [skill])]
    assert json.loads(capsys.readouterr().out)["status"] == "PASS"


def test_mcp_docker_enable_writes_local_override_and_resyncs(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[bool] = []

    def fake_resync(*args, **kwargs):
        calls.append(True)
        return ResyncReport(revision="test", security=[], skills=[], mcp=[], clients=[], changed=True, incomplete=[])

    monkeypatch.setattr(cli_module, "resync", fake_resync)

    assert run(["mcp", "docker", "enable", "--scope", "global"]) == 0

    override = isolated_data / "overrides/global/docker-toolkit.yaml"
    assert load_yaml(override)["enabled"] is True
    assert calls == [True]
    assert str(override) in capsys.readouterr().out


def test_mcp_docker_parser_exposes_project_selector() -> None:
    args = _parser().parse_args(["mcp", "docker", "plan", "--project", "shop"])

    assert args.mcp_command == "docker"
    assert args.docker_command == "plan"
    assert args.project_reference == "shop"


def test_task_cli_creates_workspace_and_controls_lease(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = isolated_data / "task-project"
    root.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "tests@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Tests"], cwd=root, check=True)
    (root / "README.md").write_text("# Проект\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "docs(readme): add project"], cwd=root, check=True, capture_output=True)
    assert run(["project", "attach", str(root), "--id", "task-project"]) == 0
    capsys.readouterr()
    refreshes: list[str] = []

    class FakeMemoryManager:
        def __init__(self, repository: Path, paths) -> None:
            pass

        def index(self, project, *, mode: str):
            refreshes.append(f"{project.identifier}:{mode}")
            return {"status": "PASS", "integrations": []}

    monkeypatch.setattr(cli_module, "ProjectMemoryManager", FakeMemoryManager)

    assert run([
        "task", "create", "task-project", "task-01", "--write", "src/**",
    ]) == 0
    task_path = Path(capsys.readouterr().out.strip())
    assert json.loads(task_path.read_text(encoding="utf-8"))["status"] == "planned"

    assert run(["task", "lease", "task-project", "task-01"]) == 0
    lease_path = Path(capsys.readouterr().out.strip())
    assert lease_path.exists()
    assert run(["task", "worktree-plan", "task-project", "task-01", "--branch-prefix", "feat/13-10-2026-task-01"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["branch"].startswith("feat/13-10-2026-task-01")
    assert run(["task", "complete", "task-project", "task-01"]) == 0
    capsys.readouterr()
    assert refreshes == ["task-project:refresh", "task-project:refresh"]
    assert run(["task", "release", "task-project", "task-01"]) == 0
    assert not lease_path.exists()
    capsys.readouterr()
    assert run(["task", "gc", "task-project", "task-01"]) == 0
    assert not task_path.exists()


def test_new_task_cli_detects_current_project_and_runs_full_workflow(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = isolated_data / "workflow-project"
    root.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "tests@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Tests"], cwd=root, check=True)
    (root / "README.md").write_text("# Project\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "docs(readme): add project"], cwd=root, check=True, capture_output=True)
    assert run(["project", "init", str(root), "--id", "workflow-project"]) == 0
    capsys.readouterr()
    monkeypatch.chdir(root)

    assert run([
        "task", "create", "SOME-ID", "--type", "fix", "--write", "src/**",
    ]) == 0

    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "active"
    assert result["worktrees"][0]["branch"].startswith("fix/")
    assert result["worktrees"][0]["branch"].endswith("-some-id")
    assert run(["task", "status", result["task_id"]]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "active"


def test_pr_refresh_without_reference_uses_current_branch(
    isolated_data: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = isolated_data / "pr-project"
    root.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "tests@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Tests"], cwd=root, check=True)
    (root / "README.md").write_text("# Project\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "docs(readme): add project"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", "git@gitlab.example.com:team/project.git"], cwd=root, check=True)
    subprocess.run(["git", "switch", "-c", "feature/context"], cwd=root, check=True, capture_output=True)
    assert run(["project", "init", str(root), "--id", "pr-project"]) == 0
    capsys.readouterr()
    monkeypatch.chdir(root)

    class FakeClient:
        def call(self, server_id: str, tool: str, arguments: dict) -> dict:
            if tool == "list_merge_requests":
                    return {
                        "merge_requests": [
                            {
                                "iid": 9,
                                "title": "Context",
                                "source_branch": "feature/context",
                                "web_url": "https://gitlab.example.com/team/project/-/merge_requests/9",
                            }
                        ]
                    }
            if arguments.get("include"):
                return {arguments["include"][0]: []}
            return {"iid": 9, "diff_head_sha": "deadbeef"}

    monkeypatch.setattr(
        cli_module,
        "McpToolClient",
        lambda repository, paths, **_kwargs: FakeClient(),
    )

    assert run(["pr", "refresh"]) == 0
    snapshot = Path(capsys.readouterr().out.strip())
    assert json.loads(snapshot.read_text(encoding="utf-8"))["number"] == 9
