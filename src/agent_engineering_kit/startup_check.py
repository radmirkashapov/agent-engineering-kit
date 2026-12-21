"""Автоматическое повторное использование проверенного состояния без изменения CLI."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from dataclasses import asdict
from pathlib import Path

from .errors import AgentKitError
from .fingerprints import add_path
from .io import load_yaml
from .managed_paths import managed_directory
from .mcp_credentials import McpCredentialStore
from .process import run_command

MAX_AGE = 300


def _git_directory(root):
    path = root / ".git"
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        if value.startswith("gitdir:"):
            path = (root / value[7:].strip()).resolve()
    return path


def _git_inputs(digest, root, *, working=True):
    git = _git_directory(root)
    for name in (("index", "HEAD") if working else ()) + ("config", "config.worktree", "commondir"):
        add_path(digest, git / name)
    if (git / "commondir").is_file():
        common = (git / (git / "commondir").read_text().strip()).resolve()
        add_path(digest, common / "config")


def _environment_names(value):
    names = set()
    if isinstance(value, dict):
        if isinstance(value.get("required_environment"), list):
            names.update(value["required_environment"])
        if isinstance(value.get("endpoint_environment"), str):
            names.add(value["endpoint_environment"])
        if isinstance(value.get("api_key_env"), str):
            names.add(value["api_key_env"])
        for item in value.values():
            names.update(_environment_names(item))
    elif isinstance(value, list):
        for item in value:
            names.update(_environment_names(item))
    elif isinstance(value, str) and value.startswith("env:"):
        names.add(value[4:])
    return names


class StartupCheck:
    def __init__(self, repository, paths, project, options):
        self.repository, self.paths, self.project = repository, paths, project
        self.options = options
        key = json.dumps([str(repository.resolve()), str(paths.data.resolve()),
                          str(project.root.resolve()) if project else None, options], sort_keys=True)
        self.name = "startup-check-" + hashlib.sha256(key.encode()).hexdigest()[:20] + ".json"

    def inputs(self, revision):
        digest = hashlib.sha256(str((revision, sys.executable, sys.version_info[:3], self.options)).encode())
        listing = run_command(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=self.repository, encoding="utf-8")
        if not listing.ok:
            raise ValueError("Kit checkout недоступен")
        for name in sorted(set(listing.stdout.split("\0")) - {""}):
            add_path(digest, self.repository / name)
        _git_inputs(digest, self.repository)
        add_path(digest, Path(__file__).parent)
        sources = list(self.repository.glob("*.env")) + [self.repository / ".env"]
        roots = [self.paths.overrides / "global"]
        if self.project:
            roots.append(self.paths.overrides / "projects" / self.project.identifier)
            digest.update(json.dumps(self.project.manifest, sort_keys=True).encode())
            add_path(digest, self.project.manifest_path)
            add_path(digest, self.paths.projects / self.project.identifier / "bindings.yaml")
            for name in self.project.manifest.get("conventions", []):
                if isinstance(name, str):
                    add_path(digest, self.project.root / name)
            from .bindings import repository_paths
            for root in repository_paths(self.project, self.paths).values():
                digest.update(str(root.resolve()).encode())
                _git_inputs(digest, root, working=False)
                for name in ("sonar-project.properties", ".sonarcloud.properties"):
                    add_path(digest, root / name)
                digest.update(str(next(root.rglob("package.json"), None) is not None).encode())
        names = {"PATH", "PATHEXT", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PYTHONPATH", "PYTHONHOME",
                 "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE"}
        names.update(_environment_names(load_yaml(self.repository / "mcp/registry.yaml")))
        if (self.repository / "models/corporate.yaml").is_file():
            names.update(_environment_names(load_yaml(self.repository / "models/corporate.yaml")))
        for root in roots:
            add_path(digest, root, follow=True)
            for path in root.rglob("*.yaml"):
                names.update(_environment_names(load_yaml(path)))
        names.update(name for name in os.environ if name.startswith(("AGENT_KIT_", "KIT_", "UV_", "PIP_", "CLINE_", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_")))
        # Значения входят только в digest, не в сохранённый документ.
        digest.update(json.dumps({name: os.environ.get(name) for name in sorted(names)}, sort_keys=True).encode())
        for path in sources:
            add_path(digest, path)
        if self.paths.secrets.is_dir():
            for path in sorted(self.paths.secrets.rglob("*")):
                if path.is_file() and path.suffix != ".json":
                    add_path(digest, path)
        add_path(digest, Path.home() / ".agent-kit/skills.env")
        return digest.hexdigest()

    def _outputs(self, report):
        digest = hashlib.sha256()
        targets = {Path(path) for path in report["clients"]}
        for name in ("client-mcp-registrations.json", "client-models.json", "managed-skill-exposures.json",
                     "opencode-managed-instructions.json", "agent-kit-status.json", "docker-mcp-toolkit.json"):
            path = self.paths.state / name
            add_path(digest, path)
            if name == "client-mcp-registrations.json" and path.is_file():
                for row in json.loads(path.read_text(encoding="utf-8")).get("registrations", []):
                    if row.get("path"):
                        targets.add(Path(row["path"]))
        # Модели могут публиковаться отдельно от native MCP.
        from .clients import _codex_config_path, _opencode_config_path, _cline_mcp_config_path
        from .client_models import _cline_paths
        targets.update((_codex_config_path(Path.home()), _opencode_config_path(Path.home()), _cline_mcp_config_path(Path.home()), *_cline_paths(Path.home())))
        targets.add(self.paths.installations / "clients")
        targets.add(self.paths.state / "components")
        if self.project:
            targets.add(self.paths.projects / self.project.identifier / "skills-repository")
        for path in sorted(targets):
            add_path(digest, path, follow=True)
        # Обнаруживаем изменения библиотек/venv без запуска каждого --version.
        for kind in ("security", "mcp", "skills"):
            add_path(digest, self.paths.installations / kind, metadata=True)
            for path in (self.paths.installations / kind).glob("*/bin/*"):
                add_path(digest, path, follow=True)
        if self.paths.secrets.is_dir():
            for path in sorted(self.paths.secrets.iterdir()):
                if not path.name.startswith("startup-check-"):
                    add_path(digest, path)
        enabled = {row["id"] for row in report.get("mcp", []) if row.get("enabled")}
        images = set()
        commands = {"git", "uv", "uvx", "go", "node", "npm", "npx", "docker", "claude", "opencode", "code", "cline"}
        if enabled:
            from .mcp_manager import McpManager
            for item in McpManager(self.repository, self.paths).available(self.project):
                if item["id"] in enabled:
                    commands.add(item["command"])
                    if image := item["installation"].get("image"):
                        images.add(image)
        for command in sorted(commands):
            executable = shutil.which(command)
            digest.update(str((command, executable)).encode())
            if executable:
                add_path(digest, Path(executable), metadata=True, follow=True)
        for image in sorted(images):
            docker = shutil.which("docker")
            if not docker:
                digest.update(b"docker-missing")
            else:
                result = run_command([docker, "image", "inspect", image, "--format", "{{.Id}}"])
                digest.update(str((result.returncode, result.stdout)).encode())
        return digest.hexdigest()

    def _remote_current(self, report):
        if not self.project or not self.project.skills_repository:
            return True
        from .project_skills import ProjectSkillRepositoryManager
        manager = ProjectSkillRepositoryManager(self.repository, self.paths, self.project)
        source = manager.source()
        branch = manager.requested_branch()
        url = source.url
        if not Path(url).is_absolute() and ":" not in url.split("/", 1)[0]:
            url = str((self.project.root / url).resolve())
        result = manager._run_git(["ls-remote", "--heads", "--", url, "refs/heads/" + branch])
        active = (report.get("project_skills") or {}).get("active_revision")
        return result.ok and bool(active) and result.stdout.split()[:1] == [active]

    def load(self, revision):
        try:
            with managed_directory(self.paths.data, self.paths.secrets, create=True, private=True) as directory:
                with directory.read(self.name) as stream:
                    value = json.load(stream) if stream else {}
            if value.get("version") != 1 or not 0 <= time.time() - value["checked_at"] < MAX_AGE:
                return None
            if self.inputs(revision) != value["inputs"] or self._outputs(value["report"]) != value["outputs"]:
                return None
            if not self._remote_current(value["report"]):
                return None
            from .resync import ResyncReport
            report = ResyncReport(**value["report"])
            if report.warnings:
                return None
            return report
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, AgentKitError):
            return None

    def save(self, report, before):
        if report.warnings or not before:
            return
        try:
            inputs = self.inputs(report.revision)
            if inputs != before or not self._remote_current(asdict(report)):
                return
            document = {"version": 1, "checked_at": time.time(), "inputs": inputs,
                        "outputs": self._outputs(asdict(report)), "report": asdict(report)}
            with managed_directory(self.paths.data, self.paths.secrets, create=True, private=True) as directory:
                McpCredentialStore._atomic_write(directory.path / self.name, json.dumps(document, ensure_ascii=False), directory)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, AgentKitError):
            pass  # Оптимизация не должна мешать обычной синхронизации.
