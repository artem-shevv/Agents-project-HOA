# Function tools

Все функции доступны агенту через `LlmAgent(tools=tools.exposed())`. Порядок вызовов выбирает модель; вычисления и доступ к данным выполняет код.

| Функция | Что делает | Код |
|---|---|---|
| `get_house_context` | Дом, дата расчёта и доступные подъезды. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L145), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L27) |
| `search_documents` | Ищет по смыслу заголовки и фрагменты в Qdrant с фильтром дома и темы. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L149) |
| `read_document` | Читает полный документ из SQLite с проверкой доступа. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L169) |
| `analyze_consumption` | Сравнивает показания, отмечает рост и неполные данные. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L184), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L36) |
| `find_incidents` | Возвращает известные события нужного подъезда. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L188), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L79) |
| `compare_contractor_quotes` | Сверяет полную цену, исключения и гарантию с ТЗ. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L192), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L183) |
| `plan_maintenance` | CP-SAT планирует все готовые или указанные работы; учитывает смены, занятость, поставки и зависимости. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L196), [расчёт](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/domain.py#L210) |
| `prepare_action` | Сохраняет черновик с документами либо по неподтверждённому сообщению; не утверждает. | [Функция](https://github.com/artem-shevv/Agents-project-HOA/blob/main/src/hoa/agent.py#L200) |

В приложении: **Справка → Демонстрация → Инструменты агента**. Там же — вызов инструмента через ADK без запроса модели.
