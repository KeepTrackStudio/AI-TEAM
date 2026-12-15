import os
import re
import sys
import json
import time
import inspect
import threading
import datetime
import urllib.request
import keyboard
import webview
from dotenv import load_dotenv, set_key
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langchain_core.tools import BaseTool
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.prebuilt import create_react_agent

import tools as tools_module
from tools import (
    BASE_DIR,
    get_calendar_service,
    get_connected_google_email,
    login_new_google_account,
    rollback_latest_backup,
)

ENV_PATH = os.path.join(BASE_DIR, ".env")
UI_PATH = os.path.join(BASE_DIR, "ui.html")
AGENTS_PATH = os.path.join(BASE_DIR, "agents.json")
CHAT_LOGS_DIR = os.path.join(BASE_DIR, "chat_logs")
os.makedirs(CHAT_LOGS_DIR, exist_ok=True)
load_dotenv(ENV_PATH)

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
GROQ_KEY = os.getenv("GROQ_API_KEY", "")
window = None
is_visible = True

FREE_MODEL_CANDIDATES = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
]

EXCLUDED_CODE_TOOLS = {"read_own_code", "patch_own_code", "evolve_own_code"}

TOOL_STEP_LABELS = {
    "open_pc_item": "🌐 프로그램/웹사이트 실행 중",
    "organize_or_list_files": "🗂️ 폴더 파일 분석·정리 중",
    "control_screen_directly": "🖱️ 화면 캡처 및 클릭 위치 분석 중",
    "get_upcoming_events": "📅 캘린더·피클 일정 조회 중",
    "create_calendar_event": "➕ 캘린더·피클 일정 등록 중",
    "send_to_pickle_bridge": "🥒 피클(Pickle) 브릿지 전송·응답 대기 중",
}


def _safe_room_txt_path(room_id: str) -> str:
    safe_id = re.sub(r"[^a-zA-Z0-9_\-가-힣]", "_", str(room_id or "default"))
    return os.path.join(CHAT_LOGS_DIR, f"{safe_id}.txt")


def save_room_txt(room_id: str, title: str, messages: list):
    os.makedirs(CHAT_LOGS_DIR, exist_ok=True)
    path = _safe_room_txt_path(room_id)
    lines = [f"# TITLE: {title}", ""]
    for m in messages:
        if m.get("isError"):
            continue
        ts = m.get("time", "")
        sender = "관리자" if m.get("isUser") else m.get("sender", "AI")
        icon = "👤" if m.get("isUser") else m.get("icon", "🤖")
        text = str(m.get("text", "")).replace("\r\n", "\n")
        lines.append(f"[{ts}] {icon} {sender}:")
        lines.append(text)
        lines.append("-" * 40)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).strip() + "\n")


def load_all_room_txts() -> list:
    os.makedirs(CHAT_LOGS_DIR, exist_ok=True)
    files = sorted(
        [os.path.join(CHAT_LOGS_DIR, fn) for fn in os.listdir(CHAT_LOGS_DIR) if fn.endswith(".txt")],
        key=lambda p: os.path.getmtime(p),
        reverse=True,
    )
    rooms = []
    header_re = re.compile(r"^\[(.*?)\]\s+(\S+)\s+(.*?):$")
    for path in files:
        room_id = os.path.splitext(os.path.basename(path))[0]
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw_lines = f.read().splitlines()
        except Exception:
            continue
        title = room_id
        start_idx = 0
        if raw_lines and raw_lines[0].startswith("# TITLE:"):
            title = raw_lines[0].replace("# TITLE:", "", 1).strip() or room_id
            start_idx = 1

        messages = []
        cur = None
        buf = []
        for line in raw_lines[start_idx:]:
            if line == "-" * 40:
                if cur is not None:
                    cur["text"] = "\n".join(buf).strip()
                    messages.append(cur)
                    cur = None
                    buf = []
                continue
            m = header_re.match(line)
            if m:
                if cur is not None:
                    cur["text"] = "\n".join(buf).strip()
                    messages.append(cur)
                ts, icon, sender = m.group(1), m.group(2), m.group(3)
                is_user = sender == "관리자"
                cur = {
                    "sender": sender,
                    "icon": icon,
                    "text": "",
                    "time": ts,
                    "isUser": is_user,
                    "isError": False,
                }
                buf = []
            elif cur is not None:
                buf.append(line)
        if cur is not None:
            cur["text"] = "\n".join(buf).strip()
            messages.append(cur)

        rooms.append({"id": room_id, "title": title, "messages": messages})
    return rooms


