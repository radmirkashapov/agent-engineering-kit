# Клиенты, MCP и credentials

Kit подключает общие правила, skills и MCP к нескольким AI-клиентам, но не управляет одинаково всеми функциями каждого клиента.

`agent-kit disable` снимает интеграцию со всех записанных клиентских путей, включая пользовательские каталоги и project-scoped skills: восстанавливает исходные файлы и удаляет созданные Kit публикации. Исходный снимок сохраняется до первой записи в private `<data>/secrets/client-restore.json`. Пользовательские изменения после установки сохраняются; конфликты показываются без перезаписи файлов. Старые установки без baseline очищаются по распознаваемым managed-блокам и метаданным с предупреждением об ограничении восстановления. Журнал может содержать credentials клиентских файлов и не предназначен для отправки в чат или Git. После отключения перезапустите клиенты. Пока Kit выключен, последующие синхронизации не публикуют интеграцию снова; для включения используйте `agent-kit enable`.

## Поддерживаемые клиенты

В репозитории есть адаптеры и договоры возможностей для `Codex` / `Codex Desktop`, `Claude Code`, `Claude Desktop`, `OpenCode` и `Cline`. Команда `agent-kit config explain` показывает выбранный клиент и происхождение итоговых настроек. Часть интеграций создаётся автоматически; для графических клиентов может потребоваться ручная регистрация. Подробные инструкции находятся в каталоге `clients/` и разделе [адаптеров в README](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/README.md#адаптеры-клиентов).

## Назначение и маршрутизация MCP

| MCP | Для чего использовать |
|---|---|
| Codebase Memory | Граф кода, вызовы, архитектура и impact analysis |
| Serena | Символы, ссылки и семантическое редактирование |
| Context7 | Текущая внешняя документация библиотек и API |
| Sentry | Read-only исследование ошибок и release health; выключен по умолчанию |
| GitHub / GitLab | Контекст соответствующего SCM и PR/MR |
| Playwright | Браузер для веб-проектов |
| SonarQube | Существующие серверные замечания качества |
| Jira Data Center / Confluence Data Center | Контекст Jira и Confluence при заданных локальных credentials |

Условные интеграции выбираются по признакам проекта. Сервер регистрируется целиком только в том случае, если клиент применяет весь объявленный набор возможностей. Поэтому профиль только для чтения может отключить сервер, совмещающий чтение и запись, если клиент не умеет ограничить набор инструментов.

Codebase Memory и Serena дополняют друг друга: сначала граф помогает определить область влияния, затем Serena уточняет конкретные символы. Не запускайте широкий поиск обоими средствами без необходимости.

Для stdio отдельный экземпляр сервера на каждое открытое подключение клиента ожидаем. Это относится и к нескольким процессам Codebase Memory или контейнерам SonarQube при нескольких окнах/проектах. Один stdio-процесс нельзя просто разделить между независимыми клиентами: сервер может хранить состояние проекта и сеанса. `resync` только публикует конфигурацию и не открывает новые MCP-соединения для health-check. Повторный запуск без изменений не переписывает клиентские файлы и не пересоздаёт копии skills. Claude Code настраивается через `~/.claude.json` (либо `<CLAUDE_CONFIG_DIR>/.claude.json`), без запуска `claude mcp get/list`; чужие поля сохраняются.

Preflight выполняется один раз в начале верхнеуровневого сеанса. Продолжение задачи, перечитывание инструкций или предупреждение об опциональном компоненте не запускает его повторно. Вложенный и параллельный `resync` для одного data home отклоняется. При неограниченном росте процессов см. [диагностику циклов](Troubleshooting#повторяющийся-resync-и-много-процессов-mcp).

Docker MCP Toolkit — опциональный runtime для поддерживаемых серверов. Kit управляет выделенным профилем agent-engineering-kit. Перед переключением используйте agent-kit mcp docker plan, затем sync. До успешного sync текущая регистрация не переключается.

## Credentials и OAuth

При bootstrap и каждом `resync` credentials автоматически импортируются из штатных env-файлов канонического checkout Kit, включая `skills-creds.<profile>.env`. Для ротации измените source и выполните `agent-kit resync --no-update`. Отсутствующий файл не очищает vault, присутствующий заменяет его целиком; OAuth остаётся у клиента. См. [правила синхронизации env](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/docs/runbooks/repository-env-sync.md).

Credentials скриптов skills хранятся отдельно от MCP: `agent-kit skills creds import --from ./skills-creds.env` создаёт общий `~/.agent-kit/skills.env`. Скрипт запускается обычным Python и может использовать `agent_engineering_kit.skill_credentials.get("GITLAB_TOKEN")`: сначала env, затем файл. Имена произвольные, требования объявляются в `requires.credentials`. Профили выбираются через `--profile`, импорт заменяет профиль целиком. Формат и Python-helper описаны в [руководстве](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/docs/runbooks/skill-credentials.md). Любой процесс с доступом под тем же OS-пользователем может читать общий файл; права файла не изолируют skills друг от друга.

Для stdio MCP скопируйте пример env-файла и импортируйте значения в machine-local vault:

```bash
cp mcp-creds.example.env mcp-creds.env
# Заполнить только нужные переменные.
agent-kit mcp creds import --from ./mcp-creds.env
agent-kit mcp creds status
agent-kit mcp enable github --scope global --resync
```

В Git и конфигурациях хранятся только ссылки env:VARIABLE или имена переменных; secret values не помещают в YAML, client config, командную строку или отчёты. Vault принадлежит Kit, а OAuth-состояние принадлежит клиенту.

Удалённая авторизация OAuth проходит в конкретном клиенте и профиле. Авторизация GitLab и Context7 не переносится автоматически между клиентами. Для GitLab используйте `agent-kit mcp oauth login gitlab`: сначала Kit синхронизирует конфигурации, поэтому Codex сохраняет `scopes = ["mcp", "read_api"]`, а OpenCode — `oauth.scope = "mcp read_api"`; затем команда сбросит прежнюю OAuth-сессию и запустит native login в доступных Codex и OpenCode. Чтобы выбрать один клиент, передайте `--client codex` или `--client opencode`; токены между профилями Kit не читает и не переносит. Для Claude Code, Claude Desktop и Cline завершите OAuth в UI/CLI самого клиента: их текущий контракт конфигурации не даёт Kit закрепить произвольный scope. При `AUTH_REQUIRED` для stdio импортируйте недостающие переменные и перезапустите клиент. Smoke-проверка показала, что токены GitHub, Sentry и SonarQube отсутствовали; `SENTRY_HOST` при этом необязателен.

agent-kit mcp launch-command <id> создаёт JSON command/args для ручной регистрации включённого stdio MCP. Команда учитывает текущий профиль доступа; remote OAuth она не заменяет.

Подробное описание MCP и безопасной загрузки учётных данных доступно в [руководстве по MCP](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/mcp/README.md) и [дизайне загрузки credentials](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/docs/superpowers/specs/2026-10-23-mcp-credentials-design.md). См. также [профили и роли](Profiles-and-roles).
