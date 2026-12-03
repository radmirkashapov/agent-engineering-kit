# Credentials для исполняемых скриптов skills

Статус: proposed. Документ описывает новый контракт; перечисленные команды ещё не реализованы.

## Контекст и границы

Skill в Kit — инструкции и ресурсы, которые читает AI-клиент. У загрузки Markdown нет отдельного процесса, куда можно внедрить environment. Процесс возникает, когда агент запускает Python-скрипт skill. Поэтому точка выдачи credentials — управляемый запуск объявленного entrypoint.

Текущие опорные места:

- `schemas/skill.schema.json`: строгая шапка с `requires.model_capabilities`, без credentials и entrypoints;
- `clients.effective_skill_sources`: effective источник, приоритеты, доступность и provenance;
- `clients._sync_clients`: публикация resources/scripts, в том числе через symlink на изменяемый источник;
- `cli.run`, ветка `skills read`: проверка текущего logical project и загрузка инструкций;
- `mcp_credentials.McpCredentialStore`, `managed_paths`: строгий env parser, приватное атомарное хранение, проверки symlink/reparse point;
- `process.run_command`: наследует всё окружение родителя, поэтому не подходит для выдачи skill credentials без отдельного построения env.

Новый механизм не меняет GitLab MCP OAuth. Он применим к GitLab, Jira и любым другим credentials исполняемых skills.

## Цели и инварианты

1. Значения хранятся вне Git, client config, Markdown, индекса кода и project memory.
2. Имя переменной задаёт skill; Kit не содержит специальной ветки для `GITLAB_TOKEN`.
3. Декларация требований сама по себе не разрешает доступ. Разрешение пользователя хранится отдельно от skill.
4. Секрет выдаётся только выбранному entrypoint разрешённого snapshot skill; соседние skills и клиент не получают его через launcher.
5. Ни имя executable, ни произвольный путь к скрипту не принимаются от вызывающего агента.
6. Изменение кода, зависимостей или требований отменяет пригодность прежнего grant.
7. Отсутствие значения, grant или соответствующего project scope прекращает запуск до создания дочернего процесса.
8. Ротация значения не требует обновления публикации и не отменяет grant на неизменный код.

Гарантия ограничивает выдачу credentials через Kit. Пользователь, администратор и процессы под тем же OS-account могут иметь доступ к vault или памяти процесса. Получивший токен доверенный Python-скрипт способен прочитать, отправить и передать его дочерним процессам. Environment не является песочницей, а срок жизни процесса не меняет срок действия токена.

## Рассмотренные варианты

| Вариант | Совместимость | Выдача секретов | Цена |
|---|---|---|---|
| Экспорт env перед запуском AI-клиента | Работает с существующими скриптами | Все дочерние команды клиента наследуют секреты | Минимальная реализация, широкое распространение credentials |
| Vault и управляемый launcher entrypoint | Небольшое изменение команды в skill | Только явно разрешённый скрипт и выбранные переменные | Новый CLI и grants; скрипту приходится доверять |
| Broker/API proxy с фиксированными операциями | Требует адаптера для каждого сервиса | Скрипт не получает исходный токен | Сильнее контроль адресатов и операций, существенно сложнее универсальных env |

Рекомендуется launcher. Broker остаётся отдельным вариантом для кода, которому нельзя выдавать исходный секрет. Существующий прямой запуск Python продолжает работать, но не получает credentials из Kit автоматически.

## Декларация skill

В Kit-шапку добавляются два необязательных поля: `requires.credentials` и `entrypoints`. Старые skills без них остаются валидными.

```yaml
---
version: 1
name: gitlab-review
description: Read GitLab merge requests.
requires:
  model_capabilities: [reasoning, tool_use]
  credentials:
    GITLAB_TOKEN:
      description: GitLab REST API token for the selected account.
      required: true
entrypoints:
  fetch-mr:
    runtime: python
    path: scripts/fetch_mr.py
    credentials: [GITLAB_TOKEN]
---

Run `agent-kit skills exec gitlab-review fetch-mr -- --project-id 42 --mr 7`.
```

