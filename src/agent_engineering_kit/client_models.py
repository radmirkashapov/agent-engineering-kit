"""Безопасная публикация модели и endpoint без управления секретами."""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .errors import AgentKitError
from .client_restore import publish_clients
from .io import write_if_changed, load_json, load_yaml
from .model_credentials import ModelCredentialStore
from .models import load_policy, validate_models
from .paths import KitPaths, ensure_runtime
from .opencode_config import config_major


CLIENT_MODEL_CAPABILITIES: dict[str, dict[str, str]] = {
    "codex": {
        "mode": "managed",
        "path": "~/.codex/config.toml",
        "credentials": "Codex reads the API key from env_key; Kit preserves an existing env_key.",
    },
    "opencode": {
        "mode": "managed",
        "path": "~/.config/opencode/opencode.json",
        "credentials": "OpenCode reads env or settings.apiKey; Kit preserves both fields.",
    },
    "cline": {
        "mode": "managed",
        "path": "~/.cline/data/settings/providers.json and models.json",
        "credentials": "Kit registers the catalog and base URL; it preserves an existing API key and imports a local credential only when the field is empty.",
    },
    "claude-code": {
        "mode": "manual",
        "path": "Claude Code settings and environment",
        "credentials": "Claude Code uses its own authentication and Anthropic-compatible transport.",
    },
    "claude-desktop": {
        "mode": "unsupported",
        "path": "Claude Desktop account settings",
        "credentials": "Claude Desktop has no managed OpenAI-compatible provider contract.",
    },
}


def _local_document(repository: Path, paths: KitPaths) -> dict[str, Any]:
    preferred = paths.overrides / "models.yaml"
    if preferred.is_file():
        return load_yaml(preferred)
    fallback = repository / "models" / "user.local.yaml"
    return load_yaml(fallback) if fallback.is_file() else {}


