"""Exercise the real Streamlit UI against the running API without model calls."""

from streamlit.testing.v1 import AppTest

from hoa.config import ROOT
from hoa.scenarios import SCENARIOS


def button(app, label):
    return next(b for b in app.button if b.label == label)


def main():
    app = AppTest.from_file(str(ROOT / "src/hoa/ui.py")).run(timeout=25)
    assert not app.exception
    assert button(app, "Войти как житель") and button(app, "Войти как менеджер")
    button(app, "Войти как менеджер").click().run(timeout=25)
    assert not app.exception
    assert app.radio(key="page").value == "Главная"
    app.radio(key="page").set_value("Помощник").run(timeout=25)
    for scenario in SCENARIOS:
        app.selectbox(key="evaluation_scenario").set_value(scenario).run(timeout=25)
        assert not app.exception, scenario
        print("Agent workspace:", scenario, "PASS", flush=True)
    for page, tab in [
        ("Работы", "График бригад"),
        ("Документы", "Поиск"),
        ("Документы", "Добавление"),
        ("Согласование", None),
        ("Работы", "Планы"),
        ("Работы", "Обращения"),
        ("Справка", None),
    ]:
        app.radio(key="page").set_value(page).run(timeout=25)
        if tab:
            app.radio(key="section-" + page).set_value(tab).run(timeout=25)
        assert not app.exception, page
        if tab == "Поиск":
            assert app.text_input[0].label == "Что найти?"
        if tab == "График бригад":
            assert any("Начало работ (МСК)" in frame.value.columns for frame in app.dataframe)
        print("Manager UI:", page, "PASS", flush=True)
    button(app, "Сменить пользователя").click().run(timeout=25)
    button(app, "Войти как житель").click().run(timeout=25)
    assert not app.exception
    assert app.radio(key="page").value == "Мои обращения"
    app.radio(key="page").set_value("Уведомления").run(timeout=25)
    assert any("отключение холодной воды" in h.value.lower() for h in app.subheader)
    assert not app.exception
    print("Resident demo login, water notification and cases: PASS")


if __name__ == "__main__":
    main()
