from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import agent_engineering_kit.mcp_launcher as launcher
from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.mcp_launcher import registration_command, write_launch_contract
from agent_engineering_kit.paths import KitPaths


def make_paths(tmp_path: Path) -> KitPaths:
    data = tmp_path / "data"
    return KitPaths(tmp_path / "repository", data, data / "runtime", data / "projects", data / "overrides")


def sample_item():
    return {
        "id": "sample",
        "args": ["serve"],
        "environment": {"TARGET": "env:SOURCE"},
        "required_environment": ["SOURCE"],
    }


def test_contract_contains_references_but_never_secret_values(tmp_path, monkeypatch):
    paths = make_paths(tmp_path)
    monkeypatch.setenv("SOURCE", "private-inherited-value")
    contract = write_launch_contract(paths, sample_item(), Path("/opt/sample-mcp"))
    assert contract == paths.installations / "clients/shared/mcp-launchers/sample.json"
    assert json.loads(contract.read_text()) == {
        "version": 2,
        "mcp_id": "sample",
        "command": "/opt/sample-mcp",
        "args": ["serve"],
        "environment": {"TARGET": "SOURCE"},
        "required_environment": ["SOURCE"],
        "data_home": str(paths.data.resolve()),
    }
    assert "private-inherited-value" not in contract.read_text()


def test_registration_command_uses_python_module_and_absolute_contract(tmp_path):
    command, args = registration_command(make_paths(tmp_path), sample_item(), Path("/opt/sample-mcp"))
    assert command == sys.executable
    assert args[:2] == ["-m", "agent_engineering_kit.mcp_launcher"]
    assert Path(args[2]).is_absolute()
    assert json.loads(Path(args[2]).read_text())["command"] == "/opt/sample-mcp"


@pytest.mark.parametrize("identifier", ["../escape", "/absolute", "a/b", "a\\b", "", ".", "..", "bad:drive", "CON", "trailing."])
def test_contract_rejects_unsafe_identifiers(tmp_path, identifier):
    item = sample_item() | {"id": identifier}
    with pytest.raises(AgentKitError):
        write_launch_contract(make_paths(tmp_path), item, Path("/opt/sample-mcp"))
    assert not list(tmp_path.rglob("*.json"))


@pytest.mark.parametrize("mapping", ["private-literal-value", "env:", "env:BAD-NAME", "env:SOURCE\x00", None])
def test_contract_rejects_literal_or_invalid_environment_sources(tmp_path, mapping):
    item = sample_item() | {"environment": {"TARGET": mapping}}
    with pytest.raises(AgentKitError) as raised:
        write_launch_contract(make_paths(tmp_path), item, Path("/opt/sample-mcp"))
    assert "private-literal-value" not in str(raised.value)
    assert not list(tmp_path.rglob("*.json"))


def test_contract_replacement_is_atomic(tmp_path, monkeypatch):
    paths = make_paths(tmp_path)
    contract = write_launch_contract(paths, sample_item(), Path("/opt/original"))
    previous = contract.read_bytes()

    def fail_replace(*args, **kwargs):
        raise OSError("private-error-value")

    monkeypatch.setattr(launcher.os, "replace", fail_replace)
    with pytest.raises(AgentKitError) as raised:
        write_launch_contract(paths, sample_item(), Path("/opt/replacement"))
    assert contract.read_bytes() == previous
    assert list(contract.parent.iterdir()) == [contract]
    assert "private-error-value" not in str(raised.value)


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink boundary")
@pytest.mark.parametrize("boundary", ["installations", "clients", "shared", "mcp-launchers"])
def test_contract_write_rejects_symlinked_managed_directories(tmp_path, boundary):
    paths = make_paths(tmp_path)
    components = ["installations", "clients", "shared", "mcp-launchers"]
    link = paths.data
    for component in components:
        link /= component
        if component == boundary:
            break
        link.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)

    with pytest.raises(AgentKitError):
        write_launch_contract(paths, sample_item(), Path("/opt/sample-mcp"))
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("changes", [
    {"args": "serve"}, {"args": [1]}, {"args": ["private\x00value"]},
    {"required_environment": "SOURCE"}, {"required_environment": ["BAD-NAME"]},
    {"environment": {"BAD=TARGET": "env:SOURCE"}},
])
def test_contract_rejects_malformed_launch_fields_before_writing(tmp_path, changes):
    with pytest.raises(AgentKitError):
        write_launch_contract(make_paths(tmp_path), sample_item() | changes, Path("/opt/sample-mcp"))
    assert not list(tmp_path.rglob("*.json"))


