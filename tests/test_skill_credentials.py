from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from agent_engineering_kit.cli import run
from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.git_hygiene import validate_git_hygiene
from agent_engineering_kit.skill_credentials import Credentials, get, requirements


REPOSITORY = Path(__file__).resolve().parents[1]


def imported(tmp_path: Path, text: str, *, profile: str = "default") -> Credentials:
    source = tmp_path / "input.env"
    source.write_text(text, encoding="utf-8")
    store = Credentials(home=tmp_path / "home", profile=profile)
    store.import_file(source)
    return store


def declarations():
    return [{"name": "review", "requires": {"credentials": {
        "CUSTOM_TOKEN": {"description": "API access", "required": True},
        "OPTIONAL_TOKEN": {"description": "Extra API access", "required": False},
    }}}]


def test_import_and_helper_share_documented_private_file(tmp_path, monkeypatch):
    monkeypatch.delenv("CUSTOM_TOKEN", raising=False)
    store = imported(tmp_path, "CUSTOM_TOKEN=private=value\nOPTIONAL_TOKEN=\n")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    assert store.path == tmp_path / "home/.agent-kit/skills.env"
    assert get("CUSTOM_TOKEN") == "private=value"
    assert get("OPTIONAL_TOKEN", "fallback", required=False) == "fallback"
    assert "CUSTOM_TOKEN" not in os.environ
    if os.name == "posix":
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
        assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700
    assert sorted(p.name for p in store.path.parent.iterdir()) == ["skills.env"]


def test_environment_wins_without_accessing_file(tmp_path, monkeypatch):
    store = imported(tmp_path, "CUSTOM_TOKEN=file-value\n")
    store.path.write_text("malformed private value", encoding="utf-8")
    monkeypatch.setenv("CUSTOM_TOKEN", "explicit-value")
    assert store.get("CUSTOM_TOKEN") == "explicit-value"
    monkeypatch.setenv("CUSTOM_TOKEN", "")
    with pytest.raises(AgentKitError):
        store.get("CUSTOM_TOKEN")


def test_optional_missing_does_not_create_file_or_directory(tmp_path):
    store = Credentials(home=tmp_path)
    assert store.get("UNSET_SKILL_CREDENTIAL", required=False) is None
    assert not store.path.parent.exists()
    with pytest.raises(AgentKitError, match="UNSET_SKILL_CREDENTIAL"):
        store.get("UNSET_SKILL_CREDENTIAL")


def test_rotation_replaces_profile_and_does_not_cache_values(tmp_path, monkeypatch):
    monkeypatch.delenv("CUSTOM_TOKEN", raising=False)
    store = imported(tmp_path, "CUSTOM_TOKEN=old-secret\nOLD=old\n")
    source = tmp_path / "rotation.env"
    source.write_text("CUSTOM_TOKEN=new-secret\n", encoding="utf-8")
    store.import_file(source)
    assert store.get("CUSTOM_TOKEN") == "new-secret"
    assert store.get("OLD", required=False) is None
    assert store.clear() and not store.clear()


def test_profiles_are_isolated_and_never_fall_back(tmp_path, monkeypatch):
    monkeypatch.delenv("CUSTOM_TOKEN", raising=False)
    default = imported(tmp_path, "CUSTOM_TOKEN=personal\n")
    work = imported(tmp_path, "CUSTOM_TOKEN=work\n", profile="work")
    assert default.get("CUSTOM_TOKEN") == "personal"
    assert work.path.name == "skills.work.env"
    assert work.get("CUSTOM_TOKEN") == "work"
    work.clear()
    assert work.get("CUSTOM_TOKEN", required=False) is None
    assert default.get("CUSTOM_TOKEN") == "personal"


@pytest.mark.parametrize("profile", ["../escape", "", "..", "a/b", "a\\b", "a.env/../x"])
def test_profile_rejects_path_traversal(tmp_path, profile):
    with pytest.raises(AgentKitError):
        Credentials(home=tmp_path, profile=profile)


@pytest.mark.parametrize("text", [
    "CUSTOM_TOKEN=$(private-value)\n", "CUSTOM_TOKEN=`private-value`\n",
    "CUSTOM_TOKEN=private-value\nCUSTOM_TOKEN=other\n", "export CUSTOM_TOKEN=private-value\n",
    "CUSTOM_TOKEN=private-value\x00\n", "malformed-private-value",
])
def test_failed_import_preserves_old_file_without_leaking_value(tmp_path, text):
    store = imported(tmp_path, "CUSTOM_TOKEN=original\n")
    source = tmp_path / "bad.env"
    source.write_text(text, encoding="utf-8")
    with pytest.raises(AgentKitError) as error:
        store.import_file(source)
    assert "private-value" not in str(error.value)
    assert store.load() == {"CUSTOM_TOKEN": "original"}


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
@pytest.mark.parametrize("unsafe", ["file", "directory"])
def test_helper_refuses_public_permissions(tmp_path, unsafe):
    store = imported(tmp_path, "CUSTOM_TOKEN=private-value\n")
    (store.path if unsafe == "file" else store.path.parent).chmod(0o644 if unsafe == "file" else 0o755)
    with pytest.raises(AgentKitError):
        store.load()


