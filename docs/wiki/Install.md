# Установка на macOS, Linux и Windows

Устанавливайте Kit из полного Git checkout. ZIP-архив не содержит Git metadata, нужных для обновления и проверки ревизии.

Перед установкой вручную подготовьте `Python 3.10+` с `pip`, `Git`, `uv`, `Node.js LTS` с `npm/npx`. Go нужен только включённому Bumblebee; готовый Gitleaks его не требует. Контейнерная среда нужна для выбранных серверов, работающих в контейнерах. Проверьте доступность команд в новой сессии терминала. Закреплённые версии средств безопасности набор устанавливает самостоятельно в управляемое локальное хранилище; глобальная установка сканера его не заменяет. Совместимый Python 3.12–3.13 выбирается из установленных либо автоматически готовится через uv. За корпоративным VPN общие адреса зеркал задаются в `catalog/corporate/security-sources.yaml` своего fork. Команды проверки и ссылки на установку — в [быстром старте](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/README.md#что-установить-вручную).

В нативной Windows инвентаризация через `Bumblebee` по умолчанию выключена. Поэтому устанавливать дополнительную Linux-подсистему для обычной работы не требуется. Остальные сканеры продолжают проверять навыки и секреты, а диагностика явно сообщает об отключённой инвентаризации. При желании разработчик самостоятельно устанавливает `WSL2` и язык `Go` внутри основного дистрибутива, затем включает `KIT_BUMBLEBEE_ENABLED=true` в локальных настройках. Набор запускает инвентаризацию через уже подготовленную подсистему, но не устанавливает её автоматически. Подробнее — [переключатели](Kit-settings).

## Установка

```bash
git clone <repository-url> agent-engineering-kit
cd agent-engineering-kit
./bootstrap/install.sh
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor
```

Bootstrap устанавливает Python CLI и записывает абсолютный путь checkout в <data>/state/repository-path. Каталог данных по умолчанию — $XDG_DATA_HOME/agent-engineering-kit либо ~/.local/share/agent-engineering-kit. AGENT_KIT_DATA_HOME задаёт другой data home, а AGENT_KIT_REPOSITORY временно указывает иной checkout и имеет приоритет над сохранённым путём.

## Windows без PowerShell

Если политика безопасности запрещает сценарии `.ps1`, откройте `cmd` в корне полного checkout и выполните:

```bat
bootstrap\install.bat
python -m agent_engineering_kit.cli resync --no-update
python -m agent_engineering_kit.cli validate --ci
python -m agent_engineering_kit.cli doctor
```

Перед первой установкой заполните локальные env-файлы по [быстрому старту](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/README.md#быстрый-старт). Повторно копировать шаблоны поверх заполненных файлов не требуется. BAT-файл запускает стандартный Python-помощник, не обращается к PowerShell и не меняет ограничения системы. Требуются разрешённые командная строка и Python с модулем установки пакетов. Ошибка любого шага останавливает установку и возвращает её код вызывающей программе.

Поддерживаются пути с пробелами и кириллицей. Проверка полного Git checkout выполняется до установки пакета; прежний зарегистрированный путь сохраняется при сбое установки пакета. После успешной установки регистрируется именно выбранная копия набора, импортируются её env-файлы и синхронизируются модели. При наличии локального файла настроек выполняется также синхронизация клиентов. По умолчанию данные Windows находятся в `%LOCALAPPDATA%\agent-engineering-kit`; переопределение `AGENT_KIT_DATA_HOME` сохраняет приоритет. Запускать `.ps1` для дальнейшей работы не нужно: используйте команды набора напрямую.

Команды через `python -m agent_engineering_kit.cli` работают и тогда, когда короткое имя `agent-kit` отсутствует в `PATH`. Для короткого имени и автоматических стартовых команд клиентов добавьте в пользовательский `PATH` каталог Python Scripts, указанный установщиком, и перезапустите консоль и клиентов. При ошибке установки сканеров прочитайте `python -m agent_engineering_kit.cli security status --format json`; в нём сохраняется причина по каждому инструменту.

Для полной синхронизации установите Git for Windows с компонентом Git Bash: он запускает закреплённый установщик Codebase Memory, поддерживающий Windows. Проверка контрольных сумм сохраняется. Linux-подсистема для этого не требуется; набор не использует системную команду Bash, которая могла бы запускать WSL. При отсутствии нужной оболочки синхронизация сообщает понятную ошибку вместо запуска PowerShell.

Bootstrap и каждый `resync` перечитывают `mcp-creds.env`, `model-creds.env`, `skills-creds.env`, `skills-creds.<profile>.env` и `kit-settings.env` из checkout Kit. После редактирования выполните `agent-kit resync --no-update`; ручной импорт больше не обязателен. Отсутствующий source сохраняет vault, присутствующий заменяет его целиком. `.env` — только legacy MCP fallback при отсутствии `mcp-creds.env`, примеры пропускаются. Полный контракт — в [руководстве](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/docs/runbooks/repository-env-sync.md).

Для разработки самого Kit создайте виртуальное окружение:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
```

## Corporate fork в GitLab

Источник обновления самого Kit задайте один раз в корпоративном fork, в `catalog/corporate/kit-update.yaml`:

```yaml
# Общий источник обновления Kit для устройств организации.
version: 1
url: https://git.company.example/platform/agent-engineering-kit.git
branch: main
```

Заполненные `url` и `branch` имеют приоритет над локальным Git upstream; их нужно задать вместе. Поддерживаются URL Git по HTTPS/SSH и SSH-адрес вида `git@git.company.example:platform/agent-engineering-kit.git`. Аутентификация настраивается через Git credential manager или SSH. Пароли, HTTP userinfo, query и fragment в URL не допускаются. Коммитите настройку через корпоративный MR вместе с остальной конфигурацией fork.

При `resync` выполняется явный `git pull --ff-only --no-rebase` из заданного источника. Локальные remote и upstream не переписываются; исходный GitHub не запрашивается отдельно. Если оба поля `null` либо файла нет, источником служит upstream текущей deployment-ветки. Неизвестные поля, неполная настройка или неверная ветка дают ошибку до сетевого обновления. Проверка входит в `validate --ci`. Грязный checkout, detached HEAD и расходящаяся история не обновляются автоматически; для закреплённой ревизии используйте `resync --no-update`.

Настройка общая для Windows, Linux и macOS; дополнительных параметров клиента не требуется.

Создайте корпоративную копию исходного GitHub-репозитория в GitLab и ведите корпоративные правила как проверенные изменения через PR/MR. Для установки клонируйте именно внутренний URL:

```bash
git clone <gitlab-corporate-url> agent-engineering-kit
cd agent-engineering-kit
./bootstrap/install.sh
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor
```

Bootstrap использует manifests из checkout, откуда запущен. Чтобы сменить рабочую копию, клонируйте новую и запустите bootstrap из неё; старую не удаляйте до успешных validate --ci и doctor. Для временного испытания задайте AGENT_KIT_REPOSITORY, затем снимите переменную.

Обновления исходного GitHub в корпоративный fork проводите отдельным PR/MR: проверьте remote и diff, интегрируйте в корпоративную основную ветку, запустите CI и повторно запустите bootstrap на машине, если сменился checkout. Полная последовательность описана в [корпоративном runbook](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/docs/runbooks/install-from-gitlab-fork.md).

## Первый запуск

```bash
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor
agent-kit help
```

resync приводит локальные установки, MCP и адаптеры к желаемому состоянию. Он публикует полный текст включённых правил, ролей и соглашений в нативные инструкции поддерживаемых клиентов. После обновления откройте новый чат; команда `agent-kit instructions --section rules` показывает действующее содержимое для текущей папки. Для Desktop документ нужно добавить в инструкции проекта вручную. Подробнее — [доставка инструкций](Client-instructions). После переключения checkout перезапустите долгоживущие клиенты. Дополнительно: [быстрый старт](Quick-start) и раздел [установки в README](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/README.md#установка).
