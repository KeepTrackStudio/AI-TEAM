import os
import time
import datetime
import pyperclip
import pyautogui
import streamlit as st
from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# .env 파일에서 환경변수(GEMINI_API_KEY) 자동 로드
load_dotenv()

SCOPES = ["https://www.googleapis.com/auth/calendar"]

st.set_page_config(page_title="0원 AI 팀 관제센터", layout="wide")
st.title("🤖 0원 AI 팀 중앙 관제센터 (Gemini + 원에이전트 + 구글캘린더/피클)")

saved_key = os.getenv("GEMINI_API_KEY", "")

with st.sidebar:
    st.header("설정")
    if saved_key:
        st.success("✅ .env 파일에서 API 키 자동 로드됨")
    google_key = st.text_input(
        "Google AI Studio 키 (비워두면 저장된 키 사용)",
        value=saved_key,
        type="password",
    )
    oneagent_hotkey = st.text_input("원에이전트 호출 단축키 (쉼표 구분)", value="alt,space")
    st.divider()
    st.caption("※ 같은 폴더에 credentials.json 파일이 있어야 구글 캘린더가 작동합니다.")
    st.caption("※ 피클(Pickle) 설정에서 구글 캘린더 동기화를 켜두면 자동 연동됩니다.")

# 구글 캘린더 인증 및 서비스 객체 생성 함수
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

# 1. 원에이전트(OneAgent) 자동 호출 도구
@tool
def run_oneagent_pc_task(command: str) -> str:
    """PC 화면 조작, 폴더 정리, 브라우저 작업 등 실제 컴퓨터 조작이 필요할 때 원에이전트를 호출해 실행합니다."""
    try:
        keys = [k.strip() for k in oneagent_hotkey.split(",")]
        pyperclip.copy(command)
        pyautogui.hotkey(*keys)
        time.sleep(0.8)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.2)
        pyautogui.press("enter")
        return f"원에이전트를 호출하여 '{command}' 작업을 전달했습니다."
    except Exception as e:
        return f"원에이전트 호출 중 오류 발생: {str(e)}"

# 2. 구글 캘린더 & 피클 실제 일정 조회 도구
@tool
def get_upcoming_events(max_results: int = 10) -> str:
    """구글 캘린더와 피클에 등록된 다가오는 일정을 조회합니다."""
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
        for event in events:
            start = event["start"].get("dateTime", event["start"].get("date"))
            lines.append(f"- {start} : {event.get('summary', '(제목 없음)')}")
        return "\n".join(lines)
    except Exception as e:
        return f"일정 조회 실패: {str(e)}"

# 3. 구글 캘린더 & 피클 실제 일정 등록 도구
@tool
def create_calendar_event(summary: str, start_iso: str, end_iso: str, description: str = "") -> str:
    """구글 캘린더와 피클에 새 일정을 등록합니다.
    start_iso와 end_iso는 반드시 한국 시간 기준 ISO 8601 형식(예: '2026-12-16T15:00:00+09:00')이어야 합니다.
    """
    try:
        service = get_calendar_service()
        event = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": start_iso, "timeZone": "Asia/Seoul"},
            "end": {"dateTime": end_iso, "timeZone": "Asia/Seoul"},
        }
        created = service.events().insert(calendarId="primary", body=event).execute()
        return f"일정 등록 완료! 제목: '{summary}', 시작: {start_iso} (링크: {created.get('htmlLink')})"
    except Exception as e:
        return f"일정 등록 실패: {str(e)}"

# 4. 중앙 관리 AI 실행
user_input = st.chat_input("AI 팀에게 지시하세요 (예: 내일 오후 3시에 팀 회의 1시간 일정 등록해줘)")

if user_input:
    st.chat_message("user").write(user_input)
    
    if not google_key:
        st.warning(".env 파일에 GEMINI_API_KEY를 저장하거나 왼쪽 사이드바에 입력해 주세요.")
    else:
        now_kst = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S (%A)")
        supervisor = ChatGoogleGenerativeAI(
            model="gemini-2.5-flash",
            google_api_key=google_key,
            temperature=0
        )
        tools = [run_oneagent_pc_task, get_upcoming_events, create_calendar_event]
        system_msg = (
            f"당신은 사용자의 PC와 일정을 총괄하는 AI 팀장입니다. 현재 한국 시각은 {now_kst}입니다. "
            "일정 조회는 'get_upcoming_events', 일정 추가는 'create_calendar_event'를 사용하세요. "
            "일정을 등록할 때는 현재 시각을 기준으로 정확한 ISO 8601 형식(+09:00)을 계산해 전달하고, 종료 시간이 명시되지 않으면 기본 1시간으로 설정하세요. "
            "PC 제어는 'run_oneagent_pc_task'에 맡기세요."
        )
        
        agent = create_react_agent(supervisor, tools, prompt=system_msg)
        
        with st.spinner("중앙 AI가 작업을 처리하는 중..."):
            res = agent.invoke({"messages": [("user", user_input)]})
            st.chat_message("assistant").write(res["messages"][-1].content)