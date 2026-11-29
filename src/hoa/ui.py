"""Streamlit is an API client: no direct database, Polza key or privileged tools."""

from __future__ import annotations

import json
import os
import time
import uuid

import httpx
import pandas as pd
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")
st.set_page_config(page_title="Тихий двор · ТСЖ", page_icon="🏡", layout="wide")
st.markdown(
    """<style>
.stApp {background:#f5f7fa;color:#1c2c3c}
[data-testid="stToolbar"] {display:none}
[data-testid="stSidebar"] {background:#ffffff;border-right:1px solid #e3e9ef}
.block-container {padding-top:2rem;max-width:1320px}
h1,h2,h3 {letter-spacing:-.035em;color:#122b40}
[data-testid="stMetric"] {background:white;border:1px solid #e3e9ef;border-radius:14px;padding:18px}
[data-testid="stChatMessage"] {background:white;border:1px solid #e3e9ef;border-radius:14px}
div.stButton>button[kind="primary"],div.stFormSubmitButton>button[kind="primary"] {background:#16766d;border:0}
.eyebrow {color:#16766d;font-size:12px;letter-spacing:.13em;font-weight:700;text-transform:uppercase}
.hero {background:#122f43;color:white;border-radius:20px;padding:30px 34px;margin:8px 0 26px}
.hero h2 {color:white;margin-top:0}.hero p{color:#c8dae5;max-width:740px}
.tag {display:inline-block;border-radius:30px;background:#e5f3ed;color:#176b55;padding:4px 12px;font-size:12px}
</style>""",
    unsafe_allow_html=True,
)


def api(method, path, body=None, *, raw=False):
    token = st.session_state.get("token", "")
    try:
        with httpx.Client(timeout=30) as client:
            response = client.request(
                method, API + path, headers={"Authorization": "Bearer " + token} if token else {}, json=body
            )
        if response.status_code == 401:
            st.session_state.pop("token", None)
            if path != "/auth/login":
                st.warning("Войдите снова — срок сессии завершён.")
                st.stop()
        if not response.is_success:
            try:
                detail = response.json().get("detail", "Не удалось выполнить запрос")
            except ValueError:
                detail = "Сервис временно недоступен"
            st.error(detail if isinstance(detail, str) else "Проверьте введённые данные")
            return None
        return response.content if raw else response.json()
    except httpx.HTTPError:
        st.error("Нет соединения с сервисом. Дождитесь запуска и обновите страницу.")
        return None


def frame(rows, columns=None):
    if not rows:
        st.caption("Пока нет записей")
        return
    df = pd.DataFrame(rows)
    if columns:
        df = df[[c for c in columns if c in df.columns]]
    st.dataframe(df, hide_index=True, width="stretch")


def ask(text):
    st.session_state["pending_prompt"] = text
    st.session_state["navigate_to"] = "Помощник"
    st.rerun()


LABELS = {
    "get_house_context": "Уточняю дом и учебную дату",
    "search_documents": "Ищу документы по смыслу",
    "read_document": "Проверяю первоисточник",
    "analyze_consumption": "Сравниваю общедомовое потребление",
    "find_incidents": "Сопоставляю осмотры и отключения",
    "check_tariffs": "Проверяю реестр, даты и применимость актов",
    "compare_contractor_quotes": "Сверяю сметы с техническим заданием",
    "plan_maintenance": "Проверяю график бригад решателем ограничений",
    "calculate_budget": "Рассчитываю бюджет с обязательными статьями",
    "check_meeting_decisions": "Сверяю исполнение с подтверждающими актами",
}


