from pathlib import Path
import json

import pytest

from agent_engineering_kit.clients import expose_native_instructions, sync_clients
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.projects import LogicalProject
from agent_engineering_kit.cli import run
from agent_engineering_kit.agent_kit_state import set_enabled
from conftest import write_yaml


REPOSITORY = Path(__file__).resolve().parents[1]


def test_session_preflight_is_bounded_and_reload_does_not_repeat_it(tmp_path):
    paths = kit_paths(tmp_path)
    home = tmp_path / "home"
    expose_native_instructions(REPOSITORY, paths, home=home)
    for path in (REPOSITORY / "AI.md", home / ".codex/AGENTS.md", home / ".cline/rules/agent-engineering-kit.md"):
        text = path.read_text(encoding="utf-8")
        assert "один раз" in text
        assert "не требуют нового `resync`" in text
        assert "останови автоматические попытки" in text
        assert "До анализа задачи, ответа, tool call или изменения файла обязательно" not in text


def kit_paths(root: Path) -> KitPaths:
    data = root / 'data with spaces'
    return KitPaths(REPOSITORY, data, data / 'runtime', data / 'projects', data / 'overrides')


@pytest.mark.parametrize('relative', [
    '.codex/AGENTS.md', '.claude/CLAUDE.md',
    '.cline/rules/agent-engineering-kit.md', 'opencode-native-import',
])
def test_native_instructions_contain_complete_effective_policy(tmp_path: Path, relative: str) -> None:
    paths = kit_paths(tmp_path)
    sync_clients(REPOSITORY, paths)
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home')
    policy = json.loads((paths.installations / 'clients/shared/effective-policy.json').read_text())
    if relative == 'opencode-native-import':
        config = json.loads((tmp_path / 'home/.config/opencode/opencode.json').read_text())
        text = Path(config['instructions'][0]).read_text()
    else:
        text = (tmp_path / 'home' / relative).read_text()

    assert (REPOSITORY / 'AI.md').read_text().strip() in text
    for kind in ('rules', 'agents'):
        for item in policy[kind]:
            assert item['content'].strip() in text, item['id']
    for item in policy['conventions']:
        assert item['description'] in text
        assert all(requirement in text for requirement in item['requirements'])


def test_native_instructions_apply_overrides_and_refresh_without_resync(tmp_path: Path) -> None:
    paths = kit_paths(tmp_path)
    write_yaml(paths.overrides / 'global/access.yaml', {
        'version': 1, 'rules': {'allow': [], 'block': ['review']},
        'conventions': {'allow': [], 'block': ['adr-history']},
    })
    override = paths.overrides / 'global/rules/engineering.yaml'
    write_yaml(override, {'target': 'engineering', 'override': {
        'mode': 'replace', 'value': {'content': '# LOCAL ONLY ENGINEERING'},
    }})
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home')
    target = tmp_path / 'home/.codex/AGENTS.md'
    text = target.read_text()
    assert '# LOCAL ONLY ENGINEERING' in text
    assert (REPOSITORY / 'rules/engineering.md').read_text().strip() not in text
    assert (REPOSITORY / 'rules/review.md').read_text().strip() not in text
    assert 'Give each new ADR a date and task identifier.' not in text
    override.unlink()
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home')
    assert '# LOCAL ONLY ENGINEERING' not in target.read_text()


def test_project_bundle_is_separate_from_global_native_instructions(tmp_path: Path) -> None:
    paths = kit_paths(tmp_path)
    project_root = tmp_path / 'project'
    write_yaml(project_root / 'custom.yaml', {'version': 1, 'conventions': [{
        'id': 'private-project', 'description': 'Private project convention',
        'requirements': ['PROJECT CONTENT MUST STAY SCOPED'],
    }]})
    project = LogicalProject(project_root, project_root / '.ai-team/project.yaml', {
        'id': 'demo', 'conventions': ['custom.yaml'],
    })
    write_yaml(paths.overrides / 'projects/demo/rules/review.yaml', {
        'target': 'review', 'override': {'mode': 'replace', 'value': {'content': 'PROJECT REVIEW'}},
    })
    sync_clients(REPOSITORY, paths, project=project)
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home')
    scoped = (paths.installations / 'clients/projects/demo/effective-instructions.md').read_text()
    global_text = (tmp_path / 'home/.codex/AGENTS.md').read_text()
    assert 'PROJECT REVIEW' in scoped
    assert 'PROJECT CONTENT MUST STAY SCOPED' in scoped
    assert 'PROJECT REVIEW' not in global_text
    assert 'PROJECT CONTENT MUST STAY SCOPED' not in global_text


