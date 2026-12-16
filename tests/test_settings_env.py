from pathlib import Path

import pytest

from agent_engineering_kit.access import resolve_access
from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.io import atomic_write
from agent_engineering_kit.local_runtime import model_enforcement
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.settings_env import read_settings


def test_layers_are_live_and_deleted_keys_revert(tmp_path):
    repo, data = tmp_path/'kit', tmp_path/'data'
    overrides = data/'overrides'
    paths = KitPaths(repo, data, data/'runtime', data/'projects', overrides)
    atomic_write(repo/'kit-settings.env', 'KIT_MODEL_ENFORCEMENT=false\nKIT_SKILLS_ALLOW=review\n')
    assert not model_enforcement(paths, 'demo')
    atomic_write(overrides/'projects/demo/kit-settings.env', 'KIT_MODEL_ENFORCEMENT=true\n')
    assert model_enforcement(paths, 'demo')
    atomic_write(overrides/'projects/demo/kit-settings.env', '# Removed\n')
    assert not model_enforcement(paths, 'demo')
    atomic_write(repo/'kit-settings.env', '# Removed\n')
    assert model_enforcement(paths, 'demo')


def test_env_selection_overrides_yaml_acl_without_mutation(tmp_path):
    repo, overrides = tmp_path/'kit', tmp_path/'data/overrides'
    atomic_write(overrides/'global/access.yaml', 'version: 1\nskills:\n  allow: []\n  block: [review]\n')
    before = (overrides/'global/access.yaml').read_bytes()
    atomic_write(repo/'kit-settings.env', 'KIT_SKILLS_ALLOW=review\n')
    decisions = resolve_access({'review', 'other'}, overrides, 'skills', repository=repo)
    assert decisions['review'].enabled and not decisions['other'].enabled
    assert (overrides/'global/access.yaml').read_bytes() == before
    atomic_write(repo/'kit-settings.env', 'KIT_SKILLS_BLOCK=*\n')
    assert not any(row.enabled for row in resolve_access({'review', 'other'}, overrides, 'skills', repository=repo).values())


@pytest.mark.parametrize('content', ['KIT_MODEL_ENFORCEMENT=nope', 'UNKNOWN=true', 'KIT_MCP_ALLOW=x\nKIT_MCP_BLOCK=x', 'KIT_MEMORY_AUTO_UPDATE=true\nKIT_MEMORY_AUTO_UPDATE=false'])
def test_invalid_settings_fail_without_echoing_values(tmp_path, content):
    atomic_write(tmp_path/'kit-settings.env', content)
    with pytest.raises(AgentKitError):
        read_settings(tmp_path, tmp_path/'data/overrides')


def test_project_selection_replaces_both_global_lists(tmp_path):
    root = tmp_path/'data/overrides'
    atomic_write(tmp_path/'kit-settings.env', 'KIT_SKILLS_BLOCK=review\n')
    atomic_write(root/'projects/demo/kit-settings.env', 'KIT_SKILLS_ALLOW=review\n')
    assert resolve_access({'review'}, root, 'skills', 'demo', repository=tmp_path)['review'].enabled


def test_explicit_mcp_selection_activates_without_project_signal(tmp_path):
    from agent_engineering_kit.mcp_manager import McpManager
    repo = Path(__file__).resolve().parents[1]
    paths = KitPaths(repo, tmp_path, tmp_path/'runtime', tmp_path/'projects', tmp_path/'overrides')
    atomic_write(tmp_path/'kit-settings.env', 'KIT_MCP_ALLOW=sonarqube\n')
    assert McpManager(repo, paths).is_enabled({'id': 'sonarqube', 'activation': 'sonar'})


def test_bumblebee_setting_respects_project_layer_and_boolean_validation(tmp_path):
    root = tmp_path / "data/overrides"
    atomic_write(tmp_path / "kit-settings.env", "KIT_BUMBLEBEE_ENABLED=false\n")
    atomic_write(root / "projects/demo/kit-settings.env", "KIT_BUMBLEBEE_ENABLED=true\n")
    assert read_settings(tmp_path, root, "demo")["KIT_BUMBLEBEE_ENABLED"] is True
    assert read_settings(tmp_path, root)["KIT_BUMBLEBEE_ENABLED"] is False
    atomic_write(tmp_path / "kit-settings.env", "KIT_BUMBLEBEE_ENABLED=invalid\n")
    with pytest.raises(AgentKitError):
        read_settings(tmp_path, root)


def test_security_mirror_settings_preserve_layering_and_reject_credentials(tmp_path):
    root = tmp_path / 'data/overrides'
    atomic_write(tmp_path / 'kit-settings.env', 'KIT_SECURITY_GITHUB_BASE_URL=https://nexus.example.test/github/\n')
    atomic_write(root.parent / 'kit-settings.env', 'KIT_SECURITY_GITHUB_BASE_URL=file:///C:/mirror\n')
    assert read_settings(tmp_path, root)['KIT_SECURITY_GITHUB_BASE_URL'] == 'file:///C:/mirror'
    atomic_write(root.parent / 'kit-settings.env', 'KIT_SECURITY_GITHUB_BASE_URL=https://user:fixture-password-42@example.test\n')
    with pytest.raises(AgentKitError) as observed:
        read_settings(tmp_path, root)
    assert 'fixture-password-42' not in str(observed.value)


def test_corporate_security_sources_apply_to_all_devices_with_local_override(tmp_path):
    from conftest import write_yaml
    write_yaml(tmp_path / 'catalog/corporate/security-sources.yaml', {
        'version': 1, 'github_base_url': 'https://nexus.example.test/github',
    })
    for device in ('windows', 'linux'):
        root = tmp_path / device / 'overrides'
        assert read_settings(tmp_path, root)['KIT_SECURITY_GITHUB_BASE_URL'] == 'https://nexus.example.test/github'
    atomic_write(tmp_path / 'windows/kit-settings.env', 'KIT_SECURITY_GITHUB_BASE_URL=file:///C:/mirror\n')
    assert read_settings(tmp_path, tmp_path / 'windows/overrides')['KIT_SECURITY_GITHUB_BASE_URL'] == 'file:///C:/mirror'
