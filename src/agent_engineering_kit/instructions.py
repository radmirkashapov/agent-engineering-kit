"""Compile complete, scoped client instructions from the effective policy."""

from __future__ import annotations

import json
from pathlib import Path

from .access import resolve_access
from .bindings import load_attached_project, repository_paths
from .conventions import load_conventions
from .errors import AgentKitError
from .io import markdown_frontmatter
from .local_runtime import model_enforcement, portable_content
from .overrides import apply_local_overrides
from .paths import KitPaths
from .projects import LogicalProject, find_project


SECTIONS = ('all', 'core', 'rules', 'conventions', 'agents', 'skills')
DISABLED_INSTRUCTIONS = (
    'Agent Engineering Kit глобально отключён на этой машине.\n'
    'Не применяй профили, роли, rules и skills Agent Engineering Kit к агентам.\n'
    'Для повторного включения выполни `agent-kit enable`.\n'
)


def instruction_directory(paths: KitPaths, project_id: str | None = None) -> Path:
    root = paths.installations / 'clients'
    return root / 'projects' / project_id if project_id else root / 'shared'


def current_instruction_project(start: Path, paths: KitPaths) -> LogicalProject | None:
    """Find the nearest manifest or bound repository, never a last-used project."""
    current = start.resolve()
    direct = find_project(current)
    candidates = [(len(direct.root.parts), direct)] if direct else []
    for descriptor in sorted(paths.projects.glob('*/project.yaml')):
        if direct and descriptor.parent.name == direct.identifier:
            continue
        attached = load_attached_project(descriptor.parent.name, paths)
        if attached is None:
            continue
        for root in repository_paths(attached, paths).values():
            if current.is_relative_to(root):
                candidates.append((len(root.parts), attached))
    if not candidates:
        return None
    depth = max(item[0] for item in candidates)
    nearest = {project.identifier: project for distance, project in candidates if distance == depth}
    if len(nearest) != 1:
        raise AgentKitError('Неоднозначная область инструкций: несколько logical projects привязаны к текущей папке')
    return next(iter(nearest.values()))


def build_instruction_policy(
    repository: Path, paths: KitPaths, *, project: LogicalProject | None = None,
    project_id: str | None = None, capability_policy: dict | None = None,
) -> dict:
    """Use the same resolution for JSON, native instructions and live CLI reads."""
    project_id = project.identifier if project else project_id
    enforce_models = model_enforcement(paths, project_id)
    if (capability_policy is None and (repository / 'catalog/corporate/mcp-profile.yaml').is_file()
            and (repository / 'models/corporate.yaml').is_file() and (project_id is None or project is not None)):
        from .policy import effective_policy
        capability_policy = effective_policy(repository, paths, project).as_dict()
    agents = []
    for path in sorted((repository / 'agents').glob('*.md')):
        metadata = markdown_frontmatter(path)
        agents.append({**metadata, 'id': metadata.get('id', path.stem),
                       'content': path.read_text(encoding='utf-8')})
    rules = [
        {'id': path.stem,
         'policy': 'enforced' if path.stem in {'security', 'context', 'models'} else 'configurable',
         'content': path.read_text(encoding='utf-8')}
        for path in sorted((repository / 'rules').glob('*.md'))
    ]

    def resolve(items: list[dict], kind: str) -> list[dict]:
        items = apply_local_overrides(items, paths.overrides, kind, project_id,
                                     enforced={item['id'] for item in items if item.get('policy') == 'enforced'})
        access = resolve_access({item['id'] for item in items}, paths.overrides, kind,
                                project_id, repository=repository)
        items = [item for item in items if access[item['id']].enabled]
        if not enforce_models:
            for item in items:
                item.pop('model', None)
                item['content'] = portable_content(item.get('content', ''))
        return items

    return {
        'version': 2, 'model_enforcement': enforce_models,
        'agents': resolve(agents, 'agents'), 'rules': resolve(rules, 'rules'),
        'conventions': load_conventions(repository, project, paths=paths, project_id=project_id)
                       if (repository / 'conventions').is_dir() else [],
        'capability_policy': capability_policy or {
            'values': {'models.enforcement': enforce_models}, 'provenance': {}, 'warnings': [],
        },
    }


