import os
import ast
import glob
import json
import shutil
import base64
import datetime
import subprocess
import webbrowser
import pyautogui
from io import BytesIO
from langchain_core.tools import tool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaInMemoryUpload, MediaIoBaseDownload

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKUP_DIR = os.path.join(BASE_DIR, "_backups")
TOKEN_PATH = os.path.join(BASE_DIR, "token.json")
CREDS_PATH = os.path.join(BASE_DIR, "credentials.json")
ALLOWED_EVOLVE_FILES = ["tools.py", "ui.html", "main.py"]
SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/drive",
]


def get_drive_service():
    creds = None
    if os.path.exists(TOKEN_PATH):
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDS_PATH):
                raise FileNotFoundError(
                    "credentials.json 파일이 없습니다. 프로젝트 폴더에 넣어주세요."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDS_PATH, SCOPES)
            creds = flow.run_local_server(port=0, prompt="select_account")
        with open(TOKEN_PATH, "w", encoding="utf-8") as token:
            token.write(creds.to_json())
    return build("drive", "v3", credentials=creds)

pyautogui.FAILSAFE = True


def get_calendar_service():
    creds = None
    if os.path.exists(TOKEN_PATH):
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDS_PATH):
                raise FileNotFoundError(
                    "credentials.json 파일이 없습니다. 프로젝트 폴더에 넣어주세요."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDS_PATH, SCOPES)
            creds = flow.run_local_server(port=0, prompt="select_account")
        with open(TOKEN_PATH, "w", encoding="utf-8") as token:
            token.write(creds.to_json())
    return build("calendar", "v3", credentials=creds)


def get_connected_google_email() -> str:
    try:
        if not os.path.exists(TOKEN_PATH):
            return ""
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                return ""
        service = build("calendar", "v3", credentials=creds)
        cal = service.calendars().get(calendarId="primary").execute()
        return cal.get("id", "")
    except Exception:
        return ""


def login_new_google_account() -> str:
    if not os.path.exists(CREDS_PATH):
        raise FileNotFoundError("credentials.json 파일이 프로젝트 폴더에 없습니다.")
    if os.path.exists(TOKEN_PATH):
        os.remove(TOKEN_PATH)
    flow = InstalledAppFlow.from_client_secrets_file(CREDS_PATH, SCOPES)
    creds = flow.run_local_server(port=0, prompt="select_account")
    with open(TOKEN_PATH, "w", encoding="utf-8") as token:
        token.write(creds.to_json())
    return get_connected_google_email()


