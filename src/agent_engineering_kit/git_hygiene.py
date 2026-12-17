"""Защита Git от локальных файлов и явных секретов."""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from pathlib import Path

from .result import ValidationResult
from .paths import KitPaths


LOCAL_ONLY_PATTERNS = (
    "models/user.local.yaml",
    "models/*.local.yaml",
    "overrides/*.local.*",
    "overrides/local/**",
    "overrides/**",
    ".local/**",
    ".runtime/**",
    "clients/**/generated/**",
    "installations/**",
    "state/**",
    "projects/**",
)
SECRET_PATTERNS = (".env", ".env.*", "secrets/**", "*.token", "*.secret", "*.pem", "*.key")
MCP_CREDENTIAL_PATTERNS = ("mcp-creds.env", "mcp-creds.*.env")
SKILL_CREDENTIAL_PATTERNS = ("skills.env", "skills.*.env", "skills-creds.env", "skills-creds.*.env", "skiils-creds.env")
STAGED_SECRET = re.compile(r"(?i)^\+.*(token|secret|password|api[_-]?key)\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{16,}")
GITLEAKS_FINDINGS_EXIT_CODE = 10


def _git(repository: Path, *arguments: str) -> tuple[int, list[str]]:
    completed = subprocess.run(
        ["git", *arguments], cwd=repository, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
    )
    return completed.returncode, [line for line in completed.stdout.splitlines() if line]


def _git_paths(repository: Path, *arguments: str) -> tuple[int, list[str]]:
    """Получить имена без Git quoting, сохранив произвольные filesystem bytes."""
    completed = subprocess.run(
        ["git", *arguments, "-z"], cwd=repository, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
    )
    return completed.returncode, [os.fsdecode(value) for value in completed.stdout.split(b"\0") if value]


def _matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def validate_git_hygiene(repository: Path, paths: KitPaths | None = None, *, require_gitleaks: bool = False,
                         run_gitleaks: bool = True) -> ValidationResult:
    result = ValidationResult()
    returncode, tracked = _git_paths(repository, "ls-files")
    if returncode != 0:
        result.error("git-hygiene", "Не удалось выполнить git ls-files")
        return result
    _, staged = _git_paths(repository, "diff", "--cached", "--name-only", "--diff-filter=ACMR")
    staged_patch = subprocess.run(["git", "diff", "--cached", "--no-ext-diff", "--unified=0"], cwd=repository, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False).stdout
    if any(STAGED_SECRET.search(line) for line in staged_patch.splitlines()):
        result.error("git-hygiene", "В staged patch обнаружен возможный literal secret")
    candidates = sorted(set(tracked + staged))
    forbidden_external_roots = ("vendor/", "upstream/superpowers/", "skills/external/")
    for path in candidates:
        if _matches(path, LOCAL_ONLY_PATTERNS):
            result.error("git-hygiene", f"Local-only файл tracked/staged: {path}")
        basename = Path(path).name
        if _matches(basename, MCP_CREDENTIAL_PATTERNS) and basename != "mcp-creds.example.env":
            result.error("git-hygiene", f"Потенциальный secret tracked/staged: {path}")
        if _matches(basename, SKILL_CREDENTIAL_PATTERNS) and basename != "skills-creds.example.env":
            result.error("git-hygiene", f"Потенциальный secret tracked/staged: {path}")
        if _matches(path, SECRET_PATTERNS) and path != ".env.example":
            result.error("git-hygiene", f"Потенциальный secret tracked/staged: {path}")
        if path.startswith(forbidden_external_roots):
            result.error("git-hygiene", f"Запрещён vendored external source: {path}")

    checks = (
        "models/user.local.yaml",
        "overrides/local/probe.yaml",
        ".runtime/probe",
        "clients/codex/generated/probe",
        "mcp-creds.env",
        "mcp-creds.work.env",
        "skills.env",
        "skills.work.env",
        "skills-creds.env",
        "skiils-creds.env",
    )
    for path in checks:
        code, _ = _git(repository, "check-ignore", "-q", path)
        if code != 0:
            result.error("git-hygiene", f"Defensive ignore не покрывает: {path}")
    # Share the installer's platform-aware resolver (gitleaks.exe on Windows).
    from .security_tools import SecurityToolManager
    gitleaks = SecurityToolManager(repository, paths).executable(
        {"id": "gitleaks", "command": "gitleaks"},
    ) if paths and run_gitleaks else None
    if not run_gitleaks:
        (result.error if require_gitleaks else result.warning)(
            "git-hygiene", "Проверка Managed Gitleaks отложена; выполнены filename и staged regex checks",
        )
    elif gitleaks and gitleaks.is_file():
        scans = ((['git', str(repository)], None, 'Git history/current revision'),
                 (['stdin'], staged_patch, 'staged patch'))
        for arguments, patch, label in scans:
            try:
                scan = subprocess.run(
                    [str(gitleaks), *arguments, '--redact', '--no-banner', '--exit-code', str(GITLEAKS_FINDINGS_EXIT_CODE)],
                    **({'input': patch, 'text': True} if patch is not None else {}),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                )
            except OSError:
                (result.error if require_gitleaks else result.warning)(
                    'git-hygiene', 'Managed Gitleaks не удалось запустить; сканирование Git history/staged patch не выполнено',
                )
                break
            if scan.returncode == GITLEAKS_FINDINGS_EXIT_CODE:
                result.error('git-hygiene', f'Managed Gitleaks обнаружил secret в {label}')
            elif scan.returncode != 0:
                (result.error if require_gitleaks else result.warning)(
                    'git-hygiene', f'Managed Gitleaks: ошибка выполнения (код {scan.returncode}); сканирование {label} не завершено',
                )
    elif paths:
        message = ("Managed Gitleaks не установлен; выполнены filename и staged regex checks. "
                   "Сканирование Git history и staged patch через Gitleaks не выполнено. "
                   "Установка: python bootstrap/agent_kit.py security install "
                   "(Gitleaks поставляется готовым архивом с SHA-256 по lock; Go не требуется)")
        (result.error if require_gitleaks else result.warning)("git-hygiene", message)
    if result.ok:
        result.info("git-hygiene", "Tracked/staged файлы и defensive .gitignore безопасны")
    return result
