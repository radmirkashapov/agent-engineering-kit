"""Приведение локального управляющего слоя к целевому состоянию."""

from __future__ import annotations

import json
import hashlib
import errno
import os
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from .conventions import load_conventions

from .clients import (
    effective_skill_sources,
    expose_native_instructions,
    expose_native_skills,
    register_native_mcp,
    sync_clients,
)
from .client_models import sync_client_models
from .agent_kit_state import read_status
from .component_state import Lifecycle
from .docker_mcp import DockerMcpToolkit
from .errors import AgentKitError
from .harness import resolve_harness
from .external_skills import ExternalSkillManager
from .io import atomic_write
from .mcp_manager import McpManager
from .override_service import initialize_override_workspace
from .paths import KitPaths, ensure_runtime
from .policy import effective_policy as resolve_effective_policy
from .project_skills import ProjectSkillRepositoryManager
from .projects import LogicalProject
from .overrides import validate_overrides
from .security_tools import SKILL_SECURITY_TOOLS, SecurityToolManager
from .sync import revision, update_repository
from .repository_env import sync_repository_env
from .redaction import redact_diagnostic
from .validation import validate


@dataclass(frozen=True)
class ResyncReport:
    revision: str
    security: list[dict]
    skills: list[dict]
    mcp: list[dict]
    clients: list[str]
    changed: bool
    incomplete: list[str]
    project_skills: dict[str, object] | None = None
    docker_mcp_skipped: str | None = None
    warnings: list[str] = field(default_factory=list)
    env_imports: list[str] = field(default_factory=list)


def build_session_manifest(
    *,
    revision: str,
    project_id: str | None,
    security: list[dict],
    skills: list[dict],
    mcp: list[dict],
    clients: list[str],
    harness: dict[str, object],
    effective_policy: Path,
    recorded_at: str,
    project_skills: dict[str, object] | None = None,
) -> dict[str, object]:
    """Собрать воспроизводимый снимок control plane для текущего сеанса."""
    return {
        "schema": "agent-engineering-kit/effective-environment/v2",
        "revision": revision,
        "recorded_at": recorded_at,
        "project_id": project_id,
        "harness": harness,
        "effective_policy_sha256": hashlib.sha256(effective_policy.read_bytes()).hexdigest(),
        "security": security,
        "skills": skills,
        "project_skills": project_skills,
        "mcp": mcp,
        "clients": clients,
    }


@contextmanager
def _resync_lock(paths: KitPaths):
    """Один resync на data home; повторный вход не ждёт и не порождает очередь."""
    path = paths.locks / "resync.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    try:
        try:
            if os.name == "nt":
                import msvcrt
                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError as error:
            if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise
            raise AgentKitError("Resync уже выполняется для этого data home; не запускайте автоматические повторы") from None
        yield
    finally:
        if acquired:
            if os.name == "nt":
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def resync(repository: Path, paths: KitPaths, *, project: LogicalProject | None = None,
           update_kit: bool = True, install_security: bool = True, expose_native: bool = True,
           force: bool = False) -> ResyncReport:
    with _resync_lock(paths):
        if update_kit:
            update_repository(repository)
        ensure_runtime(paths)
        from .startup_check import StartupCheck
        check = StartupCheck(repository, paths, project, {"security": install_security, "native": expose_native})
        current = revision(repository)
        cached = None if force or not read_status(paths).enabled else check.load(current)
        if cached is not None:
            warnings = []
            if project:
                from .memory_events import enqueue
                if message := enqueue(project, paths, check_changes=True):
                    warnings.append(message)
            return replace(cached, changed=False, env_imports=[], warnings=warnings)
        try:
            before = check.inputs(current)
        except (OSError, ValueError, RuntimeError, AgentKitError):
            before = None
        report = _resync(repository, paths, project=project, update_kit=False,
                         install_security=install_security, expose_native=expose_native, force=force)
        if read_status(paths).enabled:
            check.save(report, before)
        return report


