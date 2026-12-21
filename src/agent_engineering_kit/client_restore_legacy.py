"""Снятие распознаваемых публикаций старого Kit, у которого ещё не было baseline."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from .errors import AgentKitError
from .io import atomic_write


def restore_legacy_clients(repository, paths, report, *, journal, home=None):
    from .clients import (_cline_mcp_config_path, _cline_root, _codex_config_path,
                          _opencode_config_path, _strip_codex_managed_mcp)
    from .client_restore import _json, _snapshot
    from .client_models import _cline_paths

    home = home or Path.home()
    codex = _codex_config_path(home).parent
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude").expanduser()
    claude_json = claude / ".claude.json" if os.environ.get("CLAUDE_CONFIG_DIR") else home / ".claude.json"
    owned_clients = paths.installations / "clients"

    def owned(value):
        try:
            return Path(value).is_relative_to(owned_clients)
        except (TypeError, ValueError):
            return False

    def write(path, before, after):
        if before == after:
            return
        backup(path)
        if after.strip():
            atomic_write(path, after)
        else:
            path.unlink()
        report.restored.append(str(path))

    def backup(path):
        recovery = journal.document.setdefault("legacy_recovery", {})
        if str(path) not in recovery:
            recovery[str(path)] = _snapshot(path)
            journal.save()

    # Удаляем только зарезервированные блоки; пользовательский текст сохраняется.
    for path in (codex / "AGENTS.md", codex / "AGENTS.override.md", claude / "CLAUDE.md",
                 home / ".config/opencode/AGENTS.md", _cline_root(home) / "rules/agent-engineering-kit.md"):
        if str(path) in report.conflicts:
            continue
        if not path.is_file() or path.is_symlink():
            continue
        try:
            before = path.read_text(encoding="utf-8")
            after = re.sub(r"<!-- agent-engineering-kit:start -->[\s\S]*?<!-- agent-engineering-kit:end -->\n?", "", before)
            write(path, before, after)
        except (OSError, UnicodeError):
            report.conflicts.append(str(path))

    config = _codex_config_path(home)
    if str(config) not in report.conflicts and config.is_file() and not config.is_symlink():
        try:
            before = config.read_text(encoding="utf-8")
            after = re.sub(r"(?m)^# agent-kit:model-provider:[^\r\n]+:start\r?\n[\s\S]*?^# agent-kit:model-provider:[^\r\n]+:end\r?\n?", "", before)
            if "# agent-engineering-kit:mcp:start" in after or re.search(r"(?m)^\[mcp_servers\.agent-kit-", after):
                after = _strip_codex_managed_mcp(after)
                if after:
                    after += "\n"
            write(config, before, after)
        except (OSError, UnicodeError):
            report.conflicts.append(str(config))

    model_state = {}
    metadata = paths.state / "client-models.json"
    if metadata.is_file():
        try:
            model_state = json.loads(metadata.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            report.warnings.append("Не удалось прочитать прежние метаданные моделей; неизвестные providers сохранены")
    provider_path, models_path = _cline_paths(home)
    json_targets = [(_opencode_config_path(home), "opencode"), (claude_json, "claude-code"),
                    (_cline_mcp_config_path(home), "cline-mcp"), (provider_path, "cline"), (models_path, "cline")]
    for path, client in json_targets:
        if str(path) in report.conflicts:
            continue
        if not path.is_file() or path.is_symlink():
            continue
        try:
            original = path.read_text(encoding="utf-8")
            document = _json(original.encode("utf-8"))
            if not isinstance(document, dict):
                raise AgentKitError("Некорректный клиентский JSON")
            before = json.dumps(document, sort_keys=True)
            maps = [document.get("mcpServers"), document.get("mcp")]
            if isinstance(document.get("mcp"), dict):
                maps.append(document["mcp"].get("servers"))
            for entries in maps:
                if isinstance(entries, dict):
                    for key in list(entries):
                        if key.startswith("agent-kit-"):
                            del entries[key]
            if client == "opencode":
                instructions = document.get("instructions")
                if isinstance(instructions, list):
                    document["instructions"] = [value for value in instructions
                                                if value != str(repository / "AI.md") and not owned(value)]
                    if not document["instructions"]:
                        del document["instructions"]
                skills = document.get("skills")
                folders = skills.get("paths") if isinstance(skills, dict) else skills
                if isinstance(folders, list):
                    remaining = [value for value in folders if not owned(value)]
                    if isinstance(skills, dict):
                        skills["paths"] = remaining
                    else:
                        document["skills"] = remaining
            if client in {"opencode", "cline"}:
                identifiers = set(model_state.get(client, []))
                for key in ("provider", "providers"):
                    providers = document.get(key)
                    if isinstance(providers, dict):
                        for identifier, provider in list(providers.items()):
                            if identifier in identifiers or isinstance(provider, dict) and provider.get("_agent_kit_managed") is True:
                                del providers[identifier]
            if json.dumps(document, sort_keys=True) != before:
                write(path, original, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
        except (OSError, ValueError, UnicodeError, AgentKitError):
            report.conflicts.append(str(path))

    exposures = set()
    metadata = paths.state / "managed-skill-exposures.json"
    snapshots = [metadata, *(owned_clients / "projects").glob("*/exposures.json")]
    for metadata in snapshots:
        if metadata.is_file():
            try:
                exposures.update(json.loads(metadata.read_text(encoding="utf-8")).get("paths", []))
            except (OSError, ValueError, UnicodeError):
                report.warnings.append("Не удалось прочитать прежний список публикаций skills")
    for root in (home / ".agents/skills", claude / "skills"):
        if root.is_dir():
            exposures.update(str(path) for path in root.iterdir())
    for name in sorted(exposures):
        path = Path(name)
        if str(path) in report.conflicts:
            continue
        try:
            if path.is_symlink() and path.resolve().is_relative_to(paths.installations.resolve()):
                backup(path)
                path.unlink()
            elif path.is_dir() and (path / ".agent-kit-managed.json").is_file():
                marker = json.loads((path / ".agent-kit-managed.json").read_text(encoding="utf-8"))
                if not owned(marker.get("source")):
                    continue
                backup(path)
                shutil.rmtree(path)
            else:
                continue
            report.restored.append(str(path))
        except (OSError, ValueError, UnicodeError):
            report.conflicts.append(str(path))
