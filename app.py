#!/usr/bin/env python3
"""
WhatsApp Campaign Dashboard: design a message, manage leads, send, track results.

Local:   python app.py      then open http://127.0.0.1:5050
Vercel:  deployed as a Flask app (see README). Set DASHBOARD_PASSWORD and DATABASE_URL.

Without WhatsApp credentials it runs in DEMO mode (nothing is really sent).
"""

import csv
import hashlib
import hmac
import io
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request, send_from_directory, session

import db
import wa_api
from wa_api import normalize_phone

BASE = os.path.dirname(os.path.abspath(__file__))
PUBLIC = os.path.join(BASE, "public")
DAILY_LIMIT = int(os.getenv("WA_DAILY_LIMIT", "250"))
PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")
STEP_SECONDS = 8  # each /step call sends for at most this long

app = Flask(__name__, static_folder=PUBLIC, static_url_path="")
app.secret_key = os.getenv("SECRET_KEY") or hashlib.sha256(("wa-dashboard:" + PASSWORD).encode()).hexdigest()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=db.ON_VERCEL,
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)

db.init()
q, x, ins = db.query, db.execute, db.insert


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def demo_mode():
    return not wa_api.is_configured()


def sent_last_24h():
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    row = q("SELECT COUNT(DISTINCT phone) AS n FROM messages WHERE status='sent' AND ts >= ?", (since,), one=True)
    return int(row["n"] or 0)


def yes(v):
    return str(v or "").strip().lower() in {"yes", "y", "true", "1", "on"}


def err(message, code=400, **extra):
    return jsonify({"error": message, **extra}), code


# ================================================================ login

@app.before_request
def guard():
    if not request.path.startswith("/api/") or request.path in ("/api/session", "/api/login"):
        return None
    if db.ON_VERCEL and not PASSWORD:
        return err("Set DASHBOARD_PASSWORD in Vercel → Settings → Environment Variables, then redeploy.", 503, setup=True)
    if PASSWORD and not session.get("ok"):
        return err("Please log in.", 401, login=True)
    return None


@app.get("/api/session")
def get_session():
    return jsonify({
        "setup_needed": db.ON_VERCEL and not PASSWORD,
        "auth_required": bool(PASSWORD),
        "logged_in": bool(session.get("ok")) or not PASSWORD,
    })


@app.post("/api/login")
def login():
    given = str((request.get_json(silent=True) or {}).get("password", ""))
    if PASSWORD and hmac.compare_digest(given.encode(), PASSWORD.encode()):
        session.permanent = True
        session["ok"] = True
        return jsonify({"ok": True})
    time.sleep(1)  # slow down guessing
    return err("Wrong password.", 401)


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify({"ok": True})


# ================================================================ pages

@app.get("/")
def index():
    return send_from_directory(PUBLIC, "index.html")


def active_campaign():
    row = q("SELECT id FROM campaigns WHERE status IN ('sending','paused') ORDER BY id DESC LIMIT 1", one=True)
    return row["id"] if row else None


@app.get("/api/status")
def status():
    stats = q("""SELECT COUNT(*) AS total,
                        SUM(CASE WHEN opted_in=1 AND opted_out=0 THEN 1 ELSE 0 END) AS reachable,
                        SUM(CASE WHEN opted_out=1 THEN 1 ELSE 0 END) AS opted_out
                 FROM leads""", one=True)
    pid = wa_api.cfg()["phone_id"]
    return jsonify({
        "demo": demo_mode(),
        "storage": db.STORAGE,
        "auth": bool(PASSWORD),
        "can_manage_templates": wa_api.can_manage_templates(),
        "phone_id": ("••••" + pid[-4:]) if pid else "",
        "leads": int(stats["total"] or 0),
        "reachable": int(stats["reachable"] or 0),
        "opted_out": int(stats["opted_out"] or 0),
        "sent_24h": sent_last_24h(),
        "daily_limit": DAILY_LIMIT,
        "active": active_campaign(),
    })


# ================================================================ templates

TEMPLATE_NAME_RE = re.compile(r"^[a-z0-9_]{1,512}$")


def body_variables(text):
    return sorted({int(n) for n in re.findall(r"\{\{(\d+)\}\}", text or "")})


def need_waba():
    """Live mode without a business account ID can't use templates: say so instead of faking it."""
    if not demo_mode() and not wa_api.can_manage_templates():
        return err("Add WA_BUSINESS_ACCOUNT_ID (WhatsApp → API Setup in the Meta developer dashboard) "
                   "so the dashboard can list and create your message templates.")
    return None


