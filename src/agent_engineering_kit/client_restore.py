"""Обратимая публикация клиентов: private baseline и откат только изменений Kit."""

from __future__ import annotations

import base64
import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path

from .agent_kit_state import read_status
from .errors import AgentKitError
from .io import atomic_write
from .managed_paths import managed_directory
from .mcp_credentials import McpCredentialStore
from .paths import KitPaths

_ACTIVE: ContextVar[ClientJournal | None] = ContextVar("client_publication", default=None)
_MISSING = object()


def _absolute(path: Path) -> Path:
    # Не resolve(): необходимо сохранить сам пользовательский symlink.
    return Path(os.path.abspath(path.expanduser()))


def _internal(paths: KitPaths, path: Path) -> bool:
    return any(path.is_relative_to(_absolute(root)) for root in (
        paths.installations, paths.runtime, paths.state, paths.secrets, paths.overrides,
    ))


def _snapshot(path: Path, *, contents: bool = True) -> dict:
    if path.is_symlink():
        return {"kind": "link", "target": str(path.readlink())}
    if not path.exists():
        return {"kind": "absent"}
    info = path.stat()
    if path.is_file():
        data = path.read_bytes()
        result = {"kind": "file", "sha256": hashlib.sha256(data).hexdigest(), "mode": stat.S_IMODE(info.st_mode)}
        if contents:
            result["data"] = base64.b64encode(data).decode("ascii")
        return result
    if path.is_dir():
        entries = {item.name: _snapshot(item, contents=contents) for item in sorted(path.iterdir())}
        digest = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
        return {"kind": "directory", "entries": entries, "mode": stat.S_IMODE(info.st_mode), "sha256": digest}
    raise AgentKitError("Неподдерживаемый тип клиентского файла")


def _same(left: dict, right: dict) -> bool:
    if left["kind"] != right["kind"]:
        return False
    if left["kind"] in {"absent", "pending"}:
        return True
    if left["kind"] == "link":
        return left["target"] == right["target"]
    if left["kind"] == "directory":
        a, b = left["entries"], right["entries"]
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    return left["sha256"] == right["sha256"] and left.get("mode") == right.get("mode")


def _data(snapshot: dict) -> bytes:
    return base64.b64decode(snapshot["data"], validate=True)


def _validate_snapshot(value: dict, *, contents: bool, pending: bool = False) -> None:
    if not isinstance(value, dict):
        raise ValueError
    kind = value.get("kind")
    if kind == "absent" or kind == "pending" and pending:
        return
    if kind == "link":
        if not isinstance(value.get("target"), str) or "\0" in value["target"]:
            raise ValueError
        return
    if kind not in {"file", "directory"} or type(value.get("mode")) is not int or not 0 <= value["mode"] <= 0o7777:
        raise ValueError
    if kind == "file":
        if not isinstance(value.get("sha256"), str) or not re.fullmatch(r"[a-f0-9]{64}", value["sha256"]):
            raise ValueError
        if contents or "data" in value:
            if hashlib.sha256(_data(value)).hexdigest() != value["sha256"]:
                raise ValueError
    else:
        if not isinstance(value.get("entries"), dict):
            raise ValueError
        for name, child in value["entries"].items():
            if not isinstance(name, str) or name in {".", ".."} or Path(name).name != name:
                raise ValueError
            _validate_snapshot(child, contents=contents)


def _install(path: Path, snapshot: dict) -> None:
    kind = snapshot["kind"]
    if kind == "absent":
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "link":
        temporary = path.parent / f".agent-kit-restore-{uuid.uuid4().hex}"
        try:
            temporary.symlink_to(snapshot["target"], target_is_directory=Path(snapshot["target"]).is_dir())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    elif kind == "directory":
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        path.mkdir()
        for name, child in snapshot["entries"].items():
            if Path(name).name != name or name in {".", ".."}:
                raise AgentKitError("Небезопасный элемент каталога в журнале восстановления")
            _install(path / name, child)
        if os.name == "posix":
            path.chmod(snapshot["mode"])
    else:
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".agent-kit-restore-")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(_data(snapshot))
                if os.name == "posix":
                    os.fchmod(stream.fileno(), snapshot["mode"])
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)


def _json(text: bytes):
    value = text.decode("utf-8-sig")
    # JSONC comments/trailing commas, без изменения строк и URL внутри JSON.
    quoted = r'"(?:\\.|[^"\\])*"'
    value = re.sub(quoted + r"|//[^\n]*|/\*[\s\S]*?\*/",
                   lambda match: match[0] if match[0].startswith('"') else "", value)
    value = re.sub(quoted + r"|,\s*(?=[}\]])",
                   lambda match: match[0] if match[0].startswith('"') else "", value)
    return json.loads(value)


