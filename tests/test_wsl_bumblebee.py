import pytest

from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.process import CommandResult
from agent_engineering_kit.wsl_bumblebee import WslBumblebee


@pytest.mark.parametrize("kernel,go_code,error", [
    ("4.4-Microsoft", 0, "WSL2"),
    ("6.6-microsoft-standard-WSL2", 127, "Go внутри"),
])
def test_wsl_requires_existing_wsl2_and_linux_go(monkeypatch, kernel, go_code, error):
    monkeypatch.setattr("agent_engineering_kit.wsl_bumblebee.shutil.which", lambda _: "wsl.exe")
    calls = []

    def runner(args, **kwargs):
        assert kwargs == {"encoding": "utf-8"}
        calls.append(args)
        return CommandResult(tuple(args), go_code if args[-2:] == ["go", "version"] else 0,
                             kernel if args[-2:] == ["uname", "-r"] else "", "")

    with pytest.raises(AgentKitError, match=error):
        WslBumblebee(runner).check()
    assert not any("--install" in args for args in calls)


def test_wsl_refuses_invalid_path_conversion_output(tmp_path, monkeypatch):
    monkeypatch.setattr("agent_engineering_kit.wsl_bumblebee.shutil.which", lambda _: "wsl.exe")
    bridge = WslBumblebee(lambda args, **_: CommandResult(tuple(args), 0, "/one\n/two\n", ""))
    with pytest.raises(AgentKitError, match="преобразовать путь"):
        bridge.path(tmp_path)


def test_wsl_bad_output_encoding_is_a_safe_actionable_error(monkeypatch):
    monkeypatch.setattr("agent_engineering_kit.wsl_bumblebee.shutil.which", lambda _: "wsl.exe")

    def runner(_args, **_kwargs):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid output")

    with pytest.raises(AgentKitError, match="проверьте дистрибутив"):
        WslBumblebee(runner).check()
