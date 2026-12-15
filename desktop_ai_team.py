import os
import time
import json
import subprocess
import webbrowser
import threading
import datetime
import pyperclip
import pyautogui
import pygetwindow as gw
import keyboard
import webview
from dotenv import load_dotenv, set_key
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# 1. 환경변수(.env) 로드
ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
load_dotenv(ENV_PATH)

SCOPES = ["https://www.googleapis.com/auth/calendar"]
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
ONEAGENT_OFFSET_Y = int(os.getenv("ONEAGENT_OFFSET_Y", "95"))

window = None
is_visible = True

def push_ui_event(js_code: str):
    if window:
        try:
            window.evaluate_js(js_code)
        except Exception:
            pass

# 2. 구글 캘린더 인증
def get_calendar_service():
    creds = None
    if os.path.exists("token.json"):
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists("credentials.json"):
                raise FileNotFoundError("폴더에 credentials.json 파일이 없습니다.")
            flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            creds = flow.run_local_server(port=0)
        with open("token.json", "w") as token:
            token.write(creds.to_json())
    return build("calendar", "v3", credentials=creds)

# 3. 실제 실행 도구들
@tool
def open_pc_item(target_type: str, target: str) -> str:
    """윈도우 프로그램, 폴더 경로, 또는 웹사이트 URL을 즉시 엽니다.
    - target_type: 'app' (프로그램), 'folder' (폴더), 'url' (웹사이트) 중 하나
    - target: 실행할 대상 (예: 'notepad', 'calc', 'chrome', 'explorer', 'C:\\Users', 'https://youtube.com')
    """
    push_ui_event("setAgentState('oneagent', '앱/폴더 실행 중...')")
    try:
        t = target.strip()
        if target_type == "url":
            if not t.startswith("http"):
                t = "https://" + t
            webbrowser.open(t)
            return f"웹사이트를 열었습니다: {t}"
        elif target_type == "folder":
            expanded = os.path.expandvars(os.path.expanduser(t))
            if t.lower() in ["desktop", "바탕화면"]:
                expanded = os.path.join(os.path.expanduser("~"), "Desktop")
                if not os.path.exists(expanded):
                    expanded = os.path.join(os.path.expanduser("~"), "OneDrive", "바탕 화면")
            elif t.lower() in ["downloads", "다운로드"]:
                expanded = os.path.join(os.path.expanduser("~"), "Downloads")
            os.startfile(expanded)
            return f"폴더를 열었습니다: {expanded}"
        else:
            # 흔한 프로그램 이름 매핑
            app_map = {
                "메모장": "notepad.exe",
                "계산기": "calc.exe",
                "크롬": "chrome.exe",
                "그림판": "mspaint.exe",
                "탐색기": "explorer.exe",
                "cmd": "cmd.exe",
                "파워셀": "powershell.exe",
            }
            cmd = app_map.get(t.lower(), t)
            subprocess.Popen(cmd, shell=True)
            return f"프로그램을 실행했습니다: {cmd}"
    except Exception as e:
        return f"실행 실패 ({target}): {str(e)}"

@tool
def run_oneagent_pc_task(command: str) -> str:
    """복잡한 화면 조작, 웹 검색 후 정리, 여러 단계의 파일 작업이 필요할 때 원에이전트(OneAgent)에 작업을 지시합니다."""
    push_ui_event("setAgentState('oneagent', 'OneAgent에 작업 전달 중...')")
    try:
        windows = gw.getWindowsWithTitle("OneAgent")
        if not windows:
            return "[원에이전트 오류] 실행 중인 OneAgent 창을 찾을 수 없습니다. 원에이전트 앱을 먼저 켜주세요."
        
        win = windows[0]
        if win.isMinimized:
            win.restore()
        win.activate()
        time.sleep(0.5)

        input_x = win.left + int(win.width * 0.5)
        input_y = win.top + win.height - ONEAGENT_OFFSET_Y
        pyautogui.click(input_x, input_y)
        time.sleep(0.2)

        pyperclip.copy(command)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.2)
        pyautogui.press("enter")
        return f"[원에이전트 실행 완료] OneAgent에 '{command}' 작업을 전달했습니다."
    except Exception as e:
        return f"[원에이전트 오류] {str(e)}"

