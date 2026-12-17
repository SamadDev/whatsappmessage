"""
Thin wrapper around the official WhatsApp Business Cloud API (Meta Graph API).
Shared by the dashboard (app.py) and the command-line sender (send_bulk.py).
"""

import os
import re
import time

import requests
from dotenv import load_dotenv

load_dotenv()

# Meta error codes that mean "stop sending now": continuing would hurt your number.
STOP_CODES = {
    131048: "Spam rate limit hit: too many recipients blocked/reported your messages.",
    131056: "Pair rate limit: too many messages to the same user.",
    368: "Account temporarily blocked for policy violations.",
    131031: "Business account locked.",
    190: "Access token expired or invalid.",
}
# Temporary errors worth retrying after a pause.
RETRY_CODES = {130429, 131000, 131016, 4, 80007}


def cfg():
    return {
        "token": os.getenv("WA_ACCESS_TOKEN", ""),
        "phone_id": os.getenv("WA_PHONE_NUMBER_ID", ""),
        "waba_id": os.getenv("WA_BUSINESS_ACCOUNT_ID", ""),
        "version": os.getenv("WA_API_VERSION", "v22.0"),
    }


def is_configured() -> bool:
    c = cfg()
    return bool(c["token"] and c["phone_id"])


def can_manage_templates() -> bool:
    c = cfg()
    return bool(c["token"] and c["waba_id"])


def normalize_phone(raw: str) -> str:
    """Digits only (E.164 without '+'), e.g. '+1 (555) 010-2030' -> '15550102030'."""
    return re.sub(r"\D", "", str(raw or ""))


def _url(path: str) -> str:
    return f"https://graph.facebook.com/{cfg()['version']}/{path}"


def _headers() -> dict:
    return {"Authorization": f"Bearer {cfg()['token']}"}


def _error(r: requests.Response):
    try:
        err = r.json().get("error", {})
    except ValueError:
        err = {}
    msg = err.get("error_user_msg") or err.get("message") or r.text[:300]
    return err.get("code"), msg


class WAError(Exception):
    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


# ---------------------------------------------------------------- sending

def build_template_payload(phone, template_name, language, body_params):
    template = {"name": template_name, "language": {"code": language}}
    params = [{"type": "text", "text": str(p)} for p in body_params]
    if params:
        template["components"] = [{"type": "body", "parameters": params}]
    return {
        "messaging_product": "whatsapp",
        "to": phone,
        "type": "template",
        "template": template,
    }


def send_template(phone, template_name, language, body_params=(), max_retries=4):
    """Returns (status, code_or_message_id, detail). status is 'sent', 'failed' or 'stop'."""
    payload = build_template_payload(phone, template_name, language, body_params)
    url = _url(f"{cfg()['phone_id']}/messages")

    for attempt in range(max_retries + 1):
        try:
            r = requests.post(url, json=payload, headers=_headers(), timeout=30)
        except requests.RequestException as e:
            if attempt == max_retries:
                return "failed", None, str(e)
            time.sleep(2 ** attempt)
            continue

        if r.ok:
            msg_id = (r.json().get("messages") or [{}])[0].get("id", "")
            return "sent", msg_id, ""

        code, message = _error(r)
        if code in STOP_CODES:
            return "stop", code, f"{STOP_CODES[code]} ({message})"
        if (code in RETRY_CODES or r.status_code >= 500) and attempt < max_retries:
            time.sleep(2 ** (attempt + 1))
            continue
        return "failed", code, message

    return "failed", None, "max retries exceeded"


# ---------------------------------------------------------------- templates

def list_templates():
    c = cfg()
    r = requests.get(
        _url(f"{c['waba_id']}/message_templates"),
        params={"fields": "name,status,category,language,components,rejected_reason", "limit": 200},
        headers=_headers(),
        timeout=30,
    )
    if not r.ok:
        raise WAError(*_error(r))
    return r.json().get("data", [])


def create_template(name, category, language, components):
    c = cfg()
    r = requests.post(
        _url(f"{c['waba_id']}/message_templates"),
        json={"name": name, "category": category, "language": language, "components": components},
        headers=_headers(),
        timeout=30,
    )
    if not r.ok:
        raise WAError(*_error(r))
    return r.json()


def delete_template(name):
    c = cfg()
    r = requests.delete(
        _url(f"{c['waba_id']}/message_templates"),
        params={"name": name},
        headers=_headers(),
        timeout=30,
    )
    if not r.ok:
        raise WAError(*_error(r))
    return r.json()
