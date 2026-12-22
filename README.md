# agent-engineering-kit

Для декларативной настройки скопируйте `kit-settings.example.env` в `kit-settings.env` и заполните нужные параметры. Bootstrap автоматически применит файл; после дальнейших изменений запускайте `agent-kit resync --no-update`. Подробности и приоритет слоёв — в [wiki](docs/wiki/Kit-settings.md).

Локальный выбор модели: `agent-kit models enforcement off --scope global --resync`. Эта настройка сохраняет корпоративные исходники и CI baseline. Выбор компонентов, проектная публикация и автообновление памяти описаны в [руководстве локального runtime](docs/wiki/Local-runtime-commands.md).

## Что это

`agent-engineering-kit` — единый локальный набор правил, навыков (skills), ролей агентов, MCP и адаптеров для AI-клиентов разработки. Один экземпляр набора обслуживает на машине несколько независимых логических проектов.

```text
одна машина → один agent-engineering-kit → несколько логических проектов
```

Набор является управляющим слоем. Git-репозиторий Kit не хранит память проектов, учётные данные, сеансы, базы MCP или пользовательские настройки: локальное состояние размещается в каталоге данных машины и отделено от версионируемых определений.

## Быстрый старт

Источник обновления Kit задаётся для всего корпоративного fork в [catalog/corporate/kit-update.yaml](catalog/corporate/kit-update.yaml): заполните `url` корпоративного Git-репозитория и `branch`. Этот файл имеет приоритет над Git upstream на всех устройствах. Если оба поля равны `null` или файл отсутствует, используется upstream текущей ветки checkout. Обновление выполняется через `git pull --ff-only --no-rebase`; незакоммиченные изменения, detached HEAD и расходящаяся история останавливают обновление. Пароли и токены храните в Git credential manager или SSH; `kit-settings.env` для адреса обновлений не нужен. `resync --no-update` сохраняет локальную ревизию.