@pytest.mark.skipif(os.name != "posix", reason="symlink support")
@pytest.mark.parametrize("link", ["file", "directory"])
def test_symlink_cannot_read_overwrite_or_clear_external_credentials(tmp_path, link):
    store = Credentials(home=tmp_path / "home")
    store.path.parent.mkdir(parents=True, mode=0o700)
    external = tmp_path / "outside"
    external.mkdir(mode=0o700)
    target = external / "skills.env"
    target.write_text("CUSTOM_TOKEN=outside-value\n", encoding="utf-8")
    target.chmod(0o600)
    if link == "file":
        store.path.symlink_to(target)
    else:
        store.path.parent.rmdir()
        store.path.parent.symlink_to(external, target_is_directory=True)
    source = tmp_path / "new.env"
    source.write_text("CUSTOM_TOKEN=new-value\n", encoding="utf-8")
    for action in (store.load, lambda: store.import_file(source), store.clear):
        with pytest.raises(AgentKitError):
            action()
    assert target.read_text(encoding="utf-8") == "CUSTOM_TOKEN=outside-value\n"


def test_status_merges_declarations_and_imported_names_without_values(tmp_path, monkeypatch):
    monkeypatch.setenv("CUSTOM_TOKEN", "env-private")
    store = imported(tmp_path, "CUSTOM_TOKEN=file-private\nUNDECLARED=other-private\n")
    rows = store.status(declarations())
    assert rows == [
        {"name": "CUSTOM_TOKEN", "status": "SET", "source": "ENV", "required_by": ["review"], "optional_for": []},
        {"name": "OPTIONAL_TOKEN", "status": "OPTIONAL", "source": None, "required_by": [], "optional_for": ["review"]},
        {"name": "UNDECLARED", "status": "SET", "source": "FILE", "required_by": [], "optional_for": []},
    ]
    assert "private" not in json.dumps(rows)


def test_frontmatter_credentials_schema_is_optional_and_strict():
    schema = json.loads((REPOSITORY / "schemas/skill.schema.json").read_text())
    skill = {"version": 1, "name": "review", "description": "Review", "requires": {"model_capabilities": []}}
    jsonschema.validate(skill, schema)
    skill["requires"].update(declarations()[0]["requires"])
    jsonschema.validate(skill, schema)
    skill["requires"]["credentials"]["CUSTOM_TOKEN"]["required"] = "yes"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(skill, schema)
    with pytest.raises(AgentKitError):
        requirements([skill])


def test_cli_import_is_independent_of_repository_and_status_uses_effective_skills(tmp_path, monkeypatch, capsys):
    import agent_engineering_kit.cli as cli
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("AGENT_KIT_DATA_HOME", str(tmp_path / "unrelated-data"))
    monkeypatch.setenv("AGENT_KIT_REPOSITORY", str(tmp_path / "absent-kit"))
    monkeypatch.setattr(cli, "find_project", lambda _: None)
    skill_root = tmp_path / "skill"
    skill_root.mkdir()
    (skill_root / "SKILL.md").write_text(
        "---\nname: review\nrequires:\n  credentials:\n    CUSTOM_TOKEN:\n      description: API\n      required: true\n---\n",
        encoding="utf-8",
    )
    from types import SimpleNamespace
    monkeypatch.setattr(cli, "effective_skill_sources", lambda *_: {"review": SimpleNamespace(path=skill_root)})
    source = tmp_path / "input.env"
    source.write_text("CUSTOM_TOKEN=cli-fixture\n", encoding="utf-8")
    assert run(["skills", "creds", "import", "--from", str(source), "--profile", "work"]) == 0
    assert "cli-fixture" not in capsys.readouterr().out
    assert run(["skills", "creds", "status", "--profile", "work"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["status"] == "SET" and rows[0]["required_by"] == ["review"]
    assert run(["skills", "creds", "template"]) == 0
    assert capsys.readouterr().out == "CUSTOM_TOKEN=\n"
    assert run(["skills", "creds", "clear", "--profile", "work", "--yes"]) == 0
    assert not Credentials(home=tmp_path / "home", profile="work").path.exists()


def test_python_script_can_read_file_without_kit_launcher(tmp_path):
    store = imported(tmp_path, "UNIQUE_SKILL_TOKEN=script-private\n")
    result = subprocess.run(
        [sys.executable, "-c", "from agent_engineering_kit.skill_credentials import get; "
         "assert get('UNIQUE_SKILL_TOKEN') == 'script-private'; print('OK')"],
        env={**os.environ, "HOME": str(store.home), "USERPROFILE": str(store.home)},
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "OK\n"


@pytest.mark.parametrize("filename", ["skills.work.env", "skills.example.env", "skills-creds.env", "skiils-creds.env"])
def test_git_hygiene_rejects_skill_credentials_in_nested_directory(tmp_path, filename):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text((REPOSITORY / ".gitignore").read_text())
    directory = tmp_path / "nested"
    directory.mkdir()
    (directory / filename).write_text("CUSTOM_TOKEN=\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-f", f"nested/{filename}"], check=True)
    result = validate_git_hygiene(tmp_path)
    assert not result.ok
    assert any(f"nested/{filename}" in diagnostic.message for diagnostic in result.diagnostics)
