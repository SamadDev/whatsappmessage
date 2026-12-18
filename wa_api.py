"""
Thin wrapper around the official WhatsApp Business Cloud API (Meta Graph API).
Shared by the dashboard (app.py), the command-line sender (send_bulk.py) and test_send.py.

Credentials are read from environment variables only (.env locally, Vercel env vars when hosted).
They are never returned to the browser or printed.
"""

import os
import re
import time

import requests
from dotenv import load_dotenv

load_dotenv()

# Plain-language explanations of the Cloud API errors you are most likely to see.
# Reference: https://developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes
ERROR_HELP = {
    0: "Authentication failed. Check WA_ACCESS_TOKEN.",
    190: "Access token is invalid or expired. Create a permanent System User token and update WA_ACCESS_TOKEN.",
    10: "Permission denied. The token needs the whatsapp_business_messaging permission and access to this WhatsApp account.",
    200: "Permission denied. The token needs whatsapp_business_messaging / whatsapp_business_management permissions.",
    100: "Invalid parameter. Check WA_PHONE_NUMBER_ID / WA_BUSINESS_ACCOUNT_ID, the phone number and the template parameters.",
    4: "Too many API calls. Slowing down and retrying.",
    80007: "WhatsApp Business Account rate limit reached. Slowing down and retrying.",
    130429: "Throughput limit reached (too many messages per second). Slowing down and retrying.",
    131000: "Temporary error at WhatsApp. Retrying.",
    131016: "WhatsApp service temporarily unavailable. Retrying.",
    131026: "Message undeliverable: the number may not use WhatsApp, or has not accepted the latest terms.",
    131030: "This number is not in your allowed list. While your app is in test mode you can only message numbers "
            "added under WhatsApp → API Setup → 'To'. Add a real business number to message anyone.",
    131031: "Your WhatsApp Business Account is locked. Check WhatsApp Manager.",
    131047: "More than 24 hours since this person last messaged you: only an approved template can be sent.",
    131048: "Spam rate limit hit: too many people blocked or reported your messages. Stop and review who you message.",
    131049: "Meta chose not to deliver this marketing message to keep engagement healthy. Try again later.",
    131050: "This person has stopped marketing messages from your business.",
    131051: "Unsupported message type.",
    131056: "Too many messages to this same person in a short time.",
    132000: "Wrong number of template parameters: the values sent don't match the {{n}} placeholders in the template.",
    132001: "Template not found for this name and language, or not approved yet. Check its status in WhatsApp Manager.",
    132005: "Template text too long after filling in the parameters.",
    132007: "Template content violates WhatsApp policy.",
    132012: "Template parameter format is wrong.",
    132015: "Template is paused because of low quality. Edit it or use another one.",
    132016: "Template is disabled because of low quality.",
    133010: "Your business phone number is not registered with the Cloud API. Register it in WhatsApp Manager.",
    368: "Account temporarily blocked for policy violations.",
}

# Errors that will hit every recipient (bad setup or account problem): stop the whole campaign.
STOP_CODES = {0, 190, 10, 200, 368, 131031, 131048, 132000, 132001, 132005, 132007, 132012, 132015, 132016, 133010}
# Temporary errors: wait and retry the same message.
RETRY_CODES = {4, 80007, 130429, 131000, 131016}


def cfg():
    return {
        "token": os.getenv("WA_ACCESS_TOKEN", "").strip(),
        "phone_id": os.getenv("WA_PHONE_NUMBER_ID", "").strip(),
        "waba_id": os.getenv("WA_BUSINESS_ACCOUNT_ID", "").strip(),
        "version": os.getenv("WA_API_VERSION", "v22.0").strip(),
    }


def is_configured() -> bool:
    """Live sending needs the token and the phone number ID. Without them the dashboard runs in demo mode."""
    c = cfg()
    return bool(c["token"] and c["phone_id"])


def can_manage_templates() -> bool:
    """Listing/creating templates also needs the WhatsApp Business Account ID."""
    c = cfg()
    return bool(c["token"] and c["waba_id"])


def missing_vars():
    c = cfg()
    names = {"token": "WA_ACCESS_TOKEN", "phone_id": "WA_PHONE_NUMBER_ID", "waba_id": "WA_BUSINESS_ACCOUNT_ID"}
    return [v for k, v in names.items() if not c[k]]


def normalize_phone(raw: str) -> str:
    """
    E.164 digits without '+' or spaces, as the Cloud API expects:
    '+44 7700 900123' -> '447700900123', '0044 7700 900123' -> '447700900123'.
    Returns '' if the number can't be valid E.164 (e.g. a local number starting with 0,
    which has no country code).
    """
    s = str(raw or "").strip()
    digits = re.sub(r"\D", "", s)
    if not s.startswith("+") and digits.startswith("00"):
        digits = digits[2:]  # international dialling prefix
    if not re.fullmatch(r"[1-9]\d{7,14}", digits):
        return ""
    return digits


