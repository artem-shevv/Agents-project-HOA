# Куда смотреть

| Часть | Файл |
|---|---|
| Запуск одной командой | [start.cmd](../start.cmd) |
| Генерация одной командой без запуска сайта | [generate.cmd](../generate.cmd) |
| Три сервиса и отдельные команды генерации/настройки | [compose.yaml](../compose.yaml) |
| Страницы, формы, чат и SSE-клиент | [ui.py](../src/hoa/ui.py) |
| Пять областей проверки с данными, запросом и результатами | [scenario_ui.py](../src/hoa/scenario_ui.py) |
| Области, доступные инструменты, запросы и критерии наблюдения | [scenarios.py](../src/hoa/scenarios.py) |
| Простые проверки каждого инструмента и графы | [scenarios/](../scenarios/README.md) |
| Все function tools, их назначения и ссылки на код | [TOOLS.md](../scenarios/TOOLS.md) |
| Схемы возможных веток и фактических вызовов | [scenario_graphs.py](../src/hoa/scenario_graphs.py) |
| Просмотр исходного кода функций в интерфейсе | [toolbox.py](../src/hoa/toolbox.py) |
| Загрузка, извлечение текста, видимость и оригиналы документов | [documents.py](../src/hoa/documents.py) |
| Добавление документа и сравнение поиска до/после | [document_ui.py](../src/hoa/document_ui.py) |
| Изолированная проверка загрузки и обращений с настоящей моделью | [check_document_flow_live.py](../scripts/check_document_flow_live.py) |
| Новая пустая проверка без удаления истории | [fresh-demo.cmd](../fresh-demo.cmd), [demo.py](../src/hoa/demo.py) |
| Реальная изолированная проверка пяти областей через Polza | [check_lifecycles_live.py](../scripts/check_lifecycles_live.py) |
| HTTP API, роли, доступ, SSE и очередь | [api.py](../src/hoa/api.py) |
| Агент ADK, инструменты, фильтр темы, черновики | [agent.py](../src/hoa/agent.py) |
| Защищённый адаптер Polza → ADK | [model.py](../src/hoa/model.py) |
| Загрузка исходных данных и предметные расчёты | [domain.py](../src/hoa/domain.py) |
| Переменные, ограничения и цель CP-SAT | [scheduling.py](../src/hoa/scheduling.py) |
| Исходный код и интерактивный пример в интерфейсе | [technical_ui.py](../src/hoa/technical_ui.py) |
| SQLite, аренды запросов, идемпотентность и аудит | [store.py](../src/hoa/store.py) |
| Ожидаемые через await запросы SQLite | [async_sqlite.py](../src/hoa/async_sqlite.py) |
| Векторы, фильтры доступа, работы и даты | [search.py](../src/hoa/search.py) |
| Отдельный генератор и закрытый oracle | [generator.py](../src/hoa/generator.py) |
| Валидация готового набора и импорт | [importer.py](../src/hoa/importer.py) |
| Жизненный цикл заявок, напоминания, назначения и уведомления | [workflow.py](../src/hoa/workflow.py) |
| Русские названия полей, объектов и документов | [presentation.py](../src/hoa/presentation.py) |
| Реальные платные проверки | [check.py](../src/hoa/check.py) |
| Бесплатные автоматические проверки | [tests/](../tests/) |
| Готовая публичная выборка | [demo/public/](../demo/public/) |