@app.get("/api/templates")
def get_templates():
    if need_waba():
        return need_waba()
    if wa_api.can_manage_templates():
        try:
            return jsonify(wa_api.list_templates())
        except wa_api.WAError as e:
            return err(e.message)
    rows = q("SELECT * FROM demo_templates ORDER BY name")
    for r in rows:
        r["components"] = json.loads(r["components"])
    return jsonify(rows)


@app.post("/api/templates")
def post_template():
    d = request.get_json(force=True)
    name = (d.get("name") or "").strip().lower()
    category = d.get("category", "MARKETING")
    language = d.get("language", "en_US")
    header = (d.get("header") or "").strip()
    body = (d.get("body") or "").strip()
    footer = (d.get("footer") or "").strip()
    quick_replies = [b.strip() for b in d.get("quick_replies", []) if b.strip()]
    url_text = (d.get("url_text") or "").strip()
    url = (d.get("url") or "").strip()
    samples = d.get("samples", {})

    # Mirrors Meta's main rules so you see errors before submitting.
    errors = []
    if not TEMPLATE_NAME_RE.match(name):
        errors.append("Name: lowercase letters, numbers and underscores only.")
    if not body:
        errors.append("Body text is required.")
    if len(body) > 1024:
        errors.append("Body must be 1024 characters or fewer.")
    if len(header) > 60:
        errors.append("Header must be 60 characters or fewer.")
    if len(footer) > 60:
        errors.append("Footer must be 60 characters or fewer.")
    if "{{" in header or "{{" in footer:
        errors.append("Variables are only supported in the body here.")
    vars_ = body_variables(body)
    if vars_ and vars_ != list(range(1, len(vars_) + 1)):
        errors.append("Variables must be numbered in order: {{1}}, {{2}}, {{3}} ...")
    if re.match(r"^\s*\{\{\d+\}\}", body) or re.search(r"\{\{\d+\}\}[\s.!?]*$", body):
        errors.append("The body can't start or end with a variable. Add text before/after it.")
    missing = [n for n in vars_ if not str(samples.get(str(n), "")).strip()]
    if missing:
        errors.append("Give a sample value for variable(s): %s." % ", ".join("{{%d}}" % n for n in missing))
    if len(quick_replies) > 3:
        errors.append("At most 3 quick-reply buttons.")
    if url_text and not url.startswith("https://"):
        errors.append("Button link must start with https://")
    if errors:
        return err(" ".join(errors))
    if need_waba():
        return need_waba()

    components = []
    if header:
        components.append({"type": "HEADER", "format": "TEXT", "text": header})
    body_c = {"type": "BODY", "text": body}
    if vars_:
        body_c["example"] = {"body_text": [[str(samples[str(n)]) for n in vars_]]}
    components.append(body_c)
    if footer:
        components.append({"type": "FOOTER", "text": footer})
    buttons = [{"type": "QUICK_REPLY", "text": t[:25]} for t in quick_replies]
    if url_text:
        buttons.append({"type": "URL", "text": url_text[:25], "url": url})
    if buttons:
        components.append({"type": "BUTTONS", "buttons": buttons})

    if wa_api.can_manage_templates():
        try:
            res = wa_api.create_template(name, category, language, components)
            return jsonify({"ok": True, "status": res.get("status", "PENDING")})
        except wa_api.WAError as e:
            return err(e.message)

    x("DELETE FROM demo_templates WHERE name=? AND language=?", (name, language))
    x("INSERT INTO demo_templates (name, language, category, status, components) VALUES (?,?,?,?,?)",
      (name, language, category, "APPROVED", json.dumps(components)))
    return jsonify({"ok": True, "status": "APPROVED (demo)"})


@app.delete("/api/templates/<name>")
def del_template(name):
    if need_waba():
        return need_waba()
    if wa_api.can_manage_templates():
        try:
            wa_api.delete_template(name)
        except wa_api.WAError as e:
            return err(e.message)
    else:
        x("DELETE FROM demo_templates WHERE name=?", (name,))
    return jsonify({"ok": True})


# ================================================================ setup check & test send

@app.get("/api/setup-check")
def setup_check():
    """Verifies the WhatsApp credentials without ever returning them."""
    out = {"demo": demo_mode(), "missing": wa_api.missing_vars(), "phone": None, "templates": None, "errors": []}
    if wa_api.is_configured():
        try:
            out["phone"] = wa_api.phone_info()
        except wa_api.WAError as e:
            out["errors"].append("Phone number check failed: " + e.message)
    if wa_api.can_manage_templates():
        try:
            tpls = wa_api.list_templates()
            counts = {}
            for t in tpls:
                counts[t.get("status", "?")] = counts.get(t.get("status", "?"), 0) + 1
            out["templates"] = counts
        except wa_api.WAError as e:
            out["errors"].append("Template list failed: " + e.message)
    return jsonify(out)