`requires.credentials` описывает разрешённые для этого skill имена env. `required` обязателен и имеет тип boolean. Ключи соответствуют `[A-Za-z_][A-Za-z0-9_]*`. Описания не содержат значений. `entrypoints.<id>.credentials` выбирает подмножество для конкретного скрипта. Required применяется только к выбранному подмножеству; entrypoint без credentials запускается без skill secrets.

Env-переменные, управляющие Python, загрузчиком библиотек, shell, поиском executable и конфигурацией Kit, запрещены как credential targets: например, `PYTHONPATH`, `PYTHONHOME`, `LD_PRELOAD`, `DYLD_*`, `PATH`, `HOME`, `BASH_ENV`, `ENV`, `AGENT_KIT_*`. В реализации требуется явная политика зарезервированных имён по платформам и тесты обходов. Обычные настройки вроде URL относятся к несекретным аргументам/конфигурации скрипта; их совпадение с адресатом токена проверяет доверенный код скрипта.

В первой версии поддерживается только `runtime: python`, абсолютный Kit-managed interpreter и обычные `.py` файлы внутри snapshot. CLI не принимает `-- python`, `python -c`, shell и пользовательский путь interpreter. Относительные пути с выходом за snapshot, symlink/reparse point и внешние code resources отклоняются.

## Пользовательский workflow

Каноническое имя — `skills-creds.env`; в Git поставляется только пустой шаблон `skills-creds.example.env`. Файл `skiils-creds.env` с опечаткой не становится отдельным форматом: явный `--from` может указывать любой локальный файл.

```bash
# Только иллюстрация формата файла, значение заполняет пользователь:
# GITLAB_TOKEN=<personal-token>
# JIRA_API_TOKEN=<personal-token>

agent-kit skills creds import --profile work --from ./skills-creds.env
agent-kit skills creds status --profile work
agent-kit skills creds grant gitlab-review --entrypoint fetch-mr --profile work
agent-kit skills exec gitlab-review fetch-mr -- --project-id 42 --mr 7
```

Для project-skill grant/exec дополнительно принимают `--project-id <logical-project>`, который проверяется по текущему cwd так же, как `skills read`. Аргументы после `--` целиком передаются скрипту. Верхний CLI разбирает свои опции только до `--`.

Профиль — machine-local набор значений для аккаунта/организации. Grant привязывает scope, skill snapshot и entrypoint к одному профилю. `exec` выводит профиль из grant; он не угадывает аккаунт по имени переменной, URL или env и не делает fallback в профиль другого проекта. Для другого аккаунта создаётся другой явный grant в соответствующем scope. В первой версии один entrypoint получает значения из одного профиля.

Дополнительные команды:

- `skills creds template`: сгенерировать имена из объявленных требований effective skills без значений;
- `skills creds grants`: показать scope, источник, snapshot, entrypoint, профиль и имена переменных;
- `skills creds revoke <skill> --entrypoint <id> [--project-id <id>]`: отменить выдачу для выбранного scope;
- `skills creds clear --profile <id> --yes`: удалить профиль; его grants перестают давать возможность запуска.

Grant — осознанное локальное действие пользователя с теми же полномочиями, что импорт credentials. Его нельзя выполнять автоматически из frontmatter, при resync, чтении Markdown или запуске entrypoint. Автоматические клиентские инструкции не предписывают агенту выдавать себе grants. Ограничения не защищают от агента с произвольным выполнением команд под тем же OS-account; для такой границы нужен отдельный сервис/OS-account.

## Импорт и хранение

Профиль хранится в `<data>/secrets/skills/<profile>/skills-creds.env`, grant metadata — в `<data>/state/skill-credential-grants.json`. Идентификаторы профилей ограничены безопасной грамматикой; пути из env-файла не принимаются.

Импорт использует существующий строгий parser как данные, без `source`, expansion или выполнения shell. Разрешённые имена строятся из schema-valid effective requirements в текущем scope. Неизвестные переменные, дубли и небезопасный синтаксис отклоняются без вывода строки/значения. Декларация имени разрешает импорт, но не его выдачу skill.

Импорт атомарно заменяет выбранный профиль целиком, как существующий MCP-import; CLI сообщает эту семантику. Значение пустой строки считается отсутствующим. Другие профили, model vault и MCP vault не меняются. Импорт ничего не копирует между namespace автоматически.

