"""Exercise the real Streamlit UI against the running API without model calls."""

from streamlit.testing.v1 import AppTest

from hoa.config import ROOT


def button(app, label):
    return next(b for b in app.button if b.label == label)


def main():
    app = AppTest.from_file(str(ROOT / "src/hoa/ui.py")).run(timeout=25)
    assert not app.exception
    assert button(app, "Войти как житель") and button(app, "Войти как менеджер")
    button(app, "Войти как менеджер").click().run(timeout=25)
    assert not app.exception
    for scenario in __import__("hoa.scenarios", fromlist=["SCENARIOS"]).SCENARIOS:
        app.radio(key="evaluation_scenario").set_value(scenario).run(timeout=25)
        assert not app.exception, scenario
        print("Agent workspace:", scenario, "PASS", flush=True)
    for page in ["График бригад", "Документы", "Согласование", "Планы", "Обращения и работы"]:
        app.radio(key="page").set_value(page).run(timeout=25)
        assert not app.exception, page
        if page == "Документы":
            assert app.text_input[0].label == "Что вы хотите узнать?"
            assert app.text_input[1].label == "Фильтр по названию"
        if page == "График бригад":
            assert any("Начало работ (МСК)" in frame.value.columns for frame in app.dataframe)
        print("Manager UI:", page, "PASS", flush=True)
    button(app, "Сменить пользователя").click().run(timeout=25)
    button(app, "Войти как житель").click().run(timeout=25)
    assert not app.exception
    assert any("отключение холодной воды" in h.value.lower() for h in app.subheader)
    app.radio(key="page").set_value("Мои обращения").run(timeout=25)
    assert not app.exception
    print("Resident demo login, water notification and cases: PASS")


if __name__ == "__main__":
    main()
