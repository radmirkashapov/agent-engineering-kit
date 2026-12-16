"""Тонкие клиентские адаптеры, создаваемые только в локальной среде."""

from __future__ import annotations

import shutil
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .access import resolve_access
from .instructions import (
    DISABLED_INSTRUCTIONS, build_instruction_policy, instruction_directory, render_instructions,
)
from .catalog import resolve_desired
from .component_state import Lifecycle, read_state
from .errors import AgentKitError
from .definitions import is_english_text, validate_skill_directory
from .external_skills import ExternalSkillManager
from .harness import load_harness_clients
from .io import atomic_write, load_json, load_yaml, markdown_frontmatter
from .paths import KitPaths, ensure_runtime
from .overrides import apply_local_overrides
from .process import run_command
from .opencode_config import config_major
from .projects import LogicalProject
from .project_skills import ProjectSkillRepositoryManager, redact_url
from .result import ValidationResult

try:  # Python 3.11+ provides TOML parsing in the standard library.
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - exercised on Python 3.10 only.
    import tomli as tomllib


CLIENTS = ("codex", "claude-code", "claude-desktop", "opencode", "cline")


def _opencode_config_path(home: Path) -> Path:
    """Выбрать единственный глобальный config OpenCode без project-level записи."""
    json_path = home / ".config" / "opencode" / "opencode.json"
    jsonc_path = home / ".config" / "opencode" / "opencode.jsonc"
    return jsonc_path if jsonc_path.is_file() else json_path


def _cline_root(home: Path, environment: dict[str, str] | None = None) -> Path:
    """Resolve Cline's global root with its documented CLINE_DIR override."""
    configured = (environment or os.environ).get("CLINE_DIR")
    return Path(configured).expanduser() if configured else home / ".cline"


def _cline_mcp_config_path(home: Path, environment: dict[str, str] | None = None) -> Path:
    """Resolve Cline's documented global MCP config, including path overrides."""
    variables = environment or os.environ
    configured = variables.get("CLINE_MCP_SETTINGS_PATH")
    if configured:
        return Path(configured).expanduser()
    data_root = Path(variables["CLINE_DATA_DIR"]).expanduser() if variables.get("CLINE_DATA_DIR") else _cline_root(home, variables) / "data"
    return data_root / "settings" / "cline_mcp_settings.json"


def _codex_config_path(home: Path, environment: dict[str, str] | None = None) -> Path:
    """Resolve Codex home without embedding Unix or Windows-specific user paths."""
    configured = (environment or os.environ).get("CODEX_HOME")
    return (Path(configured).expanduser() if configured else home / ".codex") / "config.toml"


def _load_json_object(path: Path, *, label: str, default: dict) -> dict:
    if not path.is_file():
        return dict(default)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise AgentKitError(f"Некорректный JSON {label}: {path}") from error
    if not isinstance(document, dict):
        raise AgentKitError(f"{label} должен быть object: {path}")
    return document


def _load_opencode_config(path: Path) -> dict:
    if not path.is_file():
        return {"$schema": "https://opencode.ai/config.json"}
    try:
        raw = path.read_text(encoding="utf-8")
        # Поддерживаем JSONC, сохраняя семантику пользовательских полей при merge.
        cleaned = re.sub(r"(?m)^\s*//[^\n]*|/\*[\s\S]*?\*/", "", raw)
        cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
        document = json.loads(cleaned)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise AgentKitError(f"Некорректный JSON OpenCode: {path}") from error
    if not isinstance(document, dict):
        raise AgentKitError(f"OpenCode config должен быть object: {path}")
    return document


def _write_mcp_config(path: Path, content: str) -> None:
    try:
        atomic_write(path, content)
    except (OSError, UnicodeError) as error:
        raise AgentKitError(f"Не удалось записать MCP config: {path}") from error