def _url(path: str) -> str:
    return f"https://graph.facebook.com/{cfg()['version']}/{path}"


def _headers() -> dict:
    return {"Authorization": f"Bearer {cfg()['token']}"}


def _error(r: requests.Response):
    """Returns (code, readable message) from a Graph API error response."""
    try:
        err = r.json().get("error", {})
    except ValueError:
        err = {}
    code = err.get("code")
    sub = err.get("error_subcode")
    detail = (err.get("error_data") or {}).get("details") or err.get("error_user_msg") or err.get("message") or r.text[:300]
    if r.status_code == 429 and code is None:
        code = 130429
    help_text = ERROR_HELP.get(code)
    msg = f"{help_text} (Meta: {detail})" if help_text else detail
    if sub:
        msg += f" [subcode {sub}]"
    return code, msg


class WAError(Exception):
    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


# ---------------------------------------------------------------- sending

def build_template_payload(phone, template_name, language, body_params):
    """A template message: the only kind allowed to start a conversation."""
    template = {"name": template_name, "language": {"code": language}}
    params = [{"type": "text", "text": str(p)} for p in body_params]
    if params:
        template["components"] = [{"type": "body", "parameters": params}]
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": phone,
        "type": "template",
        "template": template,
    }


def send_template(phone, template_name, language, body_params=(), max_retries=4):
    """
    Sends one template message. Returns (status, code_or_message_id, detail):
      'sent'   -> accepted by WhatsApp; code_or_message_id is the wamid
      'failed' -> this recipient failed; try the next one
      'stop'   -> a problem that affects every recipient; stop the campaign
    """
    to = normalize_phone(phone)
    if not to:
        return "failed", None, "Invalid phone number: use international format with country code, e.g. +44 7700 900123."
    payload = build_template_payload(to, template_name, language, body_params)
    url = _url(f"{cfg()['phone_id']}/messages")

    for attempt in range(max_retries + 1):
        try:
            r = requests.post(url, json=payload, headers=_headers(), timeout=30)
        except requests.RequestException as e:
            if attempt == max_retries:
                return "failed", None, f"Network error: {e.__class__.__name__}"
            time.sleep(2 ** attempt)
            continue

        if r.ok:
            msg_id = (r.json().get("messages") or [{}])[0].get("id", "")
            return "sent", msg_id, ""

        code, message = _error(r)
        if code in STOP_CODES:
            return "stop", code, message
        if (code in RETRY_CODES or r.status_code >= 500) and attempt < max_retries:
            time.sleep(2 ** (attempt + 1))  # 2s, 4s, 8s, 16s
            continue
        return "failed", code, message

    return "failed", None, "Max retries exceeded."


# ---------------------------------------------------------------- setup check & templates

def phone_info():
    """Checks the token and phone number ID by reading the number's details."""
    r = requests.get(
        _url(cfg()["phone_id"]),
        params={"fields": "display_phone_number,verified_name,quality_rating,messaging_limit_tier,code_verification_status"},
        headers=_headers(),
        timeout=30,
    )
    if not r.ok:
        raise WAError(*_error(r))
    return r.json()


def list_templates():
    """All message templates of the WhatsApp Business Account (follows pagination)."""
    url = _url(f"{cfg()['waba_id']}/message_templates")
    params = {"fields": "name,status,category,language,components,rejected_reason", "limit": 100}
    out = []
    for _ in range(50):  # safety cap: 5000 templates
        r = requests.get(url, params=params, headers=_headers(), timeout=30)
        if not r.ok:
            raise WAError(*_error(r))
        data = r.json()
        out.extend(data.get("data", []))
        nxt = (data.get("paging") or {}).get("next")
        if not nxt:
            break
        url, params = nxt, None  # 'next' already contains the query
    return out


def create_template(name, category, language, components):
    r = requests.post(
        _url(f"{cfg()['waba_id']}/message_templates"),
        json={"name": name, "category": category, "language": language, "components": components},
        headers=_headers(),
        timeout=30,
    )
    if not r.ok:
        raise WAError(*_error(r))
    return r.json()


def delete_template(name):
    r = requests.delete(
        _url(f"{cfg()['waba_id']}/message_templates"),
        params={"name": name},
        headers=_headers(),
        timeout=30,
    )
    if not r.ok:
        raise WAError(*_error(r))
    return r.json()
