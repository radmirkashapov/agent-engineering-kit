# Локальная конфигурация: новые команды

Для простых переключателей и списков можно редактировать [kit-settings.env](Kit-settings) вместо вызова команд. Файл перечитывается при синхронизации; команды остаются для диагностики и сложных overrides.

Эта страница описывает реализацию в ветке разработки; до её установки команды могут отсутствовать. Исторический аудит на странице Local-customization относится к baseline 4ca8be8.

## Выбор любой модели клиента

```bash
agent-kit models enforcement off --scope global --resync
agent-kit models enforcement status
agent-kit models enforcement on --scope global --resync
```

Для отдельного проекта используйте --scope project из его root. Проектное значение применяется после глобального. Каталог корпоративных providers продолжает синхронизироваться; ключи и подписки клиента не меняются. CI валидирует committed baseline. Сгенерированные копии skills и effective agents/rules освобождаются от model metadata, но сохраняют model_capabilities. Не закладывайте обязательный vendor в обычную прозу: структурированная политика должна оставаться единственным источником model restrictions.

## Выбор подмножества

```bash
agent-kit override select skills --allow code-review verification --scope global
agent-kit override select agents --allow developer reviewer --scope global
agent-kit override select rules --block models --scope global
agent-kit override select mcp --allow codebase-memory serena --scope global
agent-kit override select conventions --block git-workflow --scope project
agent-kit resync --no-update
```

ID соглашений узнавайте из фактического conventions/*.yaml; git-workflow в примере замените существующим ID. Allow пустой означает отсутствие фильтра; block исключает перечисленные ID. Списки global/project пересекаются: проект не разблокирует глобальное исключение. Каждая команда заменяет списки только одного типа в выбранном access.yaml. Для сброса фильтра повторите select без --allow/--block. Правила технического хранения секретов не являются пользовательской convention.

Conventions доступны через `agent-kit override set conventions <id> --mode extend|replace|disable --from <yaml> --reason <text> --scope global|project`. Передавайте value с description/requirements для изменения соглашения. Для disable достаточно пустого YAML-объекта. Reset выполняется через override reset conventions.

## Коллизии skills

```bash
agent-kit project skills status
agent-kit skills explain code-review
agent-kit skills prefer code-review --source project-skills --scope project
agent-kit resync --no-update
```

Допустимые источники: built-in, external-catalog, project-skills, local-override. При совпадении имён в нескольких внешних пакетах уточните `--catalog-id <id>`. Если выбранный источник исчезнет, публикация завершится ошибкой вместо молчаливой смены реализации. Для сброса всех локальных настроек skill используйте `agent-kit skills reset <id> --scope project`; для сброса только выбора источника удалите `<data>/overrides/<scope>/skill-sources/<id>.yaml`. Не путайте совпадение ID с конфликтом смысла: для навыков с разными именами нужны понятные описания условий запуска и ручное отключение противоречащих навыков.

## Проектная публикация

Полные runtime-копии находятся в `<data>/installations/clients/projects/<project-id>/skills`. В нативных каталогах продукта `.agents/skills` (Codex/OpenCode), `.claude/skills`, `.cline/skills` создаются namespaced загрузчики. Они запрашивают тело через `agent-kit skills read <id> --project-id <id>`. Команда проверяет ближайший project.yaml: из чужого root или независимого nested проекта выдача отклоняется. Такие сгенерированные ссылки не следует коммитить.

Это контроль маршрутизации Kit, а не файловая песочница: пользователь и инструменты клиента сохраняют доступ к локальной файловой системе. В унаследованном discovery клиента может быть видно название загрузчика родителя, но команда не выдаст его инструкции из другого logical project. Существующую сессию клиента после resync перезапустите.

Каталоги discovery сверены с документацией [OpenCode](https://opencode.ai/docs/skills/), [Claude Code](https://code.claude.com/docs/en/skills), [Cline](https://github.com/cline/cline/blob/main/docs/customization/skills.mdx) и [Codex](https://learn.chatgpt.com/docs/build-skills). Поддержка этих путей не доказывает успешное использование skill моделью: это проверяется отдельно в клиентской сессии.

## Автоматическая память

Init устанавливает post-commit/post-checkout/post-merge hooks, если соответствующий hook свободен или уже управляется Kit. Пользовательские hooks сохраняются. Resync повторяет проверку изменившегося проекта, поэтому работает как резервная точка запуска. Индексация выполняется фоновым Python-процессом, не отменяет commit при ошибке и сохраняет результат в `<data>/projects/<id>/state/memory-result-<root-hash>.json`.

В пределах одного каталога данных Kit одновременно выполняется только один фоновый обработчик для всех проектов. Владение передаётся дочернему процессу до его запуска: повторные события обновляют очередь, не создавая ожидающие Python-процессы. События одного проекта объединяются; изменения, поступившие во время индексации, остаются для следующего прохода. При пустой очереди процесс завершается. После прерывания незавершённое событие подхватывается при следующем запуске. Ошибка сохраняется без бесконечных повторов; следующая проверка или Git-событие позволяет повторить попытку. Codebase Memory и Serena продолжают индексировать все привязанные репозитории.

При проблеме проверьте этот результат и выполните `agent-kit project memory-refresh`. Отсутствующий MCP означает SKIPPED, а не построенный индекс. На машине должны быть доступны исполнительные файлы MCP и agent-kit в PATH Git hooks. Git for Windows запускает эти hooks через sh; для установки Windows доступны сценарий PowerShell и `bootstrap\install.bat` для командной строки без PowerShell.

## Автоматическая проверка при запуске

Обычный `resync` автоматически использует недавний успешный результат, если входы и опубликованное состояние не изменились. Пользователь и клиент продолжают вызывать прежнюю команду. Отдельно включать оптимизацию или управлять её состоянием не нужно. Проверка не запускает MCP и контейнеры: сравнивает локальные отпечатки, а для включённых Docker MCP проверяет наличие образа. Проверка обновлений checkout Kit сохраняется; `--no-update` по-прежнему управляет только обновлением checkout. Удалённая ветка project-skills проверяется и при повторном использовании состояния.

Проверяются исходники Kit, настройки и env-файлы, окружение, локальные overrides, описание и привязки проекта, клиентские файлы, установки и их состояние. Содержимое токенов в документ не записывается; сохранённое состояние размещается в private каталоге Kit. Изменения кода продукта отдельно проверяются для обновления памяти, без повторной установки всего набора.

Результат используется не дольше пяти минут и только без предупреждений. Изменение входов, повреждённое состояние, неполная установка с предупреждениями или недоступная удалённая проверка возвращают обычную полную синхронизацию. Проверки новых и изменённых skills и security pipeline сохраняются; `validate`, `security scan`, `doctor` и явный `resync --force` выполняют свои проверки без этого сокращения. Отключённый Kit не восстанавливает клиентские интеграции. Реализация общая для Windows, Linux и macOS; WSL работает как отдельная Linux-среда.