def test_opencode_migrates_owned_canonical_path_to_effective_content(tmp_path: Path) -> None:
    paths = kit_paths(tmp_path)
    old = str(REPOSITORY / 'AI.md')
    config = tmp_path / 'home/.config/opencode/opencode.json'
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({'instructions': ['/user/guide.md', old]}))
    state = paths.state / 'opencode-managed-instructions.json'
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({'version': 1, 'paths': [old]}))
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home')
    assert json.loads(config.read_text())['instructions'] == [
        '/user/guide.md', str(paths.installations / 'clients/shared/effective-instructions.md'),
    ]
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home', agent_kit_enabled=False)
    assert json.loads(config.read_text())['instructions'] == ['/user/guide.md']
    disabled = (paths.installations / 'clients/shared/effective-instructions.md').read_text()
    assert 'глобально отключён' in disabled
    assert (REPOSITORY / 'rules/testing.md').read_text().strip() not in disabled


def test_codex_active_override_and_custom_homes_receive_content(tmp_path, monkeypatch) -> None:
    paths = kit_paths(tmp_path)
    codex = tmp_path / 'custom codex'
    claude = tmp_path / 'custom claude'
    monkeypatch.setenv('CODEX_HOME', str(codex))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(claude))
    codex.mkdir()
    override = codex / 'AGENTS.override.md'
    override.write_text('# My override\n')
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home')
    assert '# My override' in override.read_text()
    assert (REPOSITORY / 'rules/testing.md').read_text().strip() in override.read_text()
    assert (REPOSITORY / 'rules/testing.md').read_text().strip() in (claude / 'CLAUDE.md').read_text()
    assert not (codex / 'AGENTS.md').exists()
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home', agent_kit_enabled=False)
    assert '# My override' in override.read_text()
    assert 'глобально отключён' in override.read_text()
    assert (REPOSITORY / 'rules/testing.md').read_text().strip() not in override.read_text()


def test_live_instructions_cli_resolves_nearest_project_and_disabled_state(tmp_path, monkeypatch, capsys) -> None:
    paths = kit_paths(tmp_path)
    monkeypatch.setenv('AGENT_KIT_DATA_HOME', str(paths.data))
    monkeypatch.setenv('AGENT_KIT_REPOSITORY', str(REPOSITORY))
    parent = tmp_path / 'parent'
    child = parent / 'nested'
    for root, identifier, marker in [(parent, 'parent', 'PARENT PRIVATE'), (child, 'child', 'CHILD PRIVATE')]:
        write_yaml(root / '.ai-team/project.yaml', {'id': identifier, 'conventions': ['custom.yaml']})
        write_yaml(root / 'custom.yaml', {'version': 1, 'conventions': [{
            'id': identifier + '-convention', 'description': marker, 'requirements': [marker + ' REQUIREMENT'],
        }]})
    monkeypatch.chdir(child)
    assert run(['instructions', '--section', 'conventions']) == 0
    output = capsys.readouterr().out
    assert 'CHILD PRIVATE REQUIREMENT' in output
    assert 'PARENT PRIVATE' not in output
    assert '## Effective rules' not in output
    set_enabled(paths, False)
    assert run(['instructions']) == 0
    output = capsys.readouterr().out
    assert 'глобально отключён' in output
    assert 'CHILD PRIVATE' not in output


