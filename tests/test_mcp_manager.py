from __future__ import annotations

from pathlib import Path
from shutil import copytree
import pytest

from agent_engineering_kit.mcp_manager import McpManager
from agent_engineering_kit.mcp_credentials import McpCredentialStore
from agent_engineering_kit.component_state import Lifecycle, read_state, write_state
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.process import CommandResult
from agent_engineering_kit.projects import LogicalProject
from agent_engineering_kit.mcp_manager import select_capabilities
from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.catalog import resolve_desired
from agent_engineering_kit.override_service import OverrideScope, set_component_access
from conftest import write_yaml


@pytest.mark.parametrize('missing_bash', [False, True])
def test_windows_pinned_release_uses_git_bash_without_powershell(tmp_path, monkeypatch, missing_bash):
    repository = Path(__file__).resolve().parents[1]
    paths = KitPaths(repository, tmp_path / 'data', tmp_path / 'runtime', tmp_path / 'projects', tmp_path / 'overrides')
    git = tmp_path / 'Git with spaces/cmd/git.exe'
    bash = git.parent.parent / 'bin/bash.exe'
    git.parent.mkdir(parents=True)
    git.touch()
    if not missing_bash:
        bash.parent.mkdir()
        bash.touch()
    monkeypatch.setattr('agent_engineering_kit.mcp_manager.platform.system', lambda: 'Windows')
    monkeypatch.setattr('agent_engineering_kit.executables.shutil.which', lambda command: str(git) if command == 'git' else None)
    item, lock = next((item, lock) for item, lock in resolve_desired(repository, 'mcp') if item['id'] == 'codebase-memory')
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if command[:2] == ['git', 'clone']:
            source = Path(command[-1])
            source.mkdir()
            (source / 'install.sh').touch()
        elif command[0] == str(bash):
            (manager.component_root('codebase-memory') / 'bin/codebase-memory-mcp.exe').touch()
        return CommandResult(tuple(command), 0, lock.version if command[-1] == '--version' else '', '')

    manager = McpManager(repository, paths, runner=run)
    monkeypatch.setattr(manager, 'desired', lambda *_args, **_kwargs: [(item, lock)])
    result = manager.install()
    assert result.ok is not missing_bash
    assert all(command[0] not in {'powershell', 'pwsh'} for command, _ in calls)
    if missing_bash:
        assert any('Git Bash' in entry.message for entry in result.diagnostics)
        assert not any(command[:2] == ['git', 'clone'] for command, _ in calls)
    else:
        command, kwargs = next((command, kwargs) for command, kwargs in calls if command[0] == str(bash))
        assert command[1].endswith('/install.sh')
        assert command[2:] == ['--dir', (manager.component_root('codebase-memory') / 'bin').as_posix(), '--skip-config']
        assert kwargs['env']['CBM_DOWNLOAD_URL'].endswith('/' + lock.version)


def test_managed_mcp_does_not_fall_back_to_unmanaged_path(tmp_path: Path, monkeypatch) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    manager = McpManager(repository, paths)
    item = next(item for item in manager.available() if item["id"] == "serena")
    monkeypatch.setattr("agent_engineering_kit.mcp_manager.shutil.which", lambda _: "/usr/local/bin/serena")

    assert manager.executable(item) is None


