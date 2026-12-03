#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
استار | دکمه‌ساز شیشه‌ای بله
قابلیت‌ها: دکمه رنگی، کپی خودکار، ساخت پست، امضا، اشتراک، تیکت، دعوت، لیدربورد
"""

import os
import re
import json
import time
import logging
import sqlite3
import secrets
import string
import threading
from datetime import datetime, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler

import requests
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.environ.get("BALE_TOKEN") or os.environ.get("TOKEN")
if not TOKEN:
    raise SystemExit("BALE_TOKEN تنظیم نشده")

ADMIN_ID = int(os.environ.get("ADMIN_ID", "1369192211"))
BOT_USERNAME = os.environ.get("BOT_USERNAME", "Glass_star_bot")
SUPPORT_USER = "@fazellrahimii"
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
DB_PATH = os.environ.get("DB_PATH", "./data/bot.db")

API = f"https://tapi.bale.ai/bot{TOKEN}"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("star")

# ───────────────────────── تاریخ شمسی ─────────────────────────
def to_jalali(dt: datetime) -> str:
    if dt is None:
        return "—"
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", ""))
        except Exception:
            return str(dt)
    gy, gm, gd = dt.year, dt.month, dt.day
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    if gy > 1600:
        jy = 979
        gy -= 1600
    else:
        jy = 0
        gy -= 621
    gy2 = gy + 1 if gm > 2 else gy
    days = (
        365 * gy
        + (gy2 + 3) // 4
        - (gy2 + 99) // 100
        + (gy2 + 399) // 400
        - 80
        + gd
        + g_d_m[gm - 1]
    )
    jy += 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + (days % 31)
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + ((days - 186) % 30)
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


def remaining_text(expires_at) -> str:
    if not expires_at:
        return "ندارد"
    if isinstance(expires_at, str):
        try:
            expires_at = datetime.fromisoformat(expires_at.replace("Z", ""))
        except Exception:
            return "نامشخص"
    now = datetime.utcnow()
    if expires_at <= now:
        return "منقضی شده"
    delta = expires_at - now
    days = delta.days
    hours = delta.seconds // 3600
    if days > 0:
        return f"{days} روز و {hours} ساعت"
    mins = (delta.seconds % 3600) // 60
    return f"{hours} ساعت و {mins} دقیقه"


# ───────────────────────── دکمه رنگی / کپی ─────────────────────────
COLOR_MAP = {
    "🔴": "danger",   # قرمز
    "🔵": "primary",  # سبز کم‌رنگ
    "🟢": "success",  # سبز تیره
}


def parse_button_text(text: str):
    text = (text or "").strip()
    style = None
    for emoji, st in COLOR_MAP.items():
        if text.startswith(emoji):
            style = st
            text = text[len(emoji):].strip()
            break
    return text or "دکمه", style


def normalize_url(u: str) -> str:
    u = (u or "").strip()
    if not u:
        return u
    if "://" in u:
        scheme, rest = u.split("://", 1)
        u = scheme.lower() + "://" + rest
    else:
        u = "https://" + u.lstrip("/")
    return u


def parse_link_target(raw: str):
    raw = (raw or "").strip()
    if len(raw) >= 2 and raw.startswith("%") and raw.endswith("%"):
        return {"copy_text": {"text": raw[1:-1]}}
    return {"url": normalize_url(raw)}


def make_kb_btn(text: str, style: str = None):
    display, auto_style = parse_button_text(text)
    st = style or auto_style
    btn = {"text": text}
    if st:
        btn["style"] = st
    return btn


def buttons_to_inline(rows):
    out = []
    for row in rows or []:
        line = []
        for b in row:
            text = b.get("text") or "دکمه"
            display, style = parse_button_text(text)
            style = b.get("style") or style
            btn = {"text": display}
            if b.get("copy_text"):
                btn["copy_text"] = b["copy_text"]
            elif b.get("url"):
                btn["url"] = b["url"]
            elif b.get("callback_data"):
                btn["callback_data"] = b["callback_data"]
            if style:
                btn["style"] = style
            line.append(btn)
        if line:
            out.append(line)
    return out


def store_button(text: str, link_raw: str):
    display, style = parse_button_text(text)
    stored_text = text.strip()
    target = parse_link_target(link_raw)
    btn = {"text": stored_text}
    btn.update(target)
    if style:
        btn["style"] = style
    return btn


# ───────────────────────── دیتابیس ─────────────────────────
_pg = None
_use_pg = bool(DATABASE_URL)


def _connect_pg():
    global _pg
    import psycopg2
    if _pg is None or _pg.closed:
        _pg = psycopg2.connect(DATABASE_URL, sslmode="require")
        _pg.autocommit = True
    return _pg


class DB:
    def __init__(self):
        if _use_pg:
            self.kind = "pg"
        else:
            self.kind = "sqlite"
            os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
            self.path = DB_PATH

    def conn(self):
        if self.kind == "pg":
            return _connect_pg()
        c = sqlite3.connect(self.path, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    def execute(self, sql, params=(), fetch=None):
        if self.kind == "pg":
            sql = sql.replace("?", "%s")
            conn = self.conn()
            cur = conn.cursor()
            cur.execute(sql, params)
            if fetch == "one":
                row = cur.fetchone()
                if not row:
                    return None
                cols = [d[0] for d in cur.description]
                return dict(zip(cols, row))
            if fetch == "all":
                cols = [d[0] for d in cur.description] if cur.description else []
                return [dict(zip(cols, r)) for r in cur.fetchall()]
            return cur.rowcount
        else:
            conn = self.conn()
            cur = conn.cursor()
            cur.execute(sql, params)
            if fetch == "one":
                row = cur.fetchone()
                conn.commit()
                conn.close()
                return dict(row) if row else None
            if fetch == "all":
                rows = cur.fetchall()
                conn.commit()
                conn.close()
                return [dict(r) for r in rows]
            conn.commit()
            conn.close()
            return cur.rowcount

    def init(self):
        if self.kind == "pg":
            stmts = [
                """CREATE TABLE IF NOT EXISTS star_users (
                    user_id BIGINT PRIMARY KEY, username TEXT, first_name TEXT,
                    started_at TEXT, referred_by BIGINT, ref_count INTEGER DEFAULT 0)""",
                """CREATE TABLE IF NOT EXISTS star_subs (
                    user_id BIGINT PRIMARY KEY, plan TEXT, expires_at TEXT,
                    channel_id TEXT, signature_text TEXT, can_edit INTEGER DEFAULT 0)""",
                """CREATE TABLE IF NOT EXISTS star_tickets (
                    id SERIAL PRIMARY KEY, tracking TEXT UNIQUE, user_id BIGINT,
                    status TEXT, created_at TEXT)""",
                """CREATE TABLE IF NOT EXISTS star_ticket_msgs (
                    id SERIAL PRIMARY KEY, ticket_id INTEGER, from_admin INTEGER,
                    text TEXT, created_at TEXT)""",
            ]
        else:
            stmts = [
                """CREATE TABLE IF NOT EXISTS star_users (
                    user_id BIGINT PRIMARY KEY, username TEXT, first_name TEXT,
                    started_at TEXT, referred_by BIGINT, ref_count INTEGER DEFAULT 0)""",
                """CREATE TABLE IF NOT EXISTS star_subs (
                    user_id BIGINT PRIMARY KEY, plan TEXT, expires_at TEXT,
                    channel_id TEXT, signature_text TEXT, can_edit INTEGER DEFAULT 0)""",
                """CREATE TABLE IF NOT EXISTS star_tickets (
                    id INTEGER PRIMARY KEY, tracking TEXT UNIQUE, user_id BIGINT,
                    status TEXT, created_at TEXT)""",
                """CREATE TABLE IF NOT EXISTS star_ticket_msgs (
                    id INTEGER PRIMARY KEY, ticket_id INTEGER, from_admin INTEGER,
                    text TEXT, created_at TEXT)""",
            ]
        for s in stmts:
            try:
                self.execute(s)
            except Exception as e:
                log.warning("init table: %s", e)
        for alter in [
            "ALTER TABLE star_users ADD COLUMN referred_by BIGINT",
            "ALTER TABLE star_users ADD COLUMN ref_count INTEGER DEFAULT 0",
        ]:
            try:
                self.execute(alter)
            except Exception:
                pass


db = DB()
states = {}


def get_state(uid):
    return states.setdefault(uid, {"step": None, "data": {}})


def clear_state(uid):
    states.pop(uid, None)


# ───────────────────────── API بله ─────────────────────────
def api(method, **kwargs):
    try:
        r = requests.post(f"{API}/{method}", json=kwargs, timeout=30)
        data = r.json()
        if not data.get("ok"):
            log.warning("api %s: %s", method, data)
        return data
    except Exception as e:
        log.exception("api %s error: %s", method, e)
        return {"ok": False, "description": str(e)}


def send_message(chat_id, text, reply_markup=None, reply_to=None):
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    if reply_to:
        payload["reply_to_message_id"] = reply_to
    return api("sendMessage", **payload)


def answer_callback(cq_id, text=None):
    payload = {"callback_query_id": cq_id}
    if text:
        payload["text"] = text
    return api("answerCallbackQuery", **payload)


def delete_message(chat_id, message_id):
    return api("deleteMessage", chat_id=chat_id, message_id=message_id)


def get_chat_member(chat_id, user_id):
    return api("getChatMember", chat_id=chat_id, user_id=user_id)


def get_chat(chat_id):
    return api("getChat", chat_id=chat_id)


# ───────────────────────── کیبوردها ─────────────────────────
def main_kb(is_admin=False):
    rows = [
        [make_kb_btn("🟢 📝 ساخت پست")],
        [make_kb_btn("🔵 👤 حساب کاربری"), make_kb_btn("🔵 ✍️ امضا زیر پیام")],
        [make_kb_btn("🟢 🏆 لیدربورد"), make_kb_btn("🔵 🔗 دعوت دوستان")],
        [make_kb_btn("🔵 🎫 تیکت و پشتیبانی"), make_kb_btn("🔵 🤖 ربات‌های دیگر")],
        [make_kb_btn("🔵 📖 راهنما")],
    ]
    return {"keyboard": rows, "resize_keyboard": True}


def back_kb(text="🔙 بازگشت"):
    return {"keyboard": [[make_kb_btn(text)]], "resize_keyboard": True}


def inline(rows):
    return {"inline_keyboard": rows}


def plus_editor_markup(buttons, current_row):
    rows = []
    for row in buttons or []:
        line = []
        for b in row:
            display, style = parse_button_text(b.get("text") or "دکمه")
            style = b.get("style") or style
            cell = {"text": display, "callback_data": "noop"}
            if style:
                cell["style"] = style
            line.append(cell)
        if line:
            rows.append(line)
    cur = list(current_row or [])
    line = []
    for b in cur:
        display, style = parse_button_text(b.get("text") or "دکمه")
        style = b.get("style") or style
        cell = {"text": display, "callback_data": "noop"}
        if style:
            cell["style"] = style
        line.append(cell)
    line.append({"text": "➕", "callback_data": "plus:same", "style": "primary"})
    rows.append(line)
    rows.append([{"text": "➕ ردیف پایین", "callback_data": "plus:new", "style": "primary"}])
    rows.append([{"text": "✅ تمام", "callback_data": "plus:done", "style": "success"}])
    return inline(rows)


# ───────────────────────── کاربران و اشتراک ─────────────────────────
def ensure_user(user, referred_by=None):
    uid = user["id"]
    username = user.get("username") or ""
    first_name = user.get("first_name") or ""
    now = datetime.utcnow().isoformat()
    row = db.execute("SELECT user_id FROM star_users WHERE user_id=?", (uid,), fetch="one")
    if not row:
        db.execute(
            "INSERT INTO star_users (user_id, username, first_name, started_at, referred_by, ref_count) VALUES (?,?,?,?,?,?)",
            (uid, username, first_name, now, referred_by, 0),
        )
        return True
    db.execute(
        "UPDATE star_users SET username=?, first_name=? WHERE user_id=?",
        (username, first_name, uid),
    )
    return False


def get_sub(uid):
    return db.execute("SELECT * FROM star_subs WHERE user_id=?", (uid,), fetch="one")


def is_sub_active(uid):
    sub = get_sub(uid)
    if not sub or not sub.get("expires_at"):
        return False
    try:
        exp = datetime.fromisoformat(sub["expires_at"].replace("Z", ""))
        return exp > datetime.utcnow()
    except Exception:
        return False


def add_sub_days(uid, days, plan_label=None):
    now = datetime.utcnow()
    row = get_sub(uid)
    base = now
    channel_id = signature_text = None
    can_edit = 0
    if row:
        channel_id = row.get("channel_id")
        signature_text = row.get("signature_text")
        can_edit = row.get("can_edit") or 0
        if row.get("expires_at"):
            try:
                exp = datetime.fromisoformat(str(row["expires_at"]).replace("Z", ""))
                if exp > now:
                    base = exp
            except Exception:
                pass
    new_exp = base + timedelta(days=int(days))
    exp_s = new_exp.isoformat()
    plan = plan_label or (row.get("plan") if row else "gift")
    if row:
        db.execute("UPDATE star_subs SET plan=?, expires_at=? WHERE user_id=?", (plan, exp_s, uid))
    else:
        db.execute(
            "INSERT INTO star_subs (user_id, plan, expires_at, channel_id, signature_text, can_edit) VALUES (?,?,?,?,?,?)",
            (uid, plan, exp_s, channel_id, signature_text, can_edit),
        )
    return exp_s


def activate_sub(uid, plan):
    days = {"1m": 30, "3m": 90, "1y": 365}.get(plan, 30)
    return add_sub_days(uid, days, plan_label=plan)


def apply_referral_reward(referrer_id):
    row = db.execute("SELECT ref_count FROM star_users WHERE user_id=?", (referrer_id,), fetch="one")
    count = int((row or {}).get("ref_count") or 0) + 1
    db.execute("UPDATE star_users SET ref_count=? WHERE user_id=?", (count, referrer_id))
    send_message(referrer_id, "✅ دعوت موفق بود!\nتعداد دعوت‌های موفق شما: *%d*" % count)
    if count % 3 == 0:
        months = min(count // 3, 12)
        exp = add_sub_days(referrer_id, months * 30, plan_label="ref%dm" % months)
        send_message(
            referrer_id,
            "🎁 با %d دعوت موفق، *%d ماه* اشتراک برای شما فعال/تمدید شد.\nتاریخ اتمام (شمسی): %s"
            % (count, months, to_jalali(datetime.fromisoformat(exp))),
        )
    return count


def revoke_sub(uid):
    db.execute("DELETE FROM star_subs WHERE user_id=?", (uid,))


def count_users():
    row = db.execute("SELECT COUNT(*) AS c FROM star_users", fetch="one")
    return row["c"] if row else 0


def leaderboard_text(limit=15):
    rows = db.execute(
        "SELECT user_id, ref_count FROM star_users WHERE COALESCE(ref_count,0) > 0 ORDER BY ref_count DESC LIMIT ?",
        (limit,),
        fetch="all",
    ) or []
    if not rows:
        return "🏆 *لیدربورد دعوت*\n\nهنوز دعوتی ثبت نشده."
    lines = ["🏆 *لیدربورد دعوت*\n", "رتبه | آیدی عددی | دعوت موفق"]
    for i, r in enumerate(rows, 1):
        medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(i, f"{i}.")
        lines.append(f"{medal} `{r['user_id']}` — *{int(r.get('ref_count') or 0)}*")
    lines.append("\n_نام کاربران نمایش داده نمی‌شود._")
    return "\n".join(lines)


# ───────────────────────── تیکت ─────────────────────────
def new_tracking():
    return "ST" + "".join(secrets.choice(string.digits) for _ in range(8))


def create_ticket(uid, text):
    tracking = new_tracking()
    now = datetime.utcnow().isoformat()
    if db.kind == "pg":
        db.execute(
            "INSERT INTO star_tickets (tracking, user_id, status, created_at) VALUES (?,?,?,?)",
            (tracking, uid, "open", now),
        )
        row = db.execute("SELECT id FROM star_tickets WHERE tracking=?", (tracking,), fetch="one")
        tid = row["id"]
        db.execute(
            "INSERT INTO star_ticket_msgs (ticket_id, from_admin, text, created_at) VALUES (?,?,?,?)",
            (tid, 0, text, now),
        )
    else:
        row = db.execute("SELECT COALESCE(MAX(id),0)+1 AS n FROM star_tickets", fetch="one")
        tid = row["n"]
        db.execute(
            "INSERT INTO star_tickets (id, tracking, user_id, status, created_at) VALUES (?,?,?,?,?)",
            (tid, tracking, uid, "open", now),
        )
        mid = db.execute("SELECT COALESCE(MAX(id),0)+1 AS n FROM star_ticket_msgs", fetch="one")["n"]
        db.execute(
            "INSERT INTO star_ticket_msgs (id, ticket_id, from_admin, text, created_at) VALUES (?,?,?,?,?)",
            (mid, tid, 0, text, now),
        )
    return tracking, tid


def get_ticket_by_tracking(tr):
    return db.execute("SELECT * FROM star_tickets WHERE tracking=?", (tr,), fetch="one")


def close_ticket(tr):
    db.execute("UPDATE star_tickets SET status=? WHERE tracking=?", ("closed", tr))


def add_ticket_msg(ticket_id, from_admin, text):
    now = datetime.utcnow().isoformat()
    if db.kind == "pg":
        db.execute(
            "INSERT INTO star_ticket_msgs (ticket_id, from_admin, text, created_at) VALUES (?,?,?,?)",
            (ticket_id, 1 if from_admin else 0, text, now),
        )
    else:
        mid = db.execute("SELECT COALESCE(MAX(id),0)+1 AS n FROM star_ticket_msgs", fetch="one")["n"]
        db.execute(
            "INSERT INTO star_ticket_msgs (id, ticket_id, from_admin, text, created_at) VALUES (?,?,?,?,?)",
            (mid, ticket_id, 1 if from_admin else 0, text, now),
        )


def ticket_messages(ticket_id):
    return db.execute(
        "SELECT * FROM star_ticket_msgs WHERE ticket_id=? ORDER BY id",
        (ticket_id,),
        fetch="all",
    ) or []


# ───────────────────────── محتوا و پست ─────────────────────────
def extract_content_from_message(msg):
    content = {"text": None, "file_id": None, "kind": "text"}
    if msg.get("text"):
        content["text"] = msg["text"]
        content["kind"] = "text"
    elif msg.get("caption"):
        content["text"] = msg.get("caption")
    if msg.get("photo"):
        content["file_id"] = msg["photo"][-1]["file_id"]
        content["kind"] = "photo"
    elif msg.get("video"):
        content["file_id"] = msg["video"]["file_id"]
        content["kind"] = "video"
    elif msg.get("document"):
        content["file_id"] = msg["document"]["file_id"]
        content["kind"] = "document"
    elif msg.get("audio"):
        content["file_id"] = msg["audio"]["file_id"]
        content["kind"] = "audio"
    elif msg.get("voice"):
        content["file_id"] = msg["voice"]["file_id"]
        content["kind"] = "voice"
    return content


def format_preview(content, buttons):
    lines = []
    c = content or {}
    if c.get("text"):
        lines.append(c["text"][:500])
    if c.get("kind") and c["kind"] != "text":
        lines.append(f"[{c['kind']}]")
    if buttons:
        lines.append("\nدکمه‌ها:")
        for row in buttons:
            parts = []
            for b in row:
                t = b.get("text") or "?"
                if b.get("copy_text"):
                    parts.append(f"{t} → 📋کپی")
                else:
                    parts.append(f"{t} → {b.get('url', '')}")
            lines.append(" | ".join(parts))
    return "\n".join(lines) if lines else "(خالی)"


def apply_signature_if_needed(data):
    if data.get("include_sig") and data.get("sig_text"):
        content = data.get("content") or {}
        sig = data["sig_text"]
        txt = content.get("text") or ""
        content["text"] = (txt + "\n\n" + sig).strip() if txt else sig
        data["content"] = content
    return data


def send_post_payload(chat_id, payload, as_preview=False):
    content = payload.get("content") or {}
    buttons = payload.get("buttons") or []
    markup = {"inline_keyboard": buttons_to_inline(buttons)} if buttons else None
    kind = content.get("kind") or "text"
    text = content.get("text") or ""
    file_id = content.get("file_id")
    if kind == "photo" and file_id:
        return api("sendPhoto", chat_id=chat_id, photo=file_id, caption=text or None, reply_markup=markup)
    if kind == "video" and file_id:
        return api("sendVideo", chat_id=chat_id, video=file_id, caption=text or None, reply_markup=markup)
    if kind == "document" and file_id:
        return api("sendDocument", chat_id=chat_id, document=file_id, caption=text or None, reply_markup=markup)
    if kind == "audio" and file_id:
        return api("sendAudio", chat_id=chat_id, audio=file_id, caption=text or None, reply_markup=markup)
    if kind == "voice" and file_id:
        return api("sendVoice", chat_id=chat_id, voice=file_id, caption=text or None, reply_markup=markup)
    return send_message(chat_id, text or "—", reply_markup=markup)


def parse_command_buttons(text):
    rows = []
    for line in text.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split("&&")]
        row = []
        for p in parts:
            if " - " in p:
                t, u = p.split(" - ", 1)
            elif "-" in p:
                t, u = p.split("-", 1)
            else:
                continue
            t, u = t.strip(), u.strip()
            if t and u:
                row.append(store_button(t, u))
        if row:
            rows.append(row)
    return rows


def start_create_post(chat_id, uid):
    st = get_state(uid)
    st["step"] = "wait_content"
    st["data"] = {}
    send_message(
        chat_id,
        "⚠️ اگر می‌خواهید *دکمه رنگی* بسازید، آخرین نسخه بله را از bale.ai دانلود و نصب کنید.\n\n"
        "📝 لطفاً مطلب خودتان را بفرستید\n"
        "(متن، عکس، فیلم، فایل و ...)",
        reply_markup=back_kb(),
    )


def after_content(chat_id, uid):
    st = get_state(uid)
    st["step"] = "choose_btn_mode"
    kb = inline(
        [
            [
                {"text": "⌨️ دکمه دستوری", "callback_data": "btnmode:cmd", "style": "primary"},
                {"text": "➕ با دکمه", "callback_data": "btnmode:plus", "style": "success"},
            ],
            [{"text": "⏭ بدون دکمه", "callback_data": "btnmode:none"}],
        ]
    )
    send_message(chat_id, "محتوا دریافت شد ✅\n\nنوع دکمه را انتخاب کنید:", reply_markup=kb)
    send_message(chat_id, "برای انصراف: 🔙 بازگشت", reply_markup=back_kb())


def show_preview(chat_id, uid):
    st = get_state(uid)
    st["step"] = "preview"
    buttons = st["data"].get("buttons") or []
    prev = format_preview(st["data"].get("content") or {}, buttons)
    kb = {
        "keyboard": [
            [make_kb_btn("🟢 ✅ درست است"), make_kb_btn("🔵 ✏️ نیاز به اصلاح دارد")],
            [make_kb_btn("🔙 بازگشت")],
        ],
        "resize_keyboard": True,
    }
    send_message(chat_id, "👁 *پیش‌نمایش*\n\n" + prev, reply_markup=kb)
    send_post_payload(chat_id, {"content": st["data"].get("content") or {}, "buttons": buttons})


def ask_channel(chat_id, uid):
    st = get_state(uid)
    st["step"] = "wait_channel"
    send_message(
        chat_id,
        "📢 *کانال مقصد*\n\n"
        "آیدی کانال را بفرستید (با @ یا عددی).\n\n"
        f"⚠️ اگر می‌خواهید در کانال از ربات استفاده کنید:\n"
        f"بخش *مدیران* ← *افزودن مدیر* ← سرچ کنید `{BOT_USERNAME}` و ربات را اضافه کنید.\n\n"
        "ربات و خودتان باید ادمین کانال باشید.",
        reply_markup=back_kb(),
    )


def ask_send_method(chat_id, uid):
    st = get_state(uid)
    data = st["data"]
    ch = data.get("channel_id")
    sub = get_sub(uid)
    if sub and sub.get("signature_text") and sub.get("channel_id"):
        sch = str(sub["channel_id"])
        chs = str(ch)
        if sch == chs or sch.lstrip("@") == chs.lstrip("@"):
            st["data"]["sig_text"] = sub["signature_text"]
            st["step"] = "ask_include_sig"
            kb = {
                "keyboard": [
                    [make_kb_btn("🟢 ✅ بله، امضا اضافه شود"), make_kb_btn("🔴 ❌ نه، بدون امضا")],
                    [make_kb_btn("🔙 بازگشت")],
                ],
                "resize_keyboard": True,
            }
            send_message(
                chat_id,
                "✍️ برای این کانال *امضا* فعال است.\n"
                "متن امضا:\n%s\n\n"
                "آیا موقع ارسال، امضا به انتهای مطلب اضافه شود؟" % (sub["signature_text"],),
                reply_markup=kb,
            )
            return
    do_direct_send(chat_id, uid)


def do_direct_send(chat_id, uid):
    st = get_state(uid)
    data = apply_signature_if_needed(dict(st["data"]))
    ch = data.get("channel_id")
    r = send_post_payload(ch, data)
    clear_state(uid)
    if r.get("ok"):
        mid = (r.get("result") or {}).get("message_id")
        uname = None
        try:
            info = get_chat(ch)
            uname = ((info.get("result") or {}).get("username") or "").lstrip("@")
        except Exception:
            pass
        if uname and mid:
            link = f"https://ble.ir/{uname}/{mid}"
        else:
            cid = str(ch).replace("-100", "").lstrip("-")
            link = f"https://ble.ir/c/{cid}/{mid}" if mid else "—"
        send_message(chat_id, f"✅ پست ارسال شد.\n\n🔗 {link}", reply_markup=main_kb())
    else:
        send_message(chat_id, "❌ ارسال ناموفق بود.\n%s" % (r.get("description") or ""), reply_markup=main_kb())


def show_account(chat_id, uid, user):
    sub = get_sub(uid)
    active = is_sub_active(uid)
    exp = (sub or {}).get("expires_at")
    plan = (sub or {}).get("plan") or "—"
    ch = (sub or {}).get("channel_id") or "—"
    sig = "دارد" if (sub or {}).get("signature_text") else "ندارد"
    row = db.execute("SELECT ref_count FROM star_users WHERE user_id=?", (uid,), fetch="one")
    refs = int((row or {}).get("ref_count") or 0)
    name = user.get("first_name") or "—"
    uname = ("@" + user["username"]) if user.get("username") else "—"
    status = "✅ فعال" if active else "❌ غیرفعال"
    text = (
        "👤 *حساب کاربری*\n\n"
        f"🆔 آیدی عددی: `{uid}`\n"
        f"📛 نام: {name}\n"
        f"🔗 یوزرنیم: {uname}\n\n"
        f"📦 وضعیت اشتراک: {status}\n"
        f"🗓 پلن: {plan}\n"
        f"⏳ مانده: {remaining_text(exp)}\n"
        f"📅 تاریخ اتمام (شمسی): {to_jalali(exp) if exp else '—'}\n"
        f"📢 کانال امضا: {ch}\n"
        f"✍️ امضا: {sig}\n\n"
        f"🔗 دعوت‌های موفق: *{refs}*"
    )
    send_message(chat_id, text, reply_markup=main_kb())


def show_help(chat_id):
    send_message(
        chat_id,
        "📖 *راهنمای استار*\n\n"
        "1️⃣ ساخت پست: مطلب (متن/عکس/فیلم/فایل) را بفرستید.\n"
        "2️⃣ نوع دکمه را انتخاب کنید (دستوری / دستی / بدون دکمه).\n"
        "3️⃣ پیش‌نمایش را تأیید کنید و کانال مقصد را بفرستید.\n"
        "4️⃣ پست مستقیم در کانال ارسال می‌شود.\n\n"
        "🎨 *دکمه رنگی*\n"
        "اول متن دکمه یکی از این ایموجی‌ها را بگذارید:\n"
        "🔴 متن → دکمه *قرمز*\n"
        "🔵 متن → دکمه *سبز کم‌رنگ*\n"
        "🟢 متن → دکمه *سبز تیره*\n"
        "مثال: `🔴 عضویت` یا `🟢 دانلود`\n"
        "⚠️ برای دیدن رنگ‌ها آخرین نسخه بله را از bale.ai نصب کنید.\n\n"
        "📋 *دکمه کپی*\n"
        "در قسمت لینک، متن را بین دو `%` بگذارید:\n"
        "`%کد-تخفیف%`\n"
        "با لمس دکمه، متن وسط به‌صورت خودکار کپی می‌شود.\n\n"
        "⌨️ *فرمت دستوری*\n"
        "هر خط یک ردیف؛ دکمه‌های یک ردیف با `&&`:\n"
        "`🔴 کانال - https://ble.ir/xxx`\n"
        "`🔵 ربات - https://ble.ir/bot && 🟢 کپی - %کد123%`\n\n"
        "✍️ امضا: با اشتراک فعال، کانال و متن امضا را تنظیم کنید.\n"
        "🔗 دعوت: هر ۳ دعوت موفق = ۱ ماه اشتراک (تا ۱۲ ماه).\n"
        "🏆 لیدربورد: بیشترین دعوت‌ها (فقط آیدی عددی).\n"
        "🎫 پشتیبانی: از دکمه تیکت استفاده کنید.\n\n"
        "دستورات: /start — /restart",
        reply_markup=main_kb(),
    )


def show_other_bots(chat_id):
    send_message(
        chat_id,
        "🤖 *ربات‌های دیگر ما*\n\n"
        "🧬 شبیه‌ساز زندگی\n@Shabihsaz_zendegi_bot\n\n"
        "🧮 ماشین حساب مهندسی\n@Calculator5bot",
        reply_markup=main_kb(),
    )


def show_invite(chat_id, uid):
    link = "https://ble.ir/%s?start=ref_%s" % (BOT_USERNAME, uid)
    row = db.execute("SELECT ref_count FROM star_users WHERE user_id=?", (uid,), fetch="one")
    refs = int((row or {}).get("ref_count") or 0)
    send_message(
        chat_id,
        "🔗 *دعوت دوستان*\n\n"
        f"لینک اختصاصی شما:\n`{link}`\n\n"
        f"دعوت‌های موفق: *{refs}*\n"
        "هر ۳ دعوت موفق = ۱ ماه اشتراک رایگان (تا سقف ۱۲ ماه).",
        reply_markup=main_kb(),
    )


def show_ticket_menu(chat_id, uid):
    st = get_state(uid)
    st["step"] = "ticket_menu"
    kb = {
        "keyboard": [
            [make_kb_btn("🔵 💬 پیوی"), make_kb_btn("🟢 🤖 از داخل ربات")],
            [make_kb_btn("🔙 بازگشت")],
        ],
        "resize_keyboard": True,
    }
    send_message(chat_id, "🎫 *تیکت و پشتیبانی*\n\nیکی از گزینه‌ها را انتخاب کنید:", reply_markup=kb)


def show_signature_menu(chat_id, uid):
    if not is_sub_active(uid):
        kb = inline(
            [
                [
                    {"text": "۱ ماهه ۷ هزار", "callback_data": "buy:1m", "style": "primary"},
                    {"text": "۳ ماهه ۱۲ هزار", "callback_data": "buy:3m", "style": "primary"},
                ],
                [{"text": "۱ ساله ۸۰ هزار", "callback_data": "buy:1y", "style": "success"}],
            ]
        )
        send_message(
            chat_id,
            "✍️ *امضا زیر پیام*\n\nاین قابلیت نیاز به اشتراک دارد.\nیکی از پلن‌ها را انتخاب کنید:",
            reply_markup=kb,
        )
        send_message(chat_id, "منوی اصلی:", reply_markup=main_kb())
        return
    sub = get_sub(uid) or {}
    if sub.get("channel_id") and sub.get("signature_text"):
        kb = {
            "keyboard": [
                [make_kb_btn("🔵 ✏️ ویرایش متن امضا"), make_kb_btn("🔵 📢 تغییر کانال")],
                [make_kb_btn("🔙 بازگشت")],
            ],
            "resize_keyboard": True,
        }
        send_message(
            chat_id,
            f"✍️ امضای شما فعال است.\n\n📢 کانال: {sub.get('channel_id')}\nمتن:\n{sub.get('signature_text')}",
            reply_markup=kb,
        )
        st = get_state(uid)
        st["step"] = "sig_menu"
        return
    st = get_state(uid)
    st["step"] = "sig_channel"
    send_message(
        chat_id,
        "آیدی کانالی که می‌خواهید امضا زیر پست‌هایش بیاید را بفرستید (@ یا عددی). ربات باید ادمین باشد.",
        reply_markup=back_kb(),
    )


def handle_admin_text(chat_id, uid, text, msg):
    if uid != ADMIN_ID:
        return False
    t = text.strip()
    if t in ("راهنمای ادمین", "/admin"):
        send_message(
            chat_id,
            "🛠 *راهنمای ادمین*\n\n"
            f"👥 تعداد کاربران: `{count_users()}`\n\n"
            "فعال‌سازی:\n`برای ID اشتراک 1m فعال کن`\n(پلن: 1m / 3m / 1y)\n\n"
            "لغو اشتراک:\n`لغو اشتراک ID`\n\n"
            "اطلاع‌رسانی: `اطلاع رسانی ربات`\n"
            "تیکت‌های باز: `تیکت های باز`\n"
            "بستن: `بستن تیکت ST...` یا ریپلای `تیکت ببند`\n"
            "مشاهده: `تیکت ST...`",
        )
        return True
    if t in ("اطلاع رسانی ربات", "اطلاع‌رسانی ربات"):
        st = get_state(uid)
        st["step"] = "admin_broadcast"
        send_message(chat_id, "پیام اطلاع‌رسانی را بفرستید (متن/عکس/فایل/فوروارد):", reply_markup=back_kb())
        return True
    if t in ("تیکت های باز", "تیکت‌های باز", "تیکتهای باز"):
        rows = db.execute(
            "SELECT tracking, user_id FROM star_tickets WHERE status=? ORDER BY id DESC LIMIT 50",
            ("open",),
            fetch="all",
        ) or []
        if not rows:
            send_message(chat_id, "تیکت بازی وجود ندارد.")
            return True
        lines = [f"🎫 تیکت‌های باز ({len(rows)}):"]
        for r in rows:
            lines.append(f"• `{r['tracking']}` — user `{r['user_id']}`")
        send_message(chat_id, "\n".join(lines))
        return True
    mact = re.search(r"برای\s+(\d+)\s+اشتراک\s+(1m|3m|1y)\s+فعال\s*کن", t, re.I)
    if mact:
        target, plan = int(mact.group(1)), mact.group(2).lower()
        activate_sub(target, plan)
        send_message(chat_id, f"✅ اشتراک `{plan}` برای `{target}` فعال شد.")
        send_message(target, f"✅ اشتراک شما ({plan}) فعال شد.\nاز منوی «✍️ امضا زیر پیام» ادامه دهید.")
        return True
    mrev = re.search(r"لغو\s*اشتراک\s+(\d+)", t)
    if mrev:
        target = int(mrev.group(1))
        revoke_sub(target)
        send_message(chat_id, f"✅ اشتراک `{target}` لغو شد.")
        try:
            send_message(target, "اشتراک شما لغو شد.")
        except Exception:
            pass
        return True
    mclose = re.search(r"بستن\s*تیکت\s*(ST\d+)", text, re.I)
    if mclose:
        tr = mclose.group(1)
        close_ticket(tr)
        send_message(chat_id, f"✅ تیکت `{tr}` بسته شد.")
        tk = get_ticket_by_tracking(tr)
        if tk:
            try:
                send_message(tk["user_id"], f"🔒 تیکت `{tr}` توسط پشتیبانی بسته شد.")
            except Exception:
                pass
        return True
    mview = re.search(r"تیکت\s+(ST\d+)", text, re.I)
    if mview:
        tr = mview.group(1)
        tk = get_ticket_by_tracking(tr)
        if not tk:
            send_message(chat_id, "تیکت پیدا نشد.")
            return True
        body = [f"🎫 تیکت `{tr}` | status={tk['status']} | user=`{tk['user_id']}`"]
        for m in ticket_messages(tk["id"]):
            who = "ادمین" if m.get("from_admin") else "کاربر"
            body.append(f"[{who}] {m.get('text')}")
        send_message(chat_id, "\n".join(body)[:4000])
        return True
    if t in ("تیکت ببند", "بستن تیکت") and msg.get("reply_to_message"):
        rt = (msg["reply_to_message"].get("text") or "")
        m = re.search(r"(ST\d+)", rt)
        if m:
            tr = m.group(1)
            close_ticket(tr)
            send_message(chat_id, f"✅ تیکت `{tr}` بسته شد.")
            tk = get_ticket_by_tracking(tr)
            if tk:
                try:
                    send_message(tk["user_id"], f"🔒 تیکت `{tr}` بسته شد.")
                except Exception:
                    pass
            return True
    return False


def handle_start(chat_id, user, text):
    uid = user["id"]
    parts = (text or "").split(maxsplit=1)
    arg = parts[1].strip() if len(parts) == 2 else ""
    if arg.lower() == "restart":
        clear_state(uid)
        ensure_user(user)
        send_message(chat_id, "به منوی اصلی برگشتید.", reply_markup=main_kb())
        return
    referred_by = None
    if arg.startswith("ref_"):
        try:
            referred_by = int(arg[4:].strip())
            if referred_by == uid:
                referred_by = None
        except Exception:
            referred_by = None
    is_new = ensure_user(user, referred_by=referred_by)
    if is_new and referred_by:
        ref_row = db.execute("SELECT user_id FROM star_users WHERE user_id=?", (referred_by,), fetch="one")
        if ref_row:
            apply_referral_reward(referred_by)
    send_message(
        chat_id,
        "🌟 سلام! به ربات *استار* خوش آمدید.\n\n"
        "با من می‌تونی:\n"
        "📝 پست با دکمه شیشه‌ای و *رنگی* بسازی\n"
        "📋 دکمه کپی خودکار بسازی\n"
        "📢 پست را مستقیم به کانال بفرستی\n"
        "✍️ امضا زیر پست‌های کانالت بذاری\n"
        "🎫 تیکت و پشتیبانی بگیری\n"
        "🔗 دوستان را دعوت کن و اشتراک رایگان بگیر\n\n"
        "👇 از دکمه‌های پایین شروع کن.",
        reply_markup=main_kb(),
    )


def process_message(msg):
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    chat_type = chat.get("type")
    user = msg.get("from") or {}
    uid = user.get("id")
    text = (msg.get("text") or "").strip()
    if not uid or not chat_id:
        return
    is_private = chat_type == "private"
    if is_private and text.strip().lower() in ("/restart", "restart"):
        clear_state(uid)
        ensure_user(user)
        send_message(chat_id, "به منوی اصلی برگشتید.", reply_markup=main_kb())
        return
    if text.startswith("/start"):
        if is_private:
            handle_start(chat_id, user, text)
        return
    if not is_private:
        return
    ensure_user(user)
    st = get_state(uid)
    step = st.get("step")
    if text in ("🔙 بازگشت", "بازگشت"):
        clear_state(uid)
        send_message(chat_id, "منوی اصلی:", reply_markup=main_kb())
        return
    if text in ("🟢 📝 ساخت پست", "📝 ساخت پست", "ساخت پست"):
        start_create_post(chat_id, uid)
        return
    if text in ("🔵 👤 حساب کاربری", "👤 حساب کاربری", "حساب کاربری"):
        show_account(chat_id, uid, user)
        return
    if text in ("🔵 ✍️ امضا زیر پیام", "✍️ امضا زیر پیام", "امضا زیر پیام"):
        show_signature_menu(chat_id, uid)
        return
    if text in ("🟢 🏆 لیدربورد", "🏆 لیدربورد", "لیدربورد"):
        send_message(chat_id, leaderboard_text(), reply_markup=main_kb())
        return
    if text in ("🔵 🔗 دعوت دوستان", "🔗 دعوت دوستان", "دعوت دوستان"):
        show_invite(chat_id, uid)
        return
    if text in ("🔵 🎫 تیکت و پشتیبانی", "🎫 تیکت و پشتیبانی", "تیکت و پشتیبانی"):
        show_ticket_menu(chat_id, uid)
        return
    if text in ("🔵 🤖 ربات‌های دیگر", "🤖 ربات‌های دیگر", "ربات‌های دیگر ما"):
        show_other_bots(chat_id)
        return
    if text in ("🔵 📖 راهنما", "📖 راهنما", "راهنما"):
        show_help(chat_id)
        return
    if uid == ADMIN_ID and handle_admin_text(chat_id, uid, text, msg):
        return
    if step == "admin_broadcast" and uid == ADMIN_ID:
        users = db.execute("SELECT user_id FROM star_users", fetch="all") or []
        ok = fail = 0
        for u in users:
            try:
                if msg.get("forward_from") or msg.get("forward_from_chat"):
                    api("forwardMessage", chat_id=u["user_id"], from_chat_id=chat_id, message_id=msg["message_id"])
                else:
                    send_post_payload(u["user_id"], {"content": extract_content_from_message(msg), "buttons": []})
                ok += 1
            except Exception:
                fail += 1
            time.sleep(0.05)
        clear_state(uid)
        send_message(chat_id, f"ارسال شد. موفق: {ok} | ناموفق: {fail}", reply_markup=main_kb())
        return
    if step == "ticket_menu":
        if text in ("🔵 💬 پیوی", "💬 پیوی", "پیوی"):
            clear_state(uid)
            send_message(chat_id, f"برای پشتیبانی در پیوی پیام دهید:\n{SUPPORT_USER}", reply_markup=main_kb())
            return
        if text in ("🟢 🤖 از داخل ربات", "🤖 از داخل ربات", "از داخل ربات"):
            st["step"] = "ticket_wait"
            send_message(chat_id, "لطفاً پیام خودتان را بفرستید:", reply_markup=back_kb())
            return
    if step == "ticket_wait" and text:
        tracking, tid = create_ticket(uid, text)
        clear_state(uid)
        send_message(
            chat_id,
            f"✅ تیکت شما ثبت شد.\n\n🔢 شماره پیگیری: `{tracking}`\n\nپاسخ ادمین همین‌جا اعلام می‌شود.",
            reply_markup=main_kb(),
        )
        uname = ("@" + user["username"]) if user.get("username") else "—"
        kb = inline([[
            {"text": "💬 پاسخ", "callback_data": f"treply:{tracking}", "style": "primary"},
            {"text": "🗑 بستن تیکت", "callback_data": f"tclose:{tracking}", "style": "danger"},
        ]])
        send_message(ADMIN_ID, f"🎫 *تیکت جدید*\n\n🔢 `{tracking}`\n🆔 `{uid}`\n👤 {uname}\n\n{text}", reply_markup=kb)
        return
    if step and step.startswith("admin_reply_ticket:") and uid == ADMIN_ID and text:
        tr = step.split(":", 1)[1]
        tk = get_ticket_by_tracking(tr)
        if not tk or tk.get("status") != "open":
            send_message(chat_id, "تیکت باز نیست.")
            clear_state(uid)
            return
        add_ticket_msg(tk["id"], True, text)
        clear_state(uid)
        kb = inline([[
            {"text": "💬 پاسخ", "callback_data": f"ureply:{tr}", "style": "primary"},
            {"text": "🗑 بستن تیکت", "callback_data": f"uclose:{tr}", "style": "danger"},
        ]])
        send_message(tk["user_id"], f"💬 پاسخ پشتیبانی (تیکت `{tr}`):\n\n{text}", reply_markup=kb)
        send_message(chat_id, "ارسال شد.")
        return
    if step and step.startswith("user_reply_ticket:") and text:
        tr = step.split(":", 1)[1]
        tk = get_ticket_by_tracking(tr)
        if not tk or tk.get("status") != "open" or tk["user_id"] != uid:
            send_message(chat_id, "تیکت باز نیست.")
            clear_state(uid)
            return
        add_ticket_msg(tk["id"], False, text)
        clear_state(uid)
        kb = inline([[
            {"text": "💬 پاسخ", "callback_data": f"treply:{tr}", "style": "primary"},
            {"text": "🗑 بستن تیکت", "callback_data": f"tclose:{tr}", "style": "danger"},
        ]])
        send_message(ADMIN_ID, f"💬 پاسخ کاربر تیکت `{tr}` (`{uid}`):\n\n{text}", reply_markup=kb)
        send_message(chat_id, "پیام شما ارسال شد.", reply_markup=main_kb())
        return
    if step == "sig_channel" and text:
        st["data"]["sig_ch"] = text.strip()
        st["step"] = "sig_can_edit"
        kb = {
            "keyboard": [
                [make_kb_btn("🟢 ✅ بله"), make_kb_btn("🔴 ❌ خیر")],
                [make_kb_btn("🔙 بازگشت")],
            ],
            "resize_keyboard": True,
        }
        send_message(chat_id, "آیا ربات اجازه *ویرایش پیام* در این کانال را دارد؟", reply_markup=kb)
        return
    if step == "sig_can_edit":
        if "بله" in text:
            st["data"]["can_edit"] = 1
        elif "خیر" in text:
            st["data"]["can_edit"] = 0
        else:
            return
        st["step"] = "sig_text"
        send_message(chat_id, "متن امضا را بفرستید:", reply_markup=back_kb())
        return
    if step == "sig_text" and text:
        ch = st["data"].get("sig_ch")
        can_edit = st["data"].get("can_edit") or 0
        sub = get_sub(uid)
        if sub:
            db.execute(
                "UPDATE star_subs SET channel_id=?, signature_text=?, can_edit=? WHERE user_id=?",
                (ch, text, can_edit, uid),
            )
        else:
            db.execute(
                "INSERT INTO star_subs (user_id, plan, expires_at, channel_id, signature_text, can_edit) VALUES (?,?,?,?,?,?)",
                (uid, "active", (datetime.utcnow() + timedelta(days=1)).isoformat(), ch, text, can_edit),
            )
        clear_state(uid)
        send_message(chat_id, "✅ امضا ذخیره شد.", reply_markup=main_kb())
        return
    if step == "sig_menu":
        if "ویرایش متن" in text:
            st["step"] = "sig_text"
            st["data"]["sig_ch"] = (get_sub(uid) or {}).get("channel_id")
            send_message(chat_id, "متن جدید امضا را بفرستید:", reply_markup=back_kb())
            return
        if "تغییر کانال" in text:
            st["step"] = "sig_channel"
            send_message(chat_id, "آیدی کانال جدید را بفرستید:", reply_markup=back_kb())
            return
    if step == "wait_content":
        content = extract_content_from_message(msg)
        if not content.get("text") and not content.get("file_id"):
            send_message(chat_id, "محتوای معتبر نفرستادید. دوباره تلاش کنید.")
            return
        st["data"]["content"] = content
        after_content(chat_id, uid)
        return
    if step == "choose_btn_mode":
        if "دستوری" in text:
            st["step"] = "wait_cmd_buttons"
            send_message(
                chat_id,
                "دکمه‌ها را با این فرمت بفرستید:\n\n"
                "🔴 کانال ما - https://...\n"
                "🔵 ربات ما - https://...\n\n"
                "کپی: متن دکمه - %متن_کپی%\n"
                "چند دکمه در یک ردیف با &&",
                reply_markup=back_kb(),
            )
            return
        if "با دکمه" in text or text == "➕":
            st["step"] = "plus_menu"
            st["data"]["buttons"] = []
            st["data"]["current_row"] = []
            send_message(
                chat_id,
                "حالت ➕ فعال شد.\nروی ➕ بزنید و متن و لینک دکمه را بفرستید.\n"
                "برای رنگ: اول متن 🔴 یا 🔵 یا 🟢 بگذارید.\n"
                "برای کپی: لینک را مثل %متن% بفرستید.",
                reply_markup=plus_editor_markup([], []),
            )
            send_message(chat_id, "برای انصراف: 🔙 بازگشت", reply_markup=back_kb())
            return
    if step == "wait_cmd_buttons" and text:
        rows = parse_command_buttons(text)
        if not rows:
            send_message(chat_id, "فرمت نادرست است. دوباره بفرستید.")
            return
        st["data"]["buttons"] = rows
        show_preview(chat_id, uid)
        return
    if step == "plus_text" and text:
        st["data"]["_btn_text"] = text
        st["step"] = "plus_url"
        send_message(
            chat_id,
            "لینک دکمه را بفرستید:\n• لینک معمولی: https://...\n• کپی خودکار: %متن_برای_کپی%",
            reply_markup=back_kb(),
        )
        return
    if step == "plus_url" and text:
        btn = store_button(st["data"].get("_btn_text", "دکمه"), text)
        if st["data"].get("_row_mode") == "new":
            if st["data"].get("current_row"):
                st["data"].setdefault("buttons", []).append(st["data"]["current_row"])
            st["data"]["current_row"] = [btn]
        else:
            st["data"].setdefault("current_row", []).append(btn)
        st["step"] = "plus_menu"
        send_message(
            chat_id,
            "✅ دکمه اضافه شد.",
            reply_markup=plus_editor_markup(st["data"].get("buttons") or [], st["data"].get("current_row") or []),
        )
        return
    if step == "preview":
        if "درست است" in text:
            ask_channel(chat_id, uid)
            return
        if "اصلاح" in text:
            start_create_post(chat_id, uid)
            return
    if step == "wait_channel" and text:
        ch = text.strip()
        me = api("getMe")
        bot_id = (me.get("result") or {}).get("id")
        cm_bot = get_chat_member(ch, bot_id) if bot_id else {}
        cm_user = get_chat_member(ch, uid)

        def is_admin(cm):
            stt = ((cm.get("result") or {}).get("status") or "")
            return stt in ("administrator", "creator")

        if not is_admin(cm_bot):
            send_message(
                chat_id,
                f"❌ ربات در این کانال ادمین نیست.\nمدیران ← افزودن مدیر ← `{BOT_USERNAME}` را اضافه کنید.",
            )
            return
        if not is_admin(cm_user):
            send_message(chat_id, "❌ شما ادمین این کانال نیستید.")
            return
        st["data"]["channel_id"] = ch
        ask_send_method(chat_id, uid)
        return
    if step == "ask_include_sig":
        if "بله" in text:
            st["data"]["include_sig"] = True
        elif "نه" in text or "بدون" in text:
            st["data"]["include_sig"] = False
        else:
            return
        do_direct_send(chat_id, uid)
        return
    if is_private and not step:
        send_message(chat_id, "از دکمه‌های پایین استفاده کنید 👇", reply_markup=main_kb())


def process_callback(cq):
    cq_id = cq.get("id")
    data = cq.get("data") or ""
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    user = cq.get("from") or {}
    uid = user.get("id")
    answer_callback(cq_id)
    if data == "noop":
        return
    if data.startswith("btnmode:"):
        mode = data.split(":", 1)[1]
        st = get_state(uid)
        if mode == "cmd":
            st["step"] = "wait_cmd_buttons"
            send_message(
                chat_id,
                "دکمه‌ها را با این فرمت بفرستید:\n\n"
                "🔴 کانال ما - https://...\n"
                "🔵 ربات ما - https://...\n\n"
                "کپی: متن - %متن%\n"
                "چند دکمه در یک ردیف با &&",
                reply_markup=back_kb(),
            )
        elif mode == "plus":
            st["step"] = "plus_menu"
            st["data"]["buttons"] = []
            st["data"]["current_row"] = []
            send_message(
                chat_id,
                "حالت ➕ فعال شد.\nروی ➕ بزنید.\nرنگ: اول متن 🔴 / 🔵 / 🟢\nکپی: لینک را %متن% بفرستید.",
                reply_markup=plus_editor_markup([], []),
            )
            send_message(chat_id, "برای انصراف: 🔙 بازگشت", reply_markup=back_kb())
        elif mode == "none":
            st["data"]["buttons"] = []
            show_preview(chat_id, uid)
        return
    if data.startswith("plus:"):
        action = data.split(":", 1)[1]
        st = get_state(uid)
        if action == "same":
            st["step"] = "plus_text"
            st["data"]["_row_mode"] = "same"
            send_message(chat_id, "متن دکمه را بفرستید:\n(برای رنگ اولش 🔴 یا 🔵 یا 🟢 بگذارید)", reply_markup=back_kb())
        elif action == "new":
            st["step"] = "plus_text"
            st["data"]["_row_mode"] = "new"
            send_message(chat_id, "متن دکمه (ردیف جدید) را بفرستید:", reply_markup=back_kb())
        elif action == "done":
            if st["data"].get("current_row"):
                st["data"].setdefault("buttons", []).append(st["data"]["current_row"])
                st["data"]["current_row"] = []
            show_preview(chat_id, uid)
        return
    if data.startswith("buy:"):
        plan = data.split(":", 1)[1]
        prices = {"1m": "۷ هزار", "3m": "۱۲ هزار", "1y": "۸۰ هزار"}
        price = prices.get(plan, "?")
        send_message(
            chat_id,
            "💳 *درخواست اشتراک*\n\n"
            f"پلن: {plan}\nمبلغ: {price} تومان\n\n"
            f"این پیام را برای {SUPPORT_USER} فوروارد کنید و "
            f"پاکت هدیه {price} تومنی را هم ارسال کنید تا فعال شود.\n\n"
            f"آیدی عددی شما: `{uid}`",
            reply_markup=main_kb(),
        )
        return
    if data.startswith("treply:") and uid == ADMIN_ID:
        tr = data.split(":", 1)[1]
        st = get_state(uid)
        st["step"] = f"admin_reply_ticket:{tr}"
        send_message(chat_id, f"پاسخ برای تیکت `{tr}` را بنویسید:")
        return
    if data.startswith("tclose:") and uid == ADMIN_ID:
        tr = data.split(":", 1)[1]
        close_ticket(tr)
        t = get_ticket_by_tracking(tr)
        send_message(chat_id, f"✅ تیکت `{tr}` بسته شد.")
        if t:
            send_message(t["user_id"], f"🔒 تیکت `{tr}` بسته شد.")
        return
    if data.startswith("ureply:"):
        tr = data.split(":", 1)[1]
        st = get_state(uid)
        st["step"] = f"user_reply_ticket:{tr}"
        send_message(chat_id, "پیام خود را برای پشتیبانی بنویسید:")
        return
    if data.startswith("uclose:"):
        tr = data.split(":", 1)[1]
        t = get_ticket_by_tracking(tr)
        if t and t["user_id"] == uid:
            close_ticket(tr)
            send_message(chat_id, f"🔒 تیکت `{tr}` بسته شد.", reply_markup=main_kb())
            send_message(ADMIN_ID, f"کاربر تیکت `{tr}` را بست.")
        return


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def start_http():
    port = int(os.environ.get("PORT", "10000"))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    log.info("http listening on 0.0.0.0:%s", port)
    server.serve_forever()


def main():
    db.init()
    log.info("db ready kind=%s", db.kind)
    api("deleteWebhook")
    try:
        r = requests.post(f"{API}/getUpdates", json={"offset": -1, "timeout": 0}, timeout=10)
        data = r.json()
        if data.get("ok") and data.get("result"):
            last = data["result"][-1]["update_id"]
            requests.post(f"{API}/getUpdates", json={"offset": last + 1}, timeout=10)
    except Exception:
        pass
    t = threading.Thread(target=start_http, daemon=True)
    t.start()
    log.info("star bot polling, db=%s", "postgres" if db.kind == "pg" else DB_PATH)
    offset = None
    while True:
        try:
            payload = {"timeout": 30}
            if offset is not None:
                payload["offset"] = offset
            r = requests.post(f"{API}/getUpdates", json=payload, timeout=35)
            data = r.json()
            if not data.get("ok"):
                time.sleep(2)
                continue
            for upd in data.get("result") or []:
                offset = upd["update_id"] + 1
                try:
                    if "callback_query" in upd:
                        process_callback(upd["callback_query"])
                    elif "message" in upd:
                        process_message(upd["message"])
                    elif "edited_message" in upd:
                        process_message(upd["edited_message"])
                    elif "channel_post" in upd:
                        cp = upd["channel_post"]
                        ch_id = (cp.get("chat") or {}).get("id")
                        rows = db.execute(
                            "SELECT * FROM star_subs WHERE channel_id IS NOT NULL",
                            fetch="all",
                        ) or []
                        for sub in rows:
                            if not sub.get("signature_text"):
                                continue
                            sch = str(sub["channel_id"])
                            if str(ch_id) == sch or sch.lstrip("@") == str(ch_id).lstrip("@"):
                                if not is_sub_active(sub["user_id"]):
                                    break
                                mid = cp.get("message_id")
                                txt = cp.get("text") or cp.get("caption")
                                if txt and sub.get("signature_text") and sub.get("can_edit"):
                                    if sub["signature_text"] not in txt:
                                        new_t = txt + "\n\n" + sub["signature_text"]
                                        if cp.get("text"):
                                            api("editMessageText", chat_id=ch_id, message_id=mid, text=new_t)
                                        else:
                                            api("editMessageCaption", chat_id=ch_id, message_id=mid, caption=new_t)
                                break
                except Exception as e:
                    log.exception("update error: %s", e)
        except Exception as e:
            log.warning("poll error: %s", e)
            time.sleep(3)


if __name__ == "__main__":
    main()
