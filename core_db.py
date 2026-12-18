import os
import json
import gspread
from google.oauth2.service_account import Credentials

SCOPES = [
    "https://googleapis.com",
    "https://googleapis.com"
]

_gc = None

def get_gspread_client():
    global _gc
    if _gc is not None:
        return _gc
    creds_json = os.environ.get("GOOGLE_CREDENTIALS_JSON", "").strip()
    if not creds_json:
        raise ValueError("缺少環境變數 GOOGLE_CREDENTIALS_JSON")
    creds_dict = json.loads(creds_json)
    creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
    _gc = gspread.authorize(creds)
    return _gc

def get_spreadsheet(system_name: str):
    """根據 'GENIE' 或 'OPS' 取得對應的試算表物件"""
    gc = get_gspread_client()
    env_key = f"{system_name.upper()}_SHEET_ID"
    sheet_id = os.environ.get(env_key, "").strip()
    if not sheet_id:
        raise ValueError(f"缺少環境變數 {env_key}")
    return gc.open_by_key(sheet_id)

def get_or_create_worksheet(spreadsheet, title: str, headers: list = None):
    """取得指定分頁，若不存在則自動建立並寫入表頭"""
    try:
        ws = spreadsheet.worksheet(title)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=title, rows=1000, cols=max(len(headers or []), 10))
        if headers:
            ws.append_row(headers)
    return ws