def watch(run_id):
    cursor, final, started, log, usage = 0, "", time.monotonic(), [], []
    status_box, answer_box, detail_box = st.container(), st.container(), st.container()
    with status_box, st.status("Запрос в очереди…", expanded=True) as status:
        progress = st.empty()
        while time.monotonic() - started < 410:
            try:
                with httpx.Client(timeout=httpx.Timeout(15, read=20)) as client:
                    with client.stream(
                        "GET",
                        API + f"/runs/{run_id}/events",
                        headers={
                            "Authorization": "Bearer " + st.session_state.token,
                            "Last-Event-ID": str(cursor),
                        },
                    ) as response:
                        if response.status_code != 200:
                            st.error("Не удалось открыть ход выполнения. Обновите исследование.")
                            return
                        kind, data = "", []
                        for line in response.iter_lines():
                            if line.startswith("id: "):
                                cursor = int(line[4:])
                            elif line.startswith("event: "):
                                kind = line[7:]
                            elif line.startswith("data: "):
                                data.append(line[6:])
                            elif line == "" and data:
                                event = json.loads("\n".join(data))
                                data = []
                                elapsed = int(time.monotonic() - started)
                                if kind in {"status", "model"}:
                                    progress.caption(f"{event['message']} · {elapsed} с")
                                elif kind == "tool_start":
                                    text = LABELS.get(event["tool"], event["tool"])
                                    status.update(label=text)
                                    st.write("↳ " + text)
                                elif kind == "tool_result":
                                    log.append(event)
                                    if event.get("sources"):
                                        progress.caption("Источники: " + ", ".join(event["sources"]))
                                elif kind == "usage":
                                    usage.append(event)
                                elif kind == "draft":
                                    st.info("Черновик добавлен в очередь согласования правления.")
                                elif kind == "error":
                                    status.update(label="Запрос не завершён", state="error")
                                    st.error(event["message"])
                                elif kind == "final":
                                    final = event["text"]
                                elif kind == "end":
                                    final = final or event.get("answer", "")
                                    if event.get("error"):
                                        st.error(event["error"])
                                    status.update(
                                        label="Ответ готов" if final else "Запрос остановлен",
                                        state="complete" if final else "error",
                                        expanded=False,
                                    )
                                    if final:
                                        answer_box.markdown(final)
                                    if usage:
                                        tokens = sum(
                                            (u.get("usage") or {}).get("total_tokens", 0) for u in usage
                                        )
                                        cost = sum(
                                            float((u.get("usage") or {}).get("cost_rub", 0) or 0)
                                            for u in usage
                                        )
                                        answer_box.caption(
                                            f"Polza · DeepSeek V4 Flash · streamlake/fp8 · {tokens:,} токенов"
                                            + (f" · {cost:.4f} ₽" if cost else "")
                                        )
                                    if log:
                                        with detail_box.expander(
                                            "Проверенные данные и результаты инструментов"
                                        ):
                                            for item in log:
                                                st.caption(LABELS.get(item["tool"], item["tool"]))
                                                st.json(item["result"], expanded=False)
                                    return
                time.sleep(0.4)
            except (httpx.HTTPError, ValueError):
                progress.caption("Восстанавливаю соединение с сохранённого шага…")
                time.sleep(1)
        status.update(label="Обработка продолжается", state="error")
        st.info("Запрос сохранён. Обновите исследование, чтобы проверить результат.")


def login_page():
    left, right = st.columns([1.2, 1])
    with left:
        st.markdown('<div class="eyebrow">Рабочая станция правления</div>', unsafe_allow_html=True)
        st.title("Тихий двор")
        st.markdown("### Дом под управлением.\nРешения — с проверенными основаниями.")
        st.write(
            "Ассистент связывает показания, документы, ремонтные работы и решения собрания. Каждый важный вывод можно проверить по источнику."
        )
        st.caption("Учебный стенд ТСЖ · Все организации, документы и показания синтетические")
    with right:
        with st.container(border=True):
            st.subheader("Вход в личный кабинет")
            with st.form("login"):
                name = st.text_input("Пользователь", placeholder="manager или resident")
                password = st.text_input("Пароль", type="password")
                submitted = st.form_submit_button("Войти", type="primary", width="stretch")
            st.caption("Правление: исследования и согласование. Житель: обращение и ответ по своему дому.")
            if submitted:
                result = api("POST", "/auth/login", {"username": name, "password": password})
                if result:
                    st.session_state.update(token=result["token"], user=result["user"])
                    st.rerun()