Kit автоматически сокращает повторную настройку: если настройки, учётные данные, установленные компоненты и файлы клиентов не изменились, `resync` использует недавно проверенное состояние. При изменениях или сомнении выполняется полная синхронизация; проверки безопасности сохраняются. Новых команд и настроек для этого не требуется. Подробнее — [автоматическая работа Kit](docs/wiki/Local-runtime-commands.md#автоматическая-проверка-при-запуске).

### Что установить вручную

До запуска bootstrap установите инструменты ниже и убедитесь, что они доступны в `PATH` новой сессии терминала.

| Зависимость | Для чего нужна | Установка |
|---|---|---|
| Python 3.10+ и pip | CLI Kit и установка пакета | [Python](https://www.python.org/downloads/) |
| Git; на Windows — Git for Windows с Git Bash | Checkout Kit, внешние пакеты, обновления; установка Codebase Memory без PowerShell | [Git](https://git-scm.com/downloads) |
| Go, если включён Bumblebee | Сборка Bumblebee; для стандартной установки Windows и готового Gitleaks не нужен | [Go](https://go.dev/doc/install) |
| uv | Изолированная установка Python security tools и запуск uv/uvx MCP | [uv](https://docs.astral.sh/uv/getting-started/installation/) |
| Node.js LTS, npm и npx | MCP с установкой/запуском через npm/npx | [Node.js](https://nodejs.org/en/download) |
| Docker Desktop/Engine, если включены Docker MCP | GitHub, SonarQube и Docker MCP Toolkit | [Docker](https://docs.docker.com/get-started/get-docker/) |

Gitleaks, SkillEvaluator, SkillSpector, Semgrep и поддерживаемый платформой Bumblebee вручную не устанавливайте: `resync` / `agent-kit security install` ставят закреплённые версии в private installations Kit. Gitleaks автоматически получает готовый архив своей ОС и архитектуры с проверкой SHA-256 по lock-файлу; сборка через Go и Go proxy для него не используются. Глобальный Gitleaks из `PATH` не заменяет managed binary. Для Python-сканеров Kit сначала ищет установленный Python 3.12–3.13, включая реестр Windows и кэш uv. Если подходящего интерпретатора нет, один раз готовит Python 3.13 через uv для всех трёх инструментов. Запрет загрузок `UV_PYTHON_DOWNLOADS=never/manual` сохраняется. Подробнее — [управление Python](https://docs.astral.sh/uv/guides/install-python/).

Сбой установки любого компонента — сканера, внешнего skill или MCP — не прерывает bootstrap и `resync`: настройка доступной части продолжается с `WARNING` и кодом возврата 0. Ошибки регистрации в клиентах также показываются как ограничения. Без проверенного Gitleaks сканирование истории и staged patch откладывается; проверки имён файлов и staged regex выполняются всегда. Без полного набора сканеров обновление внешних пакетов и project-skills откладывается: доступны first-party, локальные и ранее проверенные версии. Непроверенные компоненты не активируются. Причины доступны через `python bootstrap/agent_kit.py security status`; после восстановления источников повторите `python bootstrap/agent_kit.py resync --no-update`. Явные `security install`, `security scan` и `doctor` сохраняют ненулевой код при ошибках. Установка самого Python-пакета Kit, корректность основной конфигурации и обнаруженные секреты остаются обязательными условиями работы.

`python bootstrap/agent_kit.py validate --ci` проверяет переносимую конфигурацию без локальных переопределений. Отсутствие или невозможность запуска Gitleaks даёт `WARNING` и итог `OK с ограничениями`: пропущенное сканирование отмечается явно, остальные проверки выполняются. Найденные секреты остаются ошибками. Для строгого pipeline добавьте `--require-gitleaks`: команда `python bootstrap/agent_kit.py validate --ci --require-gitleaks` вернёт ненулевой код также при недоступном сканере. GitHub Actions набора использует этот строгий вариант; при обновлении корпоративного pipeline добавьте тот же флаг.

За корпоративным VPN настройте один раз общий `catalog/corporate/security-sources.yaml` в fork: `github_base_url` указывает на зеркало GitHub, `pypi_index_url` — на индекс Python-пакетов. Все устройства используют эти источники автоматически; локальные `KIT_SECURITY_GITHUB_BASE_URL` и `KIT_SECURITY_PYPI_INDEX_URL` в `kit-settings.env` могут их переопределить. Из GitHub-зеркала приходят архивы Python, исходники NVIDIA по закреплённым коммитам и готовый Gitleaks нужной платформы. SHA-256 исходных и исполняемых архивов закреплены в lock, проверенные загрузки кэшируются. Токены в общий конфиг не помещаются; ограничения сети и содержимое зеркала автоматически не меняются. Подробности — [настройки зеркал](docs/wiki/Kit-settings.md).

Нужен сетевой доступ к Git-источникам, PyPI, npm и Go module/toolchain downloads либо настроенным корпоративным зеркалам. Bootstrap не устанавливает перечисленные системные зависимости и не меняет системный `PATH`.

Проверка Linux/macOS:

```bash
python3 --version
python3 -m pip --version
git --version
go version
uv --version
node --version
npm --version
npx --version
```

Проверка Windows PowerShell:

```powershell
python --version
python -m pip --version
git --version
go version
uv --version
node --version
npm --version
npx --version
```

### Linux и macOS

```bash
# Выполнять из полного Git checkout, а не из скачанного ZIP-архива.
# Создать private env-файлы до bootstrap. Они уже исключены из Git.
cp mcp-creds.example.env mcp-creds.env
cp model-creds.example.env model-creds.env
cp skills-creds.example.env skills-creds.env
# Необязательно: локальные переключатели и выбор компонентов.
cp kit-settings.example.env kit-settings.env

# Заполнить только нужные значения: URL и token корпоративных MCP,
# а также ключи provider моделей. Пустые строки допустимы.
$EDITOR mcp-creds.env
$EDITOR model-creds.env
$EDITOR skills-creds.env
$EDITOR kit-settings.env

# Bootstrap импортирует credentials-файлы и применяет заполненные настройки.
# Docker Desktop/Engine нужен для GitHub, SonarQube и выбранного Docker MCP Toolkit.
# Перед их включением запустите Docker и проверьте `docker version`.
./bootstrap/install.sh

# Проверить переносимую конфигурацию и подготовить локальное окружение.
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor

# Открыть встроенную справку.
agent-kit help
```

### Windows PowerShell

`bootstrap/install.sh` не запускается нативно в Windows. Для обычного Windows PowerShell используйте PowerShell-скрипт из корня полного Git checkout; Bash-вариант допустим только в WSL или Git Bash. Если запуск `.ps1` ограничен политикой безопасности, используйте вариант через `cmd` ниже.

В native Windows Bumblebee по умолчанию выключен: для обычного bootstrap WSL2 не нужен. Остальные средства безопасности, включая Gitleaks, продолжают устанавливаться и проверяться. Doctor показывает Bumblebee как `DISABLED`, а `security scan` явно отмечает пропуск инвентаризации проекта; это не отключает проверку skills через SkillSpector.

PowerShell-скрипты Kit сохраняются в UTF‑8 с BOM для корректной кириллицы в Windows PowerShell 5.1. Managed binaries security tools и MCP ищутся с учётом `.exe`; уже указанный суффикс и точки в имени команды сохраняются. Пути с пробелами передаются отдельными аргументами без shell-подстановки.

```powershell
# Создать private env-файлы до bootstrap и заполнить только нужные значения.
Copy-Item mcp-creds.example.env mcp-creds.env
Copy-Item model-creds.example.env model-creds.env
Copy-Item skills-creds.example.env skills-creds.env
Copy-Item kit-settings.example.env kit-settings.env
notepad mcp-creds.env
notepad model-creds.env
notepad skills-creds.env
notepad kit-settings.env

# Docker Desktop должен быть запущен, если включаются Docker MCP.
.\bootstrap\install.ps1

# Проверить установку.
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor
agent-kit help
```

### Windows через cmd без PowerShell

Установщик `bootstrap\install.bat` запускает Python-помощник из того же полного checkout. Он не вызывает PowerShell и не меняет политики безопасности. Требуются разрешённые `cmd.exe`, `Python 3.10+` с `pip` и `Git for Windows` с компонентом `Git Bash`, а также остальные зависимости из таблицы быстрого старта. Не переносите один BAT-файл отдельно от репозитория.

После установки пакета все bootstrap-варианты выполняют импорт окружения, настройку моделей и resync через `bootstrap/agent_kit.py` из выбранного checkout. Это исключает загрузку старого Kit из другого места в `PYTHONPATH` или установленного пакета. Обёртки `bootstrap/resync.sh` и `bootstrap/resync.ps1` используют тот же запуск. Окружение родительского терминала сохраняется. Сам checkout нужно предварительно обновить из используемой основной или корпоративной ветки; установка не выполняет скрытое переключение веток.

Если после обновления по-прежнему видна старая ошибка `Resync остановлен security installation`, запустите в корне актуального checkout `bootstrap\install.bat`, затем `python bootstrap\agent_kit.py resync --no-update`. Для проверки причин используйте `python bootstrap\agent_kit.py security status`. Эти команды берут код непосредственно из checkout; отдельная команда `agent-kit` в `PATH` может относиться к другой установке Python. Переменная `AGENT_KIT_REPOSITORY` выбирает manifests и документацию, но сама по себе не меняет импортируемый Python-пакет.

Для новой установки откройте `cmd` в корне checkout и подготовьте локальные файлы:

```bat
copy mcp-creds.example.env mcp-creds.env
copy model-creds.example.env model-creds.env
copy skills-creds.example.env skills-creds.env
copy kit-settings.example.env kit-settings.env
notepad mcp-creds.env
notepad model-creds.env
notepad skills-creds.env
notepad kit-settings.env
bootstrap\install.bat
python -m agent_engineering_kit.cli resync --no-update
python -m agent_engineering_kit.cli validate --ci
python -m agent_engineering_kit.cli doctor
```

При повторной установке сохраните существующие env-файлы и запустите только `bootstrap\install.bat`. Порядок такой же, как у `.ps1`: проверка Git checkout, установка пакета в пользовательский Python, атомарная регистрация пути, импорт всех поддерживаемых env-файлов, синхронизация моделей и применение настроек через `resync --no-update`, если найден `kit-settings.env`. При ошибке следующие шаги не выполняются, возвращается ненулевой код. Пути с пробелами и кириллицей поддерживаются. Для последующей работы запускайте команды `agent-kit` напрямую: оболочки `.ps1` не обязательны.

Если `agent-kit` не распознаётся, используйте `python -m agent_engineering_kit.cli` вместо короткого имени команды. Это тот же интерфейс, доступный через установленный Python. Установщик выводит каталог пользовательских Python Scripts: добавьте его в пользовательский `PATH`, затем откройте новую консоль и перезапустите AI-клиенты. Это также нужно для автоматических стартовых команд Kit внутри клиентов. Установщик не редактирует системный или пользовательский `PATH` автоматически.

При сбое средств безопасности выполните `python -m agent_engineering_kit.cli security status --format json`. Статус показывает сохранённую причину, а новые сообщения установки различают сбой команды установки, отсутствие ожидаемого файла и ошибку проверки версии. Для установки нужны `uv` и `go` в `PATH` этой консоли; проверьте `where uv`, `where go`, `uv --version` и `go version`. Подробности — [устранение неполадок](docs/wiki/Troubleshooting.md).

На Windows Kit запускает найденные нативные программы по полному пути, чтобы поиск команды не зависел от различий между консолью и дочерним процессом. Если `uv` или `go` находятся, но сохранённая причина содержит `WinError 2`, обновите Kit и повторите установку: статус хранит результат прежней попытки. Новое сообщение о сбое укажет выбранную программу.

При установке Codebase Memory полная синхронизация использует закреплённый `.sh` через оболочку из Git for Windows. Этот установщик поддерживает нативную Windows и сохраняет проверку контрольных сумм релиза; PowerShell и WSL для него не нужны. Набор находит именно Git Bash, а не одноимённый системный запускатель WSL. Если установлена сокращённая версия Git без Bash, установите полный Git for Windows с этим компонентом.

После установки откройте новый чат клиента. Синхронизация публикует полный текст включённых правил, соглашений и ролей; проверить содержимое для текущей папки можно командой `agent-kit instructions --section rules`. Навыки остаются в нативных каталогах клиента. Для Claude Desktop добавьте собранный документ в инструкции проекта вручную. Подробнее — [доставка инструкций](docs/wiki/Client-instructions.md).

### Необязательный Bumblebee через WSL2 в Windows

WSL2 устанавливает сам разработчик, если нужна инвентаризация Bumblebee. Kit не включает компоненты Windows, не устанавливает WSL и не меняет default-дистрибутив. В уже настроенном default-дистрибутиве должен быть установлен Linux Go. Проверьте вручную:

```powershell
wsl --list --verbose
wsl --exec uname -r
wsl --exec go version
```

Требуется версия 2 для default-дистрибутива; проверка ядра ожидает стандартное обозначение WSL2. После подготовки раскомментируйте строку в `kit-settings.env`:

```dotenv
KIT_BUMBLEBEE_ENABLED=true
```

Затем выполните `agent-kit resync --no-update`. На Windows Kit соберёт закреплённый Bumblebee через Go в WSL2 и будет запускать только его инвентаризацию через этот дистрибутив. Пути Windows переводятся через `wslpath`; остальные scanners и CLI остаются нативными. Если WSL2, Linux Go или доступ к пути отсутствуют, включённый Bumblebee завершится понятной ошибкой. Для отключения задайте `KIT_BUMBLEBEE_ENABLED=false`; установленные файлы при этом не удаляются.

Можно по желанию установить весь Kit внутри WSL как отдельную Linux-установку по инструкции выше. У неё будет собственное окружение и собственный home. Нативный Windows Go не заменяет Linux Go внутри WSL.

Не добавляйте `mcp-creds.env`, `model-creds.env` и `skills-creds.env` в Git, не передавайте их в чат и не помещайте literal secrets в YAML. Bootstrap и каждый `resync` перечитывают штатные env-файлы из канонического checkout Kit. После создания или редактирования файлов достаточно:

```bash
agent-kit resync --no-update
```

Для подключения продуктового репозитория перейдите в его корень и выполните:

```bash
agent-kit project init
agent-kit project status .
agent-kit config explain .
```

Kit не заменяет Git, Pull Request, CI или выбранный AI-клиент. Он формирует согласованную конфигурацию, а разработка, commit, push и PR выполняются штатными средствами Git и платформы репозитория.

Обновляются `mcp-creds.env`, `model-creds.env`, `skills-creds.env`, профили `skills-creds.<profile>.env` и `kit-settings.env`. Отсутствующий source сохраняет текущие credentials; присутствующий файл заменяет соответствующее хранилище целиком. Старый `.env` используется только как MCP fallback при отсутствии `mcp-creds.env`. Примеры не импортируются. Список источников, ограничения и восстановление описаны в [руководстве синхронизации env](docs/runbooks/repository-env-sync.md).

## Локальные настройки kit-settings.env

`kit-settings.example.env` содержит подробные комментарии и закомментированные примеры. Раскомментируйте только нужные параметры в `kit-settings.env`. Bootstrap применит заполненный файл; после редактирования выполните `agent-kit resync --no-update` и при необходимости перезапустите клиентскую сессию.

| Параметр | Что меняет |
| --- | --- |
| `KIT_MODEL_ENFORCEMENT` | `true` сохраняет обычную политику моделей Kit. `false` снимает структурированную привязку к конкретным моделям в runtime-копиях skills и effective agents/rules: модель выбирается в клиенте. Каталог providers, API keys, исходники и CI baseline сохраняются; требования reasoning/coding остаются. |
| `KIT_MEMORY_AUTO_UPDATE` | `true` включает автоматическую индексацию при init и обновления памяти при управляемой работе и Git-событиях. `false` оставляет существующие индексы без автообновления. Явный `agent-kit project memory-refresh` работает в обоих режимах. Нужны доступные Codebase Memory/Serena; `SKIPPED` означает отсутствие индексации. |
| `KIT_BUMBLEBEE_ENABLED` | По умолчанию `false` в native Windows и `true` в Linux/macOS. Отключает установку и инвентаризацию Bumblebee; другие scanners продолжают работать. При `true` на Windows используется вручную подготовленный default-дистрибутив WSL2 с Linux Go. Kit сам WSL не устанавливает. |
| `KIT_SKILLS_ALLOW/BLOCK` | Выбирает навыки по ID из `agent-kit skills available`. |
| `KIT_AGENTS_ALLOW/BLOCK` | Выбирает роли по ID из `agents/*.md`. |
| `KIT_RULES_ALLOW/BLOCK` | Выбирает инструкции по имени `rules/<id>.md` без расширения. |
| `KIT_CONVENTIONS_ALLOW/BLOCK` | Выбирает соглашения по полю `id` внутри YAML, включая подключённые соглашения проекта. |
| `KIT_MCP_ALLOW/BLOCK` | Выбирает серверы по ID; непустой ALLOW явно активирует выбранные MCP, но не заменяет установку, credentials и проверку технических границ. |

Например, следующий файл оставляет три rules и два conventions:

```dotenv
# Работать с моделью, выбранной в клиенте; автоматически обновлять память.
KIT_MODEL_ENFORCEMENT=false
KIT_MEMORY_AUTO_UPDATE=true
# Только указанные rules и conventions.
KIT_RULES_ALLOW=git,testing,review
KIT_CONVENTIONS_ALLOW=worktree-ownership,project-knowledge
```

Для исключения только отдельных элементов вместо соответствующего ALLOW используйте `KIT_RULES_BLOCK=documentation` или `KIT_CONVENTIONS_BLOCK=adr-history`. Остальной набор сохранится. Технические проверки Kit, например запрет секретов в Git, остаются отдельными от выбираемых инструкций.

ID разделяются запятыми. Пустой ALLOW разрешает весь доступный набор, `BLOCK=*` отключает весь тип. Если задан хотя бы один ключ пары, env заменяет обычное ACL-решение для этого типа; если оба отсутствуют — сохраняется прежнее поведение. Удаление строки возвращает настройки предыдущего слоя. Замена содержимого компонентов остаётся в YAML/Markdown-overrides.

Приоритет файлов: checkout Kit → `<data>/kit-settings.env` → `<data>/overrides/projects/<project-id>/kit-settings.env`. Файлы читаются заново без shell-подстановок; это не фоновый watcher. Секреты храните отдельно в credentials-файлах. Подробности — в [wiki](docs/wiki/Kit-settings.md).

## Связь с agent harness

`agent-engineering-kit` — control plane и компилятор эффективной политики, а не собственный agent runtime. Он определяет роли, rules, skills, MCP, модели, локальные overrides и способы подключения клиентов. Цикл агента, контекстное окно, sandbox, approvals, жизненный цикл задач и поток событий остаются ответственностью внешнего execution harness: Codex, Claude Code, Claude Desktop, OpenCode или Cline.

`catalog/clients.yaml` содержит проверяемый capability contract каждого адаптера. В нём отдельно перечислены возможности, которыми управляет Kit, и возможности, делегированные клиенту. `agent-kit config explain` показывает выбранный harness, а `resync` записывает контракт и хеш эффективной политики в локальный `effective-environment.json`.

Kit уже формирует контракты запусков, task workspace, leases и планы managed worktree. Само выполнение задач, очереди, повторные запуски и создание Pull Request остаются обязанностью внешнего harness или отдельного необязательного orchestrator.

## Карта репозитория

| Путь | Назначение и связи | Как переиспользовать |
|---|---|---|
| `agents/` | Переносимые определения ролей; ссылаются на rules, skills и модельные требования. | Выбрать роль через профиль или подключить к адаптеру клиента. |
| `rules/` | Общие инженерные, Git-, security- и data-handling правила. | Подключать как канонический слой, не копируя в продуктовый репозиторий. |
| `conventions/` | Необходимые соглашения о структуре, документации и рабочем процессе. | Дополнять проектными YAML из `.ai-team/project.yaml`; существующие ID не переопределяются. |
| `profiles/` | Профили разработчика, тестировщика и рецензента с ролями и разрешениями. | Компилировать в capability contract выбранного harness. |
| `skills/first-party/` | Skills самого Kit; сторонние skills здесь не vendoring-ятся. | Подключать через общий каталог discovery клиента. |
| `mcp/` | Желаемое состояние MCP и инструкция по эксплуатации. | Устанавливать и регистрировать через `resync`; доступ определяет capability policy. |
| `catalog/` | Каталоги клиентов, внешних skills, корпоративных MCP и классов данных. | Расширять декларативно с обязательной схемой, владельцем и trust metadata. |
| `locks/` | Точные проверенные версии и ревизии внешних компонентов. | Обновлять только после проверки кандидата; использовать для воспроизводимой установки и отката. |
| `schemas/` | JSON Schema всех переносимых и локальных контрактов. | Проверять новые manifest и generated state до активации. |
| `clients/` | Документация и тонкие адаптеры поддерживаемых harness. | Добавлять новый клиент через capability contract и conformance tests. |
| `src/agent_engineering_kit/` | Capability kernel, CLI, discovery, policy, run/task contracts и materialization. | Использовать публичные функции из модулей либо CLI `agent-kit`. |
| `templates/` | Начальные файлы logical project и overrides. | Создавать через команды Kit, затем уточнять только проектный слой. |
| `evals/` | Golden tasks и сравнительные проверки экспериментальных оптимизаций контекста. | Запускать до включения JEV или другого context optimizer. |
| `docs/` | ADR, согласованные дизайны, планы и канонический индекс знаний. | Начинать чтение с `docs/INDEX.md`; новые решения фиксировать отдельным ADR. |
| `tests/` | Контрактные, негативные и регрессионные проверки. | Использовать как исполняемую спецификацию CLI и форматов. |
| `bootstrap/` | Первичная установка команды и локальной структуры данных. | Запускать один раз на машине; повторный desired state поддерживает `resync`. |

## Основные принципы

- В Git находятся только универсальные и версионируемые определения.
- Долговечные знания конкретного проекта находятся в его исходном коде, тестах и документации.
- Рабочая память, локальные переопределения и сгенерированные настройки клиентов хранятся вне репозитория.
- Каждый MCP и AI-клиент самостоятельно владеет своим нативным состоянием.
- Закоммиченные определения подчиняются корпоративной политике моделей.
- Сторонние компоненты устанавливаются по точным записям lock-файлов и проверяются до активации.

## Один набор на машину

На машине используется одна каноническая рабочая копия. Codex, Codex Desktop, Claude Code, Claude Desktop, OpenCode и Cline получают из неё общие правила, действующие skills и MCP. Копировать набор внутрь рабочих проектов не нужно.

## Что находится в Git

В репозитории хранятся правила, роли агентов, собственные skills, каталоги, lock-файлы, схемы JSON, контракты безопасности, тонкие адаптеры клиентов, скрипты первоначальной установки, тесты и ADR.

## Что никогда не находится в Git

В репозиторий не попадают исходный код сторонних skills и MCP, исполняемые файлы, память проектов, базы и кэши MCP, сеансы, состояние OAuth, учётные данные, пользовательские модели, локальные переопределения, индексы и сгенерированные настройки клиентов.

## Архитектура желаемого состояния

`AI.md` служит короткой точкой входа для агента. Каталоги задают желаемое состояние, lock-файлы закрепляют проверенные ревизии, а Python CLI создаёт только локальные артефакты машины.

При `agent-kit resync` Kit собирает `effective-instructions.md`: полный текст `AI.md`, включённых правил и ролей, требования соглашений, индекс доступных навыков и итоговую политику возможностей. Сначала применяются локальные переопределения и фильтры; отключённые компоненты не публикуются. Codex и Claude Code получают содержимое в управляемых блоках файлов инструкций, Cline — в отдельном глобальном правиле. OpenCode получает абсолютный путь к собранному файлу в собственном массиве `instructions`; пользовательские пути сохраняются. Обычная текстовая ссылка на исходный каталог больше не заменяет доставку содержимого. Области проектов и ограничения клиентов описаны в [руководстве](docs/wiki/Client-instructions.md).

| Назначение | Unix по умолчанию | Windows по умолчанию |
|---|---|---|
| каноническая рабочая копия набора | полный Git checkout; путь записан в `<data>/state/repository-path` | полный Git checkout; путь записан в `<data>\state\repository-path` |
| установленные компоненты | `~/.local/share/agent-engineering-kit/installations` | `%LOCALAPPDATA%\agent-engineering-kit\installations` |
| состояние, блокировки и журналы | `~/.local/share/agent-engineering-kit/{state,locks,logs}` | `%LOCALAPPDATA%\agent-engineering-kit\{state,locks,logs}` |
| память проектов | `~/.local/share/agent-engineering-kit/projects` | `%LOCALAPPDATA%\agent-engineering-kit\projects` |
| локальные переопределения | `~/.local/share/agent-engineering-kit/overrides` | `%LOCALAPPDATA%\agent-engineering-kit\overrides` |

Механизм разрешения путей учитывает `XDG_DATA_HOME`, `LOCALAPPDATA`, `AGENT_KIT_DATA_HOME` и `AGENT_KIT_REPOSITORY`. Репозиторий, установки, память проектов и нативное состояние MCP намеренно разделены.

## Установка

Kit необходимо клонировать через Git. ZIP-архив со страницы репозитория не является эксплуатационной рабочей копией: в нём нет Git metadata, нужной для обновления, проверки hygiene и определения ревизии.

В Unix:

```bash
git clone <адрес-репозитория> agent-engineering-kit
cd agent-engineering-kit
./bootstrap/install.sh
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor
```

В PowerShell:

```powershell
git clone <адрес-репозитория> agent-engineering-kit
Set-Location agent-engineering-kit
.\bootstrap\install.ps1
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor
```

Если сценарии PowerShell запрещены, из корня checkout в `cmd` выполните `bootstrap\install.bat`, затем те же команды `agent-kit`. Установщик использует Python напрямую и не требует изменения политики запуска сценариев.

Bootstrap устанавливает Python CLI и атомарно записывает абсолютный путь текущего checkout в `<data>/state/repository-path`. Поэтому один и тот же сценарий подходит и для оригинального GitHub, и для корпоративной копии в GitLab: источником manifests становится репозиторий, из которого запущен bootstrap. После перемещения checkout либо переключения на другую корпоративную копию запустите bootstrap ещё раз.

### Смена канонического checkout

Чтобы переключить установленный Kit на другую рабочую копию, сначала полностью клонируйте нужный репозиторий, а затем запустите bootstrap именно из нового каталога:

```bash
git clone <адрес-нового-репозитория> agent-engineering-kit-corporate
cd agent-engineering-kit-corporate
./bootstrap/install.sh
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor
```

Bootstrap одновременно переустановит CLI из новой рабочей копии и заменит указатель. По умолчанию это `~/.local/share/agent-engineering-kit/state/repository-path` в Unix и `%LOCALAPPDATA%\agent-engineering-kit\state\repository-path` в Windows. `AGENT_KIT_DATA_HOME` меняет каталог данных на любой платформе, а `XDG_DATA_HOME` — в Unix. Старый checkout не удаляйте до успешного завершения `validate --ci` и `doctor`.

Переменная `AGENT_KIT_REPOSITORY` имеет приоритет над сохранённым указателем и подходит для временной проверки другой рабочей копии. После проверки удалите переменную (`unset AGENT_KIT_REPOSITORY` в Unix), чтобы снова использовать зарегистрированный checkout. После постоянного переключения перезапустите долго работающие AI-клиенты и агентные процессы: новый процесс прочитает схемы и manifests из нового checkout.

Если меняется только ветка внутри того же каталога, указатель менять не нужно. После обновления кода Kit всё равно повторно выполните bootstrap: Python-пакет устанавливается отдельно от Git checkout и должен соответствовать выбранной ревизии.

Для разработки самого набора:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
```

Сценарий для команды, которая ведёт корпоративную копию в GitLab и периодически забирает изменения из исходного GitHub, описан в [отдельной инструкции](docs/runbooks/install-from-gitlab-fork.md).

## Первый запуск

```bash
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor
```

`resync` устанавливает инструменты безопасности, проверяет и активирует сторонние skills, подготавливает MCP и создаёт нативные мосты для клиентов. Повторный запуск идемпотентен.

Sentry MCP опционален и по умолчанию выключен. Для включения снимите локальную блокировку, получите token из secret store и повторите синхронизацию:

```bash
agent-kit mcp enable sentry
export SENTRY_ACCESS_TOKEN
# Только для self-hosted Sentry; hostname без https:// и пути:
export SENTRY_HOST=sentry.company.example
agent-kit resync --no-update
agent-kit doctor
```

Не записывайте значение токена в `.env`, YAML, shell profile или Git. `SENTRY_HOST` принимает hostname с необязательным портом, но без протокола и пути. Базовая конфигурация предоставляет только read-only skill `inspect`. Отключить интеграцию можно командой `agent-kit mcp disable sentry`.

## Встроенная справка и каталог команд

`agent-kit help` показывает команды верхнего уровня. После `help` можно указать любой путь команды; вывод строится из того же CLI parser, поэтому не расходится с `--help`:

### Глобальное включение и отключение Kit

`disable` возвращает изменённые самим Kit клиентские настройки к состоянию перед его подключением: инструкции, MCP, модели и опубликованные skills. Это machine-local переключатель; он не меняет Git.

```bash
agent-kit status
agent-kit disable
agent-kit enable
agent-kit enable --reset
```

Перед первой записью в клиент Kit сохраняет исходное состояние в приватном `<data>/secrets/client-restore.json`. При `disable` неизменённые после публикации файлы возвращаются побайтно, созданные Kit файлы/ссылки/копии skills удаляются. Если пользователь позднее менял общий файл, откатываются только изменения Kit, а пользовательские значения сохраняются; JSON/JSONC при этом может быть переформатирован. Изменённые managed-копии skills архивируются в `skill_recovery` приватного журнала и убираются из клиентского discovery. Конфликтующие общие конфигурации не затираются: команда печатает их пути и возвращает код 1, но сам Kit уже выключен. Для старых установок без исходного снимка удаляются распознаваемые настройки Kit, а текущее состояние сохраняется в `legacy_recovery` приватного журнала. Ранее перезаписанные значения без старого снимка восстановить нельзя; команда явно сообщает об этом.

Журнал может содержать исходные credentials клиентских файлов: не отправляйте его в чат и не добавляйте в Git. На Windows путь по умолчанию — `%LOCALAPPDATA%\agent-engineering-kit\secrets\client-restore.json`; при `AGENT_KIT_DATA_HOME` используется выбранный data home. Хранилище защищено owner-only правами/Windows ACL. После отключения перезапустите открытые клиенты, чтобы применилось восстановление и закрылись прежние MCP-подключения.

`enable` повторно подключает имеющиеся в Kit инструкции, модели, MCP и skills; новый цикл получает новый пользовательский baseline. Установленные инструменты и локальные credentials остаются в Kit. Managed launcher при выключенном Kit не запускает MCP и не читает их credentials. Ручные инструкции Claude Desktop и регистрации вне Kit отключаются отдельно в самом клиенте. Состояние выключателя хранится в `<data>/state/agent-kit-status.json`. Пока Kit выключен, `resync` завершает восстановление и не публикует настройки клиентов; отдельная синхронизация моделей, MCP и skills тоже не подключает Kit заново. `run prepare` не создаёт request manifest. `validate` и `validate --ci` по-прежнему проверяют репозиторий.

```bash
agent-kit help
agent-kit help project init
agent-kit help project skills
agent-kit help skills add
agent-kit help task lane
agent-kit help mcp docker
agent-kit help security scan
```

Обычная форма `--help` также поддерживается:

```bash
agent-kit project init --help
```

| Команда | Назначение |
|---|---|
| `agent-kit install` | Применить desired state без обновления Git checkout. |
| `agent-kit validate [target]` | Проверить схемы, каталоги, policy, Git hygiene и безопасность. |
| `agent-kit doctor` | Диагностировать установленное окружение и runtime. |
| `agent-kit sync` / `resync` | Синхронизировать локальные установки, MCP и клиентские адаптеры. |
| `agent-kit models ...` | Просмотреть каталог моделей, объяснить поддержку клиента или безопасно синхронизировать provider и модели. |
| `agent-kit project ...` | Создать, подключить, обнаружить или сверить logical project и его память. |
| `agent-kit config explain` | Показать effective configuration, выбранный harness и происхождение решений. |
| `agent-kit skills ...` | Просмотреть, импортировать, включить, отключить или переопределить skills. |
| `agent-kit skills creds ...` | Импортировать общий файл credentials скриптов, проверить наличие и сгенерировать шаблон. |
| `agent-kit mcp ...` | Просмотреть, включить, отключить или переопределить MCP. |
| `agent-kit mcp oauth login <id>` | Синхронизировать managed MCP-конфигурации и переавторизовать remote OAuth MCP в доступных нативных CLI-клиентах. |
| `agent-kit mcp launch-command <id>` | Создать контракт и JSON команды для ручной регистрации stdio MCP без Codex и Claude Code. |
| `agent-kit mcp docker ...` | Управлять выделенным профилем Docker MCP Toolkit. |
| `agent-kit override ...` | Управлять локальными overrides правил, ролей, policy, tools и harness. |
| `agent-kit security ...` | Установить и запустить средства проверки skills и проекта. |
| `agent-kit pr refresh` | Обновить локальный недоверенный снимок открытого PR/MR через SCM MCP. |
| `agent-kit run ...` | Зафиксировать входной и итоговый контракт запуска внешнего harness. |
| `agent-kit task ...` | Вручную управлять workspace, lease, worktree и параллельными lanes. |
| `agent task create ...` | Начать обычную задачу: определить Jira-контекст, ветку и worktree. |

Высокоуровневая команда `agent` предназначена для ежедневной работы разработчика. Команды `agent-kit` предоставляют полный управляющий и аварийный интерфейс.

Подробная документация начинается с [канонического индекса](docs/INDEX.md). Инструкция по корпоративной схеме GitHub → GitLab находится в [отдельном runbook](docs/runbooks/install-from-gitlab-fork.md), описание MCP — в [mcp/README.md](mcp/README.md), а принятые архитектурные решения — в [docs/adr](docs/adr/).

## MCP из коробки

Каталог из коробки:

- `codebase-memory` — граф кода, архитектура, связи вызовов и анализ влияния;
- `serena` — поиск символов и ссылок, семантическое редактирование и рефакторинг;
- `context7` — актуальная документация библиотек, фреймворков и API; API key передаётся только в локальный stdio bridge;
- `sentry` — опциональное read-only чтение ошибок, issues, traces, проектов и release health; выключено по умолчанию, SaaS используется после включения, self-hosted задаётся через `SENTRY_HOST`.

Условные интеграции:

- `github` — включается при обнаружении удалённого репозитория GitHub;
- `gitlab` — включается при обнаружении удалённого репозитория GitLab;
- `sonarqube` — включается при наличии конфигурации Sonar;
- `playwright` — включается для веб-проектов;
- `jira-datacenter` — включается при заданных `JIRA_HOST` и `JIRA_API_TOKEN`;
- `twiki-datacenter` — включается при заданных `CONFLUENCE_HOST` и `CONFLUENCE_API_TOKEN`.

CBM и Serena дополняют друг друга: сначала CBM определяет область влияния, затем Serena уточняет конкретные символы и ссылки. Однако нативная регистрация выполняется только тогда, когда штатный client способен применить весь выбранный capability contract. В профиле `readonly` mixed read/write серверы (`codebase-memory`, `serena`, SCM, Playwright, `jira-datacenter` и `twiki-datacenter`) не регистрируются целиком под видом read-only. `planned_capabilities` показывают план, а `enabled_capabilities` — только реально применённый полный surface. Локальный пользователь может выбрать более свободный профиль через override, принимая соответствующий риск.

Serena сохраняет web dashboard, но Kit запускает сервер с `--open-web-dashboard false`: страница доступна вручную и больше не открывается новой вкладкой при каждом старте MCP.

Проверить состояние:

```bash
agent-kit mcp list
agent-kit mcp status
agent-kit mcp explain <id>
```

### Включение MCP в repository policy

Реестр `mcp/registry.yaml` определяет доступный состав, но не отменяет corporate policy и project signals. Для корпоративного или продуктового fork явное решение об активации хранится в `mcp/activation.yaml`: это версионируемый файл, который работает для всех пользователей checkout. Поле `required: true` делает сервер обязательным для compatible harness, но не обходит policy безопасности.

```bash
# Добавляет gitlab в repository policy и запускает resync; затем закоммитьте mcp/activation.yaml обычным Git workflow.
agent-kit mcp enable gitlab --scope repository --resync

# Явно запрещает MCP на уровне Kit repository.
agent-kit mcp disable gitlab --scope repository

# Удаляет только repository решение и возвращает activation к registry/project signals.
agent-kit mcp reset gitlab --scope repository
```

`mcp/activation.yaml` лишь заменяет условие project signal. Он не обходит выбранный `mcp.access_profile`, `allowed_hosts`, capability budget, обязательные credentials или пользовательский локальный blocklist. Например, Jira Data Center с read/write/admin surface требует profile `administrator`; включение только в `activation.yaml` не выдаёт ему write/admin права.

Базовый профиль для всего Kit repository хранится в `catalog/corporate/mcp-profile.yaml` и обязан ссылаться на ID из `catalog/corporate/access-profiles.yaml`. В корпоративном fork его меняют отдельным PR вместе с `mcp/activation.yaml`:

```yaml
# catalog/corporate/mcp-profile.yaml
version: 1
access_profile: administrator
```

Это разрешает whole-server registration для MCP со смешанным read/write/admin surface. Значение `tool_budget` в `catalog/corporate/mcp.yaml` остаётся независимым ограничением: если суммарная стоимость выбранных capabilities выше бюджета, часть серверов будет отключена с причиной `corporate:tool-budget-or-conflict`. Локальный policy override пользователя применяется последним и может выбрать другой профиль с обязательным `reason`.

Каждому новому или изменённому MCP соответствуют три синхронные записи: описание в `mcp/registry.yaml`, закреплённая ревизия в `locks/mcp.lock.yaml` и capability policy в `catalog/corporate/mcp.yaml`. Для remote/self-hosted endpoint добавьте hostname в `boundaries.allowed_hosts`. После commit в control-plane repository разработчик применяет новую desired state обычной командой:

```bash
agent-kit resync --no-update
agent-kit mcp explain <id>
```

Локальные `agent-kit mcp enable` и `disable` с `--scope global` или `--scope project` — только пользовательские overrides; они не изменяют repository policy и не заменяют corporate restrictions.

### Автоматическая регистрация OpenCode MCP

При `resync` Kit безопасно сливает свои MCP в глобальный `~/.config/opencode/opencode.json` или существующий `opencode.jsonc`. Записи Kit всегда называются `agent-kit-<id>` и находятся в `mcp.servers`. Только они заменяются или удаляются при следующей синхронизации; все остальные серверы и поля пользователя сохраняются. Для stdio MCP Kit регистрирует private launcher, который получает credentials из local vault, поэтому значения token не записываются в OpenCode config. Для GitLab remote OAuth запись содержит declared scope `mcp read_api`; после регистрации Kit запускает native login без чтения токена.

### Docker MCP Toolkit

Docker MCP Toolkit поддерживается как опциональный способ запуска `github` и `playwright`. По умолчанию он отключён, поэтому все серверы используют прежнюю нативную регистрацию. После включения Kit управляет только выделенным профилем `agent-engineering-kit` и гарантирует для каждого MCP единственный маршрут: native либо Docker gateway.

```bash
agent-kit mcp docker status
agent-kit mcp docker plan
agent-kit mcp docker enable --scope global
agent-kit mcp docker sync
agent-kit mcp docker disable --scope global
```

`plan` показывает предстоящие изменения. Явная команда `agent-kit mcp docker sync` применяет их к записям Kit, сохраняя пользовательские серверы в Docker profile. Клиенты переключаются на gateway `agent-kit-docker` после успешной сверки профиля. Если интеграция включена, явный `mcp docker sync` сообщает `NOT_INSTALLED` при отсутствии команды `docker` и `CONFIG_REQUIRED`, если команда есть, но Toolkit недоступен.

Для общего `agent-kit resync` Toolkit необязателен. Если Docker или Toolkit недоступен либо ранее применённый профиль не проходит проверку, Kit выводит `SKIPPED: Docker MCP Toolkit` и восстанавливает нативные маршруты MCP, в том числе после прежнего переключения на gateway. Ошибки обязательной нативной установки или регистрации MCP завершают `resync` с ошибкой. Для MCP, чья нативная команда запуска использует Docker, требуется Docker Engine.

## Skills из коробки

Собственные skills:

- `greeting` — возвращает нейтральное приветствие и служит базой для примера локального override;
- `project-bootstrap` — создаёт манифест логического проекта и внешнюю память;
- `project-orientation` — определяет проект, репозитории, компоненты и документацию;
- `docs-index` — поддерживает `docs/INDEX.md`;
- `codebase-analysis` — исследует структуру и потоки данных;
- `requirements-analysis` — отделяет факты и предположения, задаёт границы и проверяемые критерии приёмки;
- `architecture-decision` — сравнивает технические варианты и фиксирует решение, последствия, миграцию и восстановление;
- `change-impact` — оценивает входящее и исходящее влияние изменения;
- `test-design` — строит минимальную матрицу проверок по критериям приёмки и рискам;
- `code-review` — проверяет изменения на дефекты и регрессии;
- `threat-modeling` — связывает сценарии злоупотребления с защитными мерами, доказательствами и владельцами;
- `verification` — подтверждает критерии приёмки воспроизводимыми проверками;
- `agent-evaluation` — сравнивает вероятностное поведение агента на версиях выборки, рубриках и безопасных трассировках;
- `release-readiness` — даёт отдельные заключения по merge, публикации, развёртыванию, миграции и включению;
- `incident-analysis` — восстанавливает временную шкалу и причинную цепочку без назначения причины по догадке;
- `mcp-doctor` — диагностирует регистрацию и состояние MCP.

Skills не образуют обязательную последовательность. Роль определяет владельца результата, профиль — доступные возможности, а skill — переиспользуемый способ выполнить конкретную работу. `orchestrator` и клиентский harness выбирают минимально достаточный набор для задачи.

Внешний набор Superpowers устанавливается отдельно и предоставляет:

- `using-superpowers`;
- `brainstorming`;
- `writing-plans`;
- `executing-plans`;
- `dispatching-parallel-agents`;
- `subagent-driven-development`;
- `using-git-worktrees`;
- `test-driven-development`;
- `systematic-debugging`;
- `verification-before-completion`;
- `requesting-code-review`;
- `receiving-code-review`;
- `finishing-a-development-branch`;
- `writing-skills`.

Проверить состояние:

```bash
agent-kit skills list
agent-kit skills status
agent-kit skills explain <id>
```

## Как работать с проектом

### 1. При необходимости подключить logical project

Выполни команду из каталога будущего проекта:

```bash
agent-kit project init
# Если менять repository нельзя:
agent-kit project attach /workspace/my-project --id my-project
```

В интерактивном терминале `project init` предлагает язык и стек из версионируемого `catalog/project-templates.yaml`, основную ветку и при необходимости выполняет `git init`. Существующие файлы не перезаписываются. Для CI те же настройки задаются явно:

```bash
agent-kit project init ./orders \
  --template python-fastapi \
  --git \
  --default-branch main
```

Project manifest необязателен для общих настроек Kit. `project init` создаёт версионируемый `.ai-team/project.yaml`; `project attach` создаёт descriptor только в локальных данных машины и не меняет исходный repository. Компоненты Maven, Gradle, Node.js, Go, Cargo, .NET, Python и Bazel обнаруживаются автоматически. Поле `components` нужно только для ownership, criticality и дополнительных логических границ. Настройку Jira можно объявить в `integrations.jira` через `project_key`, `cloud_id` и `site_url`.

При создании manifest Kit рекурсивно ищет Git working trees в target-каталоге и записывает в `repositories` относительный путь, все безопасные `fetch_url`/`push_url` remotes и совместимое поле основного `remote`. URL с query-параметрами или credentials не сохраняются. Это даёт переносимый inventory для workspace с несколькими repository без копирования секретов.

Повторный `agent-kit project init` в том же каталоге идемпотентен: существующий `.ai-team/project.yaml` не переписывается, обновляются только локальные индексы и интеграции. Неявные пересечения logical projects запрещены: инициализация дочернего каталога существующего проекта или родительского каталога с уже инициализированными потомками завершится ошибкой. Если дочерний проект действительно должен быть независимым, примените `--nested`; его manifest получит `parent_project` с относительным путём. Обратный порядок — сначала отдельный child, затем root — всегда требует явной реорганизации manifests: Kit намеренно не создаёт root поверх независимых детей, чтобы не скрыть перекрытие памяти, policy и repository inventory.

При `project init` Kit сразу строит полный граф Codebase Memory и индекс символов Serena для каждого доступного репозитория logical project. Перед управляемыми запусками агентов (`run prepare`, высокоуровневый `task create`, создание lane) индексы обновляются в быстром режиме. После изменений, выполненных внешним harness в обход этих точек, запусти обновление явно:

```bash
agent-kit project memory-refresh
```

Сводка сохраняется в `<data>/projects/<project-id>/integrations/memory-index.json`. Нативные индексы MCP не добавляются в Git. Индексы также обновляются после `task complete` и `lane complete`, когда интегрированные изменения уже находятся в общей ветке задачи.

Проверь результат:

```bash
agent-kit project status .
agent-kit project reconcile .
agent-kit project reconcile . --apply
agent-kit config explain .
```

### 2. Начать рабочий сеанс

```bash
agent-kit resync
agent-kit doctor
```

После этого открой `docs/INDEX.md`, выбери нужную роль агента и используй только MCP и skills, относящиеся к задаче. Ревизию набора не следует менять до окончания текущей задачи.

### 2.1. Коммиты, созданные AI-агентом

Для Codex, Claude Code, Claude Desktop, OpenCode и Cline действует один и тот же маршрут — он не зависит от нативного формата конфигурации клиента. После `project init` Kit устанавливает консервативный `prepare-commit-msg` hook, не заменяя чужой hook. Если такой hook уже существует, инициализация остановится и попросит явно объединить их: автоматическое перезаписывание пользовательских hooks небезопасно.

Агент обязан выполнять коммит через wrapper; Git author остаётся разработчиком, а Kit добавляет только проверяемые trailers:

```bash
agent-kit git commit --client opencode -m "feat(api): add order endpoint"
# --client: codex | claude-code | claude-desktop | opencode | cline
```

Прямой `git commit` остаётся обычным ручным коммитом и не получает AI-метки. Это принципиально: универсальный hook не способен достоверно угадать, был ли terminal вызван человеком или агентом. Поэтому строгим контрактом для всех поддерживаемых harness является запрет прямого коммита в их managed instructions и единая команда выше; hook дополнительно нормализует trailers при вызове wrapper. При необходимости hook можно установить отдельно: `agent-kit git install-hook /path/to/repository`.

Для выделенного agent worktree включите hard guard перед запуском любого harness. Он одинаково работает с Codex, Claude Code, Claude Desktop, OpenCode и Cline: raw `git commit` будет отклонён hook'ом, а wrapper пройдёт. После завершения задачи guard следует снять, чтобы вернуть checkout разработчику:

```bash
agent-kit git strict-enable --client opencode /path/to/agent-worktree
# агент выполняет только agent-kit git commit --client opencode -m "..."
agent-kit git strict-disable /path/to/agent-worktree
```

### 3. Создать задачу и рабочее дерево

```bash
# Jira URL и обычный ID поддерживаются одинаково.
agent task create https://jira.company.example/browse/TASK-123
agent task create SOME-ID --type fix
```

Если Jira настроена и доступна, Kit добавляет summary и выбирает тип ветки по типу задачи. Если issue не найден, ID всё равно используется, а summary в имени ветки отсутствует. `--type` всегда имеет приоритет. Формат ветки: `<type>/dd-MM-yyyy-<task-id>-<summary>`. При занятом имени создаётся `-copy-N` от исходного base commit.

Низкоуровневый fallback не требует Jira и сам определяет project по текущему каталогу:

```bash
agent-kit task create TASK-123 \
  --type feat \
  --summary orders \
  --write 'services/orders/**'
agent-kit task status TASK-123
agent-kit task retry TASK-123
```

Локальная бронь области записи, или lease, предотвращает пересекающиеся изменения только на одной машине. При конфликте более поздняя задача получает `WAITING`; `status` показывает блокирующую задачу и пути. Между компьютерами синхронизацию обеспечивают Git remote, PR/MR, CI и merge queue.

Для параллельных агентов внутри одной задачи используются отдельные lane-ветки и worktree:

```bash
agent task lane create TASK-123 api --write 'services/orders/api/**'
agent task lane create TASK-123 tests --write 'services/orders/tests/**'
agent task lane status TASK-123
agent task lane integrate TASK-123 api
# Выполни напечатанный git merge обычной Git-командой.
agent task lane complete TASK-123 api
```

Непересекающиеся lanes работают параллельно. Изменения общих файлов обслуживаются по очереди. `lane integrate` только проверяет состояние и печатает Git-команды; commit и merge Kit не выполняет.

Для воспроизводимого запуска harness отдельно подготовь manifest:

```bash
agent-kit run prepare . --profile developer --verify pytest
```

`run prepare` сохраняет request manifest с ревизиями, effective policy, conventions, ролями, skills, MCP и разрешениями.

### 4. Выполнить изменение

1. Создай ветку `<type>/dd-MM-yyyy-<description>`.
2. Определи затронутые репозитории и компоненты через `.ai-team/project.yaml`.
3. Оцени влияние изменения, затем внеси минимальный связный набор правок.
4. Добавь или обнови тесты.
5. Если изменился контракт или архитектура, обнови документацию проекта.

Перед записью агент обязан выполнить `agent task lane status <task-id> <lane-id>`. Статус `WAITING` запрещает изменение файлов. После расширения write set проверка выполняется повторно.

### Обновить контекст текущего PR/MR

```bash
# Найти единственный открытый PR/MR текущей ветки.
agent-kit pr refresh

# Либо указать номер или URL.
agent-kit pr refresh 152
agent-kit pr refresh https://github.com/acme/orders/pull/42

agent-kit pr status
agent-kit pr show
```

URL определяет провайдера первым, затем используется Git remote, а GitLab является значением по умолчанию. GitLab вызывается через `list_merge_requests` и `get_merge_request`; GitHub — через `list_pull_requests` и `pull_request_read`. GitHub запускается в read-only и lockdown режимах. Снимок сохраняется только в machine-local памяти проекта, ограничивается по размеру и считается недоверенными данными. Команда ничего не изменяет в PR/MR.

Официальная документация: [GitLab MCP server](https://docs.gitlab.com/user/model_context_protocol/mcp_server/), [GitHub MCP server](https://github.com/github/github-mcp-server).

### 5. Проверить и зафиксировать результат

```bash
pytest
agent-kit validate
agent-kit validate --ci
agent-kit doctor
agent-kit run record-result <run-id> --project-id my-project --status passed \
  --verification-json '[{"id":"pytest","status":"passed"}]'
```

Перед коммитом убедись, что в подготовленных изменениях нет секретов, локальных моделей, переопределений или сгенерированного состояния среды выполнения.

### 6. Завершить работу

После интеграции коммитов явно заверши task workspace. Lease освобождается только после этого, а локальное состояние удаляется только при отсутствии активного lease и существующих managed worktree:

```bash
agent-kit task complete my-project TASK-123
agent-kit task release my-project TASK-123
# Сначала безопасно удали созданные Git worktree штатной командой git worktree remove.
agent-kit task gc my-project TASK-123
```

`task gc` откажется удалять каталог с неизвестными файлами. Если задача ещё выполняется, имеет активный lease или её managed worktree существует, очистка также будет заблокирована.

Используй коммит формата `<type>(<scope>): <description>`, обнови `app.version` и создай Pull Request. Прямая отправка изменений в `main` запрещена.

## Параллельный вайбкодинг несколькими разработчиками

Локальные leases защищают только одну машину. Между разными ПК источником координации остаётся Git: отдельные remote branches, Pull Request, CI и merge queue. Kit делает конфликт видимым раньше, но не создаёт распределённую блокировку без общего сервиса.

Рекомендуемый процесс:

1. Каждый разработчик обновляет базовую ветку и создаёт собственную ветку по соглашению `<type>/dd-MM-yyyy-<description>`.
2. Для задачи фиксируется `task workspace`: project ID, task ID, revision vector репозиториев и write set. Эти данные можно приложить к задаче или PR, не включая локальные абсолютные пути.
3. На каждом ПК используется отдельный worktree. Один writable lane владеет одним worktree; два агента не редактируют один checkout одновременно.
4. Пересекающиеся write sets требуют сериализации или явного разделения файлов. Непересекающиеся сервисы и модули можно вести параллельно.
5. Изменения передаются только коммитами и remote branch. Worktree между компьютерами не синхронизируются и не копируются.
6. Перед merge разработчик обновляет ветку от актуального `main`, повторно запускает discovery, тесты и `agent-kit validate --ci`. Merge queue последовательно применяет прошедшие CI изменения.
7. Горячие документы (`README.md`, `docs/INDEX.md`, общие ADR-списки) имеют одного integration owner. Остальные участники создают уникальные change fragments или отдельные ADR; integrator выполняет одну детерминированную сборку.

Если нужного репозитория на ПК нет, `project status` возвращает `BLOCKED` для обязательного и `DEGRADED` для необязательного binding. Агент не должен молча исключать обязательный репозиторий из impact analysis. После клонирования используется `project bind`, затем `project reconcile`.

## Адаптеры клиентов

### Codex и Codex Desktop

Используются `~/.codex/AGENTS.md`, `~/.agents/skills` и `~/.codex/config.toml` (на Windows — `%USERPROFILE%\\.codex\\…`). Kit добавляет в TOML отдельный marker-блок с таблицами `mcp_servers.agent-kit-*`; пользовательские таблицы, model provider, approvals и другие поля не меняются. Для remote OAuth Kit записывает объявленный `scopes`, поэтому Codex запрашивает их и после перезапуска. Старые одноимённые записи Kit мигрируются в этот блок, а чужие записи не удаляются.

### Claude Code

Используются `~/.claude/CLAUDE.md`, `~/.claude/skills` и пользовательская конфигурация MCP. Конечные точки OAuth могут потребовать интерактивного подтверждения.

### Claude Desktop

Для Desktop действует отдельный контракт интеграции. MCP и Desktop Extensions настраиваются нативно; возможности глобальных инструкций файловой системы ограничены самим клиентом.

Для инструкций проекта используйте собранный `<data>/installations/clients/shared/effective-instructions.md`, а для конкретного логического проекта — `clients/projects/<project-id>/effective-instructions.md` в том же каталоге установок. Добавьте содержимое в инструкции проекта Desktop. Эти файлы не подключаются к чату Desktop автоматически; после изменения политики замените ранее добавленный текст. Полный текст текущей области также возвращает `agent-kit instructions`.

### OpenCode

Используются `AGENTS.md`, нативный поиск Agent Skills и собственная MCP-конфигурация OpenCode. Kit семантически объединяет `~/.config/opencode/opencode.json` или существующий `opencode.jsonc` и изменяет только `mcp.servers.agent-kit-*`.

### Cline

Используются Cline Rules, `AGENTS.md` и нативные настройки MCP. Kit создаёт только собственное глобальное правило `~/.cline/rules/agent-engineering-kit.md` и объединяет `~/.cline/data/settings/cline_mcp_settings.json` по ключам `mcpServers.agent-kit-*`; на Windows это `%USERPROFILE%\\.cline\\…`. Учитываются штатные `CLINE_DIR`, `CLINE_DATA_DIR` и `CLINE_MCP_SETTINGS_PATH`. Чужие servers и поля в JSON сохраняются.

Для provider из корпоративного каталога Kit также безопасно обновляет штатные `~/.cline/data/settings/providers.json` и `models.json`: base URL, метаданные provider и список моделей. После `resync` provider появляется в selector Cline, а модели — в его selector моделей; вручную вводить model ID не нужно.

При `resync` полный текст включённых правил, соглашений и ролей попадает в нативные инструкции клиентов. Правило `rules/mcp-execution.md` проходит тот же resolver, что и остальные правила. Например, запросы к внешним системам при включённом правиле начинаются с фактического вызова подходящего MCP-инструмента; переход к браузеру допускается после подтверждённой ошибки.

Общий снимок не содержит проектных дополнений. После стартовой синхронизации агент читает `agent-kit instructions` из текущей рабочей папки: команда выбирает ближайший логический проект или локальную привязку репозитория и возвращает полное содержимое его политики. Проектный снимок заменяет общий для этой задачи, включая отключения. Для чтения частями используйте `--section core|rules|conventions|agents|skills`. Код навыков и вспомогательные файлы остаются в нативных каталогах навыков и загружаются по необходимости.

После обновления установщика и синхронизации начните новый чат клиента. Уже открытый чат может сохранять прежние инструкции. Для Codex учитываются `CODEX_HOME` и активный `AGENTS.override.md`, для Claude Code — `CLAUDE_CONFIG_DIR`; пользовательский текст вокруг управляемых блоков сохраняется.

В начале нового верхнеуровневого сеанса агент один раз выполняет `agent-kit resync` без `--no-update`. Успешный preflight с предупреждениями об опциональных компонентах считается завершённым. Перечитывание инструкций, tool call, продолжение задачи и перезагрузка конфигурации не требуют повторного `resync`; подчинённые агенты используют снимок родительского сеанса. При ошибке автоматические повторы прекращаются. Команда обновляет чистый checkout только через `git fetch origin` и `git pull --ff-only`; при грязной копии, сетевой ошибке или ошибке validation агент сообщает причину. Он не выполняет reset/merge или обход с `--no-update` без явного указания пользователя.

Повторная синхронизация не переписывает неизменившиеся клиентские файлы, launcher-контракты и копии skills, в том числе при Windows без symlink. Kit регистрирует MCP через конфигурации клиентов без `mcp get/list` и без запуска серверов для проверки соединения. Параллельный или вложенный `resync` для одного data home отклоняется без очереди повторов. Несколько экземпляров Codebase Memory, SonarQube или другого stdio MCP при нескольких открытых окнах/подключениях могут быть ожидаемыми: каждый клиент владеет своим соединением. Неограниченный рост после синхронизации — ошибка; см. [диагностику циклов](docs/wiki/Troubleshooting.md#повторяющийся-resync-и-много-процессов-mcp).

Подробные шаги подключения и восстановления `AUTH_REQUIRED` приведены в [инструкциях клиентов](clients/).

## Credentials для скриптов skills

Для доверенных Python-скриптов предусмотрен общий файл `~/.agent-kit/skills.env`. Клиент запускает скрипт обычным способом; отдельный launcher Kit не нужен.

Windows: `%USERPROFILE%\.agent-kit\skills.env`, для профиля `work` — `%USERPROFILE%\.agent-kit\skills.work.env`.

```bash
cp skills-creds.example.env skills-creds.env
# Заполнить переменные, необходимые скриптам.
agent-kit skills creds import --from ./skills-creds.env
agent-kit skills creds status
```

```python
from agent_engineering_kit import skill_credentials as credentials
token = credentials.get("GITLAB_TOKEN")
```

Helper читает непустой env, затем файл, не меняя окружение процесса. В шапке skill можно объявить `requires.credentials` для диагностики и `agent-kit skills creds template`. Импорт заменяет профиль целиком; `--profile work` выбирает отдельный `skills.work.env`. Значения остаются в приватном файле текущего OS-пользователя; процессы того же пользователя могут прочитать все credentials. Пакет Kit должен быть доступен Python-окружению скрипта; допускается самостоятельное чтение документированного формата. Подробности, требования к правам и ротация — в [руководстве](docs/runbooks/skill-credentials.md).

## Credentials и OAuth для MCP

При первой настройке stdio MCP скопируйте шаблон и заполните значения для включённых интеграций. В примере используется встроенный Context7 с необязательным API-ключом.

```bash
cp mcp-creds.example.env mcp-creds.env
# При наличии ключа заполнить CONTEXT7_API_KEY в mcp-creds.env.
agent-kit mcp creds import --from ./mcp-creds.env
agent-kit mcp creds status
agent-kit resync --no-update
agent-kit doctor
agent-kit security scan
```

Храните секреты в локальном файле для импорта в защищённое хранилище. В `mcp/registry.yaml` и клиентских настройках используются ссылки на переменные окружения. Локальные `mcp-creds.env` и `mcp-creds.*.env` исключены из Git, а `mcp-creds.example.env` содержит имена переменных и примеры несекретных параметров.

| Клиент | Регистрация MCP | Подключение |
|---|---|---|
| Codex CLI и Codex Desktop | Автоматическая: marker-блок `agent-kit-*` в глобальном `config.toml`; launcher получает secrets из private vault. | `agent-kit mcp enable <id> --scope global --resync` |
| Claude Code | Автоматическая через Kit и launcher в конфигурации клиента. | `agent-kit mcp enable <id> --scope global --resync` |
| Claude Desktop | Ручная в разделе MCP / Developer Settings клиента. | Следуйте [инструкции Claude Desktop](clients/claude-desktop/README.md). |
| OpenCode | Автоматическая: merge только `mcp.servers.agent-kit-*` в глобальном JSON/JSONC. | `agent-kit mcp enable <id> --scope global --resync` |
| Cline | Автоматическая: merge только `mcpServers.agent-kit-*` в штатном глобальном JSON. | `agent-kit mcp enable <id> --scope global --resync` |

Для удалённого MCP с OAuth, например GitLab, сначала примените регистрацию через `agent-kit mcp enable gitlab --scope global --resync`, затем выполните:

```bash
agent-kit mcp oauth login gitlab
```

Команда сначала синхронизирует managed MCP-конфигурации, затем сбрасывает прежнюю сессию и запускает native OAuth во всех доступных CLI-клиентах: Codex сохраняет `scopes = ["mcp", "read_api"]` и получает `mcp,read_api` после каждого перезапуска, а OpenCode использует scope из managed MCP config. Ограничьте запуск конкретным клиентом через `--client codex` или `--client opencode`; повторяйте параметр для нескольких клиентов. Kit не принимает произвольные scopes, не читает и не переносит токены. Для Claude Code, Claude Desktop и Cline завершите OAuth в самом клиенте: их текущие конфигурационные контракты Kit не позволяют зафиксировать произвольный OAuth scope. Для stdio MCP проверьте учётные данные через `agent-kit mcp creds status`, обновите файл импорта и перезапустите клиент. Встроенный Context7 запускается через stdio с необязательным `CONTEXT7_API_KEY`, который launcher передаёт дочернему процессу.

После ротации токена обновите `mcp-creds.env` в checkout Kit и выполните `agent-kit resync --no-update`, либо явно импортируйте произвольный файл командой `agent-kit mcp creds import --from <file>`. Укажите все учётные данные, которые должны остаться: импорт целиком заменяет хранилище. Новый токен применяется при следующем запуске MCP. Команда `agent-kit mcp creds clear --yes` очищает локальное хранилище учётных данных Kit; следующий resync вновь импортирует существующий source. Клиенты и Docker Desktop управляют своими OAuth-сессиями отдельно. После настройки запустите `agent-kit security scan`.

Для диагностики и ручных клиентов команда `agent-kit mcp launch-command <id>` печатает JSON с абсолютным `command` и списком `args`: для MCP с credential-переменными создаёт контракт launcher, для остальных возвращает прямую команду. Она работает без установленных Codex и Claude Code; нужны включённый stdio MCP и его установленный executable. Если executable отсутствует, выполните `agent-kit resync --no-update`. Учитывается текущий профиль доступа: сервер, запрещённый профилем, зарегистрировать этой командой нельзя. Для Claude Desktop запись по-прежнему добавляется вручную.

Новые контракты v2 содержат canonical data home, выбранный при регистрации, и только имена credential-переменных. Поэтому GUI-клиент найдёт vault даже без `AGENT_KIT_DATA_HOME` и `XDG_DATA_HOME` в своём окружении. При переносе data home заново получите команду регистрации и обновите конфигурацию клиента. Старые контракты v1 продолжают использовать окружение клиента; для обновления выполните `resync --no-update` либо `mcp launch-command <id>`. Vault, metadata и каталог `secrets` не могут быть symlink или Windows reparse point; Kit прекращает операцию, сохраняя внешние файлы.

На Windows launcher для Jira, Confluence и других MCP со стандартным npm/npx shim запускает JavaScript CLI через `node.exe`, сохраняя MCP stdio, аргументы с пробелами и код завершения. Нужен Node.js с npm: `node.exe` рядом с shim либо в `PATH` клиента и каталог `node_modules/npm/bin` рядом с shim. PowerShell и запуск от администратора для этого не требуются. После обновления Kit выполните `python bootstrap/agent_kit.py resync --no-update` и перезапустите клиент. Статус `ACTIVE` подтверждает состояние установки Kit; успешное MCP-подключение проверяется в клиенте. Подробнее — [диагностика Windows MCP](docs/wiki/Troubleshooting.md#windows-jira-mcp-не-запускается).

## Правила и роли агентов

Каталог `rules/` содержит обязательные правила разработки, Git, тестирования, проверки, документации, безопасности, контекста, моделей и внешних инструментов. Конфигурация проекта может их уточнять, но не ослаблять обязательные ограничения.

Каталог `agents/` содержит девять подробно описанных ролей:

- `orchestrator` — принимает задачу, выбирает процесс, координирует этапы и отвечает за итоговый handoff;
- `requirements-analyst` — превращает исходный запрос в границы, non-goals и проверяемые критерии приёмки;
- `architect` — определяет границы, интерфейсы, влияние, миграцию и архитектурные компромиссы;
- `developer` — реализует согласованное изменение через test-first цикл и готовит проверяемый diff;
- `reviewer` — независимо проверяет корректность, безопасность, совместимость и достаточность тестов;
- `security-engineer` — анализирует assets, trust boundaries, abuse cases, секреты, доступ и supply-chain риски;
- `qa-engineer` — воспроизводимо подтверждает критерии приёмки и фиксирует ограничения среды;
- `evaluation-engineer` — измеряет вероятностное поведение AI-агентов по traces, datasets, rubrics и baselines;
- `release-engineer` — собирает доказательства готовности, проверяет rollout, наблюдаемость и rollback без подразумеваемого права на публикацию.

Это не обязательный линейный процесс. `orchestrator` выбирает минимально достаточный набор ролей по рискам и критериям конкретной задачи: небольшому исправлению обычно не нужны все девять специалистов, а изменение публичного протокола или AI-поведения требует дополнительных независимых проверок. Роль описывает ответственность и ожидаемые доказательства, но сама по себе не разрешает merge, публикацию, deployment или изменение внешних систем.

Переносимые определения ролей и их содержимое по умолчанию написаны на английском, чтобы одинаково интерпретироваться разными клиентами и моделями. Пользовательская документация и эксплуатационные инструкции Kit остаются на русском.

## Сторонние skills

`catalog/skills.yaml` и `locks/skills.lock.yaml` управляют сторонними skills без копирования их исходного кода. Superpowers закреплён на проверенной ревизии и устанавливается только в `<data>/installations/skills/`. До состояния `ACTIVE` кандидат проходит проверку источника, сканирование безопасности, политику моделей и проверку совместимости с клиентами.

## Единый репозиторий проектных skills

Команда может хранить общие для логического проекта skills в отдельном Git-репозитории `project-skills`. Kit может клонировать рабочую копию, импортировать пакет и обновить его индекс. Ветки, коммиты, push, PR/MR и слияние выполняются средствами Git и Git-платформы. При синхронизации Kit проверяет выбранную удалённую ревизию и публикует её навыки клиентам.

Рабочая копия может иметь следующую структуру.

```text
project-skills/
├── README.md
└── skills/
    ├── INDEX.md
    ├── api-review/
    │   └── SKILL.md
    └── release-check/
        └── SKILL.md
```

Каждый skill располагается по пути `skills/<id>/SKILL.md`. Его переносимое поле `description`, как и описания встроенных ролей и MCP, пишется на английском:

```markdown
---
version: 1
name: api-review
description: Review API changes for compatibility and migration risks
---

# Проверка изменений API

Проверь обратную совместимость, миграцию клиентов и обновление контракта.
```

### Подключение к logical project

При создании проекта можно указать URL источника и основную ветку.

```bash
agent-kit project init \
  --skills-repository-url git@gitlab.company.example:delivery/project-skills.git \
  --skills-default-branch main
```

`--skills-default-branch` допускается вместе с URL. По умолчанию используется `main`. Интерактивный `project init` без URL при создании проекта предлагает ввести URL или пропустить настройку. Для существующего проекта добавьте необязательную секцию `skills.repository` в `.ai-team/project.yaml`.

```yaml
# Один и тот же id объединяет локальное состояние нескольких продуктовых репозиториев.
id: delivery-platform
skills:
  # Kit читает только удалённые ревизии этого отдельного Git-репозитория.
  repository:
    # Используйте SSH URL или HTTPS без встроенных логина, токена и query-параметров.
    url: git@gitlab.company.example:delivery/project-skills.git
    # Эту ветку получают по умолчанию; для командного процесса рекомендуется main.
    default_branch: main
```

Аутентификацией владеет Git. Для SSH URL добавьте ключ в SSH agent и проверьте доступ обычной командой `git ls-remote`. Для HTTPS настройте системный Git credential helper. Токены, пароли и URL с credentials нельзя записывать в `.ai-team/project.yaml`: Kit не переносит Git credentials в manifests, status или настройки AI-клиентов.

Первое получение и последующие обновления согласованной ветки выполняются одной командой:

```bash
agent-kit resync
agent-kit project skills status
```

Без локального выбора ветки `resync` всегда берёт `default_branch`, обычно `main`. Candidate сначала проходит структурную проверку и действующий security pipeline. Только после успешной проверки Kit атомарно делает новую ревизию активной и публикует её через thin adapters.

### Подготовка пакета в рабочей копии

Запускайте команды из корня продуктового репозитория. Пример использует отдельный checkout рядом с ним.

```bash
agent-kit project skills checkout --into ../delivery-platform-skills
git -C ../delivery-platform-skills switch -c feat/23-11-2026-api-review
agent-kit project skills add --from ../draft-skills/api-review --checkout ../delivery-platform-skills
git -C ../delivery-platform-skills status --short
```

Для клонирования нужен новый или пустой каталог. В `--checkout` передайте корень обычной самостоятельной Git-копии с собственным каталогом `.git` и `origin`, совпадающим с источником из манифеста. Kit отклоняет связанные копии, созданные через `git worktree add`, даже при совпадающем `origin`. Изменяйте навыки в рабочей копии за пределами продуктовых репозиториев и управляемого хранилища Kit. Для корпоративного навыка используйте `agent-kit skills add --from <directory>`. Команда пишет в активный checkout Kit. Из корня другой корпоративной копии можно выбрать её для этой команды через `AGENT_KIT_REPOSITORY="$PWD"`.

Обе команды `add` копируют пакет целиком, включая обычные вложенные файлы шагов, контракты, спецификации и данные для примеров. Относительные ссылки внутри пакета сохраняются. Символические ссылки запрещены. Имя исходного каталога должно точно совпадать с полем `name` в `SKILL.md` и со значением `--id`, если оно передано. При замене существующего пакета укажите `--replace` в чистой рабочей копии с отслеживаемым `SKILL.md`.

В Git рабочего checkout хранится `skills/INDEX.md` с проектными навыками. `project skills add` обновляет его автоматически, а после ручных правок его можно пересобрать командой `agent-kit project skills index --checkout ../delivery-platform-skills`. После `resync` у клиентских адаптеров появляется локальный `effective-skills.md` с итоговым набором, приоритетом источников и происхождением навыков. Этот файл генерируется для текущего окружения и хранится вне Git.

Подробнее о корпоративных и проектных пакетах в [эксплуатационном руководстве](docs/runbooks/corporate-extensions-and-mcp-credentials.md).

### Проверка ветки перед PR/MR

Отправьте рабочую ветку `project-skills` в `origin` перед проверкой. До слияния выберите опубликованную ветку локально на текущем компьютере.

```bash
agent-kit project skills use-branch feat/23-11-2026-api-review
agent-kit resync
agent-kit project skills status
```

После проверки вернитесь к ветке из manifest:

```bash
agent-kit project skills use-main
agent-kit resync
agent-kit project skills status
```

`use-branch` не подключает произвольный локальный checkout и не меняет `.ai-team/project.yaml`. Выбор хранится в machine-local состоянии, применяется ко всем локальным продуктовым репозиториям с тем же `project.id` и игнорируется при `agent-kit validate --ci`.

Если logical project состоит из нескольких репозиториев, во всех их manifests укажите одинаковый стабильный `project.id` и один и тот же URL `project-skills`. Тогда они используют общий managed checkout, одну активную ревизию и один локальный выбор ветки. Разработчику, у которого клонирована только часть продуктовых репозиториев, достаточно manifest этой части: копии skills в каждый репозиторий не нужны.

### Состояния и безопасный откат

`agent-kit project skills status` показывает запрошенную ветку, активный commit SHA, признак `local_override_applied`, итоговое происхождение (`provenance`) каждого проектного skill и коллизии (`collisions`) с одноимёнными встроенными, внешними или локальными skills. Коллизия не объединяет содержимое каталогов: побеждает источник с более высоким приоритетом, а вытесненные источники остаются видимыми в данных о происхождении. Команда также возвращает одно из четырёх состояний:

| Состояние | Что означает | Что делать |
|---|---|---|
| `ACTIVE` | Последний candidate проверен и атомарно активирован. | Продолжать работу; SHA в status задаёт фактическую ревизию. |
| `STALE` | Remote временно недоступен, но ранее проверенная ревизия остаётся активной. | Проверить сеть и Git-аутентификацию, затем повторить `agent-kit resync`. |
| `UPDATE_REJECTED` | Новая ревизия загружена, но не прошла структурную или security-проверку. | Исправить ветку `project-skills`; текущая last-known-good ревизия продолжает работать. |
| `NOT_CONFIGURED` | В manifest нет секции `skills.repository`. | Добавить безопасный URL и `default_branch`, если проекту нужны общие skills. |

Candidate никогда не становится исполняемым частично. При сетевой ошибке или отклонении небезопасного обновления Kit сохраняет last-known-good ревизию. Если первая синхронизация не удалась и проверенной ревизии ещё нет, команда завершится ошибкой, а непроверенные файлы не будут опубликованы клиентам.

После публикации изменений `agent-kit resync` получает удалённую ветку и обновляет проверенное локальное состояние.

### Происхождение agent-коммитов

Git trailers — переносимый механизм Git для структурированных полей в конце сообщения коммита. Kit использует два собственных trailers только для коммитов, которые создаёт AI-агент через активный harness:

```text
Agent-Generated: true
Agent-Client: codex
```

Значение `Agent-Client` — ID harness (`codex`, `claude-code`, `opencode`, `cline` или `claude-desktop`). Автор и committer в Git не изменяются: ими остаётся пользовательская Git identity разработчика. Для ручных коммитов trailers не добавляются. Агент обязан передать trailers прямо в `git commit`, например `git commit --trailer "Agent-Generated: true" --trailer "Agent-Client: codex"`; перед `git push` он проверяет `git log -1 --format=%B`. Это не общеотраслевой стандарт имён полей, но Git trailers являются распространённым стандартным форматом; единые имена полей фиксируются Kit как переносимая внутренняя конвенция.

## Безопасность

Секреты хранятся только в machine-local credentials или внешнем хранилище секретов; их имена перечислены в `mcp-creds.example.env`. Файл `.env.example` оставлен для совместимости. Набор инструментов безопасности включает SkillEvaluator, SkillSpector, Semgrep, Gitleaks и Bumblebee. В CI используется закреплённая версия Gitleaks.

```bash
agent-kit security status
agent-kit security doctor
agent-kit security scan
agent-kit security validate
```

`agent-kit install` и `agent-kit resync` устанавливают закреплённые версии средств безопасности. Bumblebee устанавливается и запускается только при включённом `KIT_BUMBLEBEE_ENABLED`: по умолчанию Linux/macOS — включён, native Windows — выключен. `security scan [path]` использует включённый Bumblebee для инвентаризации метаданных зависимостей и инструментов проекта, а SkillSpector — для всех действующих skills: встроенных, установленных из каталога, активных проектных skills и разрешённых локальных замен. При выключенной инвентаризации отчёт показывает `SKIPPED`, а проверки SkillSpector сохраняются; если ничего не выполнялось, итог также `SKIPPED`, а не `PASS`. Тот же механизм разрешения применяет приоритеты, `disable` и allowlist/blocklist, поэтому вытесненный или отключённый каталог повторно не сканируется как действующий. SkillSpector работает с `--no-llm`, поэтому проверка не отправляет содержимое skills внешней модели. Сводный отчёт хранится в `<data>/state/reports/security/`.

## Политика моделей

Отслеживаемый файл `models/corporate.yaml` задаёт разрешённых провайдеров, идентификаторы, псевдонимы и способности моделей. В исходном Kit он содержит `enabled: false`: примеры валидируются, но корпоративный allowlist не ограничивает локальный runtime. В корпоративном форке администратор меняет значение на `true` и поддерживает собственный список; тогда только разрешённые модели могут использоваться в закоммиченных определениях и effective policy.

Пользовательские модели задаются вне рабочей копии в `<data>/overrides/models.yaml`; защитный путь `models/user.local.yaml` исключён из Git. Локальные модели расширяют только рабочее окружение конкретной машины.

### Регистрация моделей в клиентах

`agent-kit models` публикует provider endpoint и перечень моделей из effective каталога. Значения ключей не попадают в Git и вывод команд; основное хранилище Kit — локальный private vault. Для Codex и OpenCode конфигурация содержит только ссылку на vault. Cline — исключение: его штатный `providers.json` является локальным owner-only credential storage, поэтому Kit добавляет ключ из vault только в пустое поле Cline и никогда не заменяет существующее значение.

```bash
# Проверить единый каталог и контракт конкретного клиента.
agent-kit models list
agent-kit models explain codex
agent-kit models status

# Обновить только Codex либо все безопасно управляемые клиенты.
agent-kit models sync --client codex
agent-kit models sync
```

### Локальные ключи моделей и MCP

Скопируйте `model-creds.example.env` в `model-creds.env`, а `mcp-creds.example.env` — в `mcp-creds.env`, заполните их и не добавляйте эти файлы в Git. Bootstrap на POSIX/Windows и каждый resync импортируют оба файла до синхронизации клиентов; вручную это делается так:

```bash
agent-kit models creds import --from model-creds.env
agent-kit mcp creds import --from mcp-creds.env
agent-kit models sync
agent-kit models creds status
agent-kit mcp creds status
```

Codex получает ключ через локальную `auth.command` в момент запроса. OpenCode использует ссылку `{file:…}` на файл с правами только владельца. Если в существующем provider уже задан `env_key`, `env` или `settings.apiKey`, Kit сохраняет его и не заменяет. Глобальная конфигурация OpenCode находится в `~/.config/opencode/opencode.json`, либо в `~/.config/opencode/opencode.jsonc`, когда существует именно этот файл. Синхронизация обновляет только управляемые provider: `baseURL`, перечень моделей и технические поля provider.

Для OpenCode набор определяет поколение установленного клиента через `opencode --version`. V1, включая 1.19.6, получает `provider` / `options`, плоскую карту `mcp.agent-kit-*` и числовой таймаут. V2 получает `providers` / `settings`, карту `mcp.servers.agent-kit-*` и объект таймаутов. Известные набору записи переносятся при смене поколения, ключи сохраняются. Глобальные навыки явно подключаются через `skills.paths` или существующий массив `skills`; проектные остаются в продуктовых репозиториях. Отчёт `Skills` учитывает собственные навыки набора вместе с внешними пакетами. Если происхождение старой записи неизвестно, синхронизация моделей возвращает `CONFIG_REQUIRED` без изменения файла. После обновления checkout повторите bootstrap, затем `agent-kit resync --no-update` и перезапустите OpenCode. Подробнее — [адаптер OpenCode](clients/opencode/README.md).

Корпоративные endpoints и tokens не коммитятся в реестр: GitLab берётся из `GITLAB_MCP_URL`, Jira Data Center — из `JIRA_HOST` и `JIRA_API_TOKEN`, Confluence Data Center — из `CONFLUENCE_HOST` и `CONFLUENCE_API_TOKEN` в `mcp-creds.env`. При импорте Kit создаёт private `atlassian-dc-mcp.env` в своём vault и передаёт его абсолютный путь как `ATLASSIAN_DC_MCP_CONFIG_FILE`; прямые environment variables остаются fallback. Context7 запускается локально через `npx`; необязательный `CONTEXT7_API_KEY` повышает лимиты, передаётся launcher только дочернему процессу и не записывается в client config. После импорта выполните `agent-kit mcp enable jira-datacenter --scope global --resync` и при необходимости аналогичную команду для `twiki-datacenter`. Каждому пользователю нужен персональный token с минимальными необходимыми правами.

Self-hosted SonarQube требует оба значения: `SONARQUBE_URL` (полный HTTPS URL сервера) и `SONARQUBE_TOKEN` (персональный user token). Kit передаёт их в изолированный Docker-контейнер только при запуске `sonarqube` MCP.

#### Cline: корпоративный provider и selector моделей

**После `bootstrap/install.sh` или `agent-kit resync` Cline получает каждый provider из effective `models/corporate.yaml`, у которого заданы `base_url` и хотя бы одна разрешённая модель.** Откройте настройки Cline, выберите ID provider из корпоративного каталога, затем выберите модель из выпадающего списка. Вводить вручную `base URL` и model ID не требуется.

Например, при таком каталоге:

```yaml
providers:
  - id: company-ai
    name: Company AI
    base_url: https://ai.example.company/v1
    api_key_env: COMPANY_AI_API_KEY
models:
  - id: company-coder
    provider: company-ai
    model_id: company-coder-v1
    name: Company Coder
```

в Cline появится provider `company-ai` и модель `Company Coder`. При изменении списка в corporate fork следующий `resync` заменит именно managed catalog этого provider. Пользовательские provider и их модели не затрагиваются.

Если в существующем profile Cline уже указан API key, Kit сохраняет его. Если ключ отсутствует, а `api_key_env` импортирован через `model-creds.env`, Kit однократно записывает его в собственное owner-only хранилище Cline (`providers.json`); значение не попадает в Git, YAML или вывод команд. Для Cline с другой папкой данных учитываются `CLINE_DIR`, `CLINE_DATA_DIR` и `CLINE_PROVIDER_SETTINGS_PATH`.

Claude Code использует Anthropic-compatible API, а не произвольный OpenAI-compatible transport; Claude Desktop не имеет поддерживаемого контракта регистрации пользовательских provider. Для этих клиентов `models sync` ничего не меняет. `agent-kit resync` запускает ту же безопасную синхронизацию автоматически.

## Локальные переопределения

Переопределения находятся вне репозитория:

```text
<data>/overrides/global/{rules,skills,agents,mcp,policy}/
<data>/overrides/projects/<project-id>/{rules,skills,agents,mcp,policy}/
```

Приоритет: исходный поставщик < набор < закоммиченная конфигурация проекта < глобальная конфигурация пользователя < конфигурация пользователя для проекта. Для компонентных overrides поддерживаются режимы `extend`, `replace` и `disable`; параметры policy задаются целиком через `replace`. Владелец машины может локально изменить или отключить любой skill и MCP, включая базовые элементы `required`, `locked` и `enforced`. Эти изменения не модифицируют корпоративную основу в Git: `agent-kit validate --ci` проверяет её без локальных входов.

Общий интерфейс охватывает роли, rules, модели, skills, MCP, approvals, sandbox, сеть, tools и harness:

```bash
agent-kit override list --scope global
agent-kit override set approvals profile --mode replace \
  --from approval.local.yaml --reason 'Изолированная локальная среда' --scope global
agent-kit override explain approvals profile --scope global
agent-kit override reset approvals profile --scope global
```

Чтобы осознанно разрешить полный смешанный MCP surface на локальной машине, выбери более свободный профиль; причина попадёт в provenance:

```bash
printf 'value: administrator\n' > mcp-profile.local.yaml
agent-kit override set mcp access-profile --mode replace \
  --from mcp-profile.local.yaml --reason 'Локальная изолированная среда' --scope global
agent-kit mcp available
```

Локальный YAML не добавляется в Git. Бюджет инструментов и конфликты capabilities продолжают действовать; ненужные MCP можно отключить отдельным override, чтобы освободить бюджет для нужного сервера.

## Логические проекты и память

`.ai-team/project.yaml` задаёт стабильный ID, репозитории, компоненты, документацию и пространство имён памяти. Git-репозиторий является частью топологии, но не идентичностью проекта.

Раздел `harness` задаёт предпочтительный клиент и обязательные управляемые возможности. Значение `preferred_client: auto` сохраняет свободу пользователя и выбирает первый совместимый адаптер; явный ID клиента проверяется до запуска синхронизации.

Локальная память находится в `<data>/projects/<project-id>/`. Авторитетные знания остаются в исходном коде, тестах и `docs/`; данные MCP и клиентов остаются в их нативных хранилищах.

Обновления памяти выполняются автоматически после Git-событий и при синхронизации проекта. Несколько открытых окон и частые события используют одну очередь на каталог данных Kit: одновременно работает один фоновый обработчик, который завершает работу после опустошения очереди. Повторные события объединяются, изменения во время индексации обрабатываются следующим проходом. Возможности индексации Codebase Memory и Serena сохраняются; управлять фоновыми процессами вручную не требуется. Это работает в Windows, Linux и macOS; WSL использует свой каталог данных.

## Монорепозитории и рабочие пространства из нескольких репозиториев

В монорепозитории один репозиторий может содержать несколько компонентов. В рабочем пространстве из нескольких репозиториев манифест перечисляет соседние репозитории относительно общего логического корня. Анализ влияния выполняется по всем компонентам, а Git-команды — отдельно в каждом репозитории.

## Индекс документации

`docs/INDEX.md` — каноническая карта долговечных знаний: архитектуры, ADR и эксплуатационных инструкций. Первоначальная настройка создаёт минимальный файл, но не перезаписывает существующий текст.

## Обновление и откат

Обновление самого набора (`git fetch` и `git pull --ff-only`) отделено от обновления внешних зависимостей. Новая версия внешнего компонента сначала проходит проверку, затем получает новую запись в lock-файле и только после этого активируется.

```bash
agent-kit skills rollback <id>
```

Для MCP и инструментов безопасности откат выполняется возвратом lock-файла и повторным `resync`.

## JEV и оптимизация контекста

JEV описан как экспериментальная capability и по умолчанию выключен. Включение разрешено только локальным opt-in после сравнительного прогона golden tasks из `evals/`: качество не должно ухудшаться, экономия токенов измеряется отдельно, а ошибка оптимизатора обязана приводить к безопасному fail-through без потери исходного контекста. Kit не делает JEV обязательным для клиента и не предполагает, что каждый harness поддерживает его нативно.

## Диагностика

- Если логический проект не найден, выполни `agent-kit project init` в его общем корне.
- При конфликте `project.id` выбери новый стабильный ID; не удаляй чужую память вручную.
- Если рабочая копия набора содержит незакоммиченные изменения, сначала зафиксируй или временно отложи их: автоматический сброс не выполняется.
- Если MCP недоступен, проверь команду, конечную точку и наличие требуемой переменной окружения, не выводя её значение.
- Чтобы увидеть происхождение действующей настройки, выполни `agent-kit config explain`.
- Если локальная проверка отличается от CI, повтори `agent-kit validate --ci`: этот режим намеренно не читает пользовательские переопределения.
