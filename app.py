#!/usr/bin/env python3
"""
WhatsApp Campaign Dashboard: design a message, manage leads, send, track results.

Run:  python app.py      then open http://127.0.0.1:5050
Without credentials in .env it runs in DEMO mode (nothing is really sent).
"""

import csv
import io
import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request, send_from_directory

import wa_api
from wa_api import normalize_phone

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "dashboard.db")
DAILY_LIMIT = int(os.getenv("WA_DAILY_LIMIT", "250"))

app = Flask(__name__, static_folder=os.path.join(BASE, "static"), static_url_path="/static")
db_lock = threading.Lock()


# ================================================================ database

def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def q(sql, args=(), one=False):
    with db_lock, connect() as conn:
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    return (rows[0] if rows else None) if one else rows


def x(sql, args=()):
    with db_lock, connect() as conn:
        cur = conn.execute(sql, args)
        conn.commit()
        return cur.lastrowid


def init_db():
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS leads (
            id INTEGER PRIMARY KEY,
            phone TEXT UNIQUE NOT NULL,
            name TEXT DEFAULT '',
            tag TEXT DEFAULT '',
            opted_in INTEGER DEFAULT 0,
            opted_out INTEGER DEFAULT 0,
            created TEXT
        );
        CREATE TABLE IF NOT EXISTS campaigns (
            id INTEGER PRIMARY KEY,
            template TEXT, language TEXT, created TEXT,
            total INTEGER DEFAULT 0, sent INTEGER DEFAULT 0,
            failed INTEGER DEFAULT 0, status TEXT, note TEXT DEFAULT '',
            demo INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY,
            campaign_id INTEGER, phone TEXT, name TEXT,
            status TEXT, detail TEXT, ts TEXT
        );
        CREATE TABLE IF NOT EXISTS demo_templates (
            name TEXT, language TEXT, category TEXT, status TEXT, components TEXT,
            PRIMARY KEY (name, language)
        );
        """)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def demo_mode():
    return not wa_api.is_configured()


def sent_last_24h():
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    row = q("SELECT COUNT(DISTINCT phone) AS n FROM messages WHERE status='sent' AND ts >= ?",
            (since,), one=True)
    return row["n"]


def yes(v):
    return str(v or "").strip().lower() in {"yes", "y", "true", "1", "on"}


# ================================================================ pages

@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/status")
def status():
    stats = q("""SELECT COUNT(*) AS total,
                        SUM(opted_in=1 AND opted_out=0) AS reachable,
                        SUM(opted_out=1) AS opted_out
                 FROM leads""", one=True)
    return jsonify({
        "demo": demo_mode(),
        "can_manage_templates": wa_api.can_manage_templates(),
        "phone_id": wa_api.cfg()["phone_id"][-4:].rjust(8, "•") if wa_api.cfg()["phone_id"] else "",
        "leads": stats["total"] or 0,
        "reachable": stats["reachable"] or 0,
        "opted_out": stats["opted_out"] or 0,
        "sent_24h": sent_last_24h(),
        "daily_limit": DAILY_LIMIT,
        "running": runner.current_id(),
    })


# ================================================================ templates

TEMPLATE_NAME_RE = re.compile(r"^[a-z0-9_]{1,512}$")


def body_variables(text):
    return sorted({int(n) for n in re.findall(r"\{\{(\d+)\}\}", text or "")})


@app.get("/api/templates")
def get_templates():
    if wa_api.can_manage_templates():
        try:
            return jsonify(wa_api.list_templates())
        except wa_api.WAError as e:
            return jsonify({"error": e.message}), 400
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

    # ---- validation (mirrors Meta's main rules so you get errors before submitting)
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
        errors.append(f"Give a sample value for variable(s): {', '.join('{{%d}}' % n for n in missing)}.")
    if len(quick_replies) > 3:
        errors.append("At most 3 quick-reply buttons.")
    if url_text and not url.startswith("https://"):
        errors.append("Button link must start with https://")
    if errors:
        return jsonify({"error": " ".join(errors)}), 400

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
            return jsonify({"error": e.message}), 400

    x("INSERT OR REPLACE INTO demo_templates VALUES (?,?,?,?,?)",
      (name, language, category, "APPROVED", json.dumps(components)))
    return jsonify({"ok": True, "status": "APPROVED (demo)"})


@app.delete("/api/templates/<name>")
def del_template(name):
    if wa_api.can_manage_templates():
        try:
            wa_api.delete_template(name)
        except wa_api.WAError as e:
            return jsonify({"error": e.message}), 400
    else:
        x("DELETE FROM demo_templates WHERE name=?", (name,))
    return jsonify({"ok": True})


# ================================================================ leads

@app.get("/api/leads")
def get_leads():
    search = f"%{request.args.get('q', '').strip()}%"
    tag = request.args.get("tag", "")
    sql = "SELECT * FROM leads WHERE (phone LIKE ? OR name LIKE ? OR tag LIKE ?)"
    args = [search, search, search]
    if tag:
        sql += " AND tag = ?"
        args.append(tag)
    return jsonify(q(sql + " ORDER BY id DESC", args))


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
             opted_in=MAX(opted_in, ?) WHERE id=?""", (name, tag, int(opted_in), existing["id"]))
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
        return jsonify({"error": "Invalid phone number. Use international format, e.g. +44 7700 900123."}), 400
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
        return jsonify({"error": "Nothing to import."}), 400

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
            x(f"UPDATE leads SET {field}=? WHERE id=?", (str(d[field]).strip(), lead_id))
    for field in ("opted_in", "opted_out"):
        if field in d:
            x(f"UPDATE leads SET {field}=? WHERE id=?", (int(bool(d[field])), lead_id))
    return jsonify({"ok": True})