if "token" not in st.session_state:
    login_page()
    st.stop()

user = api("GET", "/auth/me")
if not user:
    st.stop()
with st.sidebar:
    st.markdown("### 🏡 Тихий двор")
    st.caption("ТСЖ · Ростов-на-Дону")
    st.divider()
    pages = (
        ["Обзор", "Помощник", "Обращения", "Документы", "На согласовании", "Планы и заявки"]
        if user["role"] == "manager"
        else ["Обращения", "Объявления"]
    )
    if "navigate_to" in st.session_state:
        st.session_state.page = st.session_state.pop("navigate_to")
    if st.session_state.get("page") not in pages:
        st.session_state.page = pages[0]
    page = st.radio("Рабочее пространство", pages, key="page")
    st.divider()
    st.caption("Правление" if user["role"] == "manager" else "Личный кабинет жильца")
    st.write(user["id"])
    if st.button("Выйти", width="stretch"):
        st.session_state.clear()
        st.rerun()
    health = api("GET", "/health") or {}
    if health.get("ready") and health.get("worker_online"):
        st.caption("🟢 Система готова")
    elif health.get("index_error"):
        st.error("Поиск недоступен. Нужна проверка системы.")
    elif not health.get("ready"):
        st.caption("🟡 Подготавливается поиск по документам")
    else:
        st.caption("🟠 Обработчик запросов недоступен")
    st.caption("Синтетический учебный стенд\nPolza · DeepSeek V4 Flash")

if page == "Обзор":
    data = api("GET", "/overview")
    if not data:
        st.stop()
    st.markdown('<div class="eyebrow">Пульт управления домом</div>', unsafe_allow_html=True)
    st.title("Что требует внимания")
    st.caption(f"Учебная дата: {data['as_of']} · {data['house'][0]['address']}")
    st.markdown(
        '<div class="hero"><h2>От наблюдения к обоснованному решению</h2><p>Попросите ассистента проверить рост потребления, сопоставить сметы или составить график ремонта. Он найдёт основания, покажет ограничения и подготовит черновик для согласования.</p></div>',
        unsafe_allow_html=True,
    )
    a, b, c, d = st.columns(4)
    a.metric("Подъезды", len(data["zones"]))
    b.metric("Проверить потребление", sum(r["flag"] == "investigate" for r in data["consumption"]["zones"]))
    c.metric(
        "Неполные показания", sum(r["flag"] == "insufficient_data" for r in data["consumption"]["zones"])
    )
    d.metric("На согласовании", data["pending_drafts"])
    left, right = st.columns([1.3, 1])
    with left:
        st.subheader("Общедомовое потребление")
        readings = api("GET", "/records/reading") or []
        if readings:
            df = pd.DataFrame(readings)
            df["period"] = pd.to_datetime(df["period"])
            st.line_chart(
                df.pivot(index="period", columns="zone_id", values="quantity"),
                height=260,
                color=["#16766d", "#e7a44b", "#7296b4"],
            )
        st.caption("кВт⋅ч · Только общее имущество. Пропуски не заменяются нулём.")
        if st.button("Разобрать рост в подъезде 2 →", type="primary"):
            ask(
                "Почему выросло общедомовое потребление в подъезде 2? Проверь осмотры и предложи следующий шаг."
            )
    with right:
        st.subheader("Ближайшие действия")
        for event in data["incidents"]["incidents"]:
            with st.container(border=True):
                st.markdown("**" + event["title"] + "**")
                st.caption(event["zone_id"] + " · " + event["date"])
                st.write(event["evidence"])
        st.info("Закрытая задача по замене крана пока не подтверждена актом.")
    st.subheader("Начать исследование")
    scenarios = [
        (
            "Тарифные изменения",
            "Как изменится стоимость общедомовой электроэнергии в следующем месяце? Сравни с текущей датой, проверь применимость актов.",
        ),
        (
            "Сравнить подрядчиков",
            "Сравни предложения на замену крана с техническим заданием. Какое предложение полное?",
        ),
        (
            "График бригад",
            "Составь график всех ремонтных работ с учётом смен, поставок и зависимостей. Подготовь черновик.",
        ),
        (
            "Бюджет дома",
            "Подготовь план общедомовых расходов с лимитом 155000 рублей. Обязательные расходы и резерв сохрани.",
        ),
        ("Исполнение решений", "Какие решения собрания подтверждены актами, а какие ещё нужно проверить?"),
    ]
    columns = st.columns(3)
    for i, (title, prompt) in enumerate(scenarios):
        with columns[i % 3]:
            if st.button(title + " →", width="stretch"):
                ask(prompt)

