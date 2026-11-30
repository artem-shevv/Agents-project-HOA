# Function tools

Все функции доступны агенту через `LlmAgent(tools=tools.exposed())`. Порядок вызовов выбирает модель; вычисления и доступ к данным выполняет код.

| Функция | Что делает | Код |
|---|---|---|
| `get_house_context` | Дом, дата расчёта и доступные подъезды. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L110), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L26) |
| `search_documents` | Ищет по смыслу заголовки и фрагменты в Qdrant с фильтром дома и темы. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L114) |
| `read_document` | Читает полный документ из SQLite с проверкой доступа. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L122) |
| `analyze_consumption` | Сравнивает показания, отмечает рост и неполные данные. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L137), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L35) |
| `find_incidents` | Возвращает известные события нужного подъезда. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L141), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L78) |
| `check_tariffs` | Проверяет реестр, статус, дату и область действия акта. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L145), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L121) |
| `compare_contractor_quotes` | Сверяет полную цену, исключения и гарантию с ТЗ. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L149), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L182) |
| `plan_maintenance` | CP-SAT планирует все готовые или указанные работы; учитывает смены, занятость, поставки и зависимости. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L153), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L209) |
| `calculate_budget` | CP-SAT сохраняет обязательные статьи и резерв в пределах лимита. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L157), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L344) |
| `check_meeting_decisions` | Сверяет статус задачи с актом и сроком исполнения. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L161), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L384) |
| `prepare_action` | Сохраняет черновик с документами либо по неподтверждённому сообщению; не утверждает. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L165) |

В приложении: **Инструменты агента** → выбрать функцию → раскрыть исходный код. В каждом сценарии тот же блок доступен рядом со схемой.