@app.post("/api/test-send")
def test_send():
    """Sends one template message to one number, to verify the setup before a campaign."""
    d = request.get_json(force=True)
    if demo_mode():
        return err("Demo mode: add %s first." % " and ".join(wa_api.missing_vars()[:2] or ["your credentials"]))
    phone = normalize_phone(d.get("phone"))
    if not phone:
        return err("Invalid phone number. Use international format with country code, e.g. +44 7700 900123.")
    if not d.get("template"):
        return err("Choose an approved template first.")
    params = [str(p) for p in d.get("params", [])]
    status, code, detail = wa_api.send_template(phone, d["template"], d.get("language", "en_US"), params)
    if status == "sent":
        return jsonify({"ok": True, "message_id": code,
                        "note": "Accepted by WhatsApp. Check the phone: it should arrive within seconds."})
    return err(detail, 400, meta_code=code)


# ================================================================ leads

@app.get("/api/leads")
def get_leads():
    search = "%" + request.args.get("q", "").strip().lower() + "%"
    tag = request.args.get("tag", "")
    sql = "SELECT * FROM leads WHERE (phone LIKE ? OR LOWER(name) LIKE ? OR LOWER(tag) LIKE ?)"
    args = [search, search, search]
    if tag:
        sql += " AND tag = ?"
        args.append(tag)
    return jsonify(q(sql + " ORDER BY id DESC LIMIT 5000", args))


@app.get("/api/tags")
def get_tags():
    return jsonify([r["tag"] for r in q("SELECT DISTINCT tag FROM leads WHERE tag != '' ORDER BY tag")])


def upsert_lead(phone, name, tag, opted_in):
    phone = normalize_phone(phone)
    if len(phone) < 8 or len(phone) > 15:
        return "invalid"
    existing = q("SELECT id FROM leads WHERE phone=?", (phone,), one=True)
    if existing:
        x("""UPDATE leads SET name=COALESCE(NULLIF(?, ''), name), tag=COALESCE(NULLIF(?, ''), tag),
             opted_in=CASE WHEN ?=1 THEN 1 ELSE opted_in END WHERE id=?""",
          (name, tag, int(opted_in), existing["id"]))
        return "updated"
    x("INSERT INTO leads (phone, name, tag, opted_in, created) VALUES (?,?,?,?,?)",
      (phone, name, tag, int(opted_in), now()))
    return "added"


@app.post("/api/leads")
def add_lead():
    d = request.get_json(force=True)
    res = upsert_lead(d.get("phone"), (d.get("name") or "").strip(),
                      (d.get("tag") or "").strip(), yes(d.get("opted_in")))
    if res == "invalid":
        return err("Invalid phone number. Use international format, e.g. +44 7700 900123.")
    return jsonify({"ok": True, "result": res})


PHONE_COLS = ("phone", "number", "mobile", "whatsapp", "phone_number", "tel")


@app.post("/api/leads/import")
def import_leads():
    """Accepts a CSV upload (file) or pasted text (text). One lead per line."""
    consent = yes(request.form.get("consent"))
    default_tag = (request.form.get("tag") or "").strip()
    if "file" in request.files and request.files["file"].filename:
        raw = request.files["file"].read().decode("utf-8-sig", errors="replace")
    else:
        raw = request.form.get("text", "")

    lines = [l for l in raw.splitlines() if l.strip()]
    if not lines:
        return err("Nothing to import.")

    first = [c.strip().lower() for c in next(csv.reader([lines[0]]))]
    counts = {"added": 0, "updated": 0, "invalid": 0}

    if any(c in PHONE_COLS for c in first):
        reader = csv.DictReader(io.StringIO("\n".join(lines)))
        reader.fieldnames = [f.strip().lower() for f in reader.fieldnames]
        pcol = next(c for c in reader.fieldnames if c in PHONE_COLS)
        for row in reader:
            opted = yes(row["opted_in"]) if "opted_in" in row else consent
            res = upsert_lead(row.get(pcol), (row.get("name") or "").strip(),
                              (row.get("tag") or default_tag).strip(), opted)
            counts[res] += 1
    else:
        for parts in csv.reader(lines):
            phone = parts[0] if parts else ""
            name = parts[1].strip() if len(parts) > 1 else ""
            counts[upsert_lead(phone, name, default_tag, consent)] += 1

    return jsonify({"ok": True, **counts})