@tool
def get_upcoming_events(max_results: int = 10) -> str:
    """구글 캘린더와 피클에 등록된 다가오는 일정을 조회합니다."""
    push_ui_event("setAgentState('pickle', '일정 조회 중...')")
    try:
        service = get_calendar_service()
        now = datetime.datetime.utcnow().isoformat() + "Z"
        events_result = (
            service.events()
            .list(
                calendarId="primary",
                timeMin=now,
                maxResults=max_results,
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
        events = events_result.get("items", [])
        if not events:
            return "다가오는 일정이 없습니다."
        return "\n".join(
            f"- {e['start'].get('dateTime', e['start'].get('date'))} : {e.get('summary', '(제목 없음)')}"
            for e in events
        )
    except Exception as e:
        return f"일정 조회 실패: {str(e)}"

@tool
def create_calendar_event(summary: str, start_iso: str, end_iso: str, description: str = "") -> str:
    """구글 캘린더와 피클에 새 일정을 등록합니다. start_iso, end_iso는 ISO 8601 형식(예: '2026-12-16T15:00:00+09:00')입니다."""
    push_ui_event("setAgentState('pickle', '일정 등록 중...')")
    try:
        service = get_calendar_service()
        event = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": start_iso, "timeZone": "Asia/Seoul"},
            "end": {"dateTime": end_iso, "timeZone": "Asia/Seoul"},
        }
        service.events().insert(calendarId="primary", body=event).execute()
        return f"일정 등록 완료: '{summary}' ({start_iso})"
    except Exception as e:
        return f"일정 등록 실패: {str(e)}"

# 4. Python <-> HTML 브릿지 API
class BridgeAPI:
    def get_init_status(self):
        return {
            "has_key": bool(GEMINI_KEY),
            "masked_key": (GEMINI_KEY[:6] + "..." + GEMINI_KEY[-4:]) if len(GEMINI_KEY) > 10 else "",
            "has_creds": os.path.exists("credentials.json"),
            "has_token": os.path.exists("token.json"),
            "offset_y": ONEAGENT_OFFSET_Y,
        }

    def save_settings(self, api_key: str, offset_y: int):
        global GEMINI_KEY, ONEAGENT_OFFSET_Y
        if not os.path.exists(ENV_PATH):
            with open(ENV_PATH, "w", encoding="utf-8") as f:
                f.write("")
        if api_key.strip():
            GEMINI_KEY = api_key.strip()
            set_key(ENV_PATH, "GEMINI_API_KEY", GEMINI_KEY)
        ONEAGENT_OFFSET_Y = int(offset_y)
        set_key(ENV_PATH, "ONEAGENT_OFFSET_Y", str(ONEAGENT_OFFSET_Y))
        return self.get_init_status()

    def fetch_calendar_list(self):
        """일정 탭 클릭 시 구글 캘린더 데이터를 JSON 리스트로 반환"""
        try:
            service = get_calendar_service()
            now = datetime.datetime.utcnow().isoformat() + "Z"
            events_result = (
                service.events()
                .list(calendarId="primary", timeMin=now, maxResults=15, singleEvents=True, orderBy="startTime")
                .execute()
            )
            items = events_result.get("items", [])
            return {
                "ok": True,
                "events": [
                    {
                        "summary": e.get("summary", "(제목 없음)"),
                        "start": e["start"].get("dateTime", e["start"].get("date")),
                        "link": e.get("htmlLink", ""),
                    }
                    for e in items
                ],
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def open_oneagent(self):
        windows = gw.getWindowsWithTitle("OneAgent")
        if windows:
            win = windows[0]
            if win.isMinimized:
                win.restore()
            win.activate()
            return "OneAgent 창을 활성화했습니다."
        return "실행 중인 OneAgent 창이 없습니다."

    def open_project_folder(self):
        os.startfile(os.path.dirname(os.path.abspath(__file__)))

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

    def send_command(self, room_id: str, user_text: str):
        threading.Thread(target=self._run_agent, args=(room_id, user_text), daemon=True).start()

    def _run_agent(self, room_id: str, user_text: str):
        if not GEMINI_KEY:
            err = json.dumps("API 키가 없습니다. 왼쪽 하단 [⚙️ 설정]에서 Gemini API 키를 먼저 저장해 주세요.")
            push_ui_event(f"onAgentReply({json.dumps(room_id)}, '시스템', {err}, true)")
            return

        push_ui_event("setAgentState('gemini', '작업 분석 및 배분 중...')")
        try:
            now_kst = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S (%A)")
            supervisor = ChatGoogleGenerativeAI(model="gemini-2.5-flash", google_api_key=GEMINI_KEY, temperature=0)
            tools = [open_pc_item, run_oneagent_pc_task, get_upcoming_events, create_calendar_event]
            system_msg = (
                f"당신은 사용자의 PC와 일정을 총괄하는 데스크톱 AI 팀장(Gemini)입니다. 현재 한국 시각은 {now_kst}입니다.\n"
                "1) 단순 프로그램(메모장, 크롬, 계산기 등), 폴더(바탕화면, 다운로드), 웹사이트 열기는 즉시 'open_pc_item'으로 실행하세요.\n"
                "2) 화면을 보고 클릭하거나 파일을 정리하는 등 복합 PC 조작은 'run_oneagent_pc_task'에 전달하세요.\n"
                "3) 일정 조회는 'get_upcoming_events', 일정 추가는 'create_calendar_event'(ISO 8601 +09:00 형식)를 사용하세요."
            )
            agent = create_react_agent(supervisor, tools, prompt=system_msg)
            res = agent.invoke({"messages": [("user", user_text)]})
            reply = res["messages"][-1].content
            push_ui_event("setAgentState('done', '모든 단계 완료')")
            push_ui_event(f"onAgentReply({json.dumps(room_id)}, 'Gemini 팀장', {json.dumps(reply)}, false)")
        except Exception as e:
            push_ui_event("setAgentState('idle', '대기 중')")
            push_ui_event(f"onAgentReply({json.dumps(room_id)}, '시스템 오류', {json.dumps(str(e))}, true)")

# 5. 인터랙티브 Agents Room UI
HTML_UI = """
<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<style>
  :root {
    --bg-sidebar: #181820;
    --bg-main: #1e1e28;
    --bg-panel: #1a1a23;
    --bg-card: #252532;
    --bg-input: #262634;
    --border: #2e2e3e;
    --accent: #6c63ff;
    --accent-hover: #5a52e0;
    --text-primary: #f1f1f5;
    --text-secondary: #8e8ea0;
    --green: #34d399;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: 'Malgun Gothic', -apple-system, sans-serif; }
  body { background: var(--bg-main); color: var(--text-primary); height: 100vh; display: flex; overflow: hidden; user-select: none; }

  /* 1. 왼쪽 사이드바 */
  .sidebar { width: 240px; background: var(--bg-sidebar); border-right: 1px solid var(--border); display: flex; flex-direction: column; padding: 16px 12px; }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 16px; padding: 4px 8px 16px; }
  .brand-icon { width: 28px; height: 28px; background: var(--accent); border-radius: 8px; display: flex; align-items: center; justify-content: center; font-size: 15px; }
  .new-room-btn { background: var(--accent); color: #fff; border: none; border-radius: 8px; padding: 10px 12px; font-size: 13px; font-weight: 600; cursor: pointer; display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; transition: 0.15s; }
  .new-room-btn:hover { background: var(--accent-hover); }
  .nav-item { display: flex; align-items: center; gap: 10px; padding: 8px 10px; border-radius: 7px; color: var(--text-secondary); font-size: 13px; cursor: pointer; margin-bottom: 2px; }
  .nav-item:hover, .nav-item.active { background: #262633; color: var(--text-primary); }
  .section-title { font-size: 11px; color: #68687a; font-weight: 600; padding: 14px 10px 6px; letter-spacing: 0.5px; }
  .room-list { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 2px; }
  .room-item { display: flex; align-items: center; justify-content: space-between; padding: 8px 10px; border-radius: 7px; font-size: 13px; color: var(--text-secondary); cursor: pointer; }
  .room-item:hover { background: #232330; color: #ddd; }
  .room-item.active { background: #282838; color: #fff; font-weight: 600; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--accent); }
  .sidebar-footer { margin-top: 10px; border-top: 1px solid var(--border); padding-top: 12px; display: flex; align-items: center; justify-content: space-between; }
  .user-info { display: flex; align-items: center; gap: 8px; font-size: 12px; }
  .avatar-sm { width: 28px; height: 28px; border-radius: 50%; background: #323244; display: flex; align-items: center; justify-content: center; font-size: 13px; }
  .gear-btn { background: transparent; border: none; color: var(--text-secondary); font-size: 16px; cursor: pointer; padding: 6px; border-radius: 6px; }
  .gear-btn:hover { background: #282838; color: #fff; }

  /* 2. 중앙 워크스페이스 */
  .main { flex: 1; display: flex; flex-direction: column; min-width: 0; }
  .topbar { height: 54px; border-bottom: 1px solid var(--border); display: flex; align-items: center; justify-content: space-between; padding: 0 22px; }
  .topbar-left { display: flex; align-items: center; gap: 10px; }
  .room-title { font-size: 15px; font-weight: 700; }
  .badge { background: #2a2a3c; color: #a5a5c0; font-size: 11px; padding: 3px 8px; border-radius: 12px; }
  .icon-btn { background: #262634; border: 1px solid var(--border); color: var(--text-secondary); padding: 5px 10px; border-radius: 6px; font-size: 12px; cursor: pointer; }
  .icon-btn:hover { color: #fff; border-color: #45455e; }

  /* 상단 에이전트 파이프라인 */
  .pipeline { display: flex; align-items: center; justify-content: center; gap: 18px; padding: 18px 16px 14px; border-bottom: 1px solid var(--border); background: #1b1b24; }
  .agent-node { display: flex; flex-direction: column; align-items: center; width: 110px; cursor: pointer; transition: 0.2s; }
  .agent-node:hover { transform: translateY(-2px); }
  .agent-avatar { width: 54px; height: 54px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 24px; position: relative; border: 2px solid transparent; transition: 0.25s; }
  .agent-node.active .agent-avatar { border-color: #fff; transform: scale(1.07); box-shadow: 0 0 20px rgba(108, 99, 255, 0.6); }
  .av-gemini { background: radial-gradient(circle at 30% 30%, #60a5fa, #2563eb); }
  .av-oneagent { background: radial-gradient(circle at 30% 30%, #c084fc, #7c3aed); }
  .av-pickle { background: radial-gradient(circle at 30% 30%, #4ade80, #16a34a); }
  .status-pill { position: absolute; bottom: -2px; right: -2px; width: 16px; height: 16px; border-radius: 50%; background: #252532; border: 2px solid #1b1b24; display: flex; align-items: center; justify-content: center; font-size: 9px; }
  .agent-name { font-size: 13px; font-weight: 700; margin-top: 6px; }
  .agent-role { font-size: 11px; color: var(--text-secondary); margin-top: 2px; }
  .connector { width: 44px; border-top: 1.5px dashed #44445a; margin-bottom: 24px; position: relative; }
  .connector::after { content: '›'; position: absolute; right: -4px; top: -11px; color: #55556e; font-size: 14px; }

  /* 탭 */
  .tabs { display: flex; gap: 20px; padding: 0 24px; border-bottom: 1px solid var(--border); font-size: 13px; }
  .tab { padding: 10px 2px; color: var(--text-secondary); cursor: pointer; border-bottom: 2px solid transparent; }
  .tab.active { color: #fff; border-bottom-color: var(--accent); font-weight: 600; }

  /* 뷰 전환 영역 */
  .view-container { flex: 1; display: flex; flex-direction: column; overflow: hidden; }
  .chat-feed { flex: 1; overflow-y: auto; padding: 20px 24px; display: flex; flex-direction: column; gap: 16px; }
  .msg-row { display: flex; gap: 12px; align-items: flex-start; }
  .msg-avatar { width: 32px; height: 32px; border-radius: 50%; background: #2c2c3d; display: flex; align-items: center; justify-content: center; font-size: 14px; flex-shrink: 0; margin-top: 2px; }
  .msg-body { flex: 1; }
  .msg-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
  .msg-sender { font-size: 13px; font-weight: 700; }
  .msg-route { font-size: 12px; color: var(--accent); }
  .msg-time { font-size: 11px; color: #68687a; }
  .msg-text { font-size: 13.5px; line-height: 1.55; color: #e2e2ec; white-space: pre-wrap; user-select: text; }

  /* 일정 탭 전용 뷰 */
  .calendar-view { flex: 1; overflow-y: auto; padding: 22px 24px; display: none; flex-direction: column; gap: 12px; }
  .cal-card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; display: flex; justify-content: space-between; align-items: center; }
  .cal-title { font-size: 14px; font-weight: 700; margin-bottom: 4px; }
  .cal-time { font-size: 12px; color: var(--green); }

  /* 빠른 실행 칩 & 입력창 */
  .quick-bar { display: flex; gap: 8px; padding: 10px 22px 0; flex-wrap: wrap; }
  .chip { background: #252533; border: 1px solid var(--border); color: #c4c4d6; font-size: 11.5px; padding: 5px 10px; border-radius: 14px; cursor: pointer; transition: 0.15s; }
  .chip:hover { border-color: var(--accent); color: #fff; }

  .input-area { padding: 10px 22px 18px; }
  .input-box { background: var(--bg-input); border: 1px solid var(--border); border-radius: 12px; padding: 10px 14px; display: flex; align-items: center; gap: 10px; }
  .input-box:focus-within { border-color: var(--accent); }
  .mention-tag { background: #31304d; color: #a5a1ff; font-size: 12px; font-weight: 600; padding: 4px 8px; border-radius: 6px; cursor: pointer; }
  .chat-input { flex: 1; background: transparent; border: none; color: #fff; font-size: 13.5px; outline: none; }
  .send-btn { width: 32px; height: 32px; border-radius: 50%; background: var(--accent); border: none; color: #fff; font-size: 15px; cursor: pointer; display: flex; align-items: center; justify-content: center; }
  .send-btn:disabled { background: #38384a; cursor: not-allowed; }

  /* 3. 오른쪽 작업 관리 패널 */
  .right-panel { width: 270px; background: var(--bg-panel); border-left: 1px solid var(--border); padding: 18px 16px; display: flex; flex-direction: column; gap: 16px; }
  .panel-title { font-size: 14px; font-weight: 700; }
  .status-card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 14px; }
  .status-card-title { font-size: 13px; font-weight: 700; margin-bottom: 6px; }
  .status-card-desc { font-size: 12px; color: var(--text-secondary); line-height: 1.45; margin-bottom: 12px; }
  .btn-primary-full { width: 100%; background: var(--accent); color: #fff; border: none; border-radius: 7px; padding: 8px; font-size: 12px; font-weight: 600; cursor: pointer; margin-bottom: 6px; }
  .btn-primary-full:hover { background: var(--accent-hover); }
  .btn-secondary-full { width: 100%; background: #2d2d3d; color: #d4d4e0; border: 1px solid var(--border); border-radius: 7px; padding: 8px; font-size: 12px; cursor: pointer; }
  .btn-secondary-full:hover { background: #363649; }

  .step-header { display: flex; justify-content: space-between; font-size: 12px; font-weight: 700; margin-bottom: 10px; }
  .step-list { display: flex; flex-direction: column; gap: 10px; }
  .step-item { display: flex; align-items: center; justify-content: space-between; font-size: 12.5px; color: var(--text-secondary); }
  .step-item.active { color: #fff; font-weight: 600; }
  .step-item.done { color: var(--green); }
  .step-left { display: flex; align-items: center; gap: 8px; }
  .circle { width: 13px; height: 13px; border-radius: 50%; border: 1.5px solid #55556e; display: inline-block; }
  .step-item.active .circle { border-color: var(--accent); background: rgba(108,99,255,0.3); }
  .step-item.done .circle { border-color: var(--green); background: var(--green); }

  .meta-box { border-top: 1px solid var(--border); padding-top: 12px; display: flex; flex-direction: column; gap: 8px; font-size: 12px; }
  .meta-row { display: flex; justify-content: space-between; color: var(--text-secondary); }
  .meta-val { color: #d4d4e0; font-weight: 600; }
  .quit-link { margin-top: auto; text-align: center; color: #f87171; font-size: 12px; cursor: pointer; padding: 8px; border-radius: 6px; }
  .quit-link:hover { background: rgba(248, 113, 113, 0.1); }

  /* 모달 (설정 / 에이전트 상세 창) */
  .modal-backdrop { position: fixed; inset: 0; background: rgba(0,0,0,0.65); display: none; align-items: center; justify-content: center; z-index: 100; }
  .modal-box { background: #22222e; border: 1px solid #3a3a4e; border-radius: 14px; width: 440px; padding: 22px; box-shadow: 0 20px 50px rgba(0,0,0,0.5); }
  .modal-title { font-size: 16px; font-weight: 700; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; }
  .form-group { margin-bottom: 14px; }
  .form-label { display: block; font-size: 12px; color: var(--text-secondary); margin-bottom: 6px; }
  .form-input { width: 100%; background: #181822; border: 1px solid var(--border); border-radius: 8px; padding: 9px 12px; color: #fff; font-size: 13px; outline: none; }
  .form-input:focus { border-color: var(--accent); }
  .modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 18px; }
</style>
</head>
<body>

  <!-- 왼쪽 사이드바 -->
  <div class="sidebar">
    <div class="brand">
      <div class="brand-icon">🤖</div>
      <span>Agents Room</span>
    </div>
    <button class="new-room-btn" onclick="createNewRoom()">
      <span>+ 새 작업방</span>
      <span style="font-size:11px; opacity:0.85;">Ctrl+Space</span>
    </button>

    <div class="nav-item" onclick="openOneAgent()">🖥️ OneAgent 앱 열기</div>
    <div class="nav-item" onclick="openProjectFolder()">📂 프로젝트 폴더 열기</div>
    <div class="nav-item" onclick="openSettingsModal()">⚙️ API 및 좌표 설정</div>

    <div class="section-title">작업방 목록</div>
    <div class="room-list" id="roomList"></div>

    <div class="sidebar-footer">
      <div class="user-info">
        <div class="avatar-sm">👤</div>
        <div>
          <div style="font-weight:700; color:#fff;">관리자</div>
          <div style="font-size:11px; color:#8e8ea0;" id="sysStatusText">확인 중...</div>
        </div>
      </div>
      <button class="gear-btn" title="설정 열기" onclick="openSettingsModal()">⚙️</button>
    </div>
  </div>

  <!-- 중앙 워크스페이스 -->
  <div class="main">
    <div class="topbar">
      <div class="topbar-left">
        <span class="room-title" id="currentRoomTitle">PC 제어 및 일정 관리</span>
        <span class="badge" id="topBadge">대기 중</span>
      </div>
      <div style="display:flex; gap:8px;">
        <button class="icon-btn" onclick="hideWindow()">숨기기 (Ctrl+Space)</button>
      </div>
    </div>

    <!-- 상단 3인 에이전트 파이프라인 (클릭 시 멘션 자동 입력) -->
    <div class="pipeline">
      <div class="agent-node" id="node-gemini" onclick="setMention('@Gemini')">
        <div class="agent-avatar av-gemini">🧠<div class="status-pill">⚡</div></div>
        <div class="agent-name">Gemini</div>
        <div class="agent-role">총괄 지휘 · 분석</div>
      </div>
      <div class="connector"></div>
      <div class="agent-node" id="node-oneagent" onclick="setMention('@OneAgent')">
        <div class="agent-avatar av-oneagent">🖥️<div class="status-pill">🖱️</div></div>
        <div class="agent-name">OneAgent</div>
        <div class="agent-role">PC 화면 · 앱 조작</div>
      </div>
      <div class="connector"></div>
      <div class="agent-node" id="node-pickle" onclick="setMention('@Pickle')">
        <div class="agent-avatar av-pickle">🥒<div class="status-pill">📅</div></div>
        <div class="agent-name">Pickle</div>
        <div class="agent-role">구글 캘린더 · 일정</div>
      </div>
    </div>

    <div class="tabs">
      <div class="tab active" id="tab-chat" onclick="switchTab('chat')">팀 대화</div>
      <div class="tab" id="tab-cal" onclick="switchTab('cal')">📅 피클 · 캘린더 일정</div>
    </div>

    <!-- 탭 1: 팀 대화 뷰 -->
    <div class="view-container" id="view-chat">
      <div class="chat-feed" id="chatFeed"></div>

      <div class="quick-bar">
        <span class="chip" onclick="quickPrompt('크롬이랑 메모장 열어줘')">🌐 크롬+메모장 열기</span>
        <span class="chip" onclick="quickPrompt('바탕화면 폴더 열어줘')">📁 바탕화면 폴더 열기</span>
        <span class="chip" onclick="quickPrompt('이번 주 다가오는 일정 전부 알려줘')">📅 이번 주 일정 조회</span>
        <span class="chip" onclick="quickPrompt('내일 오후 3시에 팀 미팅 1시간 일정 피클에 추가해줘')">➕ 내일 3시 일정 등록</span>
      </div>

      <div class="input-area">
        <div class="input-box">
          <span class="mention-tag" id="mentionTag" onclick="setMention('@Team')">@Team</span>
          <input type="text" class="chat-input" id="cmdInput" placeholder="지시할 내용을 입력하세요 (예: 유튜브 열어줘, 내일 일정 추가해줘)..." onkeydown="if(event.key==='Enter') sendMessage()">
          <button class="send-btn" id="sendBtn" onclick="sendMessage()">↑</button>
        </div>
      </div>
    </div>

    <!-- 탭 2: 일정 뷰 -->
    <div class="calendar-view" id="view-cal">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
        <span style="font-size:15px; font-weight:700;">다가오는 구글 캘린더 · 피클 일정</span>
        <button class="icon-btn" onclick="loadCalendarTab()">🔄 새로고침</button>
      </div>
      <div id="calendarListArea" style="display:flex; flex-direction:column; gap:10px;"></div>
    </div>
  </div>

  <!-- 오른쪽 작업 관리 패널 -->
  <div class="right-panel">
    <div class="panel-title">작업 관리</div>

    <div class="status-card">
      <div class="status-card-title" id="cardTitle">🟢 에이전트 대기 중</div>
      <div class="status-card-desc" id="cardDesc">명령을 입력하면 Gemini 팀장이 판단하여 PC 앱 실행, OneAgent 또는 Pickle 캘린더에 자동 배분합니다.</div>
      <button class="btn-primary-full" onclick="switchTab('cal')">📅 피클 · 캘린더 일정 보기</button>
      <button class="btn-secondary-full" onclick="openOneAgent()">🖥️ OneAgent 창 앞으로 띄우기</button>
    </div>

    <div>
      <div class="step-header">
        <span>작업 단계</span>
        <span style="color:#8e8ea0;" id="stepCount">0/3</span>
      </div>
      <div class="step-list">
        <div class="step-item" id="step-1">
          <div class="step-left"><span class="circle"></span><span>명령 분석 및 라우팅</span></div>
          <span>Gemini ›</span>
        </div>
        <div class="step-item" id="step-2">
          <div class="step-left"><span class="circle"></span><span>PC 앱 · 화면 제어</span></div>
          <span>OneAgent ›</span>
        </div>
        <div class="step-item" id="step-3">
          <div class="step-left"><span class="circle"></span><span>일정 동기화</span></div>
          <span>Pickle ›</span>
        </div>
      </div>
    </div>

    <div class="meta-box">
      <div class="meta-row"><span>호출 단축키</span><span class="meta-val">Ctrl + Space</span></div>
      <div class="meta-row"><span>API 상태</span><span class="meta-val" id="apiMeta">확인 중</span></div>
      <div class="meta-row"><span>캘린더 인증</span><span class="meta-val" id="calMeta">확인 중</span></div>
    </div>

    <div class="quit-link" onclick="quitApp()">⊗ 관제센터 완전 종료</div>
  </div>

  <!-- 설정 모달 창 -->
  <div class="modal-backdrop" id="settingsModal">
    <div class="modal-box">
      <div class="modal-title">
        <span>⚙️ AI Team 환경 설정</span>
        <span style="cursor:pointer; color:#8e8ea0;" onclick="closeSettingsModal()">✕</span>
      </div>
      <div class="form-group">
        <label class="form-label">Google AI Studio 무료 API 키 (.env 자동 저장)</label>
        <input type="password" class="form-input" id="modalApiKey" placeholder="AIzaSy... (변경할 때만 입력)">
      </div>
      <div class="form-group">
        <label class="form-label">OneAgent 하단 입력창 클릭 위치 (하단에서 위쪽 픽셀, 기본 95)</label>
        <input type="number" class="form-input" id="modalOffsetY" value="95">
      </div>
      <div style="font-size:12px; color:#8e8ea0; line-height:1.5; background:#181822; padding:10px; border-radius:8px;">
        • <b>구글 캘린더 연동:</b> 프로젝트 폴더에 <code>credentials.json</code>을 넣은 뒤 일정을 조회하면 브라우저 로그인 창이 1회 열립니다.
      </div>
      <div class="modal-actions">
        <button class="icon-btn" onclick="openProjectFolder()">📂 폴더 열기</button>
        <button class="icon-btn" onclick="closeSettingsModal()">취소</button>
        <button class="btn-primary-full" style="width:90px; margin:0;" onclick="saveSettings()">저장</button>
      </div>
    </div>
  </div>

<script>
  // 작업방 상태 관리
  let rooms = [
    {
      id: 'room-1',
      title: 'PC 제어 및 일정 관리',
      messages: [
        {
          sender: 'Gemini 팀장',
          route: '→ 전체 에이전트',
          text: '안녕하세요! 이제 실제 PC 프로그램·폴더·웹사이트 열기, OneAgent 조작, 구글 캘린더(피클) 일정 관리가 모두 연결되었습니다.\n아래 빠른 실행 버튼을 누르거나 원하는 작업을 입력해 보세요!',
          icon: '🧠',
          time: '준비 완료'
        }
      ]
    }
  ];
  let currentRoomId = 'room-1';

  window.addEventListener('pywebviewready', async () => {
    renderRoomList();
    renderChatFeed();
    const status = await window.pywebview.api.get_init_status();
    updateStatusLabels(status);
  });

  function updateStatusLabels(status) {
    document.getElementById('sysStatusText').innerText = status.has_key ? 'Windows · 연결됨' : 'API 키 필요';
    document.getElementById('apiMeta').innerText = status.has_key ? status.masked_key : '미설정';
    document.getElementById('calMeta').innerText = status.has_token ? '인증 완료' : (status.has_creds ? '로그인 대기' : '파일 없음');
    document.getElementById('modalOffsetY').value = status.offset_y;
  }

  function getTimeStr() {
    return new Date().toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' });
  }

  function renderRoomList() {
    const list = document.getElementById('roomList');
    list.innerHTML = '';
    rooms.forEach(r => {
      const div = document.createElement('div');
      div.className = 'room-item' + (r.id === currentRoomId ? ' active' : '');
      div.innerHTML = `<span>💬 ${r.title}</span>${r.id === currentRoomId ? '<span class="dot"></span>' : ''}`;
      div.onclick = () => switchRoom(r.id);
      list.appendChild(div);
    });
  }

  function switchRoom(roomId) {
    currentRoomId = roomId;
    const room = rooms.find(r => r.id === roomId);
    document.getElementById('currentRoomTitle').innerText = room.title;
    switchTab('chat');
    renderRoomList();
    renderChatFeed();
  }

  function createNewRoom() {
    const num = rooms.length + 1;
    const newRoom = {
      id: 'room-' + Date.now(),
      title: `새 작업방 #${num}`,
      messages: [
        { sender: 'Gemini 팀장', route: '→ 새 작업방', text: '새 작업방이 열렸습니다. 어떤 작업을 실행할까요?', icon: '🧠', time: getTimeStr() }
      ]
    };
    rooms.unshift(newRoom);
    switchRoom(newRoom.id);
    setAgentState('idle', '대기 중');
  }

  function renderChatFeed() {
    const feed = document.getElementById('chatFeed');
    feed.innerHTML = '';
    const room = rooms.find(r => r.id === currentRoomId);
    room.messages.forEach(m => {
      const row = document.createElement('div');
      row.className = 'msg-row';
      row.innerHTML = `
        <div class="msg-avatar">${m.icon}</div>
        <div class="msg-body">
          <div class="msg-header">
            <span class="msg-sender">${m.sender}</span>
            <span class="msg-route">${m.route}</span>
            <span class="msg-time">${m.time}</span>
          </div>
          <div class="msg-text"></div>
        </div>
      `;
      row.querySelector('.msg-text').textContent = m.text;
      feed.appendChild(row);
    });
    feed.scrollTop = feed.scrollHeight;
  }

  function appendMessageToRoom(roomId, sender, route, text, icon) {
    const room = rooms.find(r => r.id === roomId);
    if (!room) return;
    room.messages.push({ sender, route, text, icon, time: getTimeStr() });
    if (roomId === currentRoomId) {
      renderChatFeed();
    }
  }

  function setMention(tag) {
    document.getElementById('mentionTag').innerText = tag;
    document.getElementById('cmdInput').focus();
  }

  function switchTab(tabName) {
    document.getElementById('tab-chat').classList.toggle('active', tabName === 'chat');
    document.getElementById('tab-cal').classList.toggle('active', tabName === 'cal');
    document.getElementById('view-chat').style.display = tabName === 'chat' ? 'flex' : 'none';
    document.getElementById('view-cal').style.display = tabName === 'cal' ? 'flex' : 'none';
    if (tabName === 'cal') loadCalendarTab();
  }

  async function loadCalendarTab() {
    const area = document.getElementById('calendarListArea');
    area.innerHTML = '<div style="color:#8e8ea0; font-size:13px;">구글 캘린더 일정을 불러오는 중...</div>';
    const res = await window.pywebview.api.fetch_calendar_list();
    if (!res.ok) {
      area.innerHTML = `<div class="cal-card"><div style="color:#f87171; font-size:13px;">연동 필요: ${res.error}</div></div>`;
      return;
    }
    if (res.events.length === 0) {
      area.innerHTML = '<div class="cal-card"><div style="color:#8e8ea0; font-size:13px;">등록된 다가오는 일정이 없습니다.</div></div>';
      return;
    }
    area.innerHTML = res.events.map(ev => `
      <div class="cal-card">
        <div>
          <div class="cal-title">${ev.summary}</div>
          <div class="cal-time">🕒 ${ev.start}</div>
        </div>
        <span class="badge">Pickle 동기화</span>
      </div>
    `).join('');
  }

  function setAgentState(agent, label) {
    ['node-gemini', 'node-oneagent', 'node-pickle'].forEach(id => document.getElementById(id).classList.remove('active'));
    document.getElementById('topBadge').innerText = label;

    if (agent === 'gemini') {
      document.getElementById('node-gemini').classList.add('active');
      document.getElementById('step-1').className = 'step-item active';
      document.getElementById('stepCount').innerText = '1/3';
      document.getElementById('cardTitle').innerText = '🟣 Gemini 팀장 분석 중';
      document.getElementById('cardDesc').innerText = label;
    } else if (agent === 'oneagent') {
      document.getElementById('node-oneagent').classList.add('active');
      document.getElementById('step-1').className = 'step-item done';
      document.getElementById('step-2').className = 'step-item active';
      document.getElementById('stepCount').innerText = '2/3';
      document.getElementById('cardTitle').innerText = '🖥️ PC 제어 실행 중';
      document.getElementById('cardDesc').innerText = label;
    } else if (agent === 'pickle') {
      document.getElementById('node-pickle').classList.add('active');
      document.getElementById('step-1').className = 'step-item done';
      document.getElementById('step-3').className = 'step-item active';
      document.getElementById('stepCount').innerText = '3/3';
      document.getElementById('cardTitle').innerText = '🥒 Pickle 일정 처리 중';
      document.getElementById('cardDesc').innerText = label;
    } else if (agent === 'done') {
      ['step-1', 'step-2', 'step-3'].forEach(id => document.getElementById(id).className = 'step-item done');
      document.getElementById('stepCount').innerText = '3/3';
      document.getElementById('cardTitle').innerText = '✅ 작업 완료';
      document.getElementById('cardDesc').innerText = '요청하신 작업이 실행되었습니다.';
    } else {
      ['step-1', 'step-2', 'step-3'].forEach(id => document.getElementById(id).className = 'step-item');
      document.getElementById('stepCount').innerText = '0/3';
      document.getElementById('cardTitle').innerText = '🟢 에이전트 대기 중';
    }
  }

  function sendMessage() {
    const input = document.getElementById('cmdInput');
    const text = input.value.trim();
    if (!text) return;

    const mention = document.getElementById('mentionTag').innerText;
    input.value = '';
    document.getElementById('sendBtn').disabled = true;
    ['step-1', 'step-2', 'step-3'].forEach(id => document.getElementById(id).className = 'step-item');

    appendMessageToRoom(currentRoomId, '관리자', `→ ${mention}`, text, '👤');
    window.pywebview.api.send_command(currentRoomId, `${mention} ${text}`);
  }

  function quickPrompt(text) {
    switchTab('chat');
    document.getElementById('cmdInput').value = text;
    sendMessage();
  }

  function onAgentReply(roomId, sender, replyText, isError) {
    appendMessageToRoom(roomId, sender, '→ 관리자', replyText, isError ? '⚠️' : '🧠');
    document.getElementById('sendBtn').disabled = false;
    document.getElementById('cmdInput').focus();
  }

  // 모달 열기/닫기
  function openSettingsModal() { document.getElementById('settingsModal').style.display = 'flex'; }
  function closeSettingsModal() { document.getElementById('settingsModal').style.display = 'none'; }
  async function saveSettings() {
    const key = document.getElementById('modalApiKey').value;
    const offset = document.getElementById('modalOffsetY').value || 95;
    const status = await window.pywebview.api.save_settings(key, offset);
    updateStatusLabels(status);
    document.getElementById('modalApiKey').value = '';
    closeSettingsModal();
  }

  function openOneAgent() { window.pywebview.api.open_oneagent(); }
  function openProjectFolder() { window.pywebview.api.open_project_folder(); }
  function hideWindow() { window.pywebview.api.hide_to_background(); }
  function quitApp() { window.pywebview.api.quit_app(); }
</script>
</body>
</html>
"""

# 6. 전역 단축키 (Ctrl+Space 토글) 및 창 실행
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
        title="Agents Room - AI Team 관제센터",
        html=HTML_UI,
        js_api=api,
        width=1180,
        height=760,
        min_size=(960, 620),
        background_color="#1e1e28",
    )
    window.events.closing += on_closing
    keyboard.add_hotkey("ctrl+space", toggle_window, suppress=False)
    webview.start()