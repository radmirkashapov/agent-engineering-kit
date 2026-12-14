# Автообновление env-файлов Kit

Все установщики (`bootstrap/install.sh`, `bootstrap/install.ps1`, `bootstrap/install.bat`) и `agent-kit resync` используют один `sync_repository_env`. Источники выбираются из канонического checkout Kit, а не текущего cwd продуктового проекта. Вариант BAT выполняет шаги через Python без запуска PowerShell; порядок импорта и поведение при ошибках сохраняются.

| Source в checkout Kit | Назначение |
|---|---|
| `mcp-creds.env` | Machine-local MCP vault и связанные конфиги credentials |
| `model-creds.env` | Machine-local model vault и private value files |
| `skills-creds.env` | `~/.agent-kit/skills.env` |
| `skills-creds.<profile>.env` | `~/.agent-kit/skills.<profile>.env` |
| `kit-settings.env` | Effective-настройки; прежние слои data/project сохраняют приоритет |
| `.env` | Legacy MCP fallback только при отсутствии `mcp-creds.env` |

`*.example.env` не импортируются. Для default skill-профиля используется только `skills-creds.env`; `skills-creds.default.env` отклоняется как неоднозначный источник. Именованные MCP/model профили не вводятся: файлы с другими именами по-прежнему можно явно импортировать через соответствующий `creds import --from`.

После редактирования sources выполните:

```bash
agent-kit resync --no-update
```

Обычный `agent-kit resync` сначала обновляет checkout через существующий Git workflow, затем перечитывает settings и credentials. Bootstrap импортирует sources после установки пакета и регистрации checkout, перед синхронизацией моделей. Если заполнен `kit-settings.env`, сохраняется применение полной синхронизации клиентов. Windows bootstrap останавливается и сообщает об ошибке native Python-команды.

## Замена, отсутствие и ошибки

Присутствующий credentials-source заменяет своё хранилище целиком, включая пустые значения и удалённые из source ключи. Для очистки выбранного профиля допустим существующий пустой source. Отсутствующий source не удаляет и не меняет текущий vault. Удаление profile source также не удаляет уже импортированный профиль автоматически.

Перед записью проверяется синтаксис всего набора credentials и settings. Ошибка в одном source прекращает операцию до импорта остальных; старые значения остаются. Входы читаются в память и импортируются из проверенного текста без повторного чтения файла. Shell-код не выполняется; symlink/reparse point, FIFO и прочие специальные credential-sources отклоняются. Ошибки содержат имена файлов/переменных, но не значения.

Каждый destination записывается атомарно. Это не общая файловая транзакция: при ошибке диска/прав в одном из хранилищ уже завершившиеся записи других хранилищ могут сохраниться. Устраните причину и повторите resync.

Resync сообщает только имена импортированных sources, без значений и их хэшей. Поле `changed` относится к effective environment, а не является сравнением содержимого secrets.

## Ротация и приоритет

Новые значения используются skill-helper при следующем чтении, stdio MCP — при следующем запуске, model auth helper — при следующем запросе. Непустой env и ранее заданные пользовательские credentials в нативных клиентах сохраняют свои документированные приоритеты; resync не подменяет такой ключ клиента. OAuth-токены, cookies и Docker OAuth не импортируются и автоматически не обновляются.

Если source в checkout существует, следующий bootstrap/resync снова импортирует его. Поэтому для постоянной ротации меняйте source, а не только файл vault. После `creds clear` также удалите/очистите соответствующий source, если повторный импорт нежелателен.

Файлы `.env` сторонних проектов, произвольные `.env.*` и runtime-файлы `skills.env` не сканируются. Старый `.env` интерпретируется по MCP allowlist и не является способом глобального экспорта окружения. Специализированный `mcp-creds.env` имеет приоритет целиком, без слияния с `.env`.

Windows paths skills: `%USERPROFILE%\.agent-kit\skills.env` и `%USERPROFILE%\.agent-kit\skills.<profile>.env`. Native PowerShell smoke на macOS не выполнялся; маршрутизация bootstrap проверяется контрактными тестами, общая логика импорта — Python-тестами.