@app.patch("/api/leads/<int:lead_id>")
def update_lead(lead_id):
    d = request.get_json(force=True)
    for field in ("name", "tag"):
        if field in d:
            x("UPDATE leads SET %s=? WHERE id=?" % field, (str(d[field]).strip(), lead_id))
    for field in ("opted_in", "opted_out"):
        if field in d:
            x("UPDATE leads SET %s=? WHERE id=?" % field, (int(bool(d[field])), lead_id))
    return jsonify({"ok": True})


@app.post("/api/leads/delete")
def delete_leads():
    ids = [int(i) for i in request.get_json(force=True).get("ids", [])]
    for i in ids:
        x("DELETE FROM leads WHERE id=?", (i,))
    return jsonify({"ok": True, "deleted": len(ids)})


# ================================================================ campaigns

def resolve_var(mapping, lead):
    src, val = mapping.get("source", "text"), mapping.get("value", "")
    name = (lead.get("name") or "").strip()
    if src == "name":
        return name or val or "there"
    if src == "first_name":
        return (name.split()[0] if name else "") or val or "there"
    if src == "phone":
        return "+" + lead["phone"]
    if src == "tag":
        return lead.get("tag") or val or "-"
    return val or "-"


def pick_audience(d):
    """Returns (leads_to_send, skipped_counts)."""
    aud = d.get("audience", "all")
    if aud == "selected":
        ids = [int(i) for i in d.get("lead_ids", [])]
        leads = [l for l in (q("SELECT * FROM leads WHERE id=?", (i,), one=True) for i in ids) if l]
    elif aud == "tag":
        leads = q("SELECT * FROM leads WHERE tag=?", (d.get("tag", ""),))
    else:
        leads = q("SELECT * FROM leads ORDER BY id")

    already = set()
    if d.get("skip_already", True):
        # In demo mode simulated sends count too; once live, only real sends do.
        counted = "('sent','queued','sending','simulated')" if demo_mode() else "('sent','queued','sending')"
        already = {r["phone"] for r in q(
            """SELECT DISTINCT m.phone FROM messages m JOIN campaigns c ON c.id = m.campaign_id
               WHERE c.template=? AND m.status IN """ + counted, (d.get("template"),))}

    skipped = {"not opted in": 0, "opted out": 0, "already received this message": 0}
    out = []
    for l in leads:
        if l["opted_out"]:
            skipped["opted out"] += 1
        elif not l["opted_in"]:
            skipped["not opted in"] += 1
        elif l["phone"] in already:
            skipped["already received this message"] += 1
        else:
            out.append(l)
    return out, skipped


@app.post("/api/campaigns/preview")
def preview_campaign():
    d = request.get_json(force=True)
    leads, skipped = pick_audience(d)
    body = d.get("body", "")
    samples = []
    for l in leads[:3]:
        text = body
        for i, m in enumerate(d.get("mapping", []), start=1):
            text = text.replace("{{%d}}" % i, resolve_var(m, l))
        samples.append({"phone": "+" + l["phone"], "name": l["name"], "text": text})
    return jsonify({"count": len(leads), "skipped": skipped, "samples": samples,
                    "daily_remaining": max(DAILY_LIMIT - sent_last_24h(), 0), "demo": demo_mode()})


@app.post("/api/campaigns")
def start_campaign():
    """Creates a campaign and queues one message per lead. The page then calls /step to send."""
    d = request.get_json(force=True)
    if not d.get("template"):
        return err("Choose a message template first.")
    busy = active_campaign()
    if busy:
        return err("Campaign #%d is still active. Continue or stop it first (see Live progress)." % busy, 409)
    leads, _ = pick_audience(d)
    limit = int(d.get("limit") or 0)
    if limit:
        leads = leads[:limit]
    if not leads:
        return err("No leads to send to (check opt-in status and audience).")
    rate = min(max(float(d.get("rate") or 5), 0.2), 20)
    cid = ins("INSERT INTO campaigns (template, language, created, total, status, demo, rate) VALUES (?,?,?,?,?,?,?)",
              (d["template"], d.get("language", "en_US"), now(), len(leads), "sending", int(demo_mode()), rate))
    mapping = d.get("mapping", [])
    for l in leads:
        params = [resolve_var(m, l) for m in mapping]
        x("INSERT INTO messages (campaign_id, lead_id, phone, name, params, status, ts) VALUES (?,?,?,?,?,?,?)",
          (cid, l["id"], l["phone"], l["name"], json.dumps(params), "queued", now()))
    return jsonify({"ok": True, "id": cid, "total": len(leads)})


