# Credentials для Python-скриптов skills

Скрипт skill получает переменную из собственного environment или общего файла текущего пользователя `~/.agent-kit/skills.env`. Клиент может запускать обычный `python scripts/example.py`: `agent-kit skills exec`, launcher и специальная интеграция клиента не требуются.

В Windows основной путь — `%USERPROFILE%\.agent-kit\skills.env`, например `C:\Users\alice\.agent-kit\skills.env`. Для профиля `work` — `%USERPROFILE%\.agent-kit\skills.work.env`. Helper использует `Path.home()` текущего Python-процесса; WSL использует свой Linux home, а не Windows-профиль.

## Настройка

```bash
cp skills-creds.example.env skills-creds.env
# Заполните значения в локальном файле.
agent-kit skills creds import --from ./skills-creds.env
agent-kit skills creds status
```

Импорт атомарно заменяет выбранный профиль целиком. Включайте все значения, которые должны в нём остаться. Файл импорта остаётся у пользователя; храните его приватно и не добавляйте в Git. Импорт принимает произвольные корректные имена, даже если skill не зарегистрирован в Kit.

Bootstrap и каждый `resync` также импортируют `skills-creds.env` и `skills-creds.<profile>.env` из канонического checkout Kit. После редактирования этих sources достаточно `agent-kit resync --no-update`. Отсутствующий source сохраняет текущий профиль. Подробности и приоритет остальных env-файлов — в [руководстве синхронизации](repository-env-sync.md).

Формат — строгие строки `NAME=VALUE`, пустые строки и комментарии с `#`. Кавычки не снимаются: пишите значение без обрамления кавычками. `export`, подстановки `${...}`, `$()`, backticks, повторные имена и некорректный синтаксис отклоняются. Символ `=` внутри значения сохраняется. Пустое значение означает отсутствие credentials. Файл никогда не выполняется как shell-код.

На POSIX импорт создаёт файл `0600` и каталог `0700`. Helper отказывается читать файл с доступом для других пользователей или публичный каталог, symlink/reparse point и нештатные типы файлов. Используются общие private-file операции Kit; Windows получает существующую реализацию защищённой записи ACL, но native Windows smoke этого нового workflow пока не выполнялся.

Хранилище не зависит от `AGENT_KIT_DATA_HOME`, текущего проекта или каталога запуска клиента. Это plaintext-файл с ограниченными OS-правами. Любой процесс с доступом под тем же пользователем ОС может прочитать все значения; декларации skill не являются разграничением доступа.

## Использование в Python

При установленном в окружении скрипта Python-пакете `agent-engineering-kit`:

```python
from agent_engineering_kit import skill_credentials as credentials

token = credentials.get("GITLAB_TOKEN")
optional_key = credentials.get("EXTRA_API_KEY", required=False)
```

Helper сначала возвращает непустое значение из `os.environ`, затем из файла. Пустой env не блокирует значение из файла. Отсутствующий обязательный ключ вызывает `AgentKitError` только с именем переменной. `required=False` возвращает `None` или переданный второй аргумент/default. Значения не записываются в `os.environ`, поэтому другие запускаемые команды не получают их автоматически.

Значения не кэшируются: следующий вызов видит завершившийся атомарный импорт. Несколько последовательных вызовов могут попасть по разные стороны ротации; для согласованного чтения нескольких file-only значений можно один раз вызвать `Credentials().load()` и использовать полученный словарь локально.

Наличие CLI в `PATH` не означает, что модуль установлен в каждом virtualenv. Установите пакет в Python-окружение скрипта или самостоятельно прочитайте тот же документированный файл. Для ручного reader используйте строгий parser данных, проверяйте права и типы файлов и выбирайте только нужные ключи. Полная совместимость формата означает literal values: обычный dotenv parser с expansion может обрабатывать файл иначе.

Не печатайте токен, заголовки авторизации или весь словарь. Передавайте токен HTTP-библиотеке внутри процесса, а не в argv `curl`. При прямом запуске Kit не перехватывает stdout/stderr и не маскирует ошибки стороннего скрипта; за безопасную диагностику отвечает его автор.

## Требования в шапке

```yaml
requires:
  model_capabilities: [reasoning, tool_use]
  credentials:
    GITLAB_TOKEN:
      description: GitLab REST API access for this skill.
      required: true
    EXTRA_API_KEY:
      description: Optional secondary API.
      required: false
```

`requires.credentials` необязателен. Имена соответствуют `[A-Za-z_][A-Za-z0-9_]*`, каждое требование содержит `description` и boolean `required`. Старые skills остаются валидными. Шапка используется для schema validation, списка потребителей в status и генерации шаблона; автоматической выдачи или блокировки запуска skill нет.

```bash
agent-kit skills creds template
# Для сохранения шаблона допустимо перенаправить вывод в локальный env-файл.
```

Template перечисляет только имена из effective включённых skills текущего logical project и глобальных источников. Status объединяет эти требования с именами в выбранном файле и выводит `SET`, `MISSING`, `OPTIONAL`, источник `ENV`/`FILE` и потребителей. Импортированные имена без декларации также видны. Произвольные остальные env-переменные процесса не перечисляются. Значения не выводятся. Отсутствие credentials не отключает публикацию skill и не блокирует `resync`.

## Несколько аккаунтов

```bash
agent-kit skills creds import --profile work --from ./skills-creds.work.env
agent-kit skills creds status --profile work
```

Профиль `default` хранится в `~/.agent-kit/skills.env`; профиль `work` — в `~/.agent-kit/skills.work.env`. Имена профилей: строчная латинская буква, затем буквы, цифры, `_` или `-`, всего до 64 символов. Пути в качестве профилей не принимаются.

```python
token = credentials.get("GITLAB_TOKEN", profile="work")
# Или явно выбранный reader для нескольких запросов:
work = credentials.Credentials(profile="work")
token = work.get("GITLAB_TOKEN")
```

Профиль выбирается явно автором/настройкой скрипта и не угадывается по URL или cwd. Отсутствующий профиль не подхватывает `default`. Environment имеет приоритет и для именованных профилей: если нужны одновременно два аккаунта, используйте отдельные имена переменных или явно читайте соответствующий файл через `Credentials(profile=...).load()`.

## Удаление и ротация

```bash
agent-kit skills creds clear --profile work --yes
```

Удаляется только выбранный файл, восстановление — повторным импортом. Другие профили, model/MCP credentials и OAuth не меняются. Ротация выполняется явным импортом либо изменением source в checkout и `resync`; уже прочитанное значение остаётся в памяти скрипта. Clear удаляет локальное значение, но не отзывает токен у провайдера и не удаляет копии импорт-файла. Если source остался в checkout, следующий bootstrap/resync снова импортирует его.