elif page == "Помощник":
    st.title("Исследование с ассистентом")
    st.caption("Сохранённый контекст · Источники к выводам · Действия через согласование")
    sessions = api("GET", "/sessions") or []
    top, add = st.columns([4, 1])
    ids = [s["id"] for s in sessions]
    if st.session_state.get("session_id") not in ids:
        st.session_state.session_id = ids[0] if ids else None
    with top:
        if ids:
            names = {s["id"]: s["title"] for s in sessions}
            selected = st.selectbox(
                "Исследование",
                ids,
                index=ids.index(st.session_state.session_id),
                format_func=lambda x: names[x],
            )
            st.session_state.session_id = selected
    with add:
        st.write("")
        if st.button("＋ Новое", width="stretch"):
            result = api("POST", "/sessions", {"title": "Исследование " + str(len(sessions) + 1)})
            if result:
                st.session_state.session_id = result["id"]
                st.rerun()
    history = (
        api("GET", f"/sessions/{st.session_state.session_id}/runs") if st.session_state.session_id else []
    )
    for item in history or []:
        with st.chat_message("user"):
            st.write(item["prompt"])
        with st.chat_message("assistant"):
            if item["answer"]:
                st.markdown(item["answer"])
            elif item["status"] in {"queued", "running"}:
                watch(item["id"])
            else:
                st.error(item["error"] or "Запрос не завершён")
    pending = st.session_state.pop("pending_prompt", None)
    if not history and not pending:
        st.info(
            "Например: «Почему выросло потребление в подъезде 2?» После ответа можно уточнить: «Подготовь заявку на проверку». Контекст сохраняется внутри исследования."
        )
    prompt = st.chat_input(
        "Что проверить по управлению домом?", max_chars=4000, disabled=not health.get("ready")
    )
    if pending or prompt:
        text = pending or prompt
        if not st.session_state.session_id:
            result = api("POST", "/sessions", {"title": text[:70]})
            if not result:
                st.stop()
            st.session_state.session_id = result["id"]
        result = api(
            "POST",
            "/runs",
            {"session_id": st.session_state.session_id, "text": text, "nonce": uuid.uuid4().hex},
        )
        if result:
            st.rerun()

elif page == "Обращения":
    st.title("Обращения по дому")
    st.caption(
        "Ассистент проверит известные события и подготовит ответ. Новые заявки на работы согласует правление."
    )
    with st.form("notice"):
        text = st.text_area(
            "Что произошло?",
            placeholder="Подъезд, место, что наблюдаете и когда. Например: в подвале подъезда 2 постоянно горит свет.",
            max_chars=2000,
        )
        if st.form_submit_button("Отправить на проверку", type="primary", disabled=not health.get("ready")):
            if len(text.strip()) < 10:
                st.warning("Добавьте описание: минимум 10 символов.")
            else:
                result = api("POST", "/notices", {"text": text, "nonce": uuid.uuid4().hex})
                if result:
                    st.success("Обращение принято. Обработка начнётся автоматически.")
    if st.button("Обновить обращения"):
        st.rerun()
    for item in api("GET", "/notices") or []:
        with st.container(border=True):
            st.markdown("**" + item["prompt"] + "**")
            if item["answer"]:
                st.markdown(item["answer"])
            elif item["status"] in {"queued", "running"}:
                st.caption("Проверяется ассистентом")
                if item.get("owner", user["id"]) == user["id"] and st.button(
                    "Показать проверку", key=item["id"]
                ):
                    watch(item["id"])
            else:
                st.error(item.get("error") or "Запрос отклонён")