def test_serena_keeps_dashboard_available_without_opening_browser_tabs(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")

    serena = next(item for item in McpManager(repository, paths).available() if item["id"] == "serena")

    assert serena["args"][-2:] == ["--open-web-dashboard", "false"]


def test_sentry_is_optional_read_only_and_supports_custom_host(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")

    sentry = next(item for item in McpManager(repository, paths).available() if item["id"] == "sentry")

    assert sentry["required"] is False
    assert sentry["activation"] == "sentry"
    assert sentry["policy"] == "configurable"
    assert sentry["args"] == [
        "-y",
        "@sentry/mcp-server@0.42.0",
        "--skills=inspect",
        "--sentry-dsn=",
    ]
    assert sentry["environment"] == {
        "SENTRY_ACCESS_TOKEN": "env:SENTRY_ACCESS_TOKEN",
        "SENTRY_HOST": "env:SENTRY_HOST",
    }
    assert sentry["required_environment"] == ["SENTRY_ACCESS_TOKEN"]
    assert sentry["enabled_capabilities"] == ["observability.read"]


def test_sentry_without_token_is_inactive_and_does_not_fail_doctor(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    monkeypatch.delenv("SENTRY_ACCESS_TOKEN", raising=False)
    monkeypatch.setattr("agent_engineering_kit.mcp_manager.shutil.which", lambda command: f"/usr/bin/{command}")

    manager = McpManager(repository, paths)
    sentry = next(item for item in manager.list() if item["id"] == "sentry")
    result = manager.doctor()

    assert sentry["enabled"] is False
    assert sentry["status"] == "inactive"
    assert result.ok


def test_repository_activation_enables_conditional_mcp_without_project_signal(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    kit = tmp_path / "kit"
    copytree(repository, kit, ignore=__import__("shutil").ignore_patterns(".git", "uv.lock", ".venv"))
    data = tmp_path / "data"
    paths = KitPaths(kit, data, data / "runtime", data / "projects", data / "overrides")

    from agent_engineering_kit.mcp_activation import set_activation

    set_activation(kit, "sentry", enabled=True)
    state = next(item for item in McpManager(kit, paths).list() if item["id"] == "sentry")

    assert state["enabled"] is True
    assert state["status"] != "inactive"


def test_repository_activation_uses_server_id_not_internal_project_signal(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    kit = tmp_path / "kit"
    copytree(repository, kit, ignore=__import__("shutil").ignore_patterns(".git", "uv.lock", ".venv"))
    data = tmp_path / "data"
    paths = KitPaths(kit, data, data / "runtime", data / "projects", data / "overrides")

    from agent_engineering_kit.mcp_activation import set_activation

    set_activation(kit, "sonarqube", enabled=True)
    state = next(item for item in McpManager(kit, paths).list() if item["id"] == "sonarqube")

    assert state["enabled"] is True
    assert state["status"] != "inactive"


def test_repository_activation_can_disable_always_active_mcp(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    kit = tmp_path / "kit"
    copytree(repository, kit, ignore=__import__("shutil").ignore_patterns(".git", "uv.lock", ".venv"))
    data = tmp_path / "data"
    paths = KitPaths(kit, data, data / "runtime", data / "projects", data / "overrides")

    from agent_engineering_kit.mcp_activation import set_activation

    set_activation(kit, "context7", enabled=False)
    state = next(item for item in McpManager(kit, paths).list() if item["id"] == "context7")

    assert state["enabled"] is False
    assert state["status"] == "inactive"


def test_sentry_vault_token_is_an_activation_signal(tmp_path: Path, monkeypatch) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    monkeypatch.delenv("SENTRY_ACCESS_TOKEN", raising=False)
    manager = McpManager(repository, paths)
    source = tmp_path / "credentials.env"
    source.write_text("SENTRY_ACCESS_TOKEN=fixture-token\n", encoding="utf-8")
    McpCredentialStore(paths).import_file(source, manager.available())

    sentry = next(item for item in manager.list() if item["id"] == "sentry")

    assert sentry["enabled"] is True
    assert sentry["status"] != "inactive"


def test_vault_scm_and_sonar_tokens_still_require_project_signals(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")

    def runner(args, **kwargs):
        return CommandResult(tuple(args), 0, "origin https://github.com/acme/repo.git (fetch)\nmirror https://gitlab.com/acme/repo.git (fetch)\n", "")

    manager = McpManager(repository, paths, runner=runner)
    source = tmp_path / "credentials.env"
    source.write_text("GITHUB_PERSONAL_ACCESS_TOKEN=fixture-token\nSONARQUBE_TOKEN=fixture-token\nSONARQUBE_URL=https://sonarqube.example.test\n", encoding="utf-8")
    McpCredentialStore(paths).import_file(source, manager.available())
    servers = [item for item in manager.available() if item["id"] in {"github", "gitlab", "sonarqube"}]
    assert len(servers) == 3
    assert all(manager.is_enabled(item) is False for item in servers)

    root = tmp_path / "project"
    (root / ".git").mkdir(parents=True)
    (root / "sonar-project.properties").write_text("sonar.projectKey=fixture\n", encoding="utf-8")
    project = LogicalProject(root, root / ".ai-team/project.yaml", {
        "id": "project", "repositories": [{"id": "root", "path": "."}],
    })
    assert all(manager.is_enabled(item, project) for item in servers)


def test_sentry_can_be_enabled_from_default_access_policy(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    write_yaml(paths.overrides / "global/access.yaml", {
        "version": 1,
        "mcp": {"allow": [], "block": ["sentry"]},
        "skills": {"allow": [], "block": []},
    })
    scope = OverrideScope("global", paths.overrides / "global", None)
    monkeypatch.setenv("SENTRY_ACCESS_TOKEN", "not-printed-token")

    assert next(item for item in McpManager(repository, paths).list() if item["id"] == "sentry")["status"] == "DISABLED"

    set_component_access(scope, "mcp", "sentry", enabled=True)
    sentry = next(item for item in McpManager(repository, paths).list() if item["id"] == "sentry")

    assert sentry["enabled"] is True


def test_sentry_doctor_rejects_protocol_in_custom_host(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    monkeypatch.setenv("SENTRY_ACCESS_TOKEN", "not-printed-token")
    monkeypatch.setenv("SENTRY_HOST", "https://sentry.company.example")
    monkeypatch.setattr("agent_engineering_kit.mcp_manager.shutil.which", lambda command: f"/usr/bin/{command}")

    result = McpManager(repository, paths).doctor()
    messages = "\n".join(item.message for item in result.diagnostics)

    assert not result.ok
    assert "SENTRY_HOST должен содержать hostname без протокола и пути" in messages
    assert "not-printed-token" not in messages


def test_default_profile_exposes_only_servers_with_enforceable_read_boundaries(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    root = tmp_path / "workspace"
    (root / "github/.git").mkdir(parents=True)
    (root / "gitlab/.git").mkdir(parents=True)
    manifest = {"id": "multi", "repositories": [{"id": "github", "path": "github"}, {"id": "gitlab", "path": "gitlab"}]}
    project = LogicalProject(root, root / ".ai-team/project.yaml", manifest)

    def runner(args, **kwargs):
        cwd = kwargs.get("cwd")
        host = "github.com" if cwd and cwd.name == "github" else "gitlab.com"
        return CommandResult(tuple(args), 0, f"origin https://{host}/owner/repo.git (fetch)\n", "")

    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    manager = McpManager(repository, paths, runner=runner)
    enabled = {row["id"]: row["enabled"] for row in manager.list(project)}
    assert enabled["context7"]
    assert not enabled["codebase-memory"] and not enabled["serena"]
    assert not enabled["github"] and not enabled["gitlab"]
    assert not enabled["sonarqube"] and not enabled["jira-datacenter"] and not enabled["twiki-datacenter"]


def test_access_policy_can_disable_required_mcp(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    write_yaml(paths.overrides / "global/access.yaml", {"version": 1, "mcp": {"allow": [], "block": ["context7"]}})

    manager = McpManager(repository, paths)
    context7 = next(row for row in manager.available() if row["id"] == "context7")

    assert context7["enabled"] is False
    assert context7["access_reason"] == "blocked:global"
    assert "context7" not in {item["id"] for item, _ in manager.desired()}
    listed = next(row for row in manager.list() if row["id"] == "context7")
    assert listed["status"] == "DISABLED"


def test_legacy_override_can_disable_locked_mcp(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    write_yaml(paths.overrides / "global/mcp/context7.yaml", {"target": "context7", "override": {"mode": "disable"}})

    context7 = next(row for row in McpManager(repository, paths).available() if row["id"] == "context7")

    assert context7["enabled"] is False
    assert context7["access_reason"] == "disabled:override"


def test_unmatched_activation_signal_is_inactive_but_allowed(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")

    github = next(row for row in McpManager(repository, paths).list() if row["id"] == "github")

    assert github["enabled"] is False
    assert github["access_reason"] == "corporate:partial-capability-selection-unenforceable"
    assert github["status"] == "DISABLED"


def test_missing_pinned_container_image_is_pulled_before_fast_path(tmp_path: Path, monkeypatch) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    calls: list[list[str]] = []

    def runner(args, **kwargs):
        calls.append(list(args))
        if "inspect" in args:
            return CommandResult(tuple(args), 1, "", "missing")
        return CommandResult(tuple(args), 0, "", "")

    manager = McpManager(repository, paths, runner=runner)
    github = next(row for row in resolve_desired(repository, "mcp") if row[0]["id"] == "github")
    manager.desired = lambda project=None, **_kwargs: [github]  # type: ignore[method-assign]
    manager.is_enabled = lambda item, project=None: True  # type: ignore[method-assign]
    monkeypatch.setattr("agent_engineering_kit.mcp_manager.shutil.which", lambda command: "/usr/local/bin/docker")
    write_state(paths, "mcp", "github", Lifecycle.ACTIVE, revision=github[1].revision)

    manager.install()

    assert any(args[1] == "pull" and "@sha256:" in args[2] for args in calls)
    assert read_state(paths, "mcp", "github")["status"] == Lifecycle.ACTIVE.value


def test_docker_off_is_warning_even_for_required_sonar(tmp_path, monkeypatch):
    repository = Path(__file__).resolve().parents[1]
    paths = KitPaths(repository, tmp_path, tmp_path/'runtime', tmp_path/'projects', tmp_path/'overrides')
    calls = []
    def runner(args, **kwargs):
        calls.append(list(args))
        return CommandResult(tuple(args), 1, '', 'Cannot connect to Docker daemon')
    item, lock = next(row for row in resolve_desired(repository, 'mcp') if row[0]['id'] == 'sonarqube')
    item = {**item, 'required': True}
    manager = McpManager(repository, paths, runner=runner)
    manager.desired = lambda *a, **kw: [(item, lock)]
    manager.available = lambda *a, **kw: [{**item, 'enabled': True, 'access_reason': 'allowed'}]
    manager.is_enabled = lambda *a: True
    monkeypatch.setattr(manager, 'executable', lambda _: Path('/usr/bin/docker'))
    result = manager.install()
    assert result.ok
    assert any(row.severity == 'WARNING' for row in result.diagnostics)
    assert not any('pull' in call for call in calls)
    assert manager.list()[0]['status'] == 'RUNTIME_UNAVAILABLE'
    assert manager.doctor(credential_values={}).ok
    manager.runner = lambda args, **kw: CommandResult(tuple(args), 0, 'ready', '')
    assert manager.install().ok
    assert read_state(paths, 'mcp', 'sonarqube')['status'] == 'ACTIVE'
    def failed_pull(args, **kw):
        return CommandResult(tuple(args), 1 if 'pull' in args else 0, '', 'registry failure' if 'pull' in args else '')
    manager.runner = failed_pull
    assert not manager.install(force=True).ok
    assert read_state(paths, 'mcp', 'sonarqube')['status'] == 'ERROR'


def test_corporate_capabilities_default_to_read_only(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")

    rows = {row["id"]: row for row in McpManager(repository, paths).available()}

    assert rows["context7"]["enabled_capabilities"] == ["documentation.read"]
    assert rows["jira-datacenter"]["enabled_capabilities"] == []
    assert rows["jira-datacenter"]["enabled"] is False
    assert rows["jira-datacenter"]["access_reason"] == "corporate:partial-capability-selection-unenforceable"


def test_corporate_policy_metadata_is_visible_in_list(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")

    context7 = next(row for row in McpManager(repository, paths).list() if row["id"] == "context7")

    assert context7["owner"] == "engineering-platform"
    assert context7["trust"] == "trusted"
    assert context7["data_classes"] == ["public"]
    assert context7["enabled_capabilities"] == ["documentation.read"]
    assert context7["planned_capabilities"] == ["documentation.read"]
    assert context7["capability_enforcement"] == "whole-server"
    assert context7["boundaries"]["read_only"] is True
    assert context7["audit"]["arguments"] == "redacted"


def test_capability_selection_respects_conflicts_budget_and_modes() -> None:
    capabilities = [
        {"id": "docs.read", "mode": "read", "tool_cost": 2, "conflicts_with": ["wiki.read"]},
        {"id": "wiki.read", "mode": "read", "tool_cost": 1},
        {"id": "issues.read", "mode": "read", "tool_cost": 2},
        {"id": "issues.write", "mode": "write", "tool_cost": 1},
        {"id": "issues.admin", "mode": "admin", "tool_cost": 1},
    ]

    selected = select_capabilities(capabilities, tool_budget=3)

    assert selected == ["docs.read"]


def test_editor_profile_does_not_claim_partially_selected_server_is_enforced(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")

    jira_datacenter = next(
        row for row in McpManager(repository, paths).available(access_profile="editor")
        if row["id"] == "jira-datacenter"
    )

    assert "jira.issue.write" in jira_datacenter["planned_capabilities"]
    assert jira_datacenter["enabled_capabilities"] == []
    assert jira_datacenter["enabled"] is False
    assert jira_datacenter["access_reason"] == "corporate:partial-capability-selection-unenforceable"


def test_capability_selection_obeys_profile_without_boolean_enforcement_claim() -> None:
    capabilities = [{"id": "issues.write", "mode": "write", "tool_cost": 1}]

    assert select_capabilities(capabilities, tool_budget=2, allowed_modes={"read"}) == []
    assert select_capabilities(capabilities, tool_budget=2, allowed_modes={"read", "write"}) == ["issues.write"]


def test_effective_mcp_override_rejects_credentials_in_endpoint(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    write_yaml(paths.overrides / "global/mcp/context7.yaml", {
        "target": "context7",
        "override": {"mode": "extend", "value": {"installation": {"endpoint": "https://user:password@example.com/mcp"}}},
    })

    with pytest.raises(AgentKitError, match="credentials"):
        McpManager(repository, paths).available()


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://example.com/mcp?sig=secret",
        "https://example.com/mcp?code=oauth-code",
        "https://example.com/mcp#secret",
    ],
)
def test_effective_mcp_override_rejects_query_and_fragment_urls(
    tmp_path: Path,
    endpoint: str,
) -> None:
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    write_yaml(paths.overrides / "global/mcp/context7.yaml", {
        "target": "context7",
        "override": {"mode": "extend", "value": {"installation": {"endpoint": endpoint}}},
    })

    with pytest.raises(AgentKitError, match="credentials"):
        McpManager(repository, paths).available()


@pytest.mark.parametrize('previous', [Lifecycle.ERROR, Lifecycle.NOT_INSTALLED, Lifecycle.ACTIVE])
def test_pinned_sonar_image_recovers_without_registry_access(tmp_path, monkeypatch, previous):
    repository = Path(__file__).resolve().parents[1]
    paths = KitPaths(repository, tmp_path, tmp_path/'runtime', tmp_path/'projects', tmp_path/'overrides')
    item, lock = next(row for row in resolve_desired(repository, 'mcp') if row[0]['id'] == 'sonarqube')
    calls = []
    def runner(args, **kwargs):
        calls.append(list(args))
        assert 'pull' not in args and 'run' not in args
        return CommandResult(tuple(args), 0, 'ready', '')
    manager = McpManager(repository, paths, runner=runner)
    manager.desired = lambda *a, **kw: [(item, lock)]
    manager.is_enabled = lambda *a: True
    monkeypatch.setattr(manager, 'executable', lambda _: Path('/usr/bin/docker'))
    write_state(paths, 'mcp', 'sonarqube', previous, revision='old-revision', reason='registry unavailable')
    assert manager.install().ok
    state = read_state(paths, 'mcp', 'sonarqube')
    assert state['status'] == 'ACTIVE' and state['revision'] == lock.revision
    assert 'reason' not in state
    assert any('inspect' in args and item['installation']['image'] in args for args in calls)