def test_contract_rejects_invalid_executable_without_echoing_value(tmp_path):
    with pytest.raises(AgentKitError) as raised:
        write_launch_contract(make_paths(tmp_path), sample_item(), Path("private\x00value"))
    assert "private" not in str(raised.value)
    assert not list(tmp_path.rglob("*.json"))


def prepared_contract(tmp_path: Path, **overrides):
    paths = make_paths(tmp_path)
    return paths, write_launch_contract(paths, sample_item() | overrides, Path("/opt/sample-mcp"))


def write_private_vault(paths: KitPaths, content: str) -> None:
    paths.secrets.mkdir(parents=True, mode=0o700)
    paths.secrets.chmod(0o700)
    vault = paths.secrets / "mcp-creds.env"
    vault.write_text(content, encoding="utf-8")
    vault.chmod(0o600)


def test_launch_overlays_only_declared_vault_values(tmp_path):
    paths, contract = prepared_contract(tmp_path)
    write_private_vault(paths, "SOURCE=vault-value\nUNUSED=hidden\n")
    parent = {"SOURCE": "inherited", "KEEP": "yes", "UNUSED": "parent"}
    calls = []
    launcher.launch(contract, paths=paths, environ=parent, exec_process=lambda *args: calls.append(args))
    assert calls == [("/opt/sample-mcp", ["/opt/sample-mcp", "serve"], {
        "TARGET": "vault-value", "KEEP": "yes", "UNUSED": "parent",
    })]
    assert parent == {"SOURCE": "inherited", "KEEP": "yes", "UNUSED": "parent"}


@pytest.mark.parametrize("vault", [None, "SOURCE=\n"])
def test_launch_falls_back_to_inherited_source(tmp_path, vault):
    paths, contract = prepared_contract(tmp_path)
    if vault is not None:
        write_private_vault(paths, vault)
    calls = []
    launcher.launch(contract, paths=paths, environ={"SOURCE": "inherited"}, exec_process=lambda *args: calls.append(args))
    assert calls[0][2] == {"TARGET": "inherited"}


@pytest.mark.parametrize("parent", [{}, {"SOURCE": ""}])
def test_launch_fails_before_exec_when_required_source_is_missing(tmp_path, parent):
    paths, contract = prepared_contract(tmp_path)
    write_private_vault(paths, "SOURCE=\nUNUSED=private-value\n")
    calls = []
    with pytest.raises(AgentKitError, match="SOURCE") as raised:
        launcher.launch(contract, paths=paths, environ=parent, exec_process=lambda *args: calls.append(args))
    assert calls == []
    assert "private-value" not in str(raised.value)


def test_launch_resolves_required_only_and_same_name_sources(tmp_path):
    paths, contract = prepared_contract(tmp_path, environment={"SOURCE": "env:SOURCE"}, required_environment=["SOURCE", "OTHER"])
    write_private_vault(paths, "SOURCE=vault-value\nOTHER=required-only\n")
    calls = []
    launcher.launch(contract, paths=paths, environ={}, exec_process=lambda *args: calls.append(args))
    assert calls[0][2] == {"SOURCE": "vault-value", "OTHER": "required-only"}


