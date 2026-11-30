# Function tools

Все функции доступны агенту через `LlmAgent(tools=tools.exposed())`. Порядок вызовов выбирает модель; вычисления и доступ к данным выполняет код.

| Функция | Что делает | Код |
|---|---|---|
| `get_house_context` | Дом, дата расчёта и доступные подъезды. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L108), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L22) |
| `search_documents` | Ищет по смыслу заголовки и фрагменты в Qdrant с фильтром дома и темы. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L112) |
| `read_document` | Читает полный документ из SQLite с проверкой доступа. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L120) |
| `analyze_consumption` | Сравнивает показания, отмечает рост и неполные данные. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L135), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L31) |
| `find_incidents` | Возвращает известные события нужного подъезда. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L139), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L74) |
| `check_tariffs` | Проверяет реестр, статус, дату и область действия акта. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L143), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L110) |
| `compare_contractor_quotes` | Сверяет полную цену, исключения и гарантию с ТЗ. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L147), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L171) |
| `plan_maintenance` | CP-SAT учитывает смены, занятость, поставки и зависимости. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L151), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L198) |
| `calculate_budget` | CP-SAT сохраняет обязательные статьи и резерв в пределах лимита. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L155), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L320) |
| `check_meeting_decisions` | Сверяет статус задачи с актом и сроком исполнения. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L159), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L360) |
| `prepare_action` | Сохраняет черновик с документами либо по неподтверждённому сообщению; не утверждает. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L163) |

В приложении: **Инструменты агента** → выбрать функцию → раскрыть исходный код. В каждом сценарии тот же блок доступен рядом со схемой.
