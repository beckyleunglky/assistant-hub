import os
import requests

def gas_call(system_name: str, payload: dict, timeout: int = 20) -> dict:
    """根據 'GENIE' 或 'OPS' 呼叫對應的 GAS Web App URL"""
    env_key = f"{system_name.upper()}_GAS_URL"
    gas_url = os.environ.get(env_key, "").strip()
    if not gas_url:
        raise ValueError(f"缺少環境變數 {env_key}")

    resp = requests.post(gas_url, json=payload, timeout=timeout)
    resp.raise_for_status()
    return resp.json()