@pytest.mark.parametrize("identifier,environment,credentials", [
    ("jira-datacenter", {"JIRA_HOST": "env:JIRA_HOST", "JIRA_API_TOKEN": "env:JIRA_API_TOKEN"}, "JIRA_HOST=https://jira.example.test\nJIRA_API_TOKEN=jira-token\n"),
    ("twiki-datacenter", {"CONFLUENCE_HOST": "env:CONFLUENCE_HOST", "CONFLUENCE_API_TOKEN": "env:CONFLUENCE_API_TOKEN"}, "CONFLUENCE_HOST=https://wiki.example.test\nCONFLUENCE_API_TOKEN=confluence-token\n"),
])
def test_launcher_passes_datacenter_credentials_only_to_child_process(tmp_path, identifier, environment, credentials):
    paths, contract = prepared_contract(
        tmp_path, id=identifier, environment=environment, required_environment=list(environment),
    )
    write_private_vault(paths, credentials)
    calls = []

    launcher.launch(contract, paths=paths, environ={"KEEP": "yes"}, exec_process=lambda *args: calls.append(args))

    child_environment = calls[0][2]
    assert child_environment["KEEP"] == "yes"
    assert all(child_environment[name] for name in environment)
    assert json.loads(contract.read_text())["environment"] == {
        target: source.removeprefix("env:") for target, source in environment.items()
    }
    assert all(secret not in contract.read_text() for secret in ("jira-token", "confluence-token"))
    shared_config = Path(child_environment["ATLASSIAN_DC_MCP_CONFIG_FILE"])
    assert shared_config.is_absolute()
    assert shared_config.parent == paths.secrets
    assert "jira-token" not in contract.read_text()
    assert "confluence-token" not in contract.read_text()


def test_launch_keeps_unset_optional_target_and_removes_only_renamed_sources(tmp_path):
    paths, contract = prepared_contract(tmp_path, required_environment=[])
    calls = []
    launcher.launch(contract, paths=paths, environ={"TARGET": "existing", "KEEP": "yes"}, exec_process=lambda *args: calls.append(args))
    assert calls[0][2] == {"TARGET": "existing", "KEEP": "yes"}


def test_launch_mapping_resolution_is_independent_of_target_order(tmp_path):
    paths, contract = prepared_contract(tmp_path, environment={"A": "env:B", "C": "env:A"}, required_environment=["A", "B"])
    calls = []
    launcher.launch(contract, paths=paths, environ={"A": "first", "B": "second"}, exec_process=lambda *args: calls.append(args))
    assert calls[0][2] == {"A": "second", "C": "first"}


def test_launch_uses_process_environment_by_default(tmp_path, monkeypatch):
    paths, contract = prepared_contract(tmp_path)
    monkeypatch.setenv("SOURCE", "inherited-default")
    calls = []
    launcher.launch(contract, paths=paths, exec_process=lambda *args: calls.append(args))
    assert calls[0][2]["TARGET"] == "inherited-default"
    assert "SOURCE" not in calls[0][2]


@pytest.mark.parametrize("changes", [
    {"version": 3}, {"version": True}, {"version": "1"}, {"version": 1},
    {"data_home": "relative"}, {"data_home": "/bad\x00value"}, {"data_home": None},
    {"mcp_id": "../escape"}, {"command": "relative-command"}, {"command": "bad\x00command"},
    {"args": "serve"}, {"args": ["bad\x00argument"]}, {"args": [1]},
    {"environment": {"TARGET": "private-value"}}, {"environment": {"BAD=NAME": "SOURCE"}},
    {"required_environment": "SOURCE"}, {"required_environment": ["BAD-NAME"]},
    {"unknown": "private-value"},
])
def test_launch_rejects_invalid_contract_before_exec(tmp_path, changes):
    paths, contract = prepared_contract(tmp_path)
    document = json.loads(contract.read_text()) | changes
    contract.write_text(json.dumps(document))
    calls = []
    with pytest.raises(AgentKitError) as raised:
        launcher.launch(contract, paths=paths, environ={"SOURCE": "private-value"}, exec_process=lambda *args: calls.append(args))
    assert calls == []
    assert "private-value" not in str(raised.value)