def _revert_json(before, after, current, conflicts: list[str], location: str = ""):
    if current == after:
        return before
    if before == after or current == before:
        return current
    components = location.split("/")
    if (before is _MISSING and isinstance(after, dict) and isinstance(current, dict) and len(components) > 2
            and components[-2] in {"mcpServers", "mcp", "servers", "provider", "providers"}
            and not (components[-1] == "servers" and "type" not in after)):
        # Изменённый пользователем сервер/provider сохраняется целиком, иначе
        # частичный откат мог бы оставить запись без обязательного command/type.
        conflicts.append(location)
        return current
    if isinstance(after, dict) and isinstance(current, dict) and (isinstance(before, dict) or before is _MISSING):
        original = {} if before is _MISSING else before
        result = dict(current)
        for key in original.keys() | after.keys():
            value = _revert_json(original.get(key, _MISSING), after.get(key, _MISSING),
                                 current.get(key, _MISSING), conflicts, location + "/" + key)
            if value is _MISSING:
                result.pop(key, None)
            else:
                result[key] = value
        return _MISSING if before is _MISSING and not result else result
    if (isinstance(before, list) or before is _MISSING) and isinstance(after, list) and isinstance(current, list):
        result = list(current)
        unchanged = [] if before is _MISSING else list(before)
        for value in after:
            if value in unchanged:
                unchanged.remove(value)
            elif value in result:
                result.remove(value)
        for value in unchanged:
            if value not in result:
                result.append(value)
        return result
    conflicts.append(location)
    return current


def _revert_text(before: bytes, after: bytes, current: bytes) -> bytes | None:
    before, after, current = (value.replace(b"\r\n", b"\n") for value in (before, after, current))
    a, b = before.splitlines(keepends=True), after.splitlines(keepends=True)
    result = current
    for tag, i, j, k, l in reversed(difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes()):
        if tag == "equal":
            continue
        old, managed = b"".join(a[i:j]), b"".join(b[k:l])
        if managed:
            if result.count(managed) != 1:
                return None
            result = result.replace(managed, old, 1)
        else:
            # Восстановление удалённого текста требует однозначного контекста.
            anchor = b"".join(b[max(0, k - 2):k])
            if not anchor or result.count(anchor) != 1:
                return None
            result = result.replace(anchor, anchor + old, 1)
    return result