def campaign_view(cid):
    c = q("SELECT * FROM campaigns WHERE id=?", (cid,), one=True)
    if not c:
        return None
    counts = {r["status"]: int(r["n"]) for r in q(
        "SELECT status, COUNT(*) AS n FROM messages WHERE campaign_id=? GROUP BY status", (cid,))}
    c["queued"] = counts.get("queued", 0) + counts.get("sending", 0)
    c["sent"] = counts.get("sent", 0) + counts.get("simulated", 0)
    c["failed"] = counts.get("failed", 0)
    c["messages"] = q("SELECT id, phone, name, status, detail, ts FROM messages "
                      "WHERE campaign_id=? AND status NOT IN ('queued') ORDER BY id DESC LIMIT 500", (cid,))
    return c


def finish(cid, status, note=""):
    c = campaign_view(cid)
    x("UPDATE campaigns SET status=?, note=?, sent=?, failed=? WHERE id=?",
      (status, note, c["sent"], c["failed"], cid))


@app.post("/api/campaigns/<int:cid>/step")
def step_campaign(cid):
    """Sends queued messages for up to STEP_SECONDS, then returns progress."""
    c = q("SELECT * FROM campaigns WHERE id=?", (cid,), one=True)
    if not c:
        return err("not found", 404)
    demo = demo_mode()
    delay = 1.0 / float(c["rate"] or 5)
    started = time.time()

    while c["status"] == "sending" and time.time() - started < STEP_SECONDS:
        if not demo and sent_last_24h() >= DAILY_LIMIT:
            finish(cid, "paused", "Daily limit of %d reached. Press Resume tomorrow to send the rest." % DAILY_LIMIT)
            break
        m = q("SELECT * FROM messages WHERE campaign_id=? AND status='queued' ORDER BY id LIMIT 1", (cid,), one=True)
        if not m:
            finish(cid, "done")
            break
        # Claim the message so two open tabs never send it twice.
        if x("UPDATE messages SET status='sending' WHERE id=? AND status='queued'", (m["id"],)) != 1:
            continue

        lead = q("SELECT opted_out FROM leads WHERE phone=?", (m["phone"],), one=True)
        if lead and lead["opted_out"]:
            x("UPDATE messages SET status='skipped', detail='opted out', ts=? WHERE id=?", (now(), m["id"]))
            continue

        if demo:
            time.sleep(0.25)
            status, detail = "simulated", "demo mode: not really sent"
        else:
            status, code, detail = wa_api.send_template(
                m["phone"], c["template"], c["language"], json.loads(m["params"] or "[]"))
            detail = str(code) if status == "sent" else "%s: %s" % (code, detail)

        if status == "stop":
            x("UPDATE messages SET status='failed', detail=?, ts=? WHERE id=?", (detail, now(), m["id"]))
            x("UPDATE messages SET status='cancelled' WHERE campaign_id=? AND status='queued'", (cid,))
            finish(cid, "stopped", "WhatsApp asked us to stop: " + detail)
            break
        x("UPDATE messages SET status=?, detail=?, ts=? WHERE id=?", (status, detail, now(), m["id"]))

        c = q("SELECT * FROM campaigns WHERE id=?", (cid,), one=True)  # notices Stop pressed meanwhile
        if not demo:
            time.sleep(delay)

    view = campaign_view(cid)
    x("UPDATE campaigns SET sent=?, failed=? WHERE id=?", (view["sent"], view["failed"], cid))
    return jsonify(view)


@app.post("/api/campaigns/<int:cid>/resume")
def resume_campaign(cid):
    x("UPDATE campaigns SET status='sending', note='' WHERE id=? AND status='paused'", (cid,))
    return jsonify(campaign_view(cid))


@app.post("/api/campaigns/<int:cid>/stop")
def stop_campaign(cid):
    x("UPDATE messages SET status='cancelled' WHERE campaign_id=? AND status='queued'", (cid,))
    finish(cid, "stopped", "Stopped by you.")
    return jsonify(campaign_view(cid))


@app.get("/api/campaigns")
def list_campaigns():
    return jsonify(q("SELECT * FROM campaigns ORDER BY id DESC LIMIT 100"))


@app.get("/api/campaigns/<int:cid>")
def get_campaign(cid):
    c = campaign_view(cid)
    return jsonify(c) if c else err("not found", 404)


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5050"))
    print("\n  WhatsApp dashboard: http://127.0.0.1:%d   (%s, storage: %s)\n"
          % (port, "DEMO mode" if demo_mode() else "LIVE", db.STORAGE))
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
