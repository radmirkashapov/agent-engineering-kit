# Индекс документации agent-engineering-kit

- [Доставка полного содержимого инструкций клиентам и изоляция проектов](wiki/Client-instructions.md).

- [Автообновление env-файлов через bootstrap и resync](runbooks/repository-env-sync.md).

- [Credentials Python-скриптов skills: общий файл, helper и профили](runbooks/skill-credentials.md).
- [Архитектура общего файла credentials skills](superpowers/specs/2026-12-03-skill-credentials-design.md).

- [Декларативные локальные настройки kit-settings.env](wiki/Kit-settings.md).

- [Команды локального runtime: модели, overrides, область skills и Git-события](wiki/Local-runtime-commands.md).
- [Архитектура локальной политики и проектной публикации](adr/0014-local-runtime-isolation.md).

- [Локальные модели, выбор компонентов и overrides: аудит и проект доработок](wiki/Local-customization.md).
- [Root/nested project-skills и автоматическая память](wiki/Project-scope-and-memory.md).
- [Полные примеры project.yaml](wiki/Project-manifest-examples.md).

- [GitHub Wiki](wiki/Home.md) — русскоязычное руководство по установке, настройке и повседневной работе с Kit.
- [README](../README.md) — назначение, архитектура и полное руководство по эксплуатации.
- [Быстрый старт](../README.md#быстрый-старт).
- [Встроенная справка и каталог команд](../README.md#встроенная-справка-и-каталог-команд).
- [AI.md](../AI.md) — точка входа для AI-агента.
- [Установка из корпоративного GitLab, корпоративная конфигурация и синхронизация с GitHub](runbooks/install-from-gitlab-fork.md).
- [Добавление корпоративных навыков, проектные пакеты и учётные данные MCP](runbooks/corporate-extensions-and-mcp-credentials.md).
- [ADR](adr/) — архитектурные решения.
- [Политика моделей](../models/README.md).
- [Дизайн централизованной регистрации моделей в клиентах](superpowers/specs/2026-11-17-client-model-registration-design.md).
- [План централизованной регистрации моделей в клиентах](superpowers/plans/2026-11-17-client-model-registration.md).
- [Реестр MCP](../mcp/README.md).
- [Безопасная загрузка credentials для MCP и границы OAuth](superpowers/specs/2026-10-23-mcp-credentials-design.md).
- [План безопасной загрузки credentials для MCP](superpowers/plans/2026-10-23-mcp-credentials.md).
- [Дизайн единого Git-репозитория проектных skills](superpowers/specs/2026-10-26-project-skills-repository-design.md).
- [Дизайн authoring workflow для корпоративных и project-specific skills](superpowers/specs/2026-11-23-project-skill-authoring-design.md).
- [План реализации authoring workflow для корпоративных и project-specific skills](superpowers/plans/2026-11-23-project-skill-authoring.md).
- [Дизайн базовых SDLC-ролей агентов](superpowers/specs/2026-10-28-sdlc-agent-roles-design.md).
- [Дизайн базовых SDLC-skills и профилей](superpowers/specs/2026-10-28-sdlc-skills-profiles-design.md).
- [План реализации базовых SDLC-ролей агентов](superpowers/plans/2026-10-28-sdlc-agent-roles.md).
- [План реализации единого Git-репозитория проектных skills](superpowers/plans/2026-10-26-project-skills-repository.md).
- [Подключение project-skills, добавление навыков и проверка ветки](wiki/Project-skills.md).
- [Локальные переопределения](../README.md#локальные-переопределения).
- [Kit как control plane для внешних agent harness](adr/0012-harness-control-plane.md).
- [Capability kernel, multi-repo topology и безопасная параллельная работа](adr/0013-capability-kernel.md).
- [Согласованный дизайн capability kernel](superpowers/specs/2026-10-12-capability-kernel-design.md).
- [Дизайн автоматического workflow задач и контекста PR/MR](superpowers/specs/2026-10-14-agent-workflow-and-pr-context-design.md).
- [Дизайн управляемого профиля Docker MCP Toolkit](superpowers/specs/2026-10-14-docker-mcp-toolkit-design.md).
- [План управляемого профиля Docker MCP Toolkit](superpowers/plans/2026-10-15-docker-mcp-toolkit.md).
- [Дизайн автоиндексации памяти и общей проверки безопасности](superpowers/specs/2026-10-15-project-memory-and-security-design.md).
- [План автоиндексации памяти и общей проверки безопасности](superpowers/plans/2026-10-15-project-memory-and-security.md).
- [План реализации workflow задач и контекста PR/MR](superpowers/plans/2026-10-14-agent-workflow-and-pr-context.md).
- [План реализации capability kernel](superpowers/plans/2026-10-12-capability-kernel.md).
- [Проект основы harness control plane](superpowers/specs/2026-10-09-harness-control-plane-design.md).
- [План реализации основы harness control plane](superpowers/plans/2026-10-09-harness-control-plane.md).
- [Управление MCP и skills через локальные overrides](superpowers/specs/2026-09-23-override-controls-design.md).