def _find_chrome_exe():
    candidates = [
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


@tool
def get_clipboard_text() -> str:
    """시스템 클립보드에 복사된 텍스트를 읽어옵니다."""
    try:
        import pyperclip
        return pyperclip.paste()
    except Exception as e:
        return f"클립보드 읽기 실패: {e}"


@tool
def call_groq_llm(prompt: str, model: str = "openai/gpt-oss-120b") -> str:
    """.env에 설정된 GROQ_API_KEY를 사용하여 Groq LLM에게 질문하고 답변을 받습니다. (Primary: openai/gpt-oss-120b, Fallback: openai/gpt-oss-20b)"""
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return "GROQ_API_KEY가 .env에 설정되지 않았습니다."
    
    models_to_try = [model, "openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    # 중복 제거하면서 순서 유지
    seen = set()
    unique_models = []
    for m in models_to_try:
        if m not in seen:
            seen.add(m)
            unique_models.append(m)
        
    try:
        from groq import Groq
        client = Groq(api_key=api_key)
        last_exception = None
        for current_model in unique_models:
            try:
                completion = client.chat.completions.create(
                    model=current_model,
                    messages=[
                        {"role": "user", "content": prompt}
                    ],
                    temperature=0.7,
                )
                return completion.choices[0].message.content
            except Exception as err:
                last_exception = err
                continue
        return f"Groq API 호출 실패: {last_exception}"
    except Exception as e:
        return f"Groq API 초기화/호출 실패: {e}"


@tool
def organize_or_list_files(folder_name: str, action: str = "list") -> str:
    """'바탕화면' 또는 '다운로드' 폴더의 파일 목록을 조회(action='list')하거나, 확장자별 하위 폴더로 자동 정리(action='organize')합니다."""
    folder_map = {
        "바탕화면": os.path.join(os.path.expanduser("~"), "Desktop"),
        "다운로드": os.path.join(os.path.expanduser("~"), "Downloads"),
    }
    target_dir = folder_map.get(folder_name.strip(), folder_name.strip())
    if not os.path.isdir(target_dir):
        return f"폴더를 찾을 수 없습니다: {target_dir}"

    items = [f for f in os.listdir(target_dir) if os.path.isfile(os.path.join(target_dir, f))]
    if action == "list":
        return f"[{target_dir}] 내 파일 ({len(items)}개):\n" + ("\n".join(items[:40]) if items else "(비어 있음)")

    categories = {
        "문서": [".pdf", ".docx", ".doc", ".xlsx", ".pptx", ".hwp", ".txt", ".csv"],
        "이미지": [".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"],
        "압축파일": [".zip", ".rar", ".7z", ".tar"],
        "설치_실행": [".exe", ".msi"],
    }
    moved = 0
    for fname in items:
        if fname.endswith(".lnk") or fname.endswith(".ini"):
            continue
        ext = os.path.splitext(fname)[1].lower()
        dest_cat = "기타"
        for cat, exts in categories.items():
            if ext in exts:
                dest_cat = cat
                break
        dest_dir = os.path.join(target_dir, dest_cat)
        os.makedirs(dest_dir, exist_ok=True)
        shutil.move(os.path.join(target_dir, fname), os.path.join(dest_dir, fname))
        moved += 1
    return f"[{target_dir}] 총 {moved}개 파일을 카테고리별 폴더로 정리했습니다."


@tool
def control_screen_directly(goal: str, text_to_type: str = "") -> str:
    """현재 모니터 화면을 캡처해 AI 비전으로 UI 버튼/입력창 좌표를 찾아 직접 마우스로 클릭하고, 필요시 텍스트 입력 후 엔터를 누릅니다."""
    api_key = os.getenv("GEMINI_API_KEY", "")
    if not api_key:
        return "GEMINI_API_KEY가 설정되지 않아 화면 인식을 수행할 수 없습니다."

    try:
        screenshot = pyautogui.screenshot()
        sw, sh = screenshot.size
        buf = BytesIO()
        screenshot.save(buf, format="PNG")
        b64_img = base64.b64encode(buf.getvalue()).decode("utf-8")

        vision_llm = ChatGoogleGenerativeAI(model="gemini-3.8-flash", google_api_key=api_key, temperature=0)
        prompt = (
            f"당신은 Windows 화면 제어 에이전트입니다. 현재 화면 해상도는 {sw}x{sh} 입니다.\n"
            f"사용자의 목표: '{goal}'\n"
            "이 목표를 달성하기 위해 지금 화면에서 클릭해야 할 정확한 픽셀 좌표 (x, y)를 찾으세요.\n"
            '반드시 JSON 형식으로만 답하세요: {"found": true, "x": 500, "y": 300, "reason": "설명"}'
        )
        msg = HumanMessage(
            content=[
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}},
            ]
        )
        res = vision_llm.invoke([msg]).content
        clean_json = res.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        data = json.loads(clean_json)

        if not data.get("found"):
            return f"화면에서 대상 UI를 찾지 못했습니다: {data.get('reason', '')}"

        x, y = int(data["x"]), int(data["y"])
        pyautogui.moveTo(x, y, duration=0.35)
        pyautogui.click()

        if text_to_type:
            pyautogui.sleep(0.3)
            pyautogui.write(text_to_type, interval=0.04)
            pyautogui.press("enter")
            return f"화면 ({x}, {y}) 클릭 후 '{text_to_type}' 입력 및 실행 완료 ({data.get('reason')})"

        return f"화면 ({x}, {y}) 좌표 클릭 완료 ({data.get('reason')})"
    except Exception as e:
        return f"화면 직접 제어 중 오류 발생: {e}"