elif page == "Документы":
    st.title("Основания и документы")
    st.caption(
        "Все документы — синтетические. Хеш проверяет целостность файла; доверие источнику и применимость проверяются отдельно."
    )
    docs = api("GET", "/documents") or []
    query = st.text_input(
        "Фильтр по названию или идентификатору", placeholder="Например: смета, акт, календарь"
    )
    for doc in docs:
        if query and query.casefold() not in (doc["title"] + " " + doc["id"]).casefold():
            continue
        with st.expander(doc["title"] + " · " + doc["id"]):
            st.caption("Статус: " + doc["status"] + " · SHA-256: " + doc["sha256"][:16] + "…")
            st.text(doc["text"])
            if st.button("Подготовить файл", key="load_" + doc["id"]):
                blob = api("GET", f"/documents/{doc['id']}/download", raw=True)
                if blob:
                    st.download_button(
                        "Скачать оригинал", blob, file_name=doc["file"].split("/")[-1], key="dl_" + doc["id"]
                    )
    st.divider()
    phrase = st.text_input(
        "Найти по смыслу через ассистента", placeholder="Например: свет в подвале не выключается"
    )
    if st.button("Исследовать документы", disabled=len(phrase) < 3):
        ask("Найди в документах ТСЖ сведения по смыслу: " + phrase + ". Приведи первоисточники.")

elif page == "На согласовании":
    st.title("Решение остаётся за правлением")
    st.caption(
        "Проверьте текст, источники и расчёт. Подтверждение сохраняет заявку или публикует план/объявление внутри стенда."
    )
    drafts = api("GET", "/drafts") or []
    pending_only = st.toggle("Только ожидающие решения", value=True)
    visible = [d for d in drafts if not pending_only or d["status"] == "pending"]
    if not visible:
        st.info("Черновиков пока нет. Попросите ассистента подготовить заявку, уведомление или план.")
    for draft in visible:
        payload = draft["payload"]
        with st.container(border=True):
            st.subheader(payload["title"])
            st.caption(draft["kind"] + " · " + draft["status"] + " · " + draft["owner"])
            st.write(payload["body"])
            st.caption("Основания: " + ", ".join(payload["sources"]))
            if payload.get("validated_plan"):
                with st.expander("Проверенный расчёт"):
                    st.json(payload["validated_plan"])
            if draft["status"] == "pending":
                approve, reject, _ = st.columns([1, 1, 3])
                if approve.button("Подтвердить", key="yes_" + draft["id"], type="primary"):
                    if api("POST", f"/drafts/{draft['id']}/decision", {"approve": True}):
                        st.rerun()
                if reject.button("Отклонить", key="no_" + draft["id"]):
                    if api("POST", f"/drafts/{draft['id']}/decision", {"approve": False}):
                        st.rerun()

elif page in {"Планы и заявки", "Объявления"}:
    st.title(page)
    for item in api("GET", "/publications") or []:
        payload = item["payload"]
        with st.container(border=True):
            st.subheader(payload["title"])
            st.write(payload["body"])
            if payload.get("validated_plan"):
                result = payload["validated_plan"]
                if "schedule" in result:
                    frame(result["schedule"])
                    st.caption(result["slot_origin"])
                if "selected" in result:
                    frame(result["selected"], ["title", "cost_rub", "mandatory"])
                    st.metric("Итого", f"{result['total_rub']:,} ₽")
    if page == "Планы и заявки":
        st.subheader("Подтверждённые заявки на работы")
        for item in api("GET", "/tickets") or []:
            with st.container(border=True):
                st.markdown("**" + item["payload"]["title"] + "**")
                st.write(item["payload"]["body"])
