"""Декларативные локальные настройки без выполнения shell и подстановок."""

from pathlib import Path

from .errors import AgentKitError


KINDS = ('SKILLS', 'AGENTS', 'RULES', 'CONVENTIONS', 'MCP')
BOOLEANS = {'KIT_MODEL_ENFORCEMENT', 'KIT_MEMORY_AUTO_UPDATE', 'KIT_BUMBLEBEE_ENABLED'}
LISTS = {f'KIT_{kind}_{mode}' for kind in KINDS for mode in ('ALLOW', 'BLOCK')}


def read_settings(repository: Path | None, override_root: Path, project_id: str | None = None) -> dict:
    paths = ([repository / 'kit-settings.env'] if repository else [])
    paths.append(override_root.parent / 'kit-settings.env')
    if project_id:
        paths.append(override_root / 'projects' / project_id / 'kit-settings.env')
    settings = {}
    for path in paths:
        if not path.is_file():
            continue
        seen = set()
        layer = {}
        for number, raw in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            key, separator, value = line.partition('=')
            key, value = key.strip(), value.strip()
            if not separator or key not in BOOLEANS | LISTS or key in seen:
                raise AgentKitError(f'{path}:{number}: неизвестная или повторная настройка')
            seen.add(key)
            if value[:1] in ('"', "'") and value[-1:] == value[:1]:
                value = value[1:-1]
            if key in BOOLEANS:
                if value.lower() not in ('true', 'false'):
                    raise AgentKitError(f'{path}:{number}: ожидается true или false')
                layer[key] = value.lower() == 'true'
            else:
                values = [item.strip() for item in value.split(',') if item.strip()]
                if any(not all(c.isalnum() or c in '-_*' for c in item) for item in values):
                    raise AgentKitError(f'{path}:{number}: некорректный список ID')
                layer[key] = values
        for kind in KINDS:
            keys = (f'KIT_{kind}_ALLOW', f'KIT_{kind}_BLOCK')
            if any(key in layer for key in keys):
                for key in keys:
                    settings.pop(key, None)
        settings.update(layer)
    for kind in KINDS:
        if set(settings.get(f'KIT_{kind}_ALLOW', [])) & set(settings.get(f'KIT_{kind}_BLOCK', [])):
            raise AgentKitError(f'kit-settings.env: пересечение allow/block для {kind}')
    return settings
