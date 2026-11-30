from hoa.scenario_graphs import GRAPHS, execution_graph, tool_graph
from hoa.scenarios import QUICK_QUESTIONS, SCENARIOS
from hoa.toolbox import TOOL_INFO, source_info


def test_every_workspace_has_questions_and_a_graph_with_choices():
    assert set(GRAPHS) == set(QUICK_QUESTIONS) == set(SCENARIOS)
    assert all("{" in graph and "|" in graph for graph in GRAPHS.values())
    assert all(len(questions) >= 3 for questions in QUICK_QUESTIONS.values())


def test_tool_catalog_links_to_actual_functions():
    assert len(TOOL_INFO) == 11
    for name in TOOL_INFO:
        info = source_info(name)
        assert f"async def {name}(" in info["code"]
        assert "agent.py#L" in info["link"]
        assert "{" in tool_graph(name)


def test_execution_graph_only_shows_observed_events():
    events = [
        {"type": "model", "data": {}},
        {"type": "tool_result", "data": {"tool": "search_documents", "result": {"results": []}}},
        {"type": "error", "data": {"message": "offline"}},
    ]
    graph = execution_graph(events)
    assert "Поиск по смыслу" in graph and "Проверка прервана" in graph
    assert "Сохранение черновика" not in graph and "Расчёт бюджета" not in graph