def read_room_memory_text(room_id: str, max_chars: int = 4000) -> str:
    path = _safe_room_txt_path(room_id)
    if not os.path.exists(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if len(content) > max_chars:
            content = "...(이전 대화 생략)...\n" + content[-max_chars:]
        return content
    except Exception:
        return ""


def fetch_active_groq_models(api_key: str) -> list:
    try:
        req = urllib.request.Request(
            "https://api.groq.com/openai/v1/models",
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "AgentsRoom/1.0",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            all_ids = [m["id"] for m in data.get("data", []) if m.get("active", True)]
            blocked = (
                "whisper", "guard", "tts", "embed",
                "orpheus", "canopylabs", "playai",
                "allam", "compound", "qwen3.8-27b",
            )
            chat_models = [
                mid for mid in all_ids
                if not any(bad in mid.lower() for bad in blocked)
            ]
            priority_order = [
                "openai/gpt-oss-120b",
                "qwen/qwen3-32b",
                "meta-llama/llama-4-scout-17b-16e-instruct",
                "llama-3.1-8b-instant",
            ]
            prioritized = [m for m in priority_order if m in chat_models]
            others = [m for m in chat_models if m not in prioritized]
            return (prioritized + others) or ["llama-3.1-8b-instant"]
    except Exception:
        return ["llama-3.1-8b-instant", "openai/gpt-oss-120b"]


def discover_all_tools() -> dict:
    found = {}
    for name, obj in inspect.getmembers(tools_module):
        if isinstance(obj, BaseTool) and name not in EXCLUDED_CODE_TOOLS:
            found[name] = obj
    return found


DEFAULT_AGENTS = [
    {
        "id": "gemini",
        "name": "Gemini",
        "role": "총괄 지휘 · 비전 분석",
        "icon": "🧠",
        "avatar_img": "",
        "color": "linear-gradient(135deg, #60a5fa, #2563eb)",
        "prompt": "당신은 사용자의 PC, 일정, 첨부된 이미지를 분석하고 총괄하는 AI 팀장입니다. 적절한 도구를 사용해 정확히 실행하고 보고하세요.",
        "tools": ["open_pc_item", "organize_or_list_files", "control_screen_directly", "get_upcoming_events", "create_calendar_event"],
        "api_key": "",
        "model": "auto",
        "enabled": True,
    },
    {
        "id": "pc_bot",
        "name": "PC제어",
        "role": "앱 · 파일 · 화면",
        "icon": "🖥️",
        "avatar_img": "",
        "color": "linear-gradient(135deg, #c084fc, #7c3aed)",
        "prompt": "당신은 윈도우 PC 제어 전문가입니다. 프로그램 실행, 폴더 정리, 화면 클릭 및 타이핑 작업을 처리하세요.",
        "tools": ["open_pc_item", "organize_or_list_files", "control_screen_directly"],
        "api_key": "",
        "model": "auto",
        "enabled": True,
    },
    {
        "id": "pickle",
        "name": "Pickle",
        "role": "실제 피클 연동 · 일정",
        "icon": "🥒",
        "avatar_img": "",
        "color": "linear-gradient(135deg, #4ade80, #16a34a)",
        "prompt": "당신은 실제 피클(Pickle)과 브릿지로 연결된 비서입니다. send_to_pickle_bridge 또는 캘린더 도구를 사용해 정확히 처리하세요.",
        "tools": ["send_to_pickle_bridge", "get_upcoming_events", "create_calendar_event"],
        "api_key": "",
        "model": "auto",
        "enabled": True,
    },
]


def load_agents():
    if not os.path.exists(AGENTS_PATH):
        save_agents(DEFAULT_AGENTS)
        return DEFAULT_AGENTS
    try:
        with open(AGENTS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            changed = False
            deprecated = {
                "gemini-3.8-flash", "gemini-3.6-flash", "gemini-2.5-flash",
                "gemini-2.0-flash", "gemini-2.0-flash-lite",
                "llama-3.3-70b-versatile", "canopylabs/orpheus-v1-english", "qwen/qwen3.8-27b",
            }
            cleaned = []
            for a in data:
                # architect 에이전트 제거
                if a.get("id") == "architect" or "architect" in a.get("name", "").lower():
                    changed = True
                    continue
                if a.get("model") in deprecated:
                    a["model"] = "auto"
                    changed = True
                if "avatar_img" not in a:
                    a["avatar_img"] = ""
                    changed = True
                old_tools = a.get("tools", [])
                new_tools = [t for t in old_tools if t not in EXCLUDED_CODE_TOOLS]
                if len(new_tools) != len(old_tools):
                    a["tools"] = new_tools
                    changed = True
                cleaned.append(a)
            if not cleaned:
                cleaned = DEFAULT_AGENTS
                changed = True
            if changed:
                save_agents(cleaned)
            return cleaned
    except Exception:
        return DEFAULT_AGENTS


def save_agents(agents_list):
    with open(AGENTS_PATH, "w", encoding="utf-8") as f:
        json.dump(agents_list, f, ensure_ascii=False, indent=2)


def push_js(code: str):
    if window:
        try:
            window.evaluate_js(code)
        except Exception as e:
            print("JS 호출 오류:", e)


class BridgeAPI:
    def get_init_status(self):
        return {
            "has_key": bool(GEMINI_KEY),
            "masked_key": (GEMINI_KEY[:6] + "..." + GEMINI_KEY[-4:]) if len(GEMINI_KEY) > 10 else "",
            "has_creds": os.path.exists(os.path.join(BASE_DIR, "credentials.json")),
            "google_email": get_connected_google_email(),
            "chrome_profile": os.getenv("CHROME_PROFILE", "Default"),
            "agents": load_agents(),
            "available_tools": list(discover_all_tools().keys()),
            "saved_rooms": load_all_room_txts(),
        }

    def save_room_log(self, room_id: str, title: str, messages: list):
        save_room_txt(room_id, title, messages)
        return {"ok": True}

    def delete_room_log(self, room_id: str):
        path = _safe_room_txt_path(room_id)
        if os.path.exists(path):
            try:
                os.remove(path)
            except Exception as e:
                return {"ok": False, "error": str(e)}
        return {"ok": True}

    def save_settings(self, api_key: str, chrome_profile: str):
        global GEMINI_KEY
        if not os.path.exists(ENV_PATH):
            open(ENV_PATH, "w", encoding="utf-8").close()
        if api_key and api_key.strip():
            GEMINI_KEY = api_key.strip()
            set_key(ENV_PATH, "GEMINI_API_KEY", GEMINI_KEY)
        prof = (chrome_profile or "Default").strip()
        os.environ["CHROME_PROFILE"] = prof
        set_key(ENV_PATH, "CHROME_PROFILE", prof)
        return self.get_init_status()

    def test_api_connection(self, test_key: str = ""):
        key_to_use = test_key.strip() if test_key and test_key.strip() else GEMINI_KEY
        if not key_to_use:
            return {"ok": False, "message": "테스트할 API 키가 입력되지 않았습니다."}
        if key_to_use.startswith("gsk_"):
            models = fetch_active_groq_models(key_to_use)
            return {"ok": True, "message": f"Groq 연결 성공! 활성 모델: {models[0]}"}
        for m in FREE_MODEL_CANDIDATES:
            try:
                llm = ChatGoogleGenerativeAI(model=m, google_api_key=key_to_use, temperature=0, timeout=15, max_retries=1)
                llm.invoke("ping")
                return {"ok": True, "message": f"연결 성공! ({m} 응답 정상)"}
            except Exception as e:
                last_err = str(e)
        return {"ok": False, "message": f"연결 실패: {last_err}"}

    def upsert_agent(self, agent_data: dict):
        agents = load_agents()
        idx = next((i for i, a in enumerate(agents) if a["id"] == agent_data["id"]), -1)
        if idx >= 0:
            if not agent_data.get("api_key"):
                agent_data["api_key"] = agents[idx].get("api_key", "")
            if not agent_data.get("avatar_img") and not agent_data.get("clear_avatar"):
                agent_data["avatar_img"] = agents[idx].get("avatar_img", "")
            agent_data.pop("clear_avatar", None)
            agents[idx] = agent_data
        else:
            agent_data.pop("clear_avatar", None)
            agents.append(agent_data)
        save_agents(agents)
        return agents

    def delete_agent(self, agent_id: str):
        agents = [a for a in load_agents() if a["id"] != agent_id]
        if not agents:
            agents = DEFAULT_AGENTS
        save_agents(agents)
        return agents

    def rollback_code(self):
        return rollback_latest_backup()

    def restart_app(self):
        def _do_restart():
            time.sleep(0.4)
            keyboard.unhook_all()
            os.execv(sys.executable, [sys.executable] + sys.argv)
        threading.Thread(target=_do_restart, daemon=True).start()

    def switch_google_account(self):
        try:
            email = login_new_google_account()
            return {"ok": True, "email": email, "status": self.get_init_status()}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def fetch_calendar_list(self):
        try:
            service = get_calendar_service()
            now = datetime.datetime.utcnow().isoformat() + "Z"
            res = service.events().list(
                calendarId="primary", timeMin=now, maxResults=15, singleEvents=True, orderBy="startTime"
            ).execute()
            return {
                "ok": True,
                "events": [
                    {"summary": e.get("summary", "(제목 없음)"), "start": e["start"].get("dateTime", e["start"].get("date"))}
                    for e in res.get("items", [])
                ],
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def open_project_folder(self):
        os.startfile(BASE_DIR)

    def hide_to_background(self):
        global is_visible
        if window:
            window.hide()
            is_visible = False

    def quit_app(self):
        keyboard.unhook_all()
        if window:
            window.destroy()
        os._exit(0)

    def send_command(self, room_id: str, target_agent_id: str, user_text: str, image_data_url: str = ""):
        print(f"[명령 수신] 대상={target_agent_id} | 이미지첨부={bool(image_data_url)} | 내용={user_text}")
        threading.Thread(
            target=self._run_agent,
            args=(room_id, target_agent_id, user_text, image_data_url),
            daemon=True,
        ).start()

    def _run_agent(self, room_id: str, target_agent_id: str, user_text: str, image_data_url: str = ""):
        agents = [a for a in load_agents() if a.get("enabled", True)]
        if not agents:
            agents = DEFAULT_AGENTS

        if target_agent_id == "team":
            selected = agents[0]
        else:
            selected = next((a for a in agents if a["id"] == target_agent_id), agents[0])

        is_groq = (
            selected.get("api_key", "").strip().startswith("gsk_")
            or "groq" in selected.get("name", "").lower()
            or selected["id"] == "groq"
        )
        # 이미지가 첨부된 경우 비전 지원이 확실한 Gemini로 자동 라우팅
        if image_data_url and is_groq and GEMINI_KEY:
            gemini_ag = next((a for a in agents if a["id"] == "gemini"), None)
            if gemini_ag:
                selected = gemini_ag
                is_groq = False

        active_key = selected.get("api_key", "").strip() or (GROQ_KEY if is_groq else GEMINI_KEY)

        if not active_key:
            msg = json.dumps("API 키가 없습니다. 에이전트 편집 또는 [🔑 API 키·계정 연결]에서 키를 등록해 주세요.")
            push_js(f"onAgentReply({json.dumps(room_id)}, '시스템', '⚠️', {msg}, true, '')")
            return

        push_js(f"highlightAgent({json.dumps(selected['id'])}, true)")
        push_js(f"onAgentProgress({json.dumps(room_id)}, {json.dumps(selected['name'])}, '🧠 작업방 대화 기록(메모리) 및 모델 확인 중...')")

        all_tools = discover_all_tools()
        selected_tools = [all_tools[t] for t in selected.get("tools", []) if t in all_tools]

        now_kst = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S (%A)")
        team_roster = "\n".join([f"- {a['name']} ({a['role']}): {a['prompt']}" for a in agents])
        room_memory = read_room_memory_text(room_id)
        memory_block = f"\n[이 작업방의 이전 대화 기록 (.txt 메모리)]\n{room_memory}\n" if room_memory else ""

        system_prompt = (
            f"당신의 이름은 '{selected['name']}'이며 역할은 '{selected['role']}'입니다. 현재 한국 시각은 {now_kst}입니다.\n"
            f"[당신의 행동 지침]\n{selected.get('prompt', '')}\n\n"
            f"[현재 팀 에이전트 구성]\n{team_roster}\n"
            f"{memory_block}"
            "이전 대화 기록이 있다면 자연스럽게 맥락을 이어서 답변하고, 첨부된 이미지가 있다면 세밀하게 분석해 응답하세요."
        )

        # 멀티모달 HumanMessage 구성
        if image_data_url and image_data_url.startswith("data:image"):
            user_msg = HumanMessage(
                content=[
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": image_data_url}},
                ]
            )
        else:
            user_msg = HumanMessage(content=user_text)

        pref_model = selected.get("model", "auto")
        if is_groq:
            live_groq_models = fetch_active_groq_models(active_key)
            candidates = ([pref_model] + [m for m in live_groq_models if m != pref_model]) if pref_model != "auto" else live_groq_models
        else:
            candidates = ([pref_model] + [m for m in FREE_MODEL_CANDIDATES if m != pref_model]) if pref_model != "auto" else FREE_MODEL_CANDIDATES

        last_error = ""
        for model_name in candidates:
            try:
                if is_groq:
                    push_js(f"onAgentProgress({json.dumps(room_id)}, {json.dumps(selected['name'])}, {json.dumps(f'⚡ Groq ({model_name}) 초고속 실행 중...')})")
                    llm = ChatGroq(
                        model=model_name,
                        api_key=active_key,
                        temperature=0,
                        max_tokens=800,
                        timeout=20,
                        max_retries=1,
                    )
                else:
                    push_js(f"onAgentProgress({json.dumps(room_id)}, {json.dumps(selected['name'])}, {json.dumps(f'⚡ {model_name} 모델로 작업 실행 중...')})")
                    llm = ChatGoogleGenerativeAI(
                        model=model_name,
                        google_api_key=active_key,
                        temperature=0,
                        timeout=30,
                        max_retries=1,
                    )

                if selected_tools:
                    agent = create_react_agent(llm, selected_tools, prompt=system_prompt)
                    final_content = ""
                    for step in agent.stream({"messages": [user_msg]}, stream_mode="updates"):
                        if "agent" in step:
                            msg = step["agent"]["messages"][-1]
                            if getattr(msg, "tool_calls", None):
                                for tc in msg.tool_calls:
                                    t_name = tc.get("name", "")
                                    t_args = tc.get("args", {})
                                    desc = TOOL_STEP_LABELS.get(t_name, f"🔧 {t_name} 실행 중")
                                    detail = f" ({t_args.get('filename') or t_args.get('target') or t_args.get('folder_name') or ''})" if t_args else ""
                                    push_js(f"onAgentProgress({json.dumps(room_id)}, {json.dumps(selected['name'])}, {json.dumps(desc + detail)})")
                            elif msg.content:
                                final_content = msg.content
                        elif "tools" in step:
                            push_js(f"onAgentProgress({json.dumps(room_id)}, {json.dumps(selected['name'])}, '✅ 도구 실행 완료! 결과 정리 및 응답 작성 중...')")
                    raw_content = final_content
                else:
                    res = llm.invoke([SystemMessage(content=system_prompt), user_msg])
                    raw_content = res.content

                if isinstance(raw_content, list):
                    reply = "\n".join(
                        part.get("text", str(part)) if isinstance(part, dict) else str(part)
                        for part in raw_content
                    )
                else:
                    reply = str(raw_content)

                push_js(f"highlightAgent({json.dumps(selected['id'])}, false)")
                sender_label = f"{selected['name']} ({model_name})"
                avatar_img = selected.get("avatar_img", "")
                push_js(
                    f"onAgentReply({json.dumps(room_id)}, {json.dumps(sender_label)}, "
                    f"{json.dumps(selected['icon'])}, {json.dumps(reply)}, false, {json.dumps(avatar_img)})"
                )
                return
            except Exception as e:
                last_error = str(e)
                push_js(f"onAgentProgress({json.dumps(room_id)}, {json.dumps(selected['name'])}, {json.dumps(f'⚠️ {model_name} 오류로 다음 모델로 전환 중...')})")
                continue

        push_js(f"highlightAgent({json.dumps(selected['id'])}, false)")
        err_msg = f"[{selected['name']}] 모델 호출 실패:\n{last_error}"
        push_js(f"onAgentReply({json.dumps(room_id)}, '오류', '⚠️', {json.dumps(err_msg)}, true, '')")


def toggle_window():
    global is_visible
    if not window:
        return
    if is_visible:
        window.hide()
        is_visible = False
    else:
        window.show()
        window.restore()
        is_visible = True


def on_closing():
    global is_visible
    if window:
        window.hide()
        is_visible = False
    return False


if __name__ == "__main__":
    api = BridgeAPI()
    window = webview.create_window(
        title="Agents Room - AI Team Workspace",
        url=UI_PATH,
        js_api=api,
        width=1180,
        height=760,
        min_size=(960, 620),
        background_color="#1e1e28",
    )
    window.events.closing += on_closing
    keyboard.add_hotkey("ctrl+space", toggle_window, suppress=False)
    webview.start()