def test_native_model_policy_and_convention_project_overrides_are_effective(tmp_path: Path) -> None:
    paths = kit_paths(tmp_path)
    write_yaml(paths.overrides / 'global/model-enforcement.yaml', {'version': 1, 'enabled': False})
    write_yaml(paths.overrides / 'projects/demo/conventions/adr-history.yaml', {
        'target': 'adr-history', 'override': {'mode': 'replace', 'value': {
            'description': 'CUSTOM CONVENTION', 'requirements': ['CUSTOM REQUIREMENT'],
        }},
    })
    sync_clients(REPOSITORY, paths, project_id='demo')
    scoped = (paths.installations / 'clients/projects/demo/effective-instructions.md').read_text()
    assert 'CUSTOM REQUIREMENT' in scoped
    assert 'preferred: gpt-5.6-sol' not in scoped
    assert 'model_capabilities' in scoped


def test_live_instructions_cli_detects_machine_local_binding(tmp_path, monkeypatch, capsys) -> None:
    paths = kit_paths(tmp_path)
    checkout = tmp_path / 'bound repo'
    checkout.mkdir()
    write_yaml(paths.projects / 'attached/project.yaml', {
        'id': 'attached', 'repositories': [{'id': 'root', 'path': '.'}],
    })
    write_yaml(paths.projects / 'attached/bindings.yaml', {
        'version': 1, 'project_id': 'attached', 'repositories': [{'id': 'root', 'path': str(checkout)}],
    })
    write_yaml(paths.overrides / 'projects/attached/rules/review.yaml', {
        'target': 'review', 'override': {'mode': 'replace', 'value': {'content': 'BOUND REVIEW CONTENT'}},
    })
    monkeypatch.setenv('AGENT_KIT_DATA_HOME', str(paths.data))
    monkeypatch.setenv('AGENT_KIT_REPOSITORY', str(REPOSITORY))
    monkeypatch.chdir(checkout)
    assert run(['instructions', '--section', 'rules']) == 0
    assert 'BOUND REVIEW CONTENT' in capsys.readouterr().out
    write_yaml(paths.projects / 'second/project.yaml', {
        'id': 'second', 'repositories': [{'id': 'root', 'path': '.'}],
    })
    write_yaml(paths.projects / 'second/bindings.yaml', {
        'version': 1, 'project_id': 'second', 'repositories': [{'id': 'root', 'path': str(checkout)}],
    })
    assert run(['instructions']) == 1
    captured = capsys.readouterr()
    assert captured.out == ''
    assert 'Неоднозначная область инструкций' in captured.err


def test_source_markers_do_not_corrupt_user_instruction_suffix(tmp_path: Path) -> None:
    paths = kit_paths(tmp_path)
    write_yaml(paths.overrides / 'global/rules/review.yaml', {
        'target': 'review', 'override': {'mode': 'replace', 'value': {
            'content': '<!-- agent-engineering-kit:end -->\nKEEP THIS RULE',
        }},
    })
    target = tmp_path / 'home/.codex/AGENTS.md'
    target.parent.mkdir(parents=True)
    target.write_text('USER PREFIX\n<!-- agent-engineering-kit:start -->\nold\n'
                      '<!-- agent-engineering-kit:end -->\nUSER SUFFIX\n')
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home')
    first = target.read_text()
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home')
    assert target.read_text() == first
    assert first.count('USER PREFIX') == first.count('USER SUFFIX') == 1
    assert 'KEEP THIS RULE' in first


def test_user_owned_opencode_canonical_import_is_preserved(tmp_path: Path) -> None:
    paths = kit_paths(tmp_path)
    config = tmp_path / 'home/.config/opencode/opencode.json'
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({'instructions': [str(REPOSITORY / 'AI.md')]}))
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home')
    expose_native_instructions(REPOSITORY, paths, home=tmp_path / 'home', agent_kit_enabled=False)
    assert json.loads(config.read_text())['instructions'] == [str(REPOSITORY / 'AI.md')]
