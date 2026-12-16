from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import pytest

from agent_engineering_kit import opencode_config
from agent_engineering_kit.client_models import _sync_opencode, sync_client_models
from agent_engineering_kit.clients import _sync_opencode_mcp, _sync_opencode_skill_paths
from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.process import CommandResult
from conftest import make_model_repository
from test_client_models import declare_compatible_provider


@pytest.mark.parametrize("version, expected", [("1.19.6", 1), ("opencode v2.2.6", 2)])
def test_version_probe_selects_installed_generation(monkeypatch, version, expected):
    monkeypatch.setattr(opencode_config, "run_command", lambda args: CommandResult(tuple(args), 0, version, ""))
    opencode_config._probe_major.cache_clear()
    assert opencode_config._probe_major("/fixture/opencode", 0) == expected


@pytest.mark.parametrize("version, code", [("3.0.0", 0), ("invalid", 0), ("1.19.6", 1)])
def test_failed_or_unknown_version_does_not_guess_schema(monkeypatch, version, code):
    monkeypatch.setattr(opencode_config, "run_command", lambda args: CommandResult(tuple(args), code, version, ""))
    opencode_config._probe_major.cache_clear()
    with pytest.raises(AgentKitError, match="схему OpenCode"):
        opencode_config._probe_major("/fixture/opencode", 0)


def test_without_cli_preserves_existing_generation(monkeypatch):
    monkeypatch.setattr(opencode_config, "installed_major", lambda: None)
    assert opencode_config.config_major({"provider": {}}) == 1
    assert opencode_config.config_major({"providers": {}}) == 2
    assert opencode_config.config_major({}) == 2


@pytest.mark.parametrize("major", [1, 2])
def test_models_migrate_only_owned_provider_and_preserve_credentials(tmp_path, monkeypatch, major):
    repository = make_model_repository(tmp_path, Path(__file__).resolve().parents[1], [])
    declare_compatible_provider(repository)
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    home = tmp_path / "home"
    config = home / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    key, old_key = ("provider", "providers") if major == 1 else ("providers", "provider")
    options, old_options = ("options", "settings") if major == 1 else ("settings", "options")
    config.write_text(json.dumps({old_key: {
        "company-ai": {"_agent_kit_managed": True, old_options: {"apiKey": "{env:PERSONAL_KEY}"}, "env": ["PERSONAL_KEY"]},
    }, key: {"personal": {"name": "user-owned"}},
        "instructions": ["MY-RULES.md"], "model": "company-ai/company-coder"}), encoding="utf-8")
    monkeypatch.setattr(opencode_config, "installed_major", lambda: major)

    report = sync_client_models(repository, paths, home=home, clients=("opencode",))

    assert report["opencode"]["status"] == "SYNCED"
    document = json.loads(config.read_text(encoding="utf-8"))
    provider = document[key]["company-ai"]
    assert provider[options]["apiKey"] == "{env:PERSONAL_KEY}"
    assert provider["env"] == ["PERSONAL_KEY"]
    assert old_options not in provider and "_agent_kit_managed" not in provider
    assert provider["npm" if major == 1 else "package"] == (
        "@ai-sdk/openai-compatible" if major == 1 else "@opencode/ai/providers/openai-compatible")
    assert old_key not in document and document[key]["personal"] == {"name": "user-owned"}
    assert document["instructions"] == ["MY-RULES.md"]
    second = sync_client_models(repository, paths, home=home, clients=("opencode",))
    assert second["opencode"]["changed"] is False


def test_unknown_provider_ownership_requires_configuration_without_partial_write(tmp_path, monkeypatch):
    repository = make_model_repository(tmp_path, Path(__file__).resolve().parents[1], [])
    declare_compatible_provider(repository)
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    config = tmp_path / "home/.config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    original = json.dumps({"providers": {"company-ai": {"settings": {"apiKey": "{env:PERSONAL_KEY}"}}}})
    config.write_text(original, encoding="utf-8")
    monkeypatch.setattr(opencode_config, "installed_major", lambda: 1)
    report = sync_client_models(repository, paths, home=tmp_path / "home", clients=("opencode",))
    assert report["opencode"]["status"] == "CONFIG_REQUIRED"
    assert config.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("major", [1, 2])
