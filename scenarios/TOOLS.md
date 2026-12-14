# Function tools

Все функции доступны агенту через `LlmAgent(tools=tools.exposed())`. Порядок вызовов выбирает модель; вычисления и доступ к данным выполняет код.

| Функция | Что делает | Код |
|---|---|---|
| `get_house_context` | Дом, дата расчёта и доступные подъезды. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L120), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L27) |
| `search_documents` | Ищет по смыслу заголовки и фрагменты в Qdrant с фильтром дома и темы. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L124) |
| `read_document` | Читает полный документ из SQLite с проверкой доступа. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L144) |
| `analyze_consumption` | Сравнивает показания, отмечает рост и неполные данные. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L159), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L36) |
| `find_incidents` | Возвращает известные события нужного подъезда. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L163), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L79) |
| `compare_contractor_quotes` | Сверяет полную цену, исключения и гарантию с ТЗ. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L167), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L183) |
| `plan_maintenance` | CP-SAT планирует все готовые или указанные работы; учитывает смены, занятость, поставки и зависимости. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L171), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L210) |
| `prepare_action` | Сохраняет черновик с документами либо по неподтверждённому сообщению; не утверждает. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L175) |

В приложении: **Инструменты агента** → выбрать функцию → раскрыть исходный код. В каждом сценарии тот же блок доступен рядом со схемой.
