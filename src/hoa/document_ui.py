"""Add knowledge and compare semantic retrieval before/after, without calling an agent."""

import streamlit as st

from hoa.scenarios import SCENARIOS


def work_choices(api):
    result = {row["id"]: row["title"] for row in api("GET", "/records/job") or []}
    result.update({row["job_id"]: row["title"] for row in api("GET", "/work-orders") or []})
    return result


def search_form(key, works, *, label, initial="", scenario=None):
    with st.form(key):
        phrase = st.text_input(
            "Что найти?", initial, placeholder="Например, акт осмотра подвала", max_chars=400
        )
        with st.expander("Фильтры по работе и дате"):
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


def render(api, tool_result):
    st.title("Добавить документ")
    area = st.selectbox(
        "Тема документа",
        list(SCENARIOS),
        index=list(SCENARIOS).index("incidents"),
        format_func=lambda x: SCENARIOS[x]["title"],
    )
    works = work_choices(api)
    probe_state = st.session_state.get("document_probe")
    if probe_state and "request" not in probe_state:
        probe_state = None
    with st.form("upload-knowledge"):
        title = st.text_input(
            "Название документа", placeholder="Например: Акт осмотра контейнерной площадки", max_chars=160
        )
        file = st.file_uploader("Файл", type=["txt", "md", "docx", "xlsx"], max_upload_size=5)
        with st.expander("Вставить текст вместо файла"):
            text = st.text_area("Или вставьте текст документа", max_chars=100000, height=130)
        with st.expander("Дата, связанная работа и доступ"):
            document_date = st.date_input("Дата документа", value=None, format="DD.MM.YYYY")
            work_id = st.selectbox(
                "Связанная работа",
                [None, *works],
                format_func=lambda key: works.get(key, "Не указана"),
            )
            resident_visible = area == "incidents" and st.checkbox("Разрешить поиск по документу для жильцов")
        submitted = st.form_submit_button("Добавить документ", type="primary")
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
            with st.spinner("Добавляю документ в поиск…"):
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
    with st.expander("Сравнить поиск до и после добавления"):
        probe = search_form("probe-document-search", works, label="Проверить поиск", scenario=area)
        if probe:
            result = api("POST", "/documents/search", probe)
            if result:
                probe_state = st.session_state.document_probe = {
                    "request": probe,
                    "before": result,
                    "after": None,
                }
        if probe_state:
            st.write("До добавления")
            tool_result({"tool": "search_documents", "result": probe_state["before"]})
            if probe_state.get("after"):
                st.write("После добавления")
                tool_result({"tool": "search_documents", "result": probe_state["after"]})

    st.subheader("Загруженные документы")
    documents = [d for d in api("GET", "/documents") or [] if d.get("origin") == "upload"]
    if not documents:
        st.caption("Пока нет загруженных документов.")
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