@dataclass
class RestoreReport:
    restored: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class ClientJournal:
    def __init__(self, paths: KitPaths):
        self.paths = paths
        self.path = paths.secrets / "client-restore.json"
        with managed_directory(paths.data, paths.secrets, create=True, private=True) as directory:
            with directory.read(self.path.name) as stream:
                try:
                    self.document = json.load(stream) if stream is not None else {"version": 1, "entries": {}, "legacy": False}
                except (ValueError, UnicodeError):
                    raise AgentKitError("Некорректный private журнал восстановления клиентов") from None
        if (not isinstance(self.document, dict) or type(self.document.get("version")) is not int
                or self.document.get("version") != 1 or not isinstance(self.document.get("entries"), dict)):
            raise AgentKitError("Некорректный private журнал восстановления клиентов")
        try:
            for name, entry in self.document["entries"].items():
                if not isinstance(name, str) or not Path(name).is_absolute() or not isinstance(entry, dict):
                    raise ValueError
                _validate_snapshot(entry["before"], contents=True)
                after = entry["after"]
                _validate_snapshot(after, contents=after.get("kind") == "file", pending=True)
            parents = self.document.get("created_parents", [])
            if not isinstance(parents, list) or not all(isinstance(value, str) and Path(value).is_absolute() for value in parents):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            raise AgentKitError("Некорректный private журнал восстановления клиентов") from None

    def save(self):
        try:
            with managed_directory(self.paths.data, self.paths.secrets, create=True, private=True) as directory:
                McpCredentialStore._atomic_write(self.path, json.dumps(self.document, ensure_ascii=False) + "\n", directory)
        except OSError:
            raise AgentKitError("Не удалось сохранить private журнал восстановления клиентов; клиентские файлы не должны обновляться без baseline") from None

    def prepare(self, path: Path, after: dict):
        path = _absolute(path)
        if _internal(self.paths, path):
            return
        entries = self.document["entries"]
        name = str(path)
        if name not in entries:
            entries[name] = {"before": _snapshot(path), "after": after}
            if self._legacy_state():
                self.document["legacy"] = True
            before = entries[name]["before"]
            if (before["kind"] == "link" and str(self.paths.installations) in before["target"] or
                    before["kind"] == "directory" and ".agent-kit-managed.json" in before["entries"] or
                    before["kind"] == "file" and any(marker in _data(before) for marker in (
                        b"<!-- agent-engineering-kit:start -->", b"# agent-engineering-kit:mcp:start",
                        b'"agent-kit-', b"[mcp_servers.agent-kit-", b"# agent-kit:model-provider:"))):
                self.document["legacy"] = True
            parents = self.document.setdefault("created_parents", [])
            parent = path.parent
            while not parent.exists() and not parent.is_symlink():
                if str(parent) not in parents:
                    parents.append(str(parent))
                parent = parent.parent
        else:
            previous = entries[name]["after"]
            if previous["kind"] != "pending":
                current = _snapshot(path)
                if not _same(current, previous):
                    self._rebase(path, entries[name], current)
            entries[name]["after"] = after
        self.save()  # Baseline должен пережить сбой между записью и её завершением.

    def _rebase(self, path: Path, entry: dict, current: dict):
        """Не приписывать Kit пользовательские изменения между публикациями."""
        original, previous = entry["before"], entry["after"]
        if current["kind"] in {"absent", "link"}:
            entry["before"] = current
            return
        if current["kind"] == previous["kind"] == "file" and original["kind"] in {"file", "absent"}:
            before = _data(original) if original["kind"] == "file" else b""
            conflicts = []
            value = None
            if path.suffix.lower() in {".json", ".jsonc"}:
                try:
                    merged = _revert_json(_json(before) if before else _MISSING, _json(_data(previous)),
                                          _json(_data(current)), conflicts)
                    value = b"" if merged is _MISSING else (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode()
                except (ValueError, UnicodeError):
                    pass
            else:
                value = _revert_text(before, _data(previous), _data(current))
            if value is not None:
                if not value and original["kind"] == "absent":
                    entry["before"] = {"kind": "absent"}
                else:
                    entry["before"] = {"kind": "file", "data": base64.b64encode(value).decode("ascii"),
                                       "sha256": hashlib.sha256(value).hexdigest(), "mode": current["mode"]}
                if any(location.split("/")[-2] in {"mcpServers", "mcp", "servers", "provider", "providers"}
                       for location in conflicts if len(location.split("/")) > 2):
                    entry["user_conflicts"] = True
                return
        key = "skill_recovery" if current["kind"] == "directory" else "prepublication_recovery"
        self.document.setdefault(key, {})[str(path)] = current
        entry["archived"] = key

    def _legacy_state(self):
        # Метаданные старой установки — свидетельство, что снимка «до Kit» уже нет.
        if self.path.is_file():
            return False
        try:
            for name, key in (("client-mcp-registrations.json", "registrations"),
                              ("managed-skill-exposures.json", "paths")):
                path = self.paths.state / name
                if path.is_file() and json.loads(path.read_text(encoding="utf-8")).get(key):
                    return True
            path = self.paths.state / "client-models.json"
            return path.is_file() and any(json.loads(path.read_text(encoding="utf-8")).get(key) for key in ("codex", "opencode", "cline"))
        except (OSError, ValueError, UnicodeError, AttributeError):
            return True


def publish_clients(function):
    """Одна сериализованная публикация; вложенные адаптеры используют тот же журнал."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        paths = kwargs.get("paths") or args[1]
        active = _ACTIVE.get()
        if active is not None and active.paths.data == paths.data:
            return function(*args, **kwargs)
        from .project_skills import _repository_lock
        with _repository_lock(paths.locks / "client-state.lock"):
            if not read_status(paths).enabled:
                if function.__name__ == "register_native_mcp":
                    target = paths.state / "client-mcp-registrations.json"
                    atomic_write(target, '{"version":1,"registrations":[],"disabled":true}\n')
                    return target
                if function.__name__ == "sync_client_models":
                    return {name: {"status": "DISABLED", "changed": False} for name in
                            (kwargs.get("clients") or ("codex", "opencode", "cline", "claude-code", "claude-desktop"))}
                return []
            token = _ACTIVE.set(ClientJournal(paths))
            try:
                return function(*args, **kwargs)
            finally:
                _ACTIVE.reset(token)
    return wrapped


def before_file_write(path: Path, content: str):
    journal = _ACTIVE.get()
    if journal is not None:
        # Копия skill учитывается целиком: служебные файлы внутри неё не должны
        # восстанавливаться отдельно после удаления самой копии.
        for parent in _absolute(path).parents:
            entry = journal.document["entries"].get(str(parent))
            if entry and entry["after"]["kind"] in {"pending", "directory", "link"}:
                return
        data = content.encode("utf-8")
        journal.prepare(path, {"kind": "file", "data": base64.b64encode(data).decode("ascii"),
                               "sha256": hashlib.sha256(data).hexdigest(), "mode": 0o600 if os.name == "posix" else 0o666})


@contextmanager
def track_exposure(path: Path):
    journal = _ACTIVE.get()
    if journal is None or _internal(journal.paths, _absolute(path)):
        yield
        return
    journal.prepare(path, {"kind": "pending"})
    try:
        yield
    finally:
        journal.prepare(path, _snapshot(path, contents=False))


def restore_clients(repository: Path, paths: KitPaths, *, home: Path | None = None) -> RestoreReport:
    from .project_skills import _repository_lock
    report = RestoreReport()
    with _repository_lock(paths.locks / "client-state.lock"):
        journal = ClientJournal(paths)
        legacy = not journal.path.is_file() or journal.document.get("legacy", False)
        entries = journal.document["entries"]
        for name, entry in list(entries.items()):
            path = Path(name)
            if not path.is_absolute() or _internal(paths, path):
                raise AgentKitError("Небезопасный путь в журнале восстановления клиентов")
            before, after = entry["before"], entry["after"]
            try:
                current = _snapshot(path)
                if _same(current, before):
                    del entries[name]
                    continue
                if _same(current, after):
                    _install(path, before)
                elif (before["kind"] == "absent" and current["kind"] == after["kind"] == "directory"
                      and ".agent-kit-managed.json" in after["entries"]
                      and ".agent-kit-managed.json" in current["entries"]
                      and _same(current["entries"][".agent-kit-managed.json"], after["entries"][".agent-kit-managed.json"])):
                    # Изменённую managed-копию убираем из discovery, сохраняя
                    # её целиком вне клиентов до удаления, включая binary scripts.
                    journal.document.setdefault("skill_recovery", {})[name] = current
                    journal.save()
                    _install(path, before)
                    report.warnings.append("Изменённая копия skill сохранена в skill_recovery приватного журнала: " + name)
                elif current["kind"] == after["kind"] == "file" and before["kind"] in {"file", "absent"}:
                    old = _data(before) if before["kind"] == "file" else b""
                    content = None
                    if path.suffix.lower() in {".json", ".jsonc"}:
                        try:
                            conflicts = []
                            merged = _revert_json(_json(old) if old else _MISSING, _json(_data(after)),
                                                  _json(_data(current)), conflicts)
                            content = b"" if merged is _MISSING else (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode()
                            if conflicts:
                                report.conflicts.append(name)
                        except (ValueError, UnicodeError):
                            pass
                    else:
                        content = _revert_text(old, _data(after), _data(current))
                    if content is None:
                        report.conflicts.append(name)
                        continue
                    if not content and before["kind"] == "absent":
                        path.unlink()
                    else:
                        atomic_write(path, content.decode("utf-8"))
                        if os.name == "posix":
                            # В объединённом файле могут остаться новые credentials
                            # клиента; не ослабляем его текущие права до старого baseline.
                            path.chmod(current["mode"])
                else:
                    report.conflicts.append(name)
                    continue
                report.restored.append(name)
                if entry.get("archived"):
                    report.warnings.append("Пользовательские изменения перед повторной публикацией сохранены в " + entry["archived"] + " приватного журнала: " + name)
                if entry.get("user_conflicts"):
                    report.conflicts.append(name)
                if name not in report.conflicts:
                    del entries[name]
            except (OSError, ValueError, UnicodeError):
                report.conflicts.append(name)
        if legacy:
            from .client_restore_legacy import restore_legacy_clients
            count = len(report.restored)
            journal.document["legacy"] = True
            restore_legacy_clients(repository, paths, report, journal=journal, home=home)
            if len(report.restored) != count or journal.document.get("legacy"):
                report.warnings.append("Для прежней установки нет полного снимка до Kit: удалены распознаваемые настройки Kit; ранее перезаписанные значения могут быть невосстановимы")
            journal.document["legacy"] = bool(report.conflicts)
        remaining = []
        for name in sorted(journal.document.get("created_parents", []), key=lambda value: len(Path(value).parts), reverse=True):
            path = Path(name)
            try:
                path.rmdir()
            except FileNotFoundError:
                pass
            except OSError:
                remaining.append(name)
        journal.document["created_parents"] = remaining if entries else []
        journal.save()
    return report