@pytest.mark.parametrize("content", ["not-json-private-value", "[]", "null", "{}"])
def test_launch_rejects_unreadable_or_malformed_contract_safely(tmp_path, content):
    paths, contract = prepared_contract(tmp_path)
    contract.write_text(content)
    with pytest.raises(AgentKitError) as raised:
        launcher.launch(contract, paths=paths, environ={}, exec_process=lambda *args: pytest.fail("exec called"))
    assert "private-value" not in str(raised.value)


def test_launch_missing_contract_is_a_user_error(tmp_path):
    with pytest.raises(AgentKitError):
        launcher.launch(tmp_path / "missing.json", paths=make_paths(tmp_path), environ={}, exec_process=lambda *args: pytest.fail("exec called"))


def test_launch_sanitizes_exec_error(tmp_path):
    paths, contract = prepared_contract(tmp_path)

    def fail_exec(*args):
        raise OSError("private-child-environment")

    with pytest.raises(AgentKitError) as raised:
        launcher.launch(contract, paths=paths, environ={"SOURCE": "private-value"}, exec_process=fail_exec)
    assert "sample" in str(raised.value)
    assert "private" not in str(raised.value)


def test_module_entry_point_launches_real_process_with_resolved_credentials(tmp_path):
    paths = make_paths(tmp_path)
    item = sample_item() | {"args": ["-c", "import os; print(os.environ['TARGET']); assert 'SOURCE' not in os.environ"]}
    command, args = registration_command(paths, item, Path(sys.executable))
    write_private_vault(paths, "SOURCE=fixture-token\n")
    completed = subprocess.run([command, *args], env={**os.environ, "AGENT_KIT_DATA_HOME": str(paths.data)}, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "fixture-token\n"
    assert completed.stderr == ""


@pytest.mark.parametrize("data_environment", [{}, {"AGENT_KIT_DATA_HOME": "other"}, {"XDG_DATA_HOME": "other"}])
def test_module_launch_uses_registration_vault_when_gui_environment_changes(tmp_path, data_environment):
    paths = make_paths(tmp_path)
    item = sample_item() | {"args": ["-c", "import os,sys; assert os.environ['TARGET'] == sys.stdin.read(); assert 'SOURCE' not in os.environ"]}
    command, args = registration_command(paths, item, Path(sys.executable))
    write_private_vault(paths, "SOURCE=fixture-token\n")
    environment = {key: value for key, value in os.environ.items() if key not in {"AGENT_KIT_DATA_HOME", "XDG_DATA_HOME", "SOURCE", "TARGET"}}
    environment.update({key: str(tmp_path / value) for key, value in data_environment.items()})
    assert "fixture-token" not in Path(args[2]).read_text()
    completed = subprocess.run([command, *args], env=environment, input="fixture-token", capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == completed.stderr == ""


def test_module_entry_point_reports_user_error_without_traceback(tmp_path):
    paths, contract = prepared_contract(tmp_path)
    completed = subprocess.run([sys.executable, "-m", "agent_engineering_kit.mcp_launcher", str(contract)],
        env={"AGENT_KIT_DATA_HOME": str(paths.data)}, capture_output=True, text=True)
    assert completed.returncode == 1
    assert "SOURCE" in completed.stderr
    assert "Traceback" not in completed.stderr
    assert completed.stdout == ""


def test_legacy_contract_uses_explicit_paths_without_data_home(tmp_path):
    paths, contract = prepared_contract(tmp_path)
    document = json.loads(contract.read_text())
    document["version"] = 1
    del document["data_home"]
    contract.write_text(json.dumps(document))
    write_private_vault(paths, "SOURCE=legacy-value\n")
    calls = []
    launcher.launch(contract, paths=paths, environ={}, exec_process=lambda *args: calls.append(args))
    assert calls[0][2] == {"TARGET": "legacy-value"}


def test_contract_rejects_noncanonical_data_home(tmp_path):
    paths, contract = prepared_contract(tmp_path)
    document = json.loads(contract.read_text())
    document["data_home"] = str(paths.data) + "/../other"
    contract.write_text(json.dumps(document))
    with pytest.raises(AgentKitError):
        launcher.launch(contract, paths=paths, exec_process=lambda *args: pytest.fail("exec called"))


@pytest.mark.parametrize("name", ["npx.CMD", "npm.cmd", "npx", "npx.ps1"])
@pytest.mark.parametrize("modern", [False, True])
def test_windows_npm_shims_use_node_without_shell(tmp_path, monkeypatch, name, modern):
    root = tmp_path / "node with spaces (тест)"
    npm_bin = root / "node_modules/npm/bin"
    npm_bin.mkdir(parents=True)
    product = name.split(".")[0]
    script = npm_bin / ("npm-shim.js" if modern else product + "-cli.js")
    script.touch()
    (root / "node.exe").touch()
    command = str(root / name)
    arguments = [command, "literal & text", "%PATH%", "!value!", 'a "quote"', "trailing\\"]
    environment = {"TARGET": "test-only-token"}
    calls = []
    monkeypatch.setattr(launcher, "_WINDOWS", True)
    monkeypatch.setattr(launcher.subprocess, "call", lambda *a, **kw: calls.append((a, kw)) or 5)
    monkeypatch.setattr(launcher.os, "execvpe", lambda *_: pytest.fail("CRT exec must not be used"))
    with pytest.raises(SystemExit) as raised:
        launcher._exec_process(command, arguments, environment)
    assert raised.value.code == 5
    expected = [str(root / "node.exe"), str(script), *([product] if modern else []), *arguments[1:]]
    assert calls == [((expected,), {"env": environment, "shell": False, "stdin": 0, "stdout": 1, "stderr": 2})]
    assert "test-only-token" not in expected


def test_windows_npx_resolves_node_from_child_path(tmp_path, monkeypatch):
    npm_bin = tmp_path / "node_modules/npm/bin"
    npm_bin.mkdir(parents=True)
    script = npm_bin / "npx-cli.js"
    script.touch()
    node = tmp_path / "separate node/node.exe"
    seen = []
    monkeypatch.setattr(launcher.shutil, "which", lambda name, *, path: seen.append((name, path)) or str(node))
    command = str(tmp_path / "npx.cmd")
    assert launcher._windows_launch_args(command, [command, "--version"], {"Path": "child-only"}) == [
        str(node), str(script), "--version",
    ]
    assert seen == [("node.exe", "child-only")]


@pytest.mark.parametrize("missing", ["cli", "node"])
def test_windows_npx_missing_runtime_has_actionable_error(tmp_path, monkeypatch, missing):
    npm_bin = tmp_path / "node_modules/npm/bin"
    npm_bin.mkdir(parents=True)
    if missing == "node":
        (npm_bin / "npx-cli.js").touch()
    monkeypatch.setattr(launcher.shutil, "which", lambda *_a, **_kw: None)
    command = str(tmp_path / "npx.cmd")
    with pytest.raises(AgentKitError, match="Node.js|node.exe"):
        launcher._windows_launch_args(command, [command], {})


@pytest.mark.parametrize("name", ["other.cmd", "other.bat", "other.ps1"])
def test_windows_unknown_scripts_do_not_gain_shell_execution(tmp_path, name):
    command = str(tmp_path / name)
    with pytest.raises(AgentKitError, match="native"):
        launcher._windows_launch_args(command, [command, "a & b"], {})


def test_windows_native_binary_uses_subprocess_quoting(tmp_path, monkeypatch):
    command = str(tmp_path / "tool with spaces.EXE")
    arguments = [command, 'literal "quotes" & %PATH% !data!']
    calls = []
    monkeypatch.setattr(launcher, "_WINDOWS", True)
    monkeypatch.setattr(launcher.subprocess, "call", lambda *a, **kw: calls.append((a, kw)) or 0)
    with pytest.raises(SystemExit) as raised:
        launcher._exec_process(command, arguments, {})
    assert raised.value.code == 0
    assert calls == [((arguments,), {"env": {}, "shell": False, "stdin": 0, "stdout": 1, "stderr": 2})]


def test_launch_reports_windows_error_code_without_secret_text(tmp_path):
    paths, contract = prepared_contract(tmp_path)
    def fail(*_args):
        error = OSError("private-child-environment")
        error.winerror = 5
        raise error
    with pytest.raises(AgentKitError, match=r"sample \(WinError 5\)") as raised:
        launcher.launch(contract, environ={"SOURCE": "private-value"}, exec_process=fail)
    assert "private" not in str(raised.value)


@pytest.mark.skipif(sys.platform != "win32", reason="Requires native Windows and Node.js")
@pytest.mark.parametrize("modern,exit_code", [(False, 0), (False, 5), (True, 0), (True, 5)])
def test_native_windows_npx_launcher_preserves_stdio_argv_and_exit_code(tmp_path, modern, exit_code):
    node = shutil.which("node.exe")
    assert node, "Windows MCP CI requires setup-node"
    root = tmp_path / "node runtime with spaces (тест)"
    npm_bin = root / "node_modules/npm/bin"
    npm_bin.mkdir(parents=True)
    shutil.copy2(node, root / "node.exe")
    command = root / "npx.CMD"
    command.write_text("@echo off\nexit /b 99\n")
    script = npm_bin / ("npm-shim.js" if modern else "npx-cli.js")
    script.write_text(
        "let input = ''; process.stdin.setEncoding('utf8');\n"
        "process.stdin.on('data', chunk => { input += chunk; });\n"
        "process.stdin.on('end', () => {\n"
        "  if (process.env.TARGET !== 'test-only-token' || process.env.SOURCE) process.exit(98);\n"
        "  process.stdout.write(JSON.stringify({args: process.argv.slice(2), input}));\n"
        f"  process.stderr.write('fixture stderr'); process.exitCode = {exit_code};\n"
        "});\n", encoding="utf-8",
    )
    args = ["literal & text", "%PATH%", "!data!", 'quotes " and spaces', "trailing\\", "кириллица"]
    paths = make_paths(tmp_path)
    write_private_vault(paths, "SOURCE=test-only-token\n")
    # Existing v2 contracts containing npx.CMD also work without regeneration.
    executable, launcher_args = registration_command(paths, sample_item() | {"args": args}, command)
    assert "test-only-token" not in Path(launcher_args[2]).read_text(encoding="utf-8")
    payload = b'{"jsonrpc":"2.0"}\n{"id":2}\r\n'
    # Binary pipes model the MCP client without Python text-mode CRLF conversion.
    completed = subprocess.run([executable, *launcher_args], input=payload, capture_output=True)
    assert completed.returncode == exit_code, completed.stderr
    assert completed.stderr == b"fixture stderr"
    assert json.loads(completed.stdout) == {
        "args": (["npx"] if modern else []) + args, "input": payload.decode("ascii"),
    }


@pytest.mark.skipif(sys.platform != "win32", reason="Requires native Windows and Node.js")
def test_native_windows_real_npx_cli_launches_without_network(tmp_path):
    npx = shutil.which("npx.cmd")
    assert npx, "Windows MCP CI requires setup-node with npm"
    paths = make_paths(tmp_path)
    command, args = registration_command(paths, {
        "id": "npx-version", "args": ["--version"], "environment": {}, "required_environment": [],
    }, Path(npx))
    completed = subprocess.run([command, *args], capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().split(".")[0].isdigit(), completed.stdout