def model_catalog(repository: Path, paths: KitPaths) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Вернуть effective providers и модели, пригодные для client registration."""
    corporate = load_yaml(repository / "models" / "corporate.yaml")
    local = _local_document(repository, paths)
    policy = load_policy(repository, local_path=paths.overrides / "models.yaml")
    providers: dict[str, dict[str, Any]] = {}
    for document in (corporate, local):
        for item in document.get("providers", []) or []:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                providers[item["id"]] = dict(item)
    effective = {**policy.corporate, **policy.local}
    models: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in effective.values():
        provider = item.get("provider")
        if isinstance(provider, str) and provider in providers:
            models[provider].append(dict(item))
    return providers, {identifier: sorted(values, key=lambda item: item["id"]) for identifier, values in models.items()}


def list_client_models(repository: Path, paths: KitPaths) -> list[dict[str, Any]]:
    providers, models = model_catalog(repository, paths)
    return [
        {**provider, "models": models.get(identifier, [])}
        for identifier, provider in sorted(providers.items())
    ]


def client_model_status(repository: Path, paths: KitPaths) -> dict[str, dict[str, Any]]:
    providers, models = model_catalog(repository, paths)
    result: dict[str, dict[str, Any]] = {}
    for client, capability in CLIENT_MODEL_CAPABILITIES.items():
        result[client] = {
            **capability,
            "providers": sorted(identifier for identifier in models if providers[identifier].get("base_url")),
        }
    return result


def _state_path(paths: KitPaths) -> Path:
    return paths.state / "client-models.json"


def _load_state(paths: KitPaths) -> dict[str, Any]:
    path = _state_path(paths)
    if not path.is_file():
        return {"codex": [], "opencode": [], "cline": [], "opencode_config": None}
    document = load_json(path)
    return {
        "codex": [item for item in document.get("codex", []) if isinstance(item, str)],
        "opencode": [item for item in document.get("opencode", []) if isinstance(item, str)],
        "cline": [item for item in document.get("cline", []) if isinstance(item, str)],
        "opencode_config": document.get("opencode_config") if isinstance(document.get("opencode_config"), str) else None,
    }


def _write_state(paths: KitPaths, state: dict[str, Any]) -> None:
    write_if_changed(_state_path(paths), json.dumps({"version": 1, **state}, ensure_ascii=False, indent=2) + "\n")


def _toml_value(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _codex_block(provider: dict[str, Any], *, use_credential_command: bool = False) -> str:
    identifier = provider["id"]
    lines = [
        f"# agent-kit:model-provider:{identifier}:start",
        f"[model_providers.{identifier}]",
        f"name = {_toml_value(str(provider.get('name') or identifier))}",
        f"base_url = {_toml_value(str(provider['base_url']))}",
    ]
    if use_credential_command and provider.get("api_key_env"):
        # Codex запускает команду только при запросе bearer-токена. Значение не
        # попадает ни в config.toml, ни в окружение desktop-процесса.
        lines.extend([
            "[model_providers." + identifier + ".auth]",
            'command = "agent-kit"',
            'args = ["models", "creds", "read", ' + _toml_value(str(provider["api_key_env"])) + "]",
        ])
    elif provider.get("api_key_env"):
        lines.append(f"env_key = {_toml_value(str(provider['api_key_env']))}")
    lines.append(f"wire_api = {_toml_value(str(provider.get('wire_api') or 'responses'))}")
    lines.append(f"# agent-kit:model-provider:{identifier}:end")
    return "\n".join(lines) + "\n"


def _preserved_codex_env_key(block: str) -> str | None:
    match = re.search(
        r"^env_key\s*=\s*(?:\"(?P<double>(?:\\.|[^\"\\])*)\"|'(?P<single>[^']*)')\s*(?:#.*)?$",
        block,
        flags=re.MULTILINE,
    )
    if match is None:
        return None
    if match.group("double") is not None:
        return json.loads(f'"{match.group("double")}"')
    return match.group("single")


def _sync_codex(providers: Iterable[dict[str, Any]], paths: KitPaths, home: Path) -> dict[str, Any]:
    config_path = home / ".codex" / "config.toml"
    content = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""
    state = _load_state(paths)
    owned = set(state["codex"])
    changed = False
    synchronized: list[str] = []
    for provider in providers:
        identifier = provider["id"]
        marker = re.escape(f"# agent-kit:model-provider:{identifier}:start")
        end = re.escape(f"# agent-kit:model-provider:{identifier}:end")
        existing = re.search(marker + r"\n.*?" + end + r"\n?", content, flags=re.DOTALL)
        table = re.search(r"^\[model_providers\." + re.escape(identifier) + r"\]\s*$", content, flags=re.MULTILINE)
        # Одного state недостаточно: пользователь мог удалить managed-блок
        # и использовать table для иной конфигурации provider.
        if table and not existing:
            raise AgentKitError(f"Codex model provider ownership collision: {identifier}")
        rendered_provider = dict(provider)
        if existing:
            if env_key := _preserved_codex_env_key(existing.group(0)):
                rendered_provider["api_key_env"] = env_key
        use_credential_command = bool(
            not existing or not _preserved_codex_env_key(existing.group(0))
        ) and bool(
            rendered_provider.get("api_key_env")
            and ModelCredentialStore(paths).value_file(str(rendered_provider["api_key_env"]))
        )
        block = _codex_block(rendered_provider, use_credential_command=use_credential_command)
        if existing:
            updated = content[:existing.start()] + block + content[existing.end():]
        else:
            updated = content + ("\n" if content and not content.endswith("\n\n") else "") + block
        if updated != content:
            content = updated
            changed = True
        owned.add(identifier)
        synchronized.append(identifier)
    if changed:
        write_if_changed(config_path, content)
    state["codex"] = sorted(owned)
    _write_state(paths, state)
    return {"status": "SYNCED", "path": str(config_path), "providers": synchronized, "changed": changed}


def _opencode_models(models: list[dict[str, Any]], *, major: int = 2) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for item in models:
        value: dict[str, Any] = {"name": item.get("name") or item["id"]}
        if item.get("model_id"):
            value["id" if major == 1 else "modelID"] = item["model_id"]
        limit = {key: item[source] for key, source in (("context", "context_window"), ("output", "max_output_tokens")) if item.get(source)}
        if limit and (major == 2 or {"context", "output"} <= limit.keys()):
            value["limit"] = limit
        result[item["id"]] = value
    return result


def _sync_opencode(providers: Iterable[dict[str, Any]], models: dict[str, list[dict[str, Any]]], paths: KitPaths, home: Path) -> dict[str, Any]:
    from .clients import _load_opencode_config

    json_path = home / ".config" / "opencode" / "opencode.json"
    jsonc_path = home / ".config" / "opencode" / "opencode.jsonc"
    config_path = jsonc_path if jsonc_path.is_file() else json_path
    state = _load_state(paths)
    document = _load_opencode_config(config_path)
    major = config_major(document)
    key, old_key = ("provider", "providers") if major == 1 else ("providers", "provider")
    options_key, old_options_key = ("options", "settings") if major == 1 else ("settings", "options")
    provider_map = document.setdefault(key, {})
    old_map = document.get(old_key, {})
    if not isinstance(provider_map, dict) or not isinstance(old_map, dict):
        raise AgentKitError(f"OpenCode providers/provider должен быть object: {config_path}")
    previous = json.dumps(document, ensure_ascii=False, sort_keys=True)
    providers = list(providers)
    for provider in providers:
        identifier = provider["id"]
        existing = provider_map.get(identifier, {})
        if not isinstance(existing, dict):
            raise AgentKitError(f"Некорректный provider OpenCode: {identifier}")
        old = old_map.get(identifier)
        if old is not None:
            if not isinstance(old, dict) or (identifier not in state["opencode"] and not old.get("_agent_kit_managed")):
                raise AgentKitError(f"Миграция пользовательского provider OpenCode требует проверки: {identifier}; {config_path}")
            if set(old) - {"name", "env", "npm", "package", "options", "settings", "models", "_agent_kit_managed"}:
                raise AgentKitError(f"Неизвестные поля прежнего provider OpenCode: {identifier}; {config_path}")
            if not isinstance(old.get(old_options_key, {}), dict) or not isinstance(existing.get(options_key, {}), dict):
                raise AgentKitError(f"Некорректные options/settings OpenCode: {identifier}; {config_path}")
            existing = {**old, **existing, options_key: {**(old.get(old_options_key) or {}), **(existing.get(options_key) or {})}}
            del old_map[identifier]
        existing = {k: v for k, v in existing.items() if k not in {"_agent_kit_managed", old_options_key, "package" if major == 1 else "npm"}}
        if not isinstance(existing.get(options_key, {}), dict):
            raise AgentKitError(f"Некорректные options/settings OpenCode: {identifier}; {config_path}")
        settings = dict(existing.get(options_key) or {})
        settings["baseURL"] = provider["base_url"]
        credential_file = (
            ModelCredentialStore(paths).value_file(str(provider["api_key_env"]))
            if provider.get("api_key_env") else None
        )
        if "apiKey" not in settings and credential_file:
            settings["apiKey"] = "{file:" + str(credential_file) + "}"
        updated = {**existing, "name": provider.get("name") or identifier,
                   ("npm" if major == 1 else "package"): "@ai-sdk/openai-compatible" if major == 1 else "@opencode/ai/providers/openai-compatible",
                   options_key: settings, "models": _opencode_models(models.get(identifier, []), major=major)}
        if "env" not in updated and provider.get("api_key_env"):
            updated["env"] = [provider["api_key_env"]]
        provider_map[identifier] = updated
    if major == 1 and old_map:
        raise AgentKitError(f"OpenCode V1 не поддерживает пользовательские providers V2; требуется миграция: {config_path}")
    if old_key in document and not old_map:
        del document[old_key]
    serialized = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    changed = previous != json.dumps(document, ensure_ascii=False, sort_keys=True) or not config_path.is_file()
    try:
        if changed:
            write_if_changed(config_path, serialized)
    except OSError:
        return {"status": "CONFIG_REQUIRED", "path": str(config_path), "changed": False,
                "reason": "Agent Kit needs permission to write the OpenCode user configuration"}
    state["opencode"] = sorted(provider["id"] for provider in providers)
    _write_state(paths, state)
    return {"status": "SYNCED", "path": str(config_path), "providers": state["opencode"], "changed": changed}


def _cline_paths(home: Path, environment: dict[str, str] | None = None) -> tuple[Path, Path]:
    """Разрешить documented Cline locations на Linux, macOS и Windows."""
    env = environment or os.environ
    configured = env.get("CLINE_PROVIDER_SETTINGS_PATH")
    if configured:
        providers_path = Path(configured).expanduser()
        return providers_path, providers_path.parent / "models.json"
    cline_root = Path(env["CLINE_DIR"]).expanduser() if env.get("CLINE_DIR") else home / ".cline"
    data_root = Path(env["CLINE_DATA_DIR"]).expanduser() if env.get("CLINE_DATA_DIR") else cline_root / "data"
    settings = data_root / "settings"
    return settings / "providers.json", settings / "models.json"


def _cline_document(path: Path, *, label: str, default: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return dict(default)
    try:
        document = load_json(path)
    except AgentKitError as error:
        raise AgentKitError(f"Некорректный {label}; конфигурация Cline не изменена: {path}") from error
    return document


def _cline_model_entry(model: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    identifier = str(model.get("model_id") or model["id"])
    capabilities = model.get("capabilities") if isinstance(model.get("capabilities"), dict) else {}
    supported = []
    if capabilities.get("tool_use"):
        supported.append("tools")
    if capabilities.get("reasoning"):
        supported.append("reasoning")
    if capabilities.get("long_context"):
        supported.append("streaming")
    entry: dict[str, Any] = {
        "id": identifier,
        "name": str(model.get("name") or identifier),
        "_agent_kit_managed": True,
    }
    if isinstance(model.get("context_window"), int) and model["context_window"] > 0:
        entry["contextWindow"] = model["context_window"]
    if isinstance(model.get("max_output_tokens"), int) and model["max_output_tokens"] > 0:
        entry["maxTokens"] = model["max_output_tokens"]
    if supported:
        entry["capabilities"] = supported
    if capabilities.get("reasoning"):
        entry["supportsReasoning"] = True
    return identifier, entry


def _cline_protocol(provider: dict[str, Any]) -> str:
    return "openai-responses" if provider.get("wire_api") == "responses" else "openai-chat"


def _sync_cline(
    providers: Iterable[dict[str, Any]],
    models: dict[str, list[dict[str, Any]]],
    paths: KitPaths,
    home: Path,
    *,
    environment: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Safely publish a custom OpenAI-compatible provider and its model picker."""
    providers_path, models_path = _cline_paths(home, environment)
    provider_list = list(providers)
    # Не создаём пустой internal state Cline на машине, где корпоративный
    # каталог не определяет ни одного подключаемого provider.
    if not provider_list:
        return {"status": "SYNCED", "paths": [str(providers_path), str(models_path)], "providers": [], "changed": False}
    provider_document = _cline_document(
        providers_path, label="Cline providers.json", default={"version": 1, "modes": {}, "providers": {}},
    )
    stored_providers = provider_document.setdefault("providers", {})
    if not isinstance(stored_providers, dict):
        raise AgentKitError(f"Cline providers должен быть object: {providers_path}")
    provider_document.setdefault("version", 1)
    provider_document.setdefault("modes", {})
    models_document = _cline_document(models_path, label="Cline models.json", default={"version": 1, "providers": {}})
    stored_catalog = models_document.setdefault("providers", {})
    if not isinstance(stored_catalog, dict):
        raise AgentKitError(f"Cline models providers должен быть object: {models_path}")
    models_document.setdefault("version", 1)

    credential_values = ModelCredentialStore(paths).load()
    timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    synchronized: list[str] = []
    for provider in provider_list:
        identifier = str(provider["id"])
        existing_record = stored_providers.get(identifier)
        existing_record = existing_record if isinstance(existing_record, dict) else {}
        existing_settings = existing_record.get("settings")
        settings = dict(existing_settings) if isinstance(existing_settings, dict) else {}
        settings.update({
            "provider": identifier,
            "baseUrl": str(provider["base_url"]),
            "protocol": _cline_protocol(provider),
            "client": "openai-compatible",
        })
        provider_models = models.get(identifier, [])
        model_ids = {str(item.get("model_id") or item["id"]) for item in provider_models}
        if provider_models and settings.get("model") not in model_ids:
            settings["model"] = str(provider_models[0].get("model_id") or provider_models[0]["id"])
        credential_name = provider.get("api_key_env")
        if not settings.get("apiKey") and isinstance(credential_name, str) and credential_values.get(credential_name):
            # providers.json is Cline's owner-only credential storage. Never
            # overwrite a value configured by the developer or OAuth state.
            settings["apiKey"] = credential_values[credential_name]
        record = {
            **existing_record,
            "settings": settings,
            "tokenSource": existing_record.get("tokenSource", "manual"),
        }
        if record != existing_record:
            record["updatedAt"] = timestamp
        stored_providers[identifier] = record
        model_map = dict(stored_catalog.get(identifier, {})) if isinstance(stored_catalog.get(identifier), dict) else {}
        model_map["_agent_kit_managed"] = True
        model_map["provider"] = {
            "name": str(provider.get("name") or identifier),
            "baseUrl": str(provider["base_url"]),
            "defaultModelId": settings.get("model"),
            "protocol": _cline_protocol(provider),
            "client": "openai-compatible",
        }
        model_map["models"] = dict(_cline_model_entry(model) for model in provider_models)
        stored_catalog[identifier] = model_map
        synchronized.append(identifier)
    try:
        providers_changed = write_if_changed(providers_path, json.dumps(provider_document, ensure_ascii=False, indent=2) + "\n")
        models_changed = write_if_changed(models_path, json.dumps(models_document, ensure_ascii=False, indent=2) + "\n")
    except OSError:
        return {"status": "CONFIG_REQUIRED", "paths": [str(providers_path), str(models_path)], "changed": False,
                "reason": "Agent Kit needs permission to write Cline provider settings"}
    state = _load_state(paths)
    state["cline"] = sorted(synchronized)
    _write_state(paths, state)
    return {"status": "SYNCED", "paths": [str(providers_path), str(models_path)], "providers": synchronized,
            "changed": providers_changed or models_changed}