@tool
def get_upcoming_events(max_results: int = 10) -> str:
    """연결된 구글 캘린더(피클 연동 일정 포함)에서 다가오는 일정을 조회합니다."""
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
        lines = []
        for ev in events:
            start = ev["start"].get("dateTime", ev["start"].get("date"))
            lines.append(f"- {start} | {ev.get('summary', '(제목 없음)')}")
        return "다가오는 일정 목록:\n" + "\n".join(lines)
    except Exception as e:
        return f"일정 조회 실패: {e}"


@tool
def create_calendar_event(summary: str, start_iso: str, end_iso: str, description: str = "") -> str:
    """구글 캘린더(피클 연동 일정)에 새 일정을 등록합니다. 시간은 '2026-12-15T15:00:00+09:00' 형식이어야 합니다."""
    try:
        service = get_calendar_service()
        event_body = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": start_iso, "timeZone": "Asia/Seoul"},
            "end": {"dateTime": end_iso, "timeZone": "Asia/Seoul"},
        }
        created = service.events().insert(calendarId="primary", body=event_body).execute()
        return f"일정 등록 완료: '{created.get('summary')}' ({start_iso})"
    except Exception as e:
        return f"일정 등록 실패: {e}"


@tool
def send_to_pickle_bridge(task_title: str, prompt: str, context: str = "") -> str:
    """Google Drive 브릿지(inbox.json/outbox.json)를 통해 실제 피클(Pickle) 에이전트와 양방향 통신으로 작업을 요청하고 결과를 수신합니다."""
    INBOX_FILE_ID = "19gh-vqaNIzn-ZGyjsQ0vXo7Mdp250OPR"
    OUTBOX_FILE_ID = "1zUboz62TzfxLQ0R5MybWCmRS2vbm4WYp"

    now_kst = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    created_at_iso = now_kst.isoformat()
    rand_hex = os.urandom(2).hex()
    request_id = f"req_{now_kst.strftime('%Y%m%d_%H%M%S')}_{rand_hex}"

    payload = {
        "request_id": request_id,
        "status": "pending",
        "created_at": created_at_iso,
        "from": "AgentsRoom",
        "task_title": task_title,
        "prompt": prompt,
        "context": context,
    }

    try:
        service = get_drive_service()
        raw_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        media = MediaInMemoryUpload(raw_bytes, mimetype="application/json", resumable=True)
        service.files().update(fileId=INBOX_FILE_ID, media_body=media).execute()
    except Exception as e:
        return (
            f"Google Drive inbox.json 전송 중 오류 발생: {e}\n"
            "구글 드라이브 스코프 권한이 부족한 경우 상단 [🔑 API 키·계정 연결]에서 구글 계정을 다시 로그인해 주세요."
        )

    import time

    max_wait = 360
    interval = 10
    elapsed = 0

    while elapsed < max_wait:
        time.sleep(interval)
        elapsed += interval
        try:
            request = service.files().get_media(fileId=OUTBOX_FILE_ID)
            fh = BytesIO()
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()
            fh.seek(0)
            text_data = fh.read().decode("utf-8", errors="ignore")
            if not text_data.strip():
                continue
            outbox_data = json.loads(text_data)

            if (
                outbox_data.get("request_id") == request_id
                and outbox_data.get("status") == "done"
            ):
                reply = outbox_data.get("reply", "")
                actions = outbox_data.get("actions_taken", [])
                if isinstance(actions, list):
                    actions_str = "\n".join([f"- {a}" for a in actions]) if actions else "없음"
                else:
                    actions_str = str(actions)

                return (
                    f"✅ [피클(Pickle) 응답 수신 완료]\n"
                    f"• Request ID: {request_id}\n\n"
                    f"■ 피클 답변 (reply):\n{reply}\n\n"
                    f"■ 수행 내역 (actions_taken):\n{actions_str}"
                )
        except Exception:
            pass

    return f"⏱️ 타임아웃 (360초 초과): 피클(Pickle) 응답 대기 시간 초과 (Request ID: {request_id})"