Низкоуровневые private storage операции переиспользуются из текущей реализации с POSIX `0600`/`0700`, Windows ACL и no-follow операциями. Skill-store не наследует сервисные побочные эффекты MCP-store, например создание Atlassian config. Извлечение общего private-store helper допускается с сохранением MCP/model контрактов; общего vault для всех потребителей нет.

Status показывает только имя, `SET`/`MISSING`/`OPTIONAL`, профиль и потребителей. Аудит не хранит значения, длины или хэши секретов. Vault является plaintext-файлом с ограниченными OS-правами, а не шифрованным secret manager. Исходный import-файл остаётся у пользователя; Kit не удаляет его автоматически.

`.gitignore`, git-hygiene и security scan должны учитывать `skills-creds.env`, `skills-creds.*.env` и точное имя с распространённой опечаткой `skiils-creds.env`; пример без значений остаётся разрешённым.

## Источник кода и grant

Launcher использует тот же effective resolver, что публикация и `skills read`, включая enabled/access checks, precedence и provenance. При коллизиях имён grant относится к выбранному источнику, а смена источника требует нового grant.

Перед grant создаётся закрытый content-addressed snapshot всего skill tree: шапка, scripts, references и прочие разрешённые ресурсы. Digest строится по содержимому и относительным путям, не по mtime. Symlink/reparse point, специальные файлы и выходящие за root пути запрещены для исполняемого snapshot. Snapshot и его идентичность проверяются при запуске. Подготовка snapshot не запускает код skill, package installers или import hooks.

Grant связывает logical project/global scope, source identity, digest snapshot, entrypoint, набор credential names, профиль и runtime identity. Он не содержит значений. Вызов `exec` проверяет, что effective содержимое и контракт всё ещё соответствуют grant; при изменении прекращает запуск с `GRANT_STALE`. Прямого выполнения из изменяемой symlink-публикации нет. Токен выдаётся процессу только после всех проверок.

Snapshot ограничивает случайную подмену и гонку с checkout/resync. Он не защищает от владельца OS-account, меняющего одновременно код Kit, grants и vault. Изменение любой части skill tree консервативно делает grant устаревшим, в том числе изменение документации.

Python запускается с `-I`, без user site и `PYTHON*` настроек из окружения. В первой версии поддерживаются самостоятельные скрипты, совместимые с этим режимом; относительные data resources читаются от `__file__`. Зависимости устанавливаются отдельно в одобренный runtime, не в момент выдачи токена. Изменение interpreter или dependency lock требует повторного grant. Установка зависимостей с токеном в env запрещена. Управляемая поддержка сложных Python packages может расширить этот контракт позже.

## Environment и выполнение

```text
Локальный import-файл → private skill vault
                                   ↓ выбранный профиль
effective skill → snapshot + grant → launcher → Python entrypoint → REST API
                                                  ↓
                                       фильтр stdout/stderr → AI-клиент
```

Launcher строит новое env по минимальному платформенному allowlist, затем добавляет только перечисленные в entrypoint credentials. Копирование `os.environ` целиком и fallback секретов из окружения клиента не допускаются. Системные значения, необходимые interpreter на Windows, передаются по проверенному платформенному контракту. Временный HOME/config root приватен для запуска; доступ к системным cert/proxy-настройкам задаётся отдельно доверенной локальной конфигурацией, без копирования credential env других сервисов.

Рабочий каталог — проверенный текущий project cwd, путь скрипта — абсолютный внутри snapshot. Shell не используется. Токен отсутствует в argv. При отсутствии optional credential переменная не добавляется. Kit не модифицирует env родительского AI-клиента.

Launcher управляет дочерним процессом и фильтрует stdout/stderr до передачи клиенту, без сырых временных логов. Потоковый redactor обрабатывает значения credentials, пересекающие границы chunks; он используется также для ошибок и диагностик. Произвольные преобразования, кодирование и намеренный вывод скриптом не могут быть надёжно закрыты строковой redaction. Она снижает риск случайной утечки, но не даёт права запускать недоверенный код.

Применяются timeout, ограничение объёма вывода и отмена дерева дочерних процессов, насколько это поддерживает проверенный платформенный backend. На неподдерживаемой платформе механизм не объявляется готовым. Записи audit содержат scope/skill/source/entrypoint/profile, имена выданных переменных, время, outcome и exit code; свободные script args и содержимое ответа API туда не записываются.

