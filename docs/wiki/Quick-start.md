# Быстрый старт

Для полного отключения интеграции с клиентами выполните `agent-kit disable` либо `python bootstrap/agent_kit.py disable` из checkout. Kit восстанавливает сохранённые клиентские файлы, снимает свои MCP, модели и публикации skills. Затем перезапустите открытые клиенты. `agent-kit enable` подключает установленный набор снова. Пока Kit выключен, bootstrap, `resync` и синхронизация моделей не включают клиентские интеграции автоматически. Для прежних установок без baseline доступна очистка распознаваемых настроек; ранее перезаписанные значения могут быть невосстановимы. Подробнее — [восстановление клиентов](Troubleshooting#отключение-kit-и-восстановление-клиентов).

На Windows с ограниченным запуском сценариев откройте `cmd` в корне полного checkout и установите набор командой `bootstrap\install.bat`. Этот вариант запускает Python напрямую, без PowerShell и изменения политики безопасности. Зависимости и заполнение локальных env-файлов остаются такими же, как при обычной установке. Подробнее — [установка](Install).

Если короткая команда относится к старой установленной копии, используйте `python bootstrap/agent_kit.py resync --no-update` из актуального checkout; в macOS/Linux — `python3`. Все bootstrap-варианты и обёртки resync уже используют этот способ запуска после установки зависимостей. Старое сообщение об остановке на установке сканеров и проверка выбора пакета разобраны в [устранении неполадок](Troubleshooting).

Если сканер, внешний skill или MCP не установился, bootstrap и `resync` продолжат настройку доступной части с предупреждениями. Ошибки регистрации в клиентах также не останавливают Kit. Без проверенных сканеров обновление внешних skills и project-skills откладывается; ранее проверенные версии сохраняются. Проверки имён файлов и staged regex продолжаются. Причину покажет `python bootstrap/agent_kit.py security status`; после исправления источников повторите `python bootstrap/agent_kit.py resync --no-update`. `validate --ci` тоже допускает отсутствие Gitleaks и явно сообщает `OK с ограничениями`. Для обязательного сканирования в pipeline используйте `validate --ci --require-gitleaks`; `security scan` и `doctor` сохраняют строгий диагностический результат.

Подготовка сканеров автоматическая: используется доступный Python 3.12–3.13 либо один раз загружается 3.13 через uv; Gitleaks получает готовый архив своей платформы с SHA-256 по lock. За корпоративным VPN задайте адреса зеркал один раз в `catalog/corporate/security-sources.yaml` своего fork — остальные устройства подхватят их при bootstrap и resync. Подробнее — [настройки источников](Kit-settings).

После установки проверьте локальную среду:

```bash
agent-kit resync --no-update
agent-kit validate --ci
agent-kit doctor
agent-kit help
```

Откройте новый чат клиента, чтобы он получил опубликованное содержимое правил, ролей и соглашений. Для проверки действующих требований из текущей рабочей папки выполните `agent-kit instructions --section rules`. Полный документ возвращает `agent-kit instructions`; проектные дополнения остаются в своей области. В Desktop документ нужно добавить в инструкции проекта вручную. Подробнее — [доставка инструкций](Client-instructions).

В корне продуктового репозитория при необходимости создайте logical project:

```bash
agent-kit project init
agent-kit project status .
agent-kit config explain .
```

Начните задачу через Jira URL или task ID:

```bash
agent task create https://jira.company.example/browse/TASK-123
```

Если Jira недоступна, используйте ID напрямую. Проверьте статус workspace и write set до записи:

```bash
agent-kit task status TASK-123
```

После изменений выполните относящиеся к проекту проверки и:

```bash
agent-kit validate
agent-kit doctor
```

После интеграции завершите workspace и освободите lease. Если создавали managed worktree, до task gc удалите его командой git worktree remove.

```bash
agent-kit task complete <project-id> TASK-123
agent-kit task release <project-id> TASK-123
```

См. подробнее: [задачи](Tasks), [logical projects](Projects), [CLI](CLI).