def _sync_opencode_mcp(
    paths: KitPaths,
    desired: dict[str, dict],
    manager,
    endpoint_values: dict[str, str],
    *,
    home: Path | None = None,
) -> tuple[str, bool, str]:
    """Слить только managed `agent-kit-*` entries с глобальным OpenCode config."""
    from .mcp_endpoint import resolved_endpoint
    from .mcp_launcher import registration_command

    config_path = _opencode_config_path(home or Path.home())
    document = _load_opencode_config(config_path)
    major = config_major(document)
    previous = json.dumps(document, ensure_ascii=False, sort_keys=True)
    mcp = document.setdefault("mcp", {})
    if not isinstance(mcp, dict):
        raise AgentKitError(f"OpenCode mcp должен быть object: {config_path}")
    nested = mcp.get("servers", {})
    # A user may have a server literally named "servers" in the flat V1 map.
    envelope = isinstance(nested, dict) and not isinstance(nested.get("type"), str)
    if major == 2 and not envelope:
        raise AgentKitError(f"OpenCode mcp.servers занят пользовательским сервером V1: {config_path}")
    servers = mcp.setdefault("servers", {}) if major == 2 else mcp
    if not isinstance(servers, dict):
        raise AgentKitError(f"OpenCode mcp.servers должен быть object: {config_path}")
    other = mcp if major == 2 else nested if envelope else {}
    for name in list(other):
        if name.startswith("agent-kit-"):
            del other[name]
    if major == 1 and envelope and "servers" in mcp and not nested:
        del mcp["servers"]
    expected_names = {str(item.get("registration_name", f"agent-kit-{identifier}")) for identifier, item in desired.items()}
    for name in list(servers):
        if isinstance(name, str) and name.startswith("agent-kit-") and name not in expected_names:
            del servers[name]
    for identifier, item in desired.items():
        name = str(item.get("registration_name", f"agent-kit-{identifier}"))
        installation = item["installation"]
        if installation["type"] == "remote":
            entry = {"type": "remote", "url": resolved_endpoint(item, endpoint_values)}
            if scopes := installation.get("oauth_scopes"):
                entry["oauth"] = {"scope": " ".join(scopes)}
        else:
            binary = manager.executable(item)
            if binary is None:
                continue
            command, args = (
                registration_command(paths, item, binary)
                if item.get("environment") or item.get("required_environment")
                else (str(binary), list(item.get("args", [])))
            )
            entry = {"type": "local", "command": [command, *args]}
        if timeout := item.get("client_timeout"):
            entry["timeout"] = ((max(timeout.values()) if isinstance(timeout, dict) else timeout) if major == 1
                                else timeout if isinstance(timeout, dict) else {"catalog": timeout, "execution": timeout})
        if major == 2 and item.get("direct_tool_exposure"):
            entry["codemode"] = False
        # Пользовательские поля чужих MCP не читаются и не меняются; managed
        # server целиком принадлежит Kit и атомарно приводится к desired state.
        servers[name] = entry
    changed = previous != json.dumps(document, ensure_ascii=False, sort_keys=True) or not config_path.is_file()
    if changed:
        _write_mcp_config(config_path, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    return "SYNCED", changed, str(config_path)


def _managed_mcp_command(paths: KitPaths, item: dict, manager) -> tuple[str, list[str]] | None:
    """Build a secret-free stdio registration; credentials stay in the Kit launcher."""
    from .mcp_launcher import registration_command

    binary = manager.executable(item)
    if binary is None:
        return None
    if item.get("environment") or item.get("required_environment"):
        return registration_command(paths, item, binary)
    return str(binary), list(item.get("args", []))


def _sync_cline_mcp(
    paths: KitPaths,
    desired: dict[str, dict],
    manager,
    endpoint_values: dict[str, str],
    *,
    home: Path | None = None,
    environment: dict[str, str] | None = None,
) -> tuple[str, bool, str]:
    """Merge only the `agent-kit-*` namespace into Cline's global MCP document."""
    from .mcp_endpoint import resolved_endpoint

    config_path = _cline_mcp_config_path(home or Path.home(), environment)
    document = _load_json_object(config_path, label="Cline MCP config", default={"mcpServers": {}})
    servers = document.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise AgentKitError(f"Cline mcpServers должен быть object: {config_path}")
    previous = json.dumps(servers, ensure_ascii=False, sort_keys=True)
    expected_names = {str(item.get("registration_name", f"agent-kit-{identifier}")) for identifier, item in desired.items()}
    for name in list(servers):
        if isinstance(name, str) and name.startswith("agent-kit-") and name not in expected_names:
            del servers[name]
    for identifier, item in desired.items():
        name = str(item.get("registration_name", f"agent-kit-{identifier}"))
        if item["installation"]["type"] == "remote":
            entry = {"type": "streamableHttp", "url": resolved_endpoint(item, endpoint_values)}
        else:
            command = _managed_mcp_command(paths, item, manager)
            if command is None:
                continue
            binary, args = command
            entry = {"command": binary, "args": args}
        # Cline's own UI owns approvals; Kit never auto-approves MCP tool calls.
        entry.update({"disabled": False, "autoApprove": []})
        servers[name] = entry
    changed = previous != json.dumps(servers, ensure_ascii=False, sort_keys=True) or not config_path.is_file()
    if changed:
        _write_mcp_config(config_path, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    return "SYNCED", changed, str(config_path)


_CODEX_MCP_START = "# agent-engineering-kit:mcp:start"
_CODEX_MCP_END = "# agent-engineering-kit:mcp:end"
_CODEX_MANAGED_TABLE = re.compile(r"^\s*\[mcp_servers\.agent-kit-[^\]]+\]\s*(?:#.*)?$")


def _strip_codex_managed_mcp(text: str) -> str:
    """Remove only Kit-owned tables, including registrations created by older CLI sync."""
    start_count = text.count(_CODEX_MCP_START)
    end_count = text.count(_CODEX_MCP_END)
    if start_count != end_count or start_count > 1:
        raise AgentKitError("Некорректный managed MCP block Codex; исправьте marker-блок вручную")
    if start_count:
        before, remainder = text.split(_CODEX_MCP_START, 1)
        _, after = remainder.split(_CODEX_MCP_END, 1)
        text = before.rstrip() + "\n" + after.lstrip()

    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    index = 0
    while index < len(lines):
        if not _CODEX_MANAGED_TABLE.match(lines[index]):
            kept.append(lines[index])
            index += 1
            continue
        # A TOML table continues until the next table header. `agent-kit-*` is
        # a reserved namespace, so old CLI registrations can be migrated safely.
        index += 1
        while index < len(lines) and not lines[index].lstrip().startswith("["):
            index += 1
    return "".join(kept).rstrip()


def _sync_codex_mcp(
    paths: KitPaths,
    desired: dict[str, dict],
    manager,
    endpoint_values: dict[str, str],
    *,
    home: Path | None = None,
    environment: dict[str, str] | None = None,
) -> tuple[str, bool, str]:
    """Append a reversible managed MCP block while preserving the user's TOML."""
    from .mcp_endpoint import resolved_endpoint

    config_path = _codex_config_path(home or Path.home(), environment)
    try:
        original = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""
        if original.strip():
            tomllib.loads(original)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise AgentKitError(f"Некорректный TOML Codex: {config_path}") from error

    sections: list[str] = []
    for identifier, item in sorted(desired.items()):
        name = str(item.get("registration_name", f"agent-kit-{identifier}"))
        lines = [f"[mcp_servers.{name}]"]
        if item["installation"]["type"] == "remote":
            lines.append(f"url = {json.dumps(resolved_endpoint(item, endpoint_values), ensure_ascii=False)}")
            if scopes := item["installation"].get("oauth_scopes"):
                lines.append(f"scopes = {json.dumps(scopes, ensure_ascii=False)}")
        else:
            command = _managed_mcp_command(paths, item, manager)
            if command is None:
                continue
            binary, args = command
            lines.append(f"command = {json.dumps(binary, ensure_ascii=False)}")
            lines.append(f"args = {json.dumps(args, ensure_ascii=False)}")
        timeout = item.get("client_timeout", {}).get("startup")
        if isinstance(timeout, int) and timeout > 0:
            lines.append(f"startup_timeout_ms = {timeout}")
        lines.append("enabled = true")
        sections.append("\n".join(lines))

    base = _strip_codex_managed_mcp(original)
    block = "\n".join([_CODEX_MCP_START, *sections, _CODEX_MCP_END])
    candidate = (base + "\n\n" if base else "") + block + "\n"
    try:
        tomllib.loads(candidate)
    except tomllib.TOMLDecodeError as error:
        raise AgentKitError(f"Не удалось безопасно объединить MCP с Codex config: {config_path}") from error
    changed = candidate != original
    if changed:
        _write_mcp_config(config_path, candidate)
    return "SYNCED", changed, str(config_path)


def _sync_opencode_instructions(
    repository: Path,
    paths: KitPaths,
    *,
    home: Path,
    agent_kit_enabled: bool,
) -> Path:
    """Подключить полный effective-снимок через поле OpenCode instructions."""
    config_path = _opencode_config_path(home)
    document = _load_opencode_config(config_path)
    configured = document.get("instructions", [])
    if not isinstance(configured, list) or not all(isinstance(item, str) for item in configured):
        raise AgentKitError(f"OpenCode instructions должен быть массивом строк: {config_path}")
    managed_path = str((instruction_directory(paths) / 'effective-instructions.md').resolve())
    state_path = paths.state / "opencode-managed-instructions.json"
    owned: set[str] = set()
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            candidates = state.get("paths", [])
            if isinstance(candidates, list) and all(isinstance(item, str) for item in candidates):
                owned = set(candidates)
        except (OSError, json.JSONDecodeError):
            pass
    updated = list(configured)
    # Migrate only paths owned by Kit; never remove a user's canonical import.
    for stale in owned - {managed_path}:
        updated = [item for item in updated if item != stale]
    owned.intersection_update({managed_path})
    if agent_kit_enabled:
        if managed_path not in updated:
            updated.append(managed_path)
            owned.add(managed_path)
    elif managed_path in owned:
        updated = [item for item in updated if item != managed_path]
        owned.discard(managed_path)
    changed = updated != configured or not config_path.is_file()
    if changed:
        atomic_write(config_path, json.dumps({**document, "instructions": updated}, ensure_ascii=False, indent=2) + "\n")
    atomic_write(state_path, json.dumps({"version": 1, "paths": sorted(owned)}, ensure_ascii=False, indent=2) + "\n")
    return config_path


_CLINE_RULE_START = "<!-- agent-engineering-kit:start -->"
_CLINE_RULE_END = "<!-- agent-engineering-kit:end -->"


def _sync_cline_rule(
    repository: Path,
    paths: KitPaths,
    *,
    home: Path,
    agent_kit_enabled: bool,
    instructions: str = '',
) -> Path:
    """Publish one namespaced native Cline rule without touching user rules."""
    target = _cline_root(home) / "rules" / "agent-engineering-kit.md"
    existing = target.read_text(encoding="utf-8") if target.is_file() else ""
    managed = _CLINE_RULE_START in existing and _CLINE_RULE_END in existing
    if existing.strip() and not managed:
        raise AgentKitError(f"Cline rule collision с пользовательским файлом: {target}")
    if agent_kit_enabled:
        content = (
            f"{_CLINE_RULE_START}\n"
            "# Agent Engineering Kit\n\n"
            "До анализа задачи, ответа, tool call или изменения файла обязательно выполни `agent-kit resync` без `--no-update` "
            "и продолжай только после успешного завершения. При ошибке preflight не обходи её и не используй `--no-update`, "
            "если пользователь не попросил этого явно; не копируй global rules в project.\n"
            "Если Cline создаёт commit, выполняй только `agent-kit git commit --client cline -m \"<message>\"`; "
            "не вызывай прямой `git commit`.\n\n"
            f"{instructions}\n"
            f"{_CLINE_RULE_END}\n"
        )
        atomic_write(target, content)
    elif managed:
        target.unlink()
    return target


@dataclass(frozen=True)
class EffectiveSkillSource:
    identifier: str
    path: Path
    source: str
    revision: str | None
    priority: int
    source_url: str | None = None
    catalog_id: str | None = None
    shadowed: tuple[EffectiveSkillSource, ...] = ()
    enabled: bool = True
    access_reason: str = "allowed:catalog"

    def as_dict(self) -> dict:
        return {
            "path": str(self.path), "source": self.source, "revision": self.revision,
            "priority": self.priority, "source_url": redact_url(self.source_url), "catalog_id": self.catalog_id,
            "enabled": self.enabled, "access_reason": self.access_reason,
            "shadowed": [item.as_dict() for item in sorted(self.shadowed, key=lambda item: item.priority)],
        }


def _merge_skill_source(target: dict[str, EffectiveSkillSource], candidate: EffectiveSkillSource) -> None:
    current = target.get(candidate.identifier)
    if current is None:
        target[candidate.identifier] = candidate
    elif candidate.priority >= current.priority:
        target[candidate.identifier] = replace(candidate, shadowed=(*current.shadowed, replace(current, shadowed=())))
    else:
        target[candidate.identifier] = replace(current, shadowed=(*current.shadowed, candidate))


def effective_skill_sources(
    repository: Path,
    paths: KitPaths,
    project: LogicalProject | None = None,
    project_id: str | None = None,
    *,
    include_disabled: bool = False,
) -> dict[str, EffectiveSkillSource]:
    """Разрешить все skill layers единым precedence/override/ACL pipeline."""
    project_id = project.identifier if project is not None else project_id
    sources: dict[str, EffectiveSkillSource] = {}
    for document in sorted((repository / "skills/first-party").glob("*/SKILL.md")):
        metadata = markdown_frontmatter(document)
        identifier = metadata.get("name") or metadata.get("id") or document.parent.name
        _merge_skill_source(sources, EffectiveSkillSource(identifier, document.parent, "built-in", None, 10))

    catalog = [item for item, _ in resolve_desired(repository, "skills")]
    catalog_urls = {item["id"]: item.get("source", {}).get("repository") for item in catalog}
    effective_catalog = apply_local_overrides(catalog, paths.overrides, "skills", project_id)
    access = resolve_access({item["id"] for item in catalog}, paths.overrides, "skills", project_id, repository=repository)
    manager = ExternalSkillManager(repository, paths, project_id=project_id)
    local_packages = []
    for item in effective_catalog:
        identifier = item["id"]
        if not access[identifier].enabled:
            continue
        if item.get("path"):
            local_packages.append(item)
        active = manager.active_path(identifier)
        if active:
            state = read_state(paths, "skills", identifier)
            revision = state.get("revision") if state.get("status") == Lifecycle.ACTIVE.value else state.get("active_revision")
            for document in sorted((active / "skills").glob("*/SKILL.md")):
                # Замена пакета отключает его capability directories, кроме
                # одноимённого источника, сохраняемого как shadowed provenance.
                if item.get("path") and document.parent.name != identifier:
                    continue
                _merge_skill_source(sources, EffectiveSkillSource(
                    document.parent.name, document.parent, "external-catalog", revision, 20,
                    catalog_urls[identifier], catalog_id=identifier,
                ))

    if project is not None:
        project_manager = ProjectSkillRepositoryManager(repository, paths, project)
        active_skills = project_manager.active_skills()
        if active_skills:
            # status.json описывает последнюю попытку и может содержать URL
            # отклонённого источника; provenance принадлежит только active.json.
            active = load_json(project_manager.root / "active.json")
            revision = active.get("active_revision")
            if (not isinstance(revision, str) or not isinstance(active.get("source_url"), str)
                    or active.get("project_id") != project.identifier or active.get("state") != "ACTIVE"
                    or active.get("resolved_revision") != revision or active.get("skills") != list(active_skills)
                    or any(path != project_manager.root / "revisions" / revision / "skills" / identifier
                           for identifier, path in active_skills.items())):
                raise AgentKitError("active pointer project-skills изменился во время публикации; повторите sync")
            for identifier, path in active_skills.items():
                _merge_skill_source(sources, EffectiveSkillSource(
                    identifier, path, "project-skills", revision, 30, active["source_url"],
                ))

    # Overrides выбирают целый каталог после всех переносимых источников.
    items = [{"id": identifier, "path": str(source.path)} for identifier, source in sources.items()]
    effective = apply_local_overrides(items, paths.overrides, "skills", project_id)
    enabled = {item["id"] for item in [*effective, *local_packages]}
    for item in [*effective, *local_packages]:
        identifier = item["id"]
        if not item.get("path"):
            raise AgentKitError(f"Некорректный local skill override: {identifier} требует path")
        path = Path(item["path"])
        current = sources.get(identifier)
        if current is not None and path == current.path and current.source != "built-in":
            continue
        validation = validate_skill_directory(path, repository / "schemas/skill.schema.json", identifier,
                                              f"effective skill {identifier!r}")
        if not validation.ok:
            errors = "; ".join(item.message for item in validation.diagnostics if item.severity == "ERROR")
            raise AgentKitError(f"Некорректный local skill override: {errors}")
        if current is not None and path == current.path:
            continue
        _merge_skill_source(sources, EffectiveSkillSource(
            identifier, path, "local-override", None, 40, catalog_id=current.catalog_id if current else None,
        ))
    # Capability directories внешнего пакета наследуют доступ к catalog ID.
    for identifier, current in list(sources.items()):
        roots = [paths.overrides / 'global']
        if project_id:
            roots.append(paths.overrides / 'projects' / project_id)
        preference = None
        preferred_catalog = None
        for root in roots:
            path = root / 'skill-sources' / f'{identifier}.yaml'
            if path.is_file():
                selection = load_yaml(path)
                preference = selection.get('source')
                preferred_catalog = selection.get('catalog_id')
        if preference:
            candidates = [current, *current.shadowed]
            matches = [item for item in candidates if item.source == preference and (not preferred_catalog or item.catalog_id == preferred_catalog)]
            if len(matches) > 1:
                raise AgentKitError(f'Для skill {identifier} уточните --catalog-id внешнего пакета')
            chosen = matches[0] if matches else None
            if chosen is None:
                raise AgentKitError(f'Источник {preference} недоступен для skill {identifier}')
            sources[identifier] = replace(chosen, shadowed=tuple(replace(item, shadowed=()) for item in candidates if item is not chosen))
    access = resolve_access({source.catalog_id or identifier for identifier, source in sources.items()},
                            paths.overrides, "skills", project_id, repository=repository)
    resolved: dict[str, EffectiveSkillSource] = {}
    for identifier, source in sources.items():
        decision = access[source.catalog_id or identifier]
        override_enabled = identifier in enabled
        resolved[identifier] = replace(
            source,
            enabled=override_enabled and decision.enabled,
            access_reason=decision.reason if override_enabled else "disabled:override",
        )
    return resolved if include_disabled else {
        identifier: source for identifier, source in resolved.items() if source.enabled
    }


def effective_skill_inventory(
    repository: Path, paths: KitPaths, project: LogicalProject | None = None,
) -> list[dict]:
    """Вернуть CLI-инвентарь из того же resolver, который публикует clients."""
    project_id = project.identifier if project else None
    rows = {
        item["id"]: item
        for item in ExternalSkillManager(repository, paths, project_id=project_id).list()
    }
    for identifier, source in effective_skill_sources(
        repository, paths, project, project_id, include_disabled=True,
    ).items():
        metadata = markdown_frontmatter(source.path / "SKILL.md")
        rows[identifier] = {
            **metadata,
            "id": identifier,
            **source.as_dict(),
            "status": Lifecycle.ACTIVE.value if source.enabled else "DISABLED",
        }
    return [rows[identifier] for identifier in sorted(rows)]


def project_skill_status_report(
    repository: Path, paths: KitPaths, project: LogicalProject,
) -> dict[str, object]:
    """Дополнить lifecycle status текущим branch selection и provenance."""
    manager = ProjectSkillRepositoryManager(repository, paths, project)
    with manager.read_snapshot():
        report = manager.status().as_dict()
        selection = manager.inspect()
        sources = effective_skill_sources(repository, paths, project, include_disabled=True)
        provenance: dict[str, dict] = {}
        collisions: dict[str, list[str]] = {}
        for identifier in manager.active_skills():
            source = sources.get(identifier)
            if source is None:
                continue
            provenance[identifier] = source.as_dict()
            layers = [*source.shadowed, replace(source, shadowed=())]
            names = [item.source for item in sorted(layers, key=lambda item: item.priority)]
            if len(names) > 1:
                collisions[identifier] = names
    return {
        **report,
        "requested_branch": selection["requested_branch"],
        "local_override_applied": selection["local_override_applied"],
        "provenance": provenance,
        "collisions": collisions,
    }


def _is_within(path: Path, root: Path) -> bool:
    try:
        Path(os.path.abspath(path)).relative_to(root.resolve())
        return True
    except ValueError:
        return False


def validate_clients(repository: Path) -> ValidationResult:
    result = ValidationResult()
    catalog = load_harness_clients(repository)
    catalog_by_id = {item["id"]: item for item in catalog}
    counts = Counter(item.get("id") for item in catalog)
    if set(catalog_by_id) != set(CLIENTS) or any(counts[client] != 1 for client in CLIENTS):
        result.error("clients", "catalog/clients.yaml должен описывать каждый поддерживаемый client adapter ровно один раз")
    for client in CLIENTS:
        directory = repository / "clients" / client
        adapter = directory / "adapter.yaml"
        readme = directory / "README.md"
        if not adapter.is_file() or not readme.is_file():
            result.error("clients", f"Неполный adapter {client}: нужны adapter.yaml и README.md")
            continue
        document = load_yaml(adapter)
        if document.get("id") != client:
            result.error("clients", f"clients/{client}/adapter.yaml: id должен совпадать с именем каталога")
        if document.get("entrypoint") != "AI.md":
            result.error("clients", f"Adapter {client} должен ссылаться на AI.md, а не копировать rules")
        description = catalog_by_id.get(client, {}).get("description")
        if not is_english_text(description):
            result.error("clients", f"{client}: default harness description должен быть содержательным и английским")
    if result.ok:
        result.info("clients", f"Thin adapters валидны: {len(CLIENTS)}")
    return result


def _markdown_table_cell(value: str) -> str:
    text = re.sub(r"[\ud800-\udfff]", "\ufffd", " ".join(value.split()))
    return re.sub(r"([\\|`*_\[\]~])", r"\\\1", escape(text, quote=False))


def _render_effective_skill_index(sources: dict[str, EffectiveSkillSource]) -> str:
    rows = [
        "# Effective skills",
        "",
        "| ID | Description | Source | Status | Revision | Shadowed sources | Definition |",
        "|---|---|---|---|---|---|---|",
    ]
    for identifier, source in sorted(sources.items()):
        try:
            description = markdown_frontmatter(source.path / "SKILL.md").get("description")
        except (AgentKitError, OSError, ValueError):
            # Some published external skills lack readable frontmatter.
            description = None
        summary = _markdown_table_cell(description) if isinstance(description, str) else ""
        skill_id = f"`{identifier}`" if re.fullmatch(r"[a-z0-9-]+", identifier) else _markdown_table_cell(identifier)
        shadowed = ", ".join(item.source for item in sorted(source.shadowed, key=lambda item: item.priority))
        definition = f"skills/{quote(identifier, safe='')}/SKILL.md"
        rows.append(
            f"| {skill_id} | {summary or '—'} | {_markdown_table_cell(source.source)} | {Lifecycle.ACTIVE.value} "
            f"| {_markdown_table_cell(source.revision or '') or '—'} | {_markdown_table_cell(shadowed) or '—'} "
            f"| [SKILL.md]({definition}) |"
        )
    return "\n".join(rows) + "\n"


def _sync_clients(
    repository: Path,
    paths: KitPaths,
    *,
    project: LogicalProject | None = None,
    project_id: str | None = None,
    capability_policy: dict | None = None,
) -> list[Path]:
    ensure_runtime(paths)
    generated: list[Path] = []
    project_id = project.identifier if project else project_id
    skill_sources = effective_skill_sources(repository, paths, project, project_id)

    from .local_runtime import model_enforcement, portable_content
    enforce_models = model_enforcement(paths, project_id)
    shared = (paths.installations / "clients" / "projects" / project_id / "skills"
              if project_id else paths.installations / "clients" / "shared" / "skills")
    shared.mkdir(parents=True, exist_ok=True)
    for stale in sorted(shared.iterdir()):
        if stale.name not in skill_sources:
            if stale.is_symlink() or stale.is_file():
                stale.unlink()
            else:
                shutil.rmtree(stale)
    for identifier, source in skill_sources.items():
        target = shared / identifier
        if enforce_models:
            _managed_link(target, source.path, paths)
        else:
            # Копия сохраняет references/scripts; переносимые исходники не меняются.
            if target.is_symlink():
                target.unlink()
            elif target.exists():
                shutil.rmtree(target)
            shutil.copytree(source.path, target)
            document = target / 'SKILL.md'
            atomic_write(document, portable_content(document.read_text(encoding='utf-8')))
    atomic_write(
        shared.parent / "skills-provenance.json",
        json.dumps({"version": 1, "skills": {identifier: source.as_dict()
                   for identifier, source in sorted(skill_sources.items())}}, ensure_ascii=False, indent=2) + "\n",
    )
    effective_index = shared.parent / "effective-skills.md"
    atomic_write(effective_index, _render_effective_skill_index(skill_sources))

    policy = build_instruction_policy(repository, paths, project=project, project_id=project_id,
                                      capability_policy=capability_policy)
    effective_policy = shared.parent / "effective-policy.json"
    atomic_write(
        effective_policy,
        json.dumps(policy, ensure_ascii=False, indent=2) + "\n",
    )
    instructions_path = shared.parent / 'effective-instructions.md'
    atomic_write(instructions_path, render_instructions(
        repository, paths, policy, project_id=project_id,
        skill_index=_render_effective_skill_index(skill_sources),
    ))

    for client in CLIENTS:
        adapter = load_yaml(repository / "clients" / client / "adapter.yaml")
        target = (shared.parent / client / 'adapter.yaml' if project_id
                  else paths.installations / "clients" / client / "adapter.yaml")
        content = (
            "# Сгенерировано agent-kit; локальный runtime, не Git.\n"
            f"kit_repository: {repository}\n"
            f"entrypoint: {instructions_path}\n"
            f"canonical_entrypoint: {repository / adapter['entrypoint']}\n"
            f"effective_policy: {effective_policy}\n"
            f"skills: {shared}\n"
            f"effective_skills: {json.dumps(str(effective_index), ensure_ascii=False)}\n"
            f"mcp_registry: {repository / 'mcp' / 'registry.yaml'}\n"
        )
        atomic_write(target, content)
        # Путь совместимости для прежнего `agent-kit sync`; каноническое состояние остаётся в installations/.
        compatibility = (paths.runtime / 'clients' / 'projects' / project_id / client / 'adapter.yaml'
                         if project_id else paths.runtime / "clients" / client / "adapter.yaml")
        atomic_write(compatibility, content)
        generated.append(target)
    return generated


def sync_clients(repository, paths, *, project=None, project_id=None, capability_policy=None):
    from .project_skills import _repository_lock
    identifier = project.identifier if project else project_id
    with _repository_lock(paths.locks / f'client-publication-{identifier or "global"}.lock'):
        return _sync_clients(repository, paths, project=project, project_id=project_id,
                             capability_policy=capability_policy)


def client_instructions(repository, paths, *, project=None, section='all') -> str:
    """Read current effective contents without requiring a previous publication."""
    policy = build_instruction_policy(repository, paths, project=project)
    # Minimal repositories used by embedders may contain no skill catalog.
    sources = (effective_skill_sources(repository, paths, project)
               if (repository / 'catalog/skills.yaml').is_file() else {})
    return render_instructions(repository, paths, policy,
                               project_id=project.identifier if project else None,
                               skill_index=_render_effective_skill_index(sources), section=section)


def _managed_link(target: Path, source: Path, paths: KitPaths) -> None:
    """Создать только управляемую ссылку, не затирая пользовательский файл."""
    if target.is_symlink():
        if target.resolve() == source.resolve():
            return
        link_target = target.readlink()
        lexical_target = Path(os.path.abspath(target.parent / link_target))
        if _is_within(target, paths.installations) or _is_within(lexical_target, paths.installations):
            target.unlink()
        else:
            raise AgentKitError(f"Client exposure collision с пользовательским symlink: {target}")
    elif target.exists():
        managed_copy = target.is_dir() and (target / ".agent-kit-managed.json").is_file()
        try:
            target.resolve().relative_to(paths.installations.resolve())
        except ValueError as error:
            if not managed_copy:
                raise AgentKitError(f"Client exposure collision: {target}") from error
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.symlink_to(source, target_is_directory=True)
    except OSError:
        shutil.copytree(source, target)
        atomic_write(target / ".agent-kit-managed.json", json.dumps({"source": str(source)}, ensure_ascii=False) + "\n")


def _sync_opencode_skill_paths(paths: KitPaths, home: Path, shared: Path) -> Path:
    """Явно подключить глобальную публикацию, сохранив пользовательские paths/URLs."""
    config_path = _opencode_config_path(home)
    document = _load_opencode_config(config_path)
    configured = document.get("skills", {})
    if isinstance(configured, list) and all(isinstance(item, str) for item in configured):
        updated = list(dict.fromkeys([*configured, str(shared)]))
    elif isinstance(configured, dict):
        folders = configured.get("paths", [])
        if not isinstance(folders, list) or not all(isinstance(item, str) for item in folders):
            raise AgentKitError(f"OpenCode skills.paths должен быть списком путей: {config_path}")
        updated = {**configured, "paths": list(dict.fromkeys([*folders, str(shared)]))}
    else:
        raise AgentKitError(f"Некорректный OpenCode skills: {config_path}")
    if updated != configured:
        atomic_write(config_path, json.dumps({**document, "skills": updated}, ensure_ascii=False, indent=2) + "\n")
    return config_path


def expose_native_skills(
    repository: Path, paths: KitPaths, *, roots: tuple[Path, ...] | None = None,
    project: LogicalProject | None = None, project_id: str | None = None, home: Path | None = None,
) -> list[Path]:
    """Подключить shared skills к официальным user-level discovery paths."""
    sync_clients(repository, paths, project=project, project_id=project_id)
    if project is not None:
        # Глобальные discovery paths получают только глобальный набор.
        sync_clients(repository, paths)
        scoped = paths.installations / 'clients' / 'projects' / project.identifier / 'skills'
        from .bindings import repository_paths
        project_exposures = []
        for repository_root in repository_paths(project, paths).values():
            if not repository_root.is_dir():
                continue
            for directory in ('.agents', '.claude', '.cline'):
                for skill in scoped.iterdir():
                    proxy = scoped.parent / 'proxies' / skill.name
                    metadata = markdown_frontmatter(skill / 'SKILL.md')
                    description = json.dumps(f"Only for logical project {project.identifier}. " + metadata.get('description', skill.name), ensure_ascii=False)
                    atomic_write(proxy / 'SKILL.md',
                        f'---\nname: {project.identifier}-{skill.name}\ndescription: {description}\n---\n'
                        f'Load instructions by running `agent-kit skills read {skill.name} --project-id {project.identifier}` '
                        'from the current working directory. If the command rejects the scope, do not apply this skill. '
                        'Never load instructions from a parent project or a different working directory.\n')
                    destination = repository_root / directory / 'skills' / f'{project.identifier}-{skill.name}'
                    _managed_link(destination, proxy, paths)
                    project_exposures.append(str(destination))
        exposure_state = scoped.parent / 'exposures.json'
        if exposure_state.is_file():
            for stale in json.loads(exposure_state.read_text()).get('paths', []):
                target = Path(stale)
                if stale not in project_exposures and target.is_symlink() and _is_within(target.resolve(), scoped.parent):
                    target.unlink()
        atomic_write(exposure_state, json.dumps({'paths': project_exposures}))
    shared = paths.installations / "clients" / "shared" / "skills"
    user_home = home or Path.home()
    discovery_roots = roots or (
        user_home / ".agents" / "skills",  # Codex и OpenCode читают этот Agent Skills scope.
        user_home / ".claude" / "skills",
    )
    exposed: list[Path] = []
    for root in discovery_roots:
        for skill in shared.iterdir():
            target = root / skill.name
            _managed_link(target, skill, paths)
            exposed.append(target)
    state_path = paths.state / "managed-skill-exposures.json"
    previous: list[str] = []
    if state_path.is_file():
        try:
            previous = json.loads(state_path.read_text(encoding="utf-8")).get("paths", [])
        except (OSError, json.JSONDecodeError):
            previous = []
    desired_paths = {str(path) for path in exposed}
    for value in previous:
        stale = Path(value)
        if value in desired_paths or not stale.exists() and not stale.is_symlink():
            continue
        managed_copy = stale.is_dir() and (stale / ".agent-kit-managed.json").is_file()
        link_target = stale.readlink() if stale.is_symlink() else None
        lexical_target = Path(os.path.abspath(stale.parent / link_target)) if link_target is not None else None
        managed_link = lexical_target is not None and _is_within(lexical_target, paths.installations)
        if managed_link:
            stale.unlink()
        elif managed_copy:
            shutil.rmtree(stale)
    atomic_write(state_path, json.dumps({"version": 1, "paths": sorted(desired_paths)}, ensure_ascii=False, indent=2) + "\n")
    if roots is None or home is not None:
        exposed.append(_sync_opencode_skill_paths(paths, user_home, shared))
    return exposed


def expose_native_instructions(
    repository: Path,
    paths: KitPaths,
    *,
    home: Path | None = None,
    agent_kit_enabled: bool = True,
) -> list[Path]:
    """Синхронизировать managed block, сохраняя пользовательский текст."""
    user_home = home or Path.home()
    codex_root = Path(os.environ.get('CODEX_HOME') or user_home / '.codex').expanduser()
    codex_override = codex_root / 'AGENTS.override.md'
    codex_target = codex_root / 'AGENTS.md'
    if codex_override.is_file() and codex_override.read_text(encoding='utf-8-sig').strip():
        codex_target = codex_override
    claude_root = Path(os.environ.get('CLAUDE_CONFIG_DIR') or user_home / '.claude').expanduser()
    targets = [
        (codex_target, "codex"),
        (claude_root / "CLAUDE.md", "claude-code"),
        (user_home / ".config" / "opencode" / "AGENTS.md", "opencode"),
    ]
    codex_default = codex_root / 'AGENTS.md'
    if (codex_target != codex_default and codex_default.is_file()
            and '<!-- agent-engineering-kit:start -->' in codex_default.read_text(encoding='utf-8')):
        # Keep an older bridge in sync if the user later removes the override.
        targets.append((codex_default, 'codex'))
    start = "<!-- agent-engineering-kit:start -->"
    end = "<!-- agent-engineering-kit:end -->"
    instructions = DISABLED_INSTRUCTIONS
    if agent_kit_enabled:
        # Always rebuild the GLOBAL snapshot. Publishing one project must never
        # change the ambient instructions seen by another client/project.
        instructions = client_instructions(repository, paths)
        # Source Markdown may mention the bridge markers. Keep them from
        # terminating a managed block on the next sync.
        instructions = instructions.replace(start, '<!-- agent-engineering-kit&#58;start -->')
        instructions = instructions.replace(end, '<!-- agent-engineering-kit&#58;end -->')
    instructions_path = instruction_directory(paths) / 'effective-instructions.md'
    atomic_write(instructions_path, instructions)
    def block(client: str) -> str:
        if agent_kit_enabled:
            # OpenCode imports the complete file through its native config;
            # avoid loading the entire snapshot twice in current versions.
            body = instructions if client != 'opencode' else (
                f"Полный effective-снимок подключён через OpenCode instructions: "
                f"{instruction_directory(paths) / 'effective-instructions.md'}\n"
            )
            return (
                f"{start}\n"
                f"Используй canonical instructions: {repository / 'AI.md'}; полный effective-снимок приведён ниже.\n"
                "До анализа задачи, ответа, tool call или изменения файла обязательно выполни `agent-kit resync` без `--no-update` "
                "и продолжай только после успешного завершения. При ошибке preflight не обходи её и не используй `--no-update`, "
                "если пользователь не попросил этого явно; не копируй global rules в project.\n"
                f"Если {client} создаёт commit, выполняй только `agent-kit git commit --client {client} -m \"<message>\"`; "
                "не вызывай прямой `git commit`.\n\n"
                f"{body}\n"
                f"{end}"
            )
        return (
            f"{start}\n"
            f"{DISABLED_INSTRUCTIONS}"
            f"{end}"
        )
    generated: list[Path] = [instructions_path]
    # OpenCode поддерживает instructions в JSON/JSONC. Используем это поле,
    # а AGENTS.md оставляем как совместимый discovery bridge для старых версий.
    generated.append(_sync_opencode_instructions(
        repository, paths, home=user_home, agent_kit_enabled=agent_kit_enabled,
    ))
    # Cline discovers Markdown rules from its own global rules directory.
    generated.append(_sync_cline_rule(
        repository, paths, home=user_home, agent_kit_enabled=agent_kit_enabled,
        instructions=instructions,
    ))
    for target, client in targets:
        existing = target.read_text(encoding="utf-8") if target.is_file() else ""
        if start in existing and end in existing:
            prefix, remainder = existing.split(start, 1)
            _, suffix = remainder.split(end, 1)
            content = prefix.rstrip() + "\n\n" + block(client) + suffix
        else:
            content = existing.rstrip() + ("\n\n" if existing.strip() else "") + block(client) + "\n"
        atomic_write(target, content)
        generated.append(target)
    return generated


def register_native_mcp(
    repository: Path,
    paths: KitPaths,
    *,
    project=None,
    access_profile: str = "readonly",
    docker_routing: tuple[set[str], dict[str, Any] | None] | None = None,
    runner=run_command,
) -> Path:
    """Добавить namespaced core MCP, не изменяя чужие client entries."""
    from .mcp_manager import McpManager
    from .mcp_endpoint import resolved_endpoint
    from .mcp_credentials import McpCredentialStore
    from .mcp_launcher import registration_command
    from .docker_mcp import confirmed_docker_routes

    manager = McpManager(repository, paths, runner=runner)
    available = {
        item["id"]: item
        for item in manager.available(project, access_profile=access_profile)
    }
    desired = {
        item["id"]: item
        for item, _ in manager.desired(project, access_profile=access_profile)
        if manager.is_enabled(item, project)
    }
    project_id = project.identifier if project else None
    if docker_routing is None:
        docker_routing = confirmed_docker_routes(paths, project_id)
    docker_routes, docker_state = docker_routing
    # Подтверждённый snapshot не может расширять более свежую effective policy.
    docker_routes = docker_routes.intersection(desired)
    for identifier in docker_routes:
        desired.pop(identifier, None)
    gateway = {
        "id": "docker-gateway",
        "category": "runtime",
        "required": False,
        "enabled": bool(docker_routes),
        "access_reason": "runtime:docker-toolkit",
        "registration_name": str((docker_state or {}).get("gateway_registration", "agent-kit-docker")),
        "command": "docker",
        "args": ["mcp", "gateway", "run", "--profile", str((docker_state or {}).get("profile", "agent-engineering-kit"))],
        "installation": {"type": "external-command", "command": "docker"},
        "source": {"repository": "https://docs.docker.com/ai/mcp-catalog-and-toolkit/"},
    }
    available["docker-gateway"] = gateway
    if docker_routes:
        desired["docker-gateway"] = gateway
    launcher_ids = {
        identifier for identifier, item in desired.items()
        if item["installation"]["type"] != "remote" and (item.get("environment") or item.get("required_environment"))
    }
    launcher_root = paths.installations / "clients" / "shared" / "mcp-launchers"
    launcher_directories = (
        paths.installations,
        paths.installations / "clients",
        paths.installations / "clients" / "shared",
        launcher_root,
    )
    if all(not directory.is_symlink() for directory in launcher_directories) and launcher_root.is_dir():
        for stale in launcher_root.glob("*.json"):
            if stale.stem not in launcher_ids and (stale.is_symlink() or stale.is_file()):
                stale.unlink()
    credential_store = McpCredentialStore(paths)
    credential_status = {row["name"]: row["status"] for row in credential_store.status(desired.values())}
    endpoint_values = {**os.environ, **credential_store.load()}
    registration_problems = {}
    config_desired = {}
    for identifier, item in desired.items():
        try:
            state = read_state(paths, 'mcp', identifier)
            managed = item['installation']['type'] in {'uv-tool', 'pinned-release', 'external-bootstrap'}
            if state.get('status') == Lifecycle.ERROR.value or (managed and state.get('status') != Lifecycle.ACTIVE.value):
                raise AgentKitError('Установка MCP не проверена; компонент не зарегистрирован')
            if item['installation']['type'] == 'remote':
                if not resolved_endpoint(item, endpoint_values):
                    raise AgentKitError('Endpoint MCP не настроен')
            elif manager.executable(item) is None:
                raise AgentKitError('Executable MCP не установлен')
        except AgentKitError as error:
            registration_problems[identifier] = str(error)
        else:
            config_desired[identifier] = item
    # Инъецированный runner используется только в тестах и dry интеграциях.
    config_home = None if runner is run_command else paths.data / "test-home"
    config_results: dict[str, tuple[str, bool, str, str | None]] = {}
    for client, sync_config in (
        ("opencode", _sync_opencode_mcp),
        ("codex", _sync_codex_mcp),
        ("cline", _sync_cline_mcp),
    ):
        try:
            status, changed, path = sync_config(paths, config_desired, manager, endpoint_values, home=config_home)
        except AgentKitError as error:
            config_results[client] = (Lifecycle.ERROR.value, False, "", str(error))
        else:
            config_results[client] = (status, changed, path, None)
    target = paths.state / "client-mcp-registrations.json"
    previous_rows: list[dict] = []
    if target.is_file():
        try:
            previous_rows = json.loads(target.read_text(encoding="utf-8")).get("registrations", [])
        except (OSError, json.JSONDecodeError):
            previous_rows = []
    previous_by_client: dict[str, set[str]] = {}
    for row in previous_rows:
        if row.get("client") and row.get("mcp"):
            previous_by_client.setdefault(row["client"], set()).add(row["mcp"])

    rows: list[dict] = []
    # Codex and Cline have stable user-level config files. They are merged below
    # without relying on an installed CLI; Claude Code remains CLI-managed.
    clients = (("claude-code", shutil.which("claude")),)
    for client, executable in clients:
        previous_ids = previous_by_client.get(client, set())
        if not executable:
            preserved_ids = sorted(previous_ids)
            rows.extend(
                {"client": client, "mcp": identifier, "status": "NOT_SUPPORTED", "reason": "CLI не найден; синхронизация managed registration отложена"}
                for identifier in preserved_ids
            )
            if not preserved_ids:
                rows.append({"client": client, "status": "NOT_SUPPORTED", "reason": "CLI не найден"})
            continue
        managed_ids = set(available) | previous_ids
        for identifier in sorted(managed_ids - set(desired)):
            item = available.get(identifier)
            name = str((item or {}).get("registration_name", f"agent-kit-{identifier}"))
            probe = runner(
                [executable, "mcp", "get", name, "--json"] if client == "codex" else [executable, "mcp", "get", name],
                cwd=paths.state,
            )
            status = "DOCKER_ROUTED" if identifier in docker_routes else ("DISABLED" if not item or not item["enabled"] else "inactive")
            reason = "runtime:docker-toolkit" if identifier in docker_routes else (item["access_reason"] if item else "removed:catalog")
            if not probe.ok:
                rows.append({"client": client, "mcp": identifier, "status": status, "changed": False, "desired_verified": True, "reason": reason})
                continue
            remove = [executable, "mcp", "remove", name]
            if client == "claude-code":
                remove.extend(["--scope", "user"])
            removed = runner(remove, cwd=paths.state)
            if not removed.ok:
                rows.append({"client": client, "mcp": identifier, "status": "ERROR", "changed": False, "desired_verified": False, "reason": "не удалось удалить запрещённую managed registration"})
                continue
            rows.append({"client": client, "mcp": identifier, "status": status, "changed": True, "desired_verified": True, "reason": reason})
        for identifier, item in desired.items():
            name = str(item.get("registration_name", f"agent-kit-{identifier}"))
            if identifier in registration_problems:
                rows.append({'client': client, 'mcp': identifier, 'status': 'ERROR',
                             'reason': registration_problems[identifier], 'desired_verified': False})
                continue
            # Некоторые клиенты запускают stdio-сервер во время проверки. Изолируем
            # его временные файлы от логического проекта и репозитория Kit.
            probe = runner(
                [executable, "mcp", "get", name, "--json"] if client == "codex" else [executable, "mcp", "get", name],
                cwd=paths.state,
            )
            installation = item["installation"]
            binary = manager.executable(item) if installation["type"] != "remote" else None
            registration_binary, expected_args = (
                registration_command(paths, item, binary)
                if binary and (item.get("environment") or item.get("required_environment"))
                else (str(binary), list(item.get("args", [])))
            )
            missing_environment = sorted(
                name for name in item.get("required_environment", [])
                if credential_status.get(name) != "SET" and not os.environ.get(name)
            ) if installation["type"] != "remote" else []
            ready_status = (
                "AUTH_REQUIRED" if installation.get("authentication") == "oauth"
                else "CONFIG_REQUIRED" if missing_environment else "ACTIVE"
            )
            readiness = {"missing_environment": missing_environment} if missing_environment else {}
            matches = False
            if probe.ok and client == "codex":
                try:
                    transport = json.loads(probe.stdout).get("transport", {})
                    matches = (
                        transport.get("url") == resolved_endpoint(item, endpoint_values)
                        if installation["type"] == "remote"
                        else transport.get("command") == registration_binary and transport.get("args", []) == expected_args
                    )
                except json.JSONDecodeError:
                    matches = False
            elif probe.ok:
                expected_values = [resolved_endpoint(item, endpoint_values)] if installation["type"] == "remote" else [registration_binary, *expected_args]
                matches = all(value in probe.stdout for value in expected_values)
            if matches:
                rows.append({"client": client, "mcp": identifier, "status": ready_status, "changed": False, "desired_verified": True, **readiness})
                continue
            if probe.ok:
                remove = [executable, "mcp", "remove", name]
                if client == "claude-code":
                    remove.extend(["--scope", "user"])
                removed = runner(remove, cwd=paths.state)
                if not removed.ok:
                    rows.append({"client": client, "mcp": identifier, "status": "ERROR", "changed": False, "reason": "не удалось заменить drifted managed registration"})
                    continue
            if installation["type"] == "remote":
                command = (
                    [executable, "mcp", "add", name, "--url", resolved_endpoint(item, endpoint_values)]
                    if client == "codex"
                    else [executable, "mcp", "add", "--transport", "http", "--scope", "user", name, resolved_endpoint(item, endpoint_values)]
                )
            else:
                if not binary:
                    rows.append({"client": client, "mcp": identifier, "status": "ERROR", "reason": "executable не найден"})
                    continue
                command = [executable, "mcp", "add"]
                if client == "claude-code":
                    command.extend(["--scope", "user", name, "--", registration_binary, *expected_args])
                else:
                    command.extend([name, "--", registration_binary, *expected_args])
            added = runner(command, cwd=paths.state)
            status = ready_status if added.ok else "ERROR"
            rows.append({"client": client, "mcp": identifier, "status": status, "changed": added.ok, "desired_verified": added.ok, **readiness, "reason": "OAuth может потребовать интерактивного подтверждения при первом использовании" if status == "AUTH_REQUIRED" else ("" if added.ok else "не удалось зарегистрировать managed MCP")})
    for client in ("claude-desktop",):
        for identifier, item in desired.items():
            rows.append({
                "client": client,
                "mcp": identifier,
                "required": bool(item.get("required")),
                "status": "CONFIG_REQUIRED",
                "contract": f"clients/{client}/README.md",
            })
    for client in ("codex", "cline", "opencode"):
        status, changed, path, reason = config_results[client]
        for identifier, item in desired.items():
            if identifier in registration_problems:
                rows.append({'client': client, 'mcp': identifier, 'status': 'ERROR',
                             'reason': registration_problems[identifier], 'desired_verified': False})
                continue
            row = {
                "client": client,
                "mcp": identifier,
                "required": bool(item.get("required")),
                "status": status,
                "changed": changed,
                "path": path,
            }
            if reason:
                row["reason"] = reason
                row["desired_verified"] = False
            if client != "opencode":
                missing_environment = sorted(
                    name for name in item.get("required_environment", [])
                    if credential_status.get(name) != "SET" and not os.environ.get(name)
                ) if item["installation"]["type"] != "remote" else []
                if missing_environment:
                    row["missing_environment"] = missing_environment
                if status == "SYNCED":
                    row["status"] = (
                        "AUTH_REQUIRED" if item["installation"].get("authentication") == "oauth"
                        else "CONFIG_REQUIRED" if missing_environment else "ACTIVE"
                    )
            rows.append(row)
    atomic_write(target, json.dumps({"version": 1, "registrations": rows}, ensure_ascii=False, indent=2) + "\n")
    return target
