# Устранение неполадок

## Политика безопасности запрещает install.ps1

Используйте `bootstrap\install.bat` из `cmd`, находясь в корне полного Git checkout. Установщик выполняет те же шаги через Python, не вызывает PowerShell и не изменяет его политику. Не нужен запуск с параметром обхода ограничений. На машине должны быть разрешены командная строка, Python и остальные необходимые инструменты. После установки выполняйте команды `agent-kit` напрямую; сценарии `.ps1` для синхронизации не обязательны. Подробнее — [установка](Install).

Начните с диагностики и объяснения effective-конфигурации:

```bash
agent-kit doctor
agent-kit config explain .
agent-kit project status .
agent-kit mcp status
agent-kit skills status
```

## Первая установка сообщает Managed Gitleaks не установлен

Gitleaks ставится Kit автоматически; для текущего `go-install` требуются Go и uv в `PATH`. В старых версиях resync strict validation ошибочно выполнялась до установки scanners, а native Windows resolver не учитывал `gitleaks.exe`. Обновите Kit и повторите bootstrap/resync. В исправленном порядке статические проверки выполняются до установки, затем запускается обязательный Gitleaks scan; отсутствие scanner или ошибка сканирования по-прежнему блокирует публикацию. Самостоятельная установка глобального Gitleaks не заменяет managed binary. Поиск `.exe` общий для управляемых security tools и MCP, включая имена с точками.

В нативной Windows Bumblebee по умолчанию выключен и не требует WSL2. Чтобы включить инвентаризацию, разработчик самостоятельно готовит основной дистрибутив WSL2 с Linux Go и задаёт `KIT_BUMBLEBEE_ENABLED=true`. При отсутствии подсистемы или Go ошибка будет явной; установка WSL автоматически не запускается. Отключение возвращает `DISABLED`/`SKIPPED` для Bumblebee, сохраняя остальные проверки.

Если ошибка PowerShell отображается как `РќРµ...`, используйте актуальные `.ps1`, сохранённые в UTF‑8 с BOM, либо сохраните свою копию в этой кодировке. Это проблема чтения исходника Windows PowerShell 5.1; она не является причиной ошибки Gitleaks. Требования перечислены в [быстром старте](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/README.md#что-установить-вручную).

## MCP сообщает AUTH_REQUIRED

Если Python-скрипту skill не хватает credentials, используйте `agent-kit skills creds status` и импортируйте `skills-creds.env` через `agent-kit skills creds import --from <file>`. Для именованного профиля одинаково укажите `--profile` при импорте и `profile=` в helper. Непустой env имеет приоритет перед файлом. При ошибке прав на POSIX требуются `0700` для `~/.agent-kit` и `0600` для `skills.env`/`skills.<profile>.env`. `ModuleNotFoundError: agent_engineering_kit` означает, что пакет Kit нужно установить в используемый Python/virtualenv. Подробнее — [credentials skills](https://github.com/radmirkashapov/agent-engineering-kit/blob/main/docs/runbooks/skill-credentials.md).

Для stdio проверьте `agent-kit mcp creds status`, импортируйте нужные значения через `agent-kit mcp creds import --from <env-file>` и перезапустите клиент. В smoke-проверке отсутствовали токены GitHub, Sentry и SonarQube; `SENTRY_HOST` необязателен. Для удалённого MCP завершите OAuth в том же клиенте и профиле, где запрашиваете инструмент. Очистка локального хранилища не удаляет OAuth-состояние клиента или Docker Desktop.

Для GitLab с обновлённым `read_api` scope выполните `agent-kit mcp oauth login gitlab`. Команда сначала обновляет managed MCP-конфигурации: для Codex сохраняет `scopes = ["mcp", "read_api"]`, для OpenCode — `oauth.scope = "mcp read_api"`; затем переавторизует доступные Codex и OpenCode. Это сохраняет запрошенный scope после перезапуска. `--client codex` или `--client opencode` выбирает один клиент. Если клиент не найден в `PATH` либо не имеет native OAuth CLI, завершите вход через его интерфейс. `agent-kit mcp creds clear --yes` не сбрасывает OAuth-состояние remote MCP.

`Context7` может показывать `AUTH_REQUIRED`, пока OAuth не пройден в нужном клиенте и профиле. Это состояние авторизации интеграции; оно само по себе не указывает на ошибку установки.

## Изменение не видно в клиенте

Проверьте effective source через agent-kit config explain, затем выполните подходящий agent-kit resync. Если менялся checkout Kit, запустите bootstrap из нужной копии и перезапустите долгоживущие клиенты. Для MCP проверьте capability contract и выбранный профиль; запрошенное разрешение не означает, что клиент его применил.

## Project status показывает отсутствующий repository

Сверьте manifest и локальные пути. В multi-repo проекте привяжите clone командой agent-kit project bind, затем проверьте project status и project reconcile. Не исключайте обязательный repository из анализа влияния.

## Task находится в WAITING

agent-kit task status показывает конкурирующий task и пересекающиеся пути. Не записывайте файлы, пока write set заблокирован. Разделите области или работайте по очереди; lease защищает только текущую машину.

## task complete вернула ошибку после завершения

В smoke-проверке для workspace без разрешённого logical project команда записала статус completed, затем вернула ошибку при последующем обновлении памяти. Сначала проверьте состояние через `agent-kit task status <TASK>`; если workspace уже завершён, выполните `agent-kit task release <project-id> <TASK>`. После удаления управляемых рабочих деревьев можно запустить `agent-kit task gc <project-id> <TASK>`. Подробность и точный пример — в [отчёте smoke-проверки](Smoke-test).

## Project skills не обновляются

Проверьте agent-kit project skills status, сетевую доступность и выбранную ветку. При сбое сети продолжайте с ранее активной ревизией; candidate без успешной проверки не активируйте. Сверяйте доступные команды через agent-kit help project skills.

## Индексы памяти устарели или неполны

После внешних изменений исходников запустите `agent-kit project memory-refresh`. Если команда завершилась с кодом 0 и статусом `SKIPPED` для Codebase Memory или Serena, индексация не выполнялась: проверьте, включены ли MCP и доступны ли их исполняемые файлы. Убедитесь, что нужные репозитории привязаны. Отчёт индексации находится в локальной памяти, он не входит в Git.

## Security scan завершился ошибкой

Статус `FAIL` из-за findings во внешних skills требует ручного разбора; он не означает, что установка Kit сломана. Проверьте сводку [smoke-проверки](Smoke-test), просмотрите findings и при необходимости настройте ключи semantic analyzers. Не трактуйте такой результат как чистый и не копируйте секреты в диагностику.

При передаче проблемы приложите команду и версию Kit, статус и безопасный фрагмент вывода. Удалите лишние абсолютные пути и данные.

## Docker выключен: установка SonarQube отложена

Начиная с 0.38.3 недоступный Docker daemon при установке контейнерного MCP даёт WARNING, а не останавливает resync. Doctor показывает RUNTIME_UNAVAILABLE с указанием запустить Docker. После запуска Docker выполните `agent-kit resync --no-update`, затем `agent-kit doctor`. Уже запущенный клиент может потребовать переподключения MCP.

Если Docker доступен, но закреплённый образ не загружается, ошибка установки сохраняется: проверьте доступ к registry, proxy, авторизацию Docker и доступность указанного digest. Предупреждение о выключенном Docker не означает, что MCP работает.

Падение doctor с `UnboundLocalError: local variable 'json' referenced before assignment` также исправлено в 0.38.3. Обновите checkout Kit и переустановите CLI через bootstrap своей платформы. Один `resync --no-update` не обновляет установленный Python-код.