@app.post("/api/leads/delete")
def delete_leads():
    ids = [int(i) for i in request.get_json(force=True).get("ids", [])]
    for i in ids:
        x("DELETE FROM leads WHERE id=?", (i,))
    return jsonify({"ok": True, "deleted": len(ids)})


# ================================================================ campaigns

def template_body(components):
    for c in components or []:
        if c.get("type", "").upper() == "BODY":
            return c.get("text", "")
    return ""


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
        leads = [q("SELECT * FROM leads WHERE id=?", (i,), one=True) for i in ids]
        leads = [l for l in leads if l]
    elif aud == "tag":
        leads = q("SELECT * FROM leads WHERE tag=?", (d.get("tag", ""),))
    else:
        leads = q("SELECT * FROM leads")

    already = set()
    if d.get("skip_already", True):
        already = {r["phone"] for r in q(
            """SELECT m.phone FROM messages m JOIN campaigns c ON c.id = m.campaign_id
               WHERE c.template=? AND m.status='sent'""", (d.get("template"),))}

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
    remaining = max(DAILY_LIMIT - sent_last_24h(), 0)
    return jsonify({"count": len(leads), "skipped": skipped, "samples": samples,
                    "daily_remaining": remaining, "demo": demo_mode()})


class Runner:
    """Sends one campaign at a time on a background thread."""

    def __init__(self):
        self.lock = threading.Lock()
        self.cid = None
        self.stop_flag = threading.Event()

    def current_id(self):
        return self.cid

    def start(self, cid, d, leads):
        with self.lock:
            if self.cid:
                return False
            self.cid = cid
            self.stop_flag.clear()
        threading.Thread(target=self._run, args=(cid, d, leads), daemon=True).start()
        return True

    def stop(self):
        self.stop_flag.set()

    def _run(self, cid, d, leads):
        demo = demo_mode()
        rate = min(max(float(d.get("rate", 5)), 0.2), 20)
        delay = 1.0 / rate
        mapping = d.get("mapping", [])
        sent = failed = 0
        final, note = "done", ""
        try:
            for lead in leads:
                if self.stop_flag.is_set():
                    final, note = "stopped", "Stopped by you."
                    break
                if not demo and sent_last_24h() >= DAILY_LIMIT:
                    final, note = "paused", f"Daily limit of {DAILY_LIMIT} reached. Send again tomorrow; already-sent leads are skipped."
                    break
                # skip anyone who opted out while the campaign was running
                fresh = q("SELECT opted_out FROM leads WHERE id=?", (lead["id"],), one=True)
                if not fresh or fresh["opted_out"]:
                    continue

                params = [resolve_var(m, lead) for m in mapping]
                if demo:
                    time.sleep(min(delay, 0.4))
                    status, detail = "simulated", "demo mode: not really sent"
                else:
                    status, code, detail = wa_api.send_template(
                        lead["phone"], d["template"], d["language"], params)
                    if status == "sent":
                        detail = code
                    elif status == "stop":
                        x("INSERT INTO messages (campaign_id, phone, name, status, detail, ts) VALUES (?,?,?,?,?,?)",
                          (cid, lead["phone"], lead["name"], "failed", f"{code}: {detail}", now()))
                        failed += 1
                        final, note = "stopped", f"WhatsApp asked us to stop: {detail}"
                        break
                    else:
                        detail = f"{code}: {detail}"

                x("INSERT INTO messages (campaign_id, phone, name, status, detail, ts) VALUES (?,?,?,?,?,?)",
                  (cid, lead["phone"], lead["name"], status, str(detail or ""), now()))
                if status in ("sent", "simulated"):
                    sent += 1
                else:
                    failed += 1
                x("UPDATE campaigns SET sent=?, failed=? WHERE id=?", (sent, failed, cid))
                if not demo:
                    time.sleep(delay)
        except Exception as e:  # keep the dashboard alive whatever happens
            final, note = "error", str(e)
        finally:
            x("UPDATE campaigns SET sent=?, failed=?, status=?, note=? WHERE id=?",
              (sent, failed, final, note, cid))
            with self.lock:
                self.cid = None


