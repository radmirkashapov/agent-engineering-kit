# Настройки через kit-settings.env

Для обычной настройки Kit команды переопределения не обязательны. В checkout Kit скопируйте `kit-settings.example.env` в `kit-settings.env`, раскомментируйте нужные строки и выполните `agent-kit resync --no-update`. При bootstrap заполненный файл запускает ту же синхронизацию автоматически на Linux/macOS и Windows.

```dotenv
# Модель выбирается в клиенте; корпоративный каталог остаётся доступным.
KIT_MODEL_ENFORCEMENT=false
# Индексы обновляются автоматически при init и Git-событиях.
KIT_MEMORY_AUTO_UPDATE=true
# Использовать только выбранные skills и роли.
KIT_SKILLS_ALLOW=code-review,verification
KIT_AGENTS_ALLOW=developer,reviewer
# Явно выбрать MCP; credentials задаются в mcp-creds.env, не здесь.
KIT_MCP_ALLOW=codebase-memory,serena,context7
```

Файл перечитывается при каждом обращении к effective-настройкам. После редактирования запустите resync для обновления конфигураций клиентов; уже открытая сессия может потребовать перезапуска. Фонового наблюдателя за файлом нет.

## Расположение и приоритет

Сначала применяются обычные настройки и YAML-overrides. Затем читаются, по возрастанию приоритета:

1. `<checkout-kit>/kit-settings.env` — удобно заполнить до bootstrap.
2. `<data>/kit-settings.env` — персональные настройки независимо от checkout.
3. `<data>/overrides/projects/<project-id>/kit-settings.env` — настройки текущего logical project.

`<data>` — `~/.local/share/agent-engineering-kit` на Linux/macOS по умолчанию, `%LOCALAPPDATA%/agent-engineering-kit` на Windows. `AGENT_KIT_DATA_HOME` может изменить его.

Никакие файлы не копируются в YAML-overrides. Удаление строки возвращает предыдущее значение; удаление всего файла убирает его слой. При задании ALLOW или BLOCK для одного типа в более позднем файле заменяется вся пара списков этого типа. Общие сведения об итоговой конфигурации доступны через `agent-kit config explain --help` и JSON-формат config explain.

## Допустимые значения

Boolean-параметры — только `true`/`false`. Списки ID разделяются запятыми. Поддерживаются пары `KIT_SKILLS_ALLOW/BLOCK`, `KIT_AGENTS_ALLOW/BLOCK`, `KIT_RULES_ALLOW/BLOCK`, `KIT_CONVENTIONS_ALLOW/BLOCK`, `KIT_MCP_ALLOW/BLOCK`.

Пустой ALLOW означает отсутствие фильтра; `BLOCK=*` отключает все элементы данного типа. `ALLOW=*` разрешает все, кроме BLOCK. Один ID в обоих списках — ошибка. Неизвестные ключи, повторные ключи и некорректные значения останавливают применение настроек. Используйте полные строки-комментарии, начинающиеся с `#`; shell-подстановки и inline-комментарии не поддерживаются.

Env-списки заменяют решения allow/block из обычного ACL. Они не восстанавливают удалённое определение после YAML override с mode: disable и не обходят требования установки MCP, credentials или технические границы сервера. Для замены содержимого skills, agents, rules, conventions и конфигураций MCP по-прежнему нужен YAML/Markdown override. Глобальный переключатель Kit остаётся `agent-kit disable/enable`.

## CI и секреты

`kit-settings.env` игнорируется Git; `kit-settings.example.env` версионируется. Не помещайте сюда токены, API keys и пароли: для них остаются `mcp-creds.env` и `model-creds.env`. Процессные env-переменные с именами `KIT_*` не используются: источником служат именно файлы. CI baseline продолжает проверяться без локальных настроек.
