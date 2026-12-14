"""Add knowledge and compare semantic retrieval before/after, without calling an agent."""

import streamlit as st

from hoa.scenarios import SCENARIOS
from hoa.technical_ui import search_code


def work_choices(api):
    result = {row["id"]: row["title"] for row in api("GET", "/records/job") or []}
    result.update({row["job_id"]: row["title"] for row in api("GET", "/work-orders") or []})
    return result


def search_form(key, works, *, label, initial="", scenario=None):
    with st.form(key):
        phrase = st.text_input("Фраза для поиска по смыслу", initial, max_chars=400)
        work_id = st.selectbox(
            "Связь с работой", [None, *works], format_func=lambda key: works.get(key, "Любая")
        )
        start, end = st.columns(2)
        date_from = start.date_input("Дата документа от", value=None, format="DD.MM.YYYY")
        date_to = end.date_input("Дата документа до", value=None, format="DD.MM.YYYY")
        if st.form_submit_button(label, type="primary"):
            return {
                "text": phrase,
                "scenario": scenario,
                "work_id": work_id,
                "date_from": date_from.isoformat() if date_from else None,
                "date_to": date_to.isoformat() if date_to else None,
            }


def render(api, names, tool_result):
    st.title("Добавить документы в поиск")
    st.caption(
        "Проверить поиск → добавить файл или текст → увидеть новый источник → повторить вопрос агенту."
    )
    area = st.selectbox(
        "Область документа и проверочного поиска",
        list(SCENARIOS),
        index=list(SCENARIOS).index("incidents"),
        format_func=lambda x: SCENARIOS[x]["title"],
    )
    works = work_choices(api)
    search_code()
    probe = search_form(
        "probe-document-search",
        works,
        label="Проверить поиск",
        initial="упали от ветра мусорные баки",
        scenario=area,
    )
    if probe:
        result = api("POST", "/documents/search", probe)
        if result:
            st.session_state.document_probe = {
                "request": probe,
                "before": result,
                "after": None,
            }
    probe_state = st.session_state.get("document_probe")
    if probe_state and "request" not in probe_state:
        probe_state = None
    if probe_state:
        if probe_state.get("after"):
            left, right = st.columns(2)
            with left:
                st.subheader("До добавления")
                tool_result({"tool": "search_documents", "result": probe_state["before"]})
            with right:
                st.subheader("После добавления")
                tool_result({"tool": "search_documents", "result": probe_state["after"]})
        else:
            tool_result({"tool": "search_documents", "result": probe_state["before"]})
    st.subheader("Добавить источник")
    with st.form("upload-knowledge"):
        title = st.text_input(
            "Название документа", placeholder="Например: Акт осмотра контейнерной площадки", max_chars=160
        )
        file = st.file_uploader("Файл до 5 МБ: TXT, MD, DOCX, XLSX", type=["txt", "md", "docx", "xlsx"])
        text = st.text_area("Или вставьте текст документа", max_chars=100000, height=130)
        document_date = st.date_input("Дата документа (если известна)", value=None, format="DD.MM.YYYY")
        work_id = st.selectbox(
            "Связанная работа (если есть)",
            [None, *works],
            format_func=lambda key: works.get(key, "Не указана"),
        )
        resident_visible = st.checkbox(
            "Разрешить агенту жильцов использовать этот документ",
            value=False,
            disabled=area != "incidents",
            help="Доступно только для документов области «Обращения». Финансовые документы доступны правлению.",
        )
        st.caption(
            "Добавление в поиск не подтверждает подлинность акта и не изменяет расчётные показания, тарифы или бюджет автоматически."
        )
        submitted = st.form_submit_button("Добавить и обновить поиск", type="primary")
    if submitted:
        if len(title.strip()) < 3 or (not file and not text.strip()):
            st.warning("Укажите название и выберите файл или вставьте текст")
        elif file and text.strip():
            st.warning("Используйте один вариант: файл или текст")
        else:
            data = {
                "title": title,
                "scenario": area,
                "resident_visible": str(bool(resident_visible and area == "incidents")).lower(),
                "text": text if not file else "",
            }
            if document_date:
                data["document_date"] = document_date.isoformat()
            if work_id:
                data["work_id"] = work_id
            files = (
                {"file": (file.name, file.getvalue(), file.type or "application/octet-stream")}
                if file
                else None
            )
            with st.spinner("Извлекаю текст и обновляю векторный индекс…"):
                result = api("POST", "/documents/upload", data=data, files=files)
                if result:
                    st.session_state.document_upload_result = {
                        "message": result["message"],
                        "indexed": result["indexed"],
                        "title": result["document"]["title"],
                    }
                    if result["indexed"] and probe_state:
                        after = api(
                            "POST",
                            "/documents/search",
                            probe_state["request"],
                        )
                        if after:
                            probe_state["after"] = after
                    st.rerun()
    if result := st.session_state.get("document_upload_result"):
        (st.success if result["indexed"] else st.warning)(result["title"] + ": " + result["message"])
    st.subheader("Добавленные документы")
    documents = [d for d in api("GET", "/documents") or [] if d.get("origin") == "upload"]
    if not documents:
        st.info("Добавленных документов пока нет.")
    for doc in documents:
        with st.expander(doc["title"]):
            st.caption("В поиске" if doc.get("index_status") == "ready" else "Сохранён, нужна индексация")
            st.caption(
                "Доступен агенту жильцов"
                if doc.get("visibility") == "residents"
                else "Доступен только правлению"
            )
            st.text(doc["text"])
            if doc.get("document_date") or doc.get("work_id"):
                st.caption(
                    f"Дата: {doc.get('document_date') or 'не указана'} · Работа: {works.get(doc.get('work_id'), 'не указана')}"
                )
            if doc.get("index_status") != "ready" and st.button(
                "Повторить индексацию", key="reindex-" + doc["id"]
            ):
                indexed = api("POST", f"/documents/{doc['id']}/index")
                if indexed and indexed["indexed"]:
                    st.session_state.document_upload_result = {
                        "title": doc["title"],
                        "message": "Документ доступен для поиска и чтения агентом",
                        "indexed": True,
                    }
                    if probe_state:
                        after = api(
                            "POST",
                            "/documents/search",
                            probe_state["request"],
                        )
                        if after:
                            probe_state["after"] = after
                    st.rerun()
                elif indexed:
                    st.warning("Индекс пока недоступен. Файл сохранён.")