## Угрозы и защиты

| Угроза | Мера | Остаточный риск / проверка |
|---|---|---|
| Skill объявляет все известные env и читает vault | Отдельный grant на entrypoint и credential names | Нельзя автоматически доверять шапке; проверить отсутствие auto-grant |
| Обновление или подмена кода после grant | Content-addressed snapshot, проверка effective digest и runtime identity | Same-user доступ вне модели; тест изменения source и переключения ветки |
| Выдача аккаунта другого проекта | Profile binding в scope-bound grant, без fallback | API host проверяет скрипт; тест root/nested и соседних проектов |
| Утечка через client env или argv | Минимальный env, credential subset, абсолютный interpreter, без shell | Дочерние процессы скрипта могут унаследовать токен; env-capture тест |
| Утечка через ошибку/traceback/stdout | Redaction всех исходящих потоков, без raw logs | Кодированные/намеренные утечки требуют broker или изоляции |
| Подмена vault/скрипта через путь | Проверенные managed paths, no-follow, запрет внешних entrypoints | Native POSIX/Windows проверки обязательны |
| Python import injection | `-I`, одобренный interpreter/dependencies, env allowlist | Доверять одобренным зависимостям всё равно необходимо |
| Секрет в Git или memory | Git hygiene, отсутствие значений в публикации и audit | Пользователь может самостоятельно скопировать секрет в файл |

За implementation evidence отвечает разработчик механизма. Владелец credentials принимает доверие к конкретному skill/runtime при grant. Сетевые адресаты и фактические API-права ограничиваются самим токеном, доверенным скриптом или отдельной sandbox/network policy; список env не ограничивает REST-операции.

## Ошибки и совместимость клиентов

Ошибки `SKILL_DISABLED`, `PROJECT_SCOPE_MISMATCH`, `ENTRYPOINT_UNKNOWN`, `GRANT_REQUIRED`, `GRANT_STALE`, `CREDENTIAL_MISSING`, `UNSAFE_STORAGE`, `RUNTIME_UNSUPPORTED` диагностируются именами сущностей без значений секретов. Missing/stale не запускает браузер, не импортирует файл автоматически и не меняет grant.

Codex, Claude Code, OpenCode и Cline могут вызывать тот же CLI, если клиент предоставляет выполнение локальных команд. Для GUI-only клиента без такого инструмента автопередача не заявляется. Клиенту публикуется только команда запуска и требования. Wrapper или project proxy включает canonical data home/context без значений, чтобы запуск из GUI не зависел от переменных терминала. Project ID всё равно сверяется с cwd, а не принимается на доверии из wrapper.

## Внедрение, приёмка и откат

1. Расширить схему и validator, не меняя существующие skills. Проверить перенос требований через source overlays, model projection и публикацию.
2. Добавить отдельные skill credential store/import/status/template и Git hygiene. Проверить атомарную ротацию, права, ошибочный синтаксис, profiles и отсутствие значений в diagnostics.
3. Добавить snapshot/grant/revoke и безопасный Python runner. Проверить source/runtime drift, credential subset, env injection, path escape, streaming redaction, timeout/cancel и параллельную ротацию.
4. Добавить инструкции CLI и smoke skill с фиктивным токеном и локальным HTTP endpoint. Проверить реальный дочерний env, отсутствие токена в argv/config/audit, root/nested и клиентов с разными наборами CLI.
5. Только затем подключить реальный GitLab skill с отдельным минимально необходимым API-токеном. Название `GITLAB_TOKEN` — пример; тот же путь обязан работать с произвольным незарезервированным именем.

До завершения native Windows проверки поддержка на Windows считается неподтверждённой. Тест redaction не считается доказательством безопасности произвольного скрипта.

Откат механизма прекращает выдачу secrets через `skills exec`; старые plain skills продолжают читаться. Vault остаётся приватным и удаляется отдельной командой пользователя. Revoke/clear прекращает будущую выдачу, но не отзывает уже выданный токен на стороне сервиса и не очищает память работающего процесса. Для аварийного отзыва требуется остановить запуски и отозвать credential у провайдера.