runner = Runner()


@app.post("/api/campaigns")
def start_campaign():
    d = request.get_json(force=True)
    if not d.get("template"):
        return jsonify({"error": "Choose a message template first."}), 400
    if runner.current_id():
        return jsonify({"error": "A campaign is already sending. Wait for it or stop it."}), 409
    leads, _ = pick_audience(d)
    limit = int(d.get("limit") or 0)
    if limit:
        leads = leads[:limit]
    if not leads:
        return jsonify({"error": "No leads to send to (check opt-in status and audience)."}), 400
    cid = x("INSERT INTO campaigns (template, language, created, total, status, demo) VALUES (?,?,?,?,?,?)",
            (d["template"], d.get("language", "en_US"), now(), len(leads), "sending", int(demo_mode())))
    runner.start(cid, d, leads)
    return jsonify({"ok": True, "id": cid, "total": len(leads)})


@app.get("/api/campaigns")
def list_campaigns():
    return jsonify(q("SELECT * FROM campaigns ORDER BY id DESC LIMIT 100"))


@app.get("/api/campaigns/<int:cid>")
def get_campaign(cid):
    c = q("SELECT * FROM campaigns WHERE id=?", (cid,), one=True)
    if not c:
        return jsonify({"error": "not found"}), 404
    c["messages"] = q("SELECT * FROM messages WHERE campaign_id=? ORDER BY id DESC", (cid,))
    return jsonify(c)


@app.post("/api/campaigns/<int:cid>/stop")
def stop_campaign(cid):
    if runner.current_id() == cid:
        runner.stop()
    return jsonify({"ok": True})


init_db()

if __name__ == "__main__":
    port = int(os.getenv("PORT", "5050"))
    print(f"\n  WhatsApp dashboard: http://127.0.0.1:{port}   ({'DEMO mode' if demo_mode() else 'LIVE'})\n")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
