from __future__ import annotations

import os
from pathlib import Path

import pytest

import agent_engineering_kit.repository_env as env_module
from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.mcp_credentials import McpCredentialStore
from agent_engineering_kit.model_credentials import ModelCredentialStore
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.repository_env import sync_repository_env
from agent_engineering_kit.skill_credentials import Credentials


@pytest.fixture
def environment(tmp_path, monkeypatch):
    repository = tmp_path / "kit"
    repository.mkdir()
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(env_module.McpManager, "available", lambda *_: [
        {"id": "gitlab", "required_environment": ["MCP_TOKEN"]},
    ])
    monkeypatch.setattr(env_module, "list_client_models", lambda *_: [
        {"id": "provider", "api_key_env": "MODEL_KEY"},
    ])
    return repository, paths


def write(path: Path, text: str):
    path.write_text(text, encoding="utf-8")


def test_imports_all_sources_and_rotates_values_before_consumers(environment):
    repo, paths = environment
    write(repo / "mcp-creds.env", "MCP_TOKEN=first\n")
    write(repo / "model-creds.env", "MODEL_KEY=first\n")
    write(repo / "skills-creds.env", "SKILL_TOKEN=first\n")
    write(repo / "skills-creds.work.env", "SKILL_TOKEN=work\n")
    write(repo / "kit-settings.env", "KIT_MODEL_ENFORCEMENT=false\n")
    write(repo / "skills-creds.example.env", "EXAMPLE_KEY=not-imported\n")
    assert sync_repository_env(repo, paths) == [
        "mcp-creds.env", "model-creds.env", "skills-creds.env", "skills-creds.work.env",
    ]
    assert McpCredentialStore(paths).load() == {"MCP_TOKEN": "first"}
    models = ModelCredentialStore(paths)
    assert models.load() == {"MODEL_KEY": "first"}
    assert (models.value_directory / "MODEL_KEY").read_text() == "first"
    assert Credentials().load() == {"SKILL_TOKEN": "first"}
    assert Credentials(profile="work").load() == {"SKILL_TOKEN": "work"}
    assert not Credentials(profile="example").path.exists()
    write(repo / "mcp-creds.env", "MCP_TOKEN=rotated\n")
    write(repo / "model-creds.env", "MODEL_KEY=rotated\n")
    write(repo / "skills-creds.env", "SKILL_TOKEN=rotated\n")
    sync_repository_env(repo, paths)
    assert McpCredentialStore(paths).load()["MCP_TOKEN"] == "rotated"
    assert (models.value_directory / "MODEL_KEY").read_text() == "rotated"
    assert Credentials().load()["SKILL_TOKEN"] == "rotated"


def test_missing_sources_preserve_credentials_and_ignore_arbitrary_cwd(environment, monkeypatch, tmp_path):
    repo, paths = environment
    McpCredentialStore(paths).import_text("MCP_TOKEN=existing\n", [{"id": "mcp", "required_environment": ["MCP_TOKEN"]}])
    Credentials().import_text("SKILL_TOKEN=existing\n")
    foreign = tmp_path / "other-project"
    foreign.mkdir()
    write(foreign / "skills-creds.env", "SKILL_TOKEN=foreign\n")
    monkeypatch.chdir(foreign)
    assert sync_repository_env(repo, paths) == []
    assert Credentials().load() == {"SKILL_TOKEN": "existing"}
    assert McpCredentialStore(paths).load() == {"MCP_TOKEN": "existing"}


@pytest.mark.parametrize("filename,content", [
    ("skills-creds.work.env", "TOKEN=$(hidden)\n"),
    ("skills-creds.work.env", "TOKEN=first\nTOKEN=second\n"),
    ("model-creds.env", "UNKNOWN=hidden\n"),
    ("mcp-creds.env", "UNKNOWN=hidden\n"),
    ("kit-settings.env", "UNKNOWN=hidden\n"),
    ("skills-creds.bad.name.env", "TOKEN=hidden\n"),
    ("skills-creds.default.env", "TOKEN=hidden\n"),
])
def test_invalid_input_set_is_rejected_before_any_credential_write(environment, filename, content):
    repo, paths = environment
    Credentials().import_text("SKILL_TOKEN=existing\n")
    write(repo / "skills-creds.env", "SKILL_TOKEN=new\n")
    write(repo / "mcp-creds.env", "MCP_TOKEN=new\n")
    write(repo / filename, content)
    with pytest.raises(AgentKitError) as error:
        sync_repository_env(repo, paths)
    assert "hidden" not in str(error.value)
    assert Credentials().load() == {"SKILL_TOKEN": "existing"}
    assert McpCredentialStore(paths).load() == {}


def test_legacy_dotenv_is_mcp_fallback_only(environment):
    repo, paths = environment
    write(repo / ".env", "MCP_TOKEN=legacy\n")
    sync_repository_env(repo, paths)
    assert McpCredentialStore(paths).load() == {"MCP_TOKEN": "legacy"}
    write(repo / "mcp-creds.env", "MCP_TOKEN=canonical\n")
    write(repo / ".env", "invalid-unused-source")
    sync_repository_env(repo, paths)
    assert McpCredentialStore(paths).load() == {"MCP_TOKEN": "canonical"}


def test_present_empty_source_explicitly_replaces_only_its_profile(environment):
    repo, paths = environment
    Credentials().import_text("SKILL_TOKEN=personal\n")
    Credentials(profile="work").import_text("SKILL_TOKEN=work\n")
    write(repo / "skills-creds.work.env", "# clear this profile\n")
    sync_repository_env(repo, paths)
    assert Credentials(profile="work").load() == {}
    assert Credentials().load() == {"SKILL_TOKEN": "personal"}


def test_model_key_removed_from_source_removes_previous_client_value_file(environment):
    repo, paths = environment
    write(repo / "model-creds.env", "MODEL_KEY=first\n")
    sync_repository_env(repo, paths)
    store = ModelCredentialStore(paths)
    assert store.value_file("MODEL_KEY") is not None
    write(repo / "model-creds.env", "# removed\n")
    sync_repository_env(repo, paths)
    assert store.load() == {}
    assert store.value_file("MODEL_KEY") is None


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink/fifo")
@pytest.mark.parametrize("kind", ["symlink", "fifo"])
def test_automatic_import_rejects_nonregular_sources_without_writing(environment, kind, tmp_path):
    repo, paths = environment
    source = repo / "skills-creds.env"
    if kind == "symlink":
        outside = tmp_path / "outside.env"
        write(outside, "SKILL_TOKEN=outside\n")
        source.symlink_to(outside)
    else:
        os.mkfifo(source)
    with pytest.raises(AgentKitError):
        sync_repository_env(repo, paths)
    assert not Credentials().path.exists()