def test_mcp_migrates_owned_entries_and_uses_native_timeouts(tmp_path, monkeypatch, major):
    paths = KitPaths(tmp_path, tmp_path / "data", tmp_path / "runtime", tmp_path / "projects", tmp_path / "overrides")
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    previous = {"agent-kit-old": {"type": "remote", "url": "https://old.invalid"},
                "personal": {"type": "remote", "url": "https://user.invalid"}}
    config.write_text(json.dumps({"mcp": {"servers": previous} if major == 1 else previous}), encoding="utf-8")
    monkeypatch.setattr(opencode_config, "installed_major", lambda: major)
    desired = {"example": {"id": "example", "installation": {"type": "remote", "endpoint": "https://example.invalid/mcp"},
                            "client_timeout": {"startup": 120000, "catalog": 120000}, "direct_tool_exposure": True}}
    status, changed, _ = _sync_opencode_mcp(paths, desired, None, {}, home=tmp_path)
    assert status == "SYNCED" and changed
    mcp = json.loads(config.read_text(encoding="utf-8"))["mcp"]
    server = (mcp if major == 1 else mcp["servers"])["agent-kit-example"]
    assert server["timeout"] == (120000 if major == 1 else {"startup": 120000, "catalog": 120000})
    assert ("codemode" in server) == (major == 2)
    assert "agent-kit-old" not in json.dumps(mcp)
    assert "https://user.invalid" in json.dumps(mcp)
    assert _sync_opencode_mcp(paths, desired, None, {}, home=tmp_path)[1] is False


@pytest.mark.parametrize("skills", [{"paths": ["/personal"], "urls": ["https://example.invalid/skills"]}, ["/personal"]])
def test_explicit_skill_path_is_idempotent_and_preserves_user_sources(tmp_path, skills):
    paths = KitPaths(tmp_path, tmp_path / "data", tmp_path / "runtime", tmp_path / "projects", tmp_path / "overrides")
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"skills": skills}), encoding="utf-8")
    shared = paths.installations / "clients/shared/skills"
    _sync_opencode_skill_paths(paths, tmp_path, shared)
    first = config.read_bytes()
    _sync_opencode_skill_paths(paths, tmp_path, shared)
    assert config.read_bytes() == first
    value = json.loads(first)["skills"]
    assert (value if isinstance(value, list) else value["paths"]) == ["/personal", str(shared)]
    if isinstance(value, dict):
        assert value["urls"] == skills["urls"]


@pytest.mark.skipif(not os.environ.get("OPENCODE_TEST_EXECUTABLE"), reason="Requires pinned OpenCode CLI")
def test_real_opencode_loads_generated_models_mcp_and_skill_paths(tmp_path, monkeypatch):
    executable = os.environ["OPENCODE_TEST_EXECUTABLE"]
    major = opencode_config._probe_major(executable, Path(executable).stat().st_mtime_ns)
    monkeypatch.setattr(opencode_config, "installed_major", lambda: major)
    paths = KitPaths(tmp_path, tmp_path / "data", tmp_path / "runtime", tmp_path / "projects", tmp_path / "overrides")
    _sync_opencode([{"id": "kit-test", "base_url": "https://example.invalid/v1"}], {
        "kit-test": [{"id": "kit-model", "model_id": "actual-model", "context_window": 100000, "max_output_tokens": 8000}],
    }, paths, tmp_path)
    _sync_opencode_mcp(paths, {"example": {
        "id": "example", "installation": {"type": "remote", "endpoint": "https://example.invalid/mcp"},
        "client_timeout": {"startup": 120000, "catalog": 120000}, "direct_tool_exposure": True,
    }}, None, {}, home=tmp_path)
    config = tmp_path / ".config/opencode/opencode.json"
    document = json.loads(config.read_text(encoding="utf-8"))
    server = (document["mcp"] if major == 1 else document["mcp"]["servers"])["agent-kit-example"]
    server["enabled" if major == 1 else "disabled"] = major == 2
    config.write_text(json.dumps(document), encoding="utf-8")
    shared = paths.installations / "clients/shared/skills"
    shared.mkdir(parents=True)
    _sync_opencode_skill_paths(paths, tmp_path, shared)
    env = {key: value for key, value in os.environ.items() if not key.startswith(("OPENCODE", "XDG_"))}
    env.update(HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / ".config"),
               XDG_DATA_HOME=str(tmp_path / ".local/share"), XDG_CACHE_HOME=str(tmp_path / ".cache"),
               XDG_STATE_HOME=str(tmp_path / ".state"), OPENCODE_DISABLE_PROJECT_CONFIG="true",
               OPENCODE_DISABLE_MODELS_FETCH="true")
    completed = subprocess.run([executable, "debug", "config", *(["--standalone"] if major == 2 else [])],
                               cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    output = json.loads(completed.stdout)
    resolved = output if major == 1 else next(item["info"] for item in output if item.get("path") == str(config))
    provider = resolved["provider" if major == 1 else "providers"]["kit-test"]
    assert provider["models"]["kit-model"]["id" if major == 1 else "modelID"] == "actual-model"
    assert "agent-kit-example" in json.dumps(resolved["mcp"])
    assert str(shared) in json.dumps(resolved["skills"])