def render_instructions(
    repository: Path, paths: KitPaths, policy: dict, *, project_id: str | None = None,
    skill_index: str = '', section: str = 'all',
) -> str:
    """Render contents, not a chain of references for the model to discover."""
    directory = instruction_directory(paths, project_id)
    scope_instruction = (
        'Проектный effective-снимок уже получен для этой области; повторять его чтение не требуется. '
        if project_id else
        'Для текущего logical project выполни `agent-kit instructions` из его рабочей папки после resync. '
    )
    lines = [
        '# Agent Engineering Kit — effective instructions', '',
        f"Область: {'logical project ' + project_id if project_id else 'общая конфигурация машины'}.",
        f'Корень Kit для относительных ссылок из исходных инструкций: {repository}.',
        f'Canonical entrypoint: {repository / "AI.md"}.',
        f'Каталог публикации и относительных ссылок индекса skills: {directory}.', '',
        'Ниже находится полный снимок выбранных компонентов после overrides и allow/block. '
        'Он имеет приоритет над перечнями и ссылками в canonical AI.md. '
        'Повторённые в canonical-тексте требования не восстанавливают отключённые правила. '
        'Отключённые компоненты не загружай из исходников. '
        'Определения ролей применяй при выборе соответствующей роли, а не все одновременно.',
        scope_instruction +
        'Полученный проектный снимок целиком заменяет общую политику Kit для этой задачи; '
        'отсутствующие в нём компоненты не наследуются из общего снимка. '
        'При смене проекта получи снимок заново. '
        'Если tool обрезал вывод, прочитай отдельно `agent-kit instructions --section core`, '
        '`--section rules`, `--section conventions`, `--section agents` и `--section skills`.',
        f"Привязки к моделям: {'включены' if policy['model_enforcement'] else 'отключены; модель выбирается клиентом'}. "
        'Это значение имеет приоритет над упоминаниями моделей в исходной прозе Kit.', '',
    ]
    if section != 'all':
        lines += [f'Это только раздел {section} общей политики выбранной области. '
                  'Отсутствие других разделов в этом выводе не означает их отключение.', '']
    if section in ('all', 'core'):
        lines += ['## Canonical entrypoint', '', (repository / 'AI.md').read_text(encoding='utf-8-sig').strip(), '']
    for kind in ('rules', 'conventions', 'agents'):
        if section not in ('all', kind):
            continue
        lines += [f'## Effective {kind}', '']
        if not policy[kind]:
            lines += ['Нет включённых компонентов.', '']
        for item in policy[kind]:
            lines += [f"### {kind}/{item['id']}", '']
            if kind == 'conventions':
                lines += [item['description'], '']
                lines += [f'- {requirement}' for requirement in item['requirements']]
            else:
                metadata = {key: value for key, value in item.items() if key != 'content'}
                lines += ['Метаданные effective-компонента:', '', '```json',
                          json.dumps(metadata, ensure_ascii=False, indent=2), '```', '',
                          item.get('content', '').strip()]
            lines += ['']
    if section in ('all', 'skills'):
        lines += ['## Skills discovery', '',
                  'Загружай тело нужного skill через нативный каталог клиента. '
                  'Скрипты и references разрешай относительно каталога этого skill. '
                  'Для проектного skill используй `agent-kit skills read <id> --project-id <id>` '
                  'из текущей рабочей папки.', '', skill_index.strip(), '']
    if section == 'all':
        lines += ['## Effective capability policy', '', '```json',
                  json.dumps(policy['capability_policy'], ensure_ascii=False, indent=2), '```', '']
    return '\n'.join(lines).rstrip() + '\n'