def _resync(
    repository: Path,
    paths: KitPaths,
    *,
    project: LogicalProject | None = None,
    update_kit: bool = True,
    install_security: bool = True,
    expose_native: bool = True,
    force: bool = False,
) -> ResyncReport:
    from .settings_env import read_settings
    if update_kit:
        update_repository(repository)
    read_settings(repository, paths.overrides, project.identifier if project else None)
    agent_kit_enabled = read_status(paths).enabled
    initialize_override_workspace(repository, paths)
    current_revision = revision(repository)
    # Переносимая база проверяется до machine-local inputs. Project skills
    # активируются ниже до проверки overrides, чтобы их ID были известны при
    # первой настройке проекта.
    # Static checks still run before installation. A clean machine cannot yet
    # require the scanner that this operation is about to install.
    repository_validation = validate(repository, paths, "all", include_local=False,
                                     require_gitleaks=False, run_gitleaks=False)
    if not repository_validation.ok:
        messages = "; ".join(item.message for item in repository_validation.diagnostics if item.severity == "ERROR")
        raise AgentKitError(f"Resync остановлен repository validation: {messages}")
    env_imports = sync_repository_env(repository, paths, project=project)
    if not agent_kit_enabled:
        from .client_restore import restore_clients
        restored = restore_clients(repository, paths)
        return ResyncReport(current_revision, [], [], [], [], bool(restored.restored), [],
                            warnings=["Agent Kit отключён: настройки клиентов не публикуются; для подключения выполните agent-kit enable",
                                      *restored.warnings, *("Проверьте пользовательские изменения: " + path for path in restored.conflicts)],
                            env_imports=env_imports)
    security_manager = SecurityToolManager(repository, paths, project_id=project.identifier if project else None)
    warnings: list[str] = []
    if install_security:
        try:
            security_result = security_manager.install(force=force)
        except (AgentKitError, OSError) as error:
            warnings.append("Security installation: " + redact_diagnostic(str(error)))
        else:
            warnings.extend(
                "Security installation: " + redact_diagnostic(item.message)
                for item in getattr(security_result, "diagnostics", []) if item.severity in {"ERROR", "WARNING"}
            )
    security_state = security_manager.status()
    if any(item["id"] == "gitleaks" and item["status"] == Lifecycle.ACTIVE.value for item in security_state):
        scanned = validate(repository, paths, "git-hygiene", include_local=False)
        if not scanned.ok:
            messages = "; ".join(item.message for item in scanned.diagnostics if item.severity == "ERROR")
            raise AgentKitError(f"Resync остановлен repository security validation: {messages}")
        warnings.extend(item.message for item in getattr(scanned, 'diagnostics', []) if item.severity == 'WARNING')
    else:
        warnings.append("Managed Gitleaks недоступен или не проверен: сканирование Git history/staged patch "
                        "не выполнено; filename и staged regex checks выполнены")
    unavailable = [item["id"] for item in security_state
                   if item["id"] in SKILL_SECURITY_TOOLS
                   and item["status"] != Lifecycle.ACTIVE.value]
    deferred = "Обновление внешних skills и project-skills отложено: недоступны проверенные " + ", ".join(unavailable)
    if unavailable:
        warnings.append(deferred)

    project_status = None
    if project:
        project_manager = ProjectSkillRepositoryManager(repository, paths, project)
        try:
            project_status = project_manager.defer(deferred) if unavailable else project_manager.resync()
        except (AgentKitError, OSError) as error:
            warnings.append('Project skills: ' + redact_diagnostic(str(error)))
            try:
                project_status = project_manager.status()
            except (AgentKitError, OSError):
                project_status = None
    project_skills = project_status.as_dict() if project_status else None

    try:
        known_skill_ids = set(effective_skill_sources(
            repository, paths, project, include_disabled=True,
        ))
    except AgentKitError as error:
        raise AgentKitError(f"Resync остановлен local overrides validation: {error}") from None
    override_validation = validate_overrides(
        repository,
        paths.overrides,
        project.identifier if project else None,
        additional_skill_ids=known_skill_ids,
        additional_convention_ids={item['id'] for item in load_conventions(repository, project)} if project else None,
    )
    if not override_validation.ok:
        messages = "; ".join(item.message for item in override_validation.diagnostics if item.severity == "ERROR")
        raise AgentKitError(f"Resync остановлен local overrides validation: {messages}")

    skill_manager = ExternalSkillManager(repository, paths, project_id=project.identifier if project else None)
    if unavailable:
        skill_state = [item for item in skill_manager.list()
                       if item.get("source") not in {"first-party", "local-override"}]
    else:
        try:
            skill_state = skill_manager.resync(force=force)
        except (AgentKitError, OSError) as error:
            warnings.append('External skills: ' + redact_diagnostic(str(error)))
            skill_state = skill_manager.list()
    blocked = [item["id"] for item in skill_state if item.get('enabled', True) and item.get("status") != Lifecycle.ACTIVE.value]
    if blocked and not unavailable:
        warnings.append(f"External skills не ACTIVE; используются только проверенные версии: {', '.join(blocked)}")

    capability_resolution = resolve_effective_policy(repository, paths, project)
    mcp_access_profile = str(capability_resolution.values.get("mcp.access_profile", "readonly"))
    mcp_manager = McpManager(repository, paths)
    mcp_result = None
    try:
        mcp_result = mcp_manager.install(project=project, access_profile=mcp_access_profile, force=force)
    except (AgentKitError, OSError) as error:
        warnings.append('MCP installation: ' + redact_diagnostic(str(error)))
    warnings.extend('MCP installation: ' + redact_diagnostic(item.message)
                    for item in getattr(mcp_result, 'diagnostics', []) if item.severity in {'ERROR', 'WARNING'})
    mcp_state = mcp_manager.list(project, access_profile=mcp_access_profile)
    project_id = project.identifier if project else None
    docker_routes, docker_state, docker_mcp_skipped = DockerMcpToolkit(repository, paths).routing_for_resync(project_id)
    generated = sync_clients(
        repository,
        paths,
        project=project,
        project_id=project_id,
        capability_policy=capability_resolution.as_dict(),
    )
    # Model adapters own only endpoint and model metadata. Credentials remain
    # in each client's own environment or secure storage.
    try:
        model_reports = sync_client_models(repository, paths)
    except (AgentKitError, OSError) as error:
        warnings.append('Client models: ' + redact_diagnostic(str(error)))
        model_reports = {}
    warnings.extend(f"{client} models: CONFIG_REQUIRED: {redact_diagnostic(item.get('reason') or item.get('path', ''))}"
                    for client, item in (model_reports or {}).items() if item.get("status") == "CONFIG_REQUIRED")
    incomplete: list[str] = []
    if expose_native:
        try:
            generated.extend(expose_native_skills(repository, paths, project=project, project_id=project_id))
        except (AgentKitError, OSError) as error:
            warnings.append('Client skills: ' + redact_diagnostic(str(error)))
        try:
            if agent_kit_enabled:
                # Сохраняем совместимость с внешними адаптерами старого API.
                generated.extend(expose_native_instructions(repository, paths))
            else:
                generated.extend(expose_native_instructions(repository, paths, agent_kit_enabled=False))
        except (AgentKitError, OSError) as error:
            warnings.append('Client instructions: ' + redact_diagnostic(str(error)))
        registrations = []
        try:
            registration_path = register_native_mcp(
                repository, paths, project=project, access_profile=mcp_access_profile,
                docker_routing=(docker_routes, docker_state),
            )
            generated.append(registration_path)
            registrations = json.loads(registration_path.read_text(encoding="utf-8")).get("registrations", [])
        except (AgentKitError, OSError, json.JSONDecodeError) as error:
            warnings.append('Client MCP registration: ' + redact_diagnostic(str(error)))
        required_mcp = {
            item["id"]
            for item, _ in mcp_manager.desired(project, access_profile=mcp_access_profile)
            if item.get("required") and mcp_manager.is_enabled(item, project)
        }
        registration_errors = [
            item for item in registrations
            if item.get("status") == Lifecycle.ERROR.value
        ]
        if registration_errors:
            details = "; ".join(
                f"{item.get('client')}/{item.get('mcp')}: {item.get('reason') or 'registration error'}"
                for item in registration_errors
            )
            warnings.append('Client MCP registration: ' + redact_diagnostic(details))
        incomplete = []
        for item in registrations:
            if item.get("status") not in {"AUTH_REQUIRED", "CONFIG_REQUIRED"} or not item.get("mcp"):
                continue
            severity = "required" if item.get("mcp") in required_mcp else "optional"
            incomplete.append(f"{item.get('client')}/{item.get('mcp')}: {item.get('status')} ({severity})")

    previous_path = paths.state / "effective-environment.json"
    previous = previous_path.read_text(encoding="utf-8") if previous_path.exists() else ""
    skill_inventory = skill_manager.list()
    effective = build_session_manifest(
        revision=current_revision,
        project_id=project.identifier if project else None,
        security=security_state,
        skills=skill_inventory,
        mcp=mcp_state,
        clients=[str(path) for path in generated],
        harness=resolve_harness(
            repository,
            project.manifest if project else None,
            policy_values=capability_resolution.values,
        ),
        effective_policy=(paths.installations / "clients" / "projects" / project.identifier / "effective-policy.json"
                          if project else paths.installations / "clients" / "shared" / "effective-policy.json"),
        recorded_at=datetime.now(timezone.utc).isoformat(),
        project_skills=project_skills,
    )
    serialized = json.dumps(effective, ensure_ascii=False, indent=2) + "\n"
    comparable_previous = ""
    if previous:
        try:
            previous_document = json.loads(previous)
            previous_document.pop("recorded_at", None)
            comparable_previous = json.dumps(previous_document, ensure_ascii=False, sort_keys=True)
        except json.JSONDecodeError:
            comparable_previous = previous
    comparable_current = dict(effective)
    comparable_current.pop("recorded_at", None)
    changed = comparable_previous != json.dumps(comparable_current, ensure_ascii=False, sort_keys=True)
    atomic_write(previous_path, serialized)
    atomic_write(
        paths.state / "session-revision.json",
        json.dumps({"revision": current_revision, "immutable_for_session": True}, ensure_ascii=False, indent=2) + "\n",
    )
    if project and agent_kit_enabled:
        from .memory_events import enqueue, install_memory_hooks
        from .bindings import repository_paths
        for root in repository_paths(project, paths).values():
            install_memory_hooks(root)
        if message := enqueue(project, paths, check_changes=True):
            warnings.append(message)
    return ResyncReport(
        current_revision, security_state, skill_inventory, mcp_state,
        [str(path) for path in generated], changed, incomplete, project_skills,
        docker_mcp_skipped=docker_mcp_skipped,
        warnings=warnings,
        env_imports=env_imports,
    )