# =========================================================
# 자기 진화(Self-Evolution) 엔진 도구
# =========================================================

@tool
def read_own_code(filename: str) -> str:
    """이 앱의 소스 코드를 읽습니다. filename은 'tools.py', 'ui.html', 'main.py' 중 하나여야 합니다."""
    if filename not in ALLOWED_EVOLVE_FILES:
        return f"접근 불가 파일입니다. 허용된 파일: {ALLOWED_EVOLVE_FILES}"
    filepath = os.path.join(BASE_DIR, filename)
    with open(filepath, "r", encoding="utf-8") as f:
        return f.read()


@tool
def patch_own_code(filename: str, target_snippet: str, replacement_snippet: str) -> str:
    """파일 전체를 다시 쓰지 않고, 기존 코드의 특정 부분(target_snippet)만 새 코드(replacement_snippet)로 3초 만에 빠르게 교체합니다."""
    if filename not in ALLOWED_EVOLVE_FILES:
        return f"수정 불가 파일입니다. 허용된 파일: {ALLOWED_EVOLVE_FILES}"

    filepath = os.path.join(BASE_DIR, filename)
    with open(filepath, "r", encoding="utf-8") as f:
        old_code = f.read()

    if target_snippet not in old_code:
        return "오류: 교체할 기존 코드(target_snippet)를 파일에서 정확히 찾지 못했습니다. read_own_code로 정확한 줄을 먼저 확인하세요."

    if old_code.count(target_snippet) > 1:
        return "오류: 동일한 코드 조각이 2곳 이상 존재합니다. 앞뒤 줄을 조금 더 포함해서 유일하게 지정해 주세요."

    new_code = old_code.replace(target_snippet, replacement_snippet, 1)

    if filename.endswith(".py"):
        try:
            ast.parse(new_code)
        except SyntaxError as e:
            return f"문법 오류로 반영 취소됨: {e}"

    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copy2(filepath, os.path.join(BACKUP_DIR, f"{filename}.{ts}.bak"))

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(new_code)

    return f"부분 패치 완료! ({filename}) 상단의 [🔄 앱 재시작] 버튼을 누르면 즉시 반영됩니다."


@tool
def evolve_own_code(filename: str, new_code: str, summary: str) -> str:
    """파일 전체 구조를 크게 바꿀 때만 사용합니다. 기존 코드를 자동 백업하고 문법 검증 후 새 코드로 덮어씁니다."""
    if filename not in ALLOWED_EVOLVE_FILES:
        return f"수정 불가 파일입니다. 허용된 파일: {ALLOWED_EVOLVE_FILES}"

    if filename.endswith(".py"):
        try:
            ast.parse(new_code)
        except SyntaxError as e:
            return f"파이썬 문법 오류로 코드 반영이 자동 취소되었습니다: {e}"

    filepath = os.path.join(BASE_DIR, filename)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(BACKUP_DIR, f"{filename}.{ts}.bak")
    shutil.copy2(filepath, backup_path)

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(new_code)

    return f"진화 완료! ({filename} 업데이트됨: {summary})\n상단의 [🔄 앱 재시작 (진화 반영)] 버튼을 누르면 새 기능이 즉시 적용됩니다."


def rollback_latest_backup() -> str:
    if not os.path.exists(BACKUP_DIR):
        return "복구할 백업 파일이 없습니다."
    backups = sorted(glob.glob(os.path.join(BACKUP_DIR, "*.bak")), reverse=True)
    if not backups:
        return "복구할 백업 파일이 없습니다."
    latest = backups[0]
    orig_name = os.path.basename(latest).split(".")[0] + "." + os.path.basename(latest).split(".")[1]
    shutil.copy2(latest, os.path.join(BASE_DIR, orig_name))
    return f"직전 백업({os.path.basename(latest)})으로 {orig_name} 파일을 복구했습니다."