@publish_clients
def sync_client_models(
    repository: Path, paths: KitPaths, *, home: Path | None = None, clients: Iterable[str] | None = None,
    environment: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Синхронизировать только безопасно управляемые client model contracts."""
    ensure_runtime(paths)
    validation = validate_models(repository, include_local=True, local_path=paths.overrides / "models.yaml")
    if not validation.ok:
        messages = "; ".join(item.message for item in validation.diagnostics if item.severity == "ERROR")
        raise AgentKitError(f"Некорректный local model catalog: {messages}")
    selected = tuple(clients or CLIENT_MODEL_CAPABILITIES)
    unknown = sorted(set(selected) - set(CLIENT_MODEL_CAPABILITIES))
    if unknown:
        raise AgentKitError(f"Неизвестный client model adapter: {', '.join(unknown)}")
    user_home = home or Path.home()
    providers, models = model_catalog(repository, paths)
    compatible = [provider for identifier, provider in providers.items() if provider.get("base_url") and identifier in models]
    result: dict[str, dict[str, Any]] = {}
    for client in selected:
        mode = CLIENT_MODEL_CAPABILITIES[client]["mode"]
        if mode == "managed":
            if client == "codex":
                result[client] = _sync_codex(compatible, paths, user_home)
            elif client == "opencode":
                try:
                    result[client] = _sync_opencode(compatible, models, paths, user_home)
                except AgentKitError as error:
                    from .clients import _opencode_config_path
                    result[client] = {"status": "CONFIG_REQUIRED", "path": str(_opencode_config_path(user_home)),
                                      "changed": False, "reason": str(error)}
            else:
                result[client] = _sync_cline(compatible, models, paths, user_home, environment=environment)
        else:
            result[client] = {"status": mode.upper(), **CLIENT_MODEL_CAPABILITIES[client], "changed": False}
    return result
