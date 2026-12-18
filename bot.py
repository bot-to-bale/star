#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
استار | دکمه‌ساز شیشه‌ای بله
قابلیت‌ها: دکمه رنگی، کپی خودکار، ساخت پست، امضا، اشتراک، تیکت، دعوت، لیدربورد، ارسال با دستور (VIP)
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
BACKUP_CHAT_ID = int(os.environ.get("BACKUP_CHAT_ID", "5801092981"))
BOT_USERNAME = os.environ.get("BOT_USERNAME", "Glass_star_bot")
SUPPORT_USER = "@fazellrahimii"
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
DB_PATH = os.environ.get("DB_PATH", "./data/bot.db")
KEEP_ALIVE_URLS = [
    u.strip()
    for u in os.environ.get(
        "KEEP_ALIVE_URLS",
        "https://khat-akhbar.onrender.com,https://bot-to-bale.onrender.com",
    ).split(",")
    if u.strip()
]
BACKUP_INTERVAL_SEC = int(os.environ.get("BACKUP_INTERVAL_SEC", "3600"))  # هر ۱ ساعت
DEGRADED_NOTIFY_SEC = int(os.environ.get("DEGRADED_NOTIFY_SEC", "1800"))  # هر ۳۰ دقیقه اگر خراب باشد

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
        self.degraded = False
        self._degraded_notified = False
        if _use_pg:
            self.kind = "pg"
        else:
            self.kind = "sqlite"
            os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)

    def _mark_degraded(self, err):
        self.degraded = True
        log.exception("database error (degraded mode): %s", err)
        if not self._degraded_notified:
            self._degraded_notified = True
            try:
                send_message(
                    ADMIN_ID,
                    "⚠️ *دیتابیس خراب یا در دسترس نیست*\n"
                    "ربات بدون دیتابیس ادامه می‌دهد.\n"
                    f"خطا: `{str(err)[:300]}`\n\n"
                    "با `آپلود` بک‌آپ بگیرید و با `بازیابی` فایل سالم را برگردانید.",
                )
            except Exception:
                pass

    def execute(self, sql, params=(), fetch=None):
        try:
            if self.kind == "pg":
                sql_pg = sql.replace("?", "%s")
                conn = _connect_pg()
                with conn.cursor() as cur:
                    cur.execute(sql_pg, params)
                    if fetch == "one":
                        row = cur.fetchone()
                        if not row:
                            return None
                        cols = [d[0] for d in cur.description]
                        return dict(zip(cols, row))
                    if fetch == "all":
                        rows = cur.fetchall()
                        cols = [d[0] for d in cur.description]
                        return [dict(zip(cols, r)) for r in rows]
                    return None
            else:
                conn = sqlite3.connect(DB_PATH)
                conn.row_factory = sqlite3.Row
                try:
                    cur = conn.execute(sql, params)
                    if fetch == "one":
                        row = cur.fetchone()
                        return dict(row) if row else None
                    if fetch == "all":
                        return [dict(r) for r in cur.fetchall()]
                    conn.commit()
                    return None
                finally:
                    conn.close()
        except Exception as e:
            self._mark_degraded(e)
            if fetch == "all":
                return []
            return None

    def init(self):
        if self.kind == "pg":
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_users (
                    user_id BIGINT PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    started_at TEXT,
                    referred_by BIGINT,
                    ref_count INTEGER DEFAULT 0
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_subs (
                    user_id BIGINT PRIMARY KEY,
                    plan TEXT,
                    expires_at TEXT,
                    channel_id TEXT,
                    signature_text TEXT,
                    can_edit INTEGER DEFAULT 0
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_tickets (
                    id SERIAL PRIMARY KEY,
                    tracking TEXT UNIQUE,
                    user_id BIGINT,
                    status TEXT DEFAULT 'open',
                    created_at TEXT
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_ticket_msgs (
                    id SERIAL PRIMARY KEY,
                    ticket_id INTEGER,
                    from_admin INTEGER,
                    text TEXT,
                    created_at TEXT
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_states (
                    user_id BIGINT PRIMARY KEY,
                    step TEXT,
                    data TEXT
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_pending_posts (
                    code TEXT PRIMARY KEY,
                    user_id BIGINT,
                    payload TEXT,
                    created_at TEXT
                )
                """
            )
        else:
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    started_at TEXT,
                    referred_by INTEGER,
                    ref_count INTEGER DEFAULT 0
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_subs (
                    user_id INTEGER PRIMARY KEY,
                    plan TEXT,
                    expires_at TEXT,
                    channel_id TEXT,
                    signature_text TEXT,
                    can_edit INTEGER DEFAULT 0
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tracking TEXT UNIQUE,
                    user_id INTEGER,
                    status TEXT DEFAULT 'open',
                    created_at TEXT
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_ticket_msgs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id INTEGER,
                    from_admin INTEGER,
                    text TEXT,
                    created_at TEXT
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_states (
                    user_id INTEGER PRIMARY KEY,
                    step TEXT,
                    data TEXT
                )
                """
            )
            self.execute(
                """
                CREATE TABLE IF NOT EXISTS star_pending_posts (
                    code TEXT PRIMARY KEY,
                    user_id INTEGER,
                    payload TEXT,
                    created_at TEXT
                )
                """
            )
        # اشتراک همیشگی ادمین
        far = (datetime.utcnow() + timedelta(days=36500)).isoformat()
        row = self.execute("SELECT user_id FROM star_subs WHERE user_id=?", (ADMIN_ID,), fetch="one")
        if row:
            self.execute(
                "UPDATE star_subs SET plan=?, expires_at=? WHERE user_id=?",
                ("lifetime", far, ADMIN_ID),
            )
        else:
            self.execute(
                "INSERT INTO star_subs (user_id, plan, expires_at, channel_id, signature_text, can_edit) VALUES (?,?,?,?,?,?)",
                (ADMIN_ID, "lifetime", far, None, None, 0),
            )


db = DB()


# ───────────────────────── API بله ─────────────────────────
def api(method, **kwargs):
    try:
        r = requests.post(f"{API}/{method}", json=kwargs, timeout=30)
        data = r.json()
        if not data.get("ok"):
            log.warning("api %s: %s", method, data)
        return data
    except Exception as e:
        log.warning("api error %s: %s", method, e)
        return {"ok": False, "description": str(e)}


def send_message(chat_id, text, reply_markup=None, **extra):
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    payload.update(extra)
    return api("sendMessage", **payload)


def answer_callback(cq_id, text=None):
    payload = {"callback_query_id": cq_id}
    if text:
        payload["text"] = text
    return api("answerCallbackQuery", **payload)


def get_chat(chat_id):
    return api("getChat", chat_id=chat_id)


def delete_message(chat_id, message_id):
    return api("deleteMessage", chat_id=chat_id, message_id=message_id)


def send_document_file(chat_id, file_path, caption=None, filename=None):
    try:
        with open(file_path, "rb") as f:
            data = {"chat_id": str(chat_id)}
            if caption:
                data["caption"] = caption
            files = {"document": (filename or os.path.basename(file_path), f)}
            r = requests.post(f"{API}/sendDocument", data=data, files=files, timeout=120)
            return r.json()
    except Exception as e:
        log.warning("send_document_file: %s", e)
        return {"ok": False, "description": str(e)}


def export_db_snapshot_path():
    """مسیر فایل بک‌آپ (sqlite یا json برای postgres)."""
    os.makedirs("/tmp", exist_ok=True)
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    if db.kind == "sqlite":
        src = DB_PATH
        if not os.path.isfile(src):
            return None, "فایل دیتابیس پیدا نشد."
        dst = f"/tmp/star_backup_{ts}.db"
        import shutil
        shutil.copy2(src, dst)
        return dst, None
    # postgres → JSON
    tables = [
        "star_users",
        "star_subs",
        "star_tickets",
        "star_ticket_msgs",
        "star_states",
        "star_pending_posts",
    ]
    payload = {"kind": "pg_json", "exported_at": datetime.utcnow().isoformat(), "tables": {}}
    for t in tables:
        try:
            rows = db.execute(f"SELECT * FROM {t}", fetch="all") or []
            payload["tables"][t] = rows
        except Exception as e:
            payload["tables"][t] = {"error": str(e)}
    dst = f"/tmp/star_backup_{ts}.json"
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, default=str)
    return dst, None


def do_backup_and_send(targets=None, caption_prefix="📦 بک‌آپ دیتابیس استار"):
    targets = targets or [BACKUP_CHAT_ID, ADMIN_ID]
    path, err = export_db_snapshot_path()
    if err or not path:
        msg = err or "بک‌آپ ساخته نشد."
        try:
            send_message(ADMIN_ID, f"❌ {msg}")
        except Exception:
            pass
        return False
    cap = f"{caption_prefix}\n🕐 {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC\nنوع: {db.kind}"
    ok_any = False
    for tid in targets:
        try:
            r = send_document_file(tid, path, caption=cap)
            if r.get("ok"):
                ok_any = True
            else:
                log.warning("backup send to %s failed: %s", tid, r)
        except Exception as e:
            log.warning("backup send to %s error: %s", tid, e)
    try:
        os.remove(path)
    except Exception:
        pass
    return ok_any


def download_bale_file(file_id, dest_path):
    r = api("getFile", file_id=file_id)
    if not r.get("ok"):
        return False, r.get("description") or "getFile failed"
    file_path = (r.get("result") or {}).get("file_path")
    if not file_path:
        return False, "file_path خالی است"
    # Bale file URL patterns
    urls = [
        f"https://tapi.bale.ai/file/bot{TOKEN}/{file_path}",
        f"https://api.bale.ai/file/bot{TOKEN}/{file_path}",
    ]
    last_err = None
    for url in urls:
        try:
            resp = requests.get(url, timeout=120)
            if resp.status_code == 200 and resp.content:
                with open(dest_path, "wb") as f:
                    f.write(resp.content)
                return True, None
            last_err = f"HTTP {resp.status_code}"
        except Exception as e:
            last_err = str(e)
    return False, last_err or "دانلود ناموفق"


def restore_from_file(local_path):
    """بازیابی از فایل .db یا .json"""
    if local_path.endswith(".json") or db.kind == "pg":
        try:
            with open(local_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception as e:
            return False, f"خواندن JSON ناموفق: {e}"
        tables = (payload or {}).get("tables") or {}
        if not tables:
            return False, "جداول در فایل نیست."
        # پاکسازی و درج مجدد ساده
        order = [
            "star_users",
            "star_subs",
            "star_tickets",
            "star_ticket_msgs",
            "star_states",
            "star_pending_posts",
        ]
        for t in order:
            rows = tables.get(t)
            if not isinstance(rows, list):
                continue
            try:
                db.execute(f"DELETE FROM {t}")
            except Exception:
                pass
            for row in rows:
                if not isinstance(row, dict):
                    continue
                cols = list(row.keys())
                placeholders = ",".join(["?"] * len(cols))
                col_sql = ",".join(cols)
                try:
                    db.execute(
                        f"INSERT INTO {t} ({col_sql}) VALUES ({placeholders})",
                        tuple(row[c] for c in cols),
                    )
                except Exception as e:
                    log.warning("restore row %s: %s", t, e)
        db.degraded = False
        db._degraded_notified = False
        return True, "بازیابی JSON انجام شد."
    # sqlite file replace
    if db.kind != "sqlite":
        return False, "برای Postgres فایل JSON بفرستید."
    try:
        import shutil
        # صحت فایل
        test = sqlite3.connect(local_path)
        test.execute("SELECT name FROM sqlite_master LIMIT 1")
        test.close()
        shutil.copy2(local_path, DB_PATH)
        db.degraded = False
        db._degraded_notified = False
        db.init()
        return True, "بازیابی SQLite انجام شد."
    except Exception as e:
        return False, f"بازیابی ناموفق: {e}"


def backup_worker():
    while True:
        try:
            do_backup_and_send(
                targets=[BACKUP_CHAT_ID, ADMIN_ID],
                caption_prefix="📦 بک‌آپ خودکار ساعتی استار",
            )
        except Exception as e:
            log.warning("backup_worker: %s", e)
        time.sleep(BACKUP_INTERVAL_SEC)


def degraded_notify_worker():
    while True:
        time.sleep(DEGRADED_NOTIFY_SEC)
        if not getattr(db, "degraded", False):
            continue
        try:
            text = (
                "⚠️ دیتابیس استار هنوز در حالت خرابی است.\n"
                "ادمین: با `آپلود` وضعیت را ببینید و با `بازیابی` فایل سالم را برگردانید."
            )
            send_message(BACKUP_CHAT_ID, text)
            send_message(ADMIN_ID, text)
        except Exception:
            pass


_BOT_ID = None


def get_bot_id():
    global _BOT_ID
    if _BOT_ID is not None:
        return _BOT_ID
    r = api("getMe")
    if r.get("ok"):
        _BOT_ID = (r.get("result") or {}).get("id")
    return _BOT_ID


def get_chat_member(chat_id, user_id):
    return api("getChatMember", chat_id=chat_id, user_id=user_id)


def is_admin_status(status: str) -> bool:
    return status in ("creator", "administrator")


def check_channel_access(channel, uid):
    """
    بررسی دسترسی کانال:
    1) ربات باید ادمین باشد
    2) کاربر باید ادمین/مالک باشد (برای ADMIN_ID این چک رد می‌شود)
    برمی‌گرداند: (ok: bool, message: str|None)
    """
    bot_id = get_bot_id()
    if not bot_id:
        return False, "ربات شناسه خودش را دریافت نکرد. کمی بعد دوباره تلاش کنید."

    # وضعیت ربات در کانال
    bot_m = get_chat_member(channel, bot_id)
    if not bot_m.get("ok"):
        desc = (bot_m.get("description") or "").lower()
        # عدم دسترسی به لیست اعضا/مدیران
        if any(k in desc for k in ("member", "admin", "chat not found", "not found", "forbidden", "permission", "ندارد", "اجازه")):
            return (
                False,
                "❌ ربات به این کانال دسترسی ندارد یا ادمین نیست.\n\n"
                f"لطفاً ربات را از بخش *مدیران ← افزودن مدیر* اضافه کنید و "
                f"مجوز *مشاهده اعضا و مدیران* را هم بدهید.\n"
                f"یوزرنیم ربات: `{BOT_USERNAME}`",
            )
        return False, f"❌ خطا در بررسی کانال:\n{bot_m.get('description') or 'نامشخص'}"

    bot_status = ((bot_m.get("result") or {}).get("status") or "").lower()
    if not is_admin_status(bot_status):
        return (
            False,
            "❌ ربات در این کانال *ادمین* نیست.\n\n"
            f"از بخش *مدیران ← افزودن مدیر* سرچ کنید `{BOT_USERNAME}` و ربات را ادمین کنید.\n"
            "مجوز ارسال پیام و مشاهده اعضا را هم فعال کنید.",
        )

    # ادمین اصلی ربات: فقط ادمین بودن ربات کافی است
    if uid == ADMIN_ID:
        return True, None

    # وضعیت کاربر
    user_m = get_chat_member(channel, uid)
    if not user_m.get("ok"):
        desc = (user_m.get("description") or "").lower()
        if any(k in desc for k in ("member", "admin", "forbidden", "permission", "ندارد", "اجازه")):
            return (
                False,
                "❌ ربات مجوز *مشاهده اعضا و مدیران* را ندارد.\n\n"
                "لطفاً در تنظیمات ادمین ربات، این مجوز را فعال کنید و دوباره آیدی کانال را بفرستید.",
            )
        return False, f"❌ خطا در بررسی دسترسی شما:\n{user_m.get('description') or 'نامشخص'}"

    user_status = ((user_m.get("result") or {}).get("status") or "").lower()
    if not is_admin_status(user_status):
        return (
            False,
            "❌ شما در این کانال *ادمین یا مالک* نیستید.\n"
            "فقط مدیران کانال می‌توانند از ربات برای ارسال پست استفاده کنند.",
        )

    return True, None


# ───────────────────────── کیبوردها ─────────────────────────
def main_kb(is_admin=False):
    rows = [
        [make_kb_btn("📝 ساخت پست", style="success")],
        [make_kb_btn("👤 حساب کاربری"), make_kb_btn("✍️ امضا زیر پیام")],
        [make_kb_btn("🏆 لیدربورد", style="success"), make_kb_btn("🔗 دعوت دوستان")],
        [make_kb_btn("🎫 تیکت و پشتیبانی"), make_kb_btn("🤖 ربات‌های دیگر")],
        [make_kb_btn("⭐ ثبت نظر"), make_kb_btn("📖 راهنما")],
    ]
    return {"keyboard": rows, "resize_keyboard": True}


def back_kb(text="🔙 بازگشت"):
    return {"keyboard": [[make_kb_btn(text)]], "resize_keyboard": True}


def inline(rows):
    return {"inline_keyboard": rows}


def plus_editor_markup(buttons, current_row):
    """اول فقط یک ➕؛ بعد دکمه‌ها + ➕ کنار ردیف جاری + ➕ ردیف پایین + تمام."""
    has_any = bool(buttons) or bool(current_row)
    if not has_any:
        return inline([[{"text": "➕", "callback_data": "plus:same", "style": "primary"}]])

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

    # ردیف جاری + ➕ کنارش
    line = []
    for b in list(current_row or []):
        display, style = parse_button_text(b.get("text") or "دکمه")
        style = b.get("style") or style
        cell = {"text": display, "callback_data": "noop"}
        if style:
            cell["style"] = style
        line.append(cell)
    line.append({"text": "➕", "callback_data": "plus:same", "style": "primary"})
    rows.append(line)

    # ردیف پایین
    rows.append([{"text": "➕", "callback_data": "plus:new", "style": "primary"}])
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
    if uid == ADMIN_ID:
        return True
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


def leaderboard_text():
    rows = db.execute(
        "SELECT user_id, ref_count FROM star_users WHERE ref_count > 0 ORDER BY ref_count DESC LIMIT 20",
        fetch="all",
    ) or []
    if not rows:
        return "🏆 *لیدربورد دعوت*\n\nهنوز دعوتی ثبت نشده."
    lines = ["🏆 *لیدربورد دعوت*\n", "رتبه | آیدی عددی | دعوت موفق"]
    for i, r in enumerate(rows, 1):
        lines.append(f"{i}. `{r['user_id']}` — *{r['ref_count']}*")
    return "\n".join(lines)


# ───────────────────────── تیکت ─────────────────────────
def _new_tracking():
    return "ST" + "".join(secrets.choice(string.digits) for _ in range(8))


def create_ticket(uid, text):
    tracking = _new_tracking()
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
    return tracking, tid


def get_ticket_by_tracking(tr):
    return db.execute("SELECT * FROM star_tickets WHERE tracking=?", (tr,), fetch="one")


def close_ticket(tr):
    db.execute("UPDATE star_tickets SET status=? WHERE tracking=?", ("closed", tr))


def add_ticket_msg(ticket_id, from_admin, text):
    now = datetime.utcnow().isoformat()
    db.execute(
        "INSERT INTO star_ticket_msgs (ticket_id, from_admin, text, created_at) VALUES (?,?,?,?)",
        (ticket_id, 1 if from_admin else 0, text, now),
    )


# ───────────────────────── state ─────────────────────────
def get_state(uid):
    row = db.execute("SELECT step, data FROM star_states WHERE user_id=?", (uid,), fetch="one")
    if not row:
        return {"step": None, "data": {}}
    try:
        data = json.loads(row["data"] or "{}")
    except Exception:
        data = {}
    return {"step": row["step"], "data": data}


def set_state(uid, step, data=None):
    if data is None:
        st = get_state(uid)
        data = st.get("data") or {}
    raw = json.dumps(data, ensure_ascii=False)
    row = db.execute("SELECT user_id FROM star_states WHERE user_id=?", (uid,), fetch="one")
    if row:
        db.execute("UPDATE star_states SET step=?, data=? WHERE user_id=?", (step, raw, uid))
    else:
        db.execute("INSERT INTO star_states (user_id, step, data) VALUES (?,?,?)", (uid, step, raw))


def clear_state(uid):
    db.execute("DELETE FROM star_states WHERE user_id=?", (uid,))


# StateProxy: هر تغییر step/data در دیتابیس ذخیره می‌شود
class StateProxy(dict):
    def __init__(self, uid):
        self._uid = uid
        st = get_state(uid)
        super().__init__(step=st["step"], data=dict(st.get("data") or {}))

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        set_state(self._uid, self.get("step"), self.get("data") or {})

    def save(self):
        """بعد از تغییر تودرتوی data حتماً صدا بزنید."""
        set_state(self._uid, self.get("step"), self.get("data") or {})


def get_state_proxy(uid):
    return StateProxy(uid)


# ───────────────────────── محتوا و ارسال ─────────────────────────
def extract_content_from_message(msg):
    content = {"text": None, "file_id": None, "kind": "text"}
    if msg.get("text") and not msg.get("photo") and not msg.get("document"):
        content["text"] = msg["text"]
        content["kind"] = "text"
    elif msg.get("caption") is not None or msg.get("photo") or msg.get("video") or msg.get("document"):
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


def save_pending_post(uid, payload):
    code = secrets.token_hex(4)
    now = datetime.utcnow().isoformat()
    db.execute(
        "INSERT INTO star_pending_posts (code, user_id, payload, created_at) VALUES (?,?,?,?)",
        (code, uid, json.dumps(payload, ensure_ascii=False), now),
    )
    return code


def get_pending_post(code):
    row = db.execute("SELECT * FROM star_pending_posts WHERE code=?", (code,), fetch="one")
    if not row:
        return None
    try:
        payload = json.loads(row["payload"])
    except Exception:
        payload = {}
    return {"user_id": row["user_id"], "payload": payload}


def start_create_post(chat_id, uid):
    st = get_state_proxy(uid)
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
    st = get_state_proxy(uid)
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
    st = get_state_proxy(uid)
    st["step"] = "preview"
    buttons = st["data"].get("buttons") or []
    prev = format_preview(st["data"].get("content") or {}, buttons)
    kb = {
        "keyboard": [
            [make_kb_btn("✅ درست است", style="success"), make_kb_btn("✏️ نیاز به اصلاح دارد")],
            [make_kb_btn("🔙 بازگشت")],
        ],
        "resize_keyboard": True,
    }
    send_message(chat_id, "👁 *پیش‌نمایش*\n\n" + prev, reply_markup=kb)
    send_post_payload(chat_id, {"content": st["data"].get("content") or {}, "buttons": buttons})


def ask_channel(chat_id, uid):
    st = get_state_proxy(uid)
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
    st = get_state_proxy(uid)
    data = dict(st.get("data") or {})
    ch = data.get("channel_id")
    sub = get_sub(uid)
    # امضا
    if sub and sub.get("signature_text") and sub.get("channel_id"):
        sch = str(sub["channel_id"])
        chs = str(ch)
        if sch == chs or sch.lstrip("@") == chs.lstrip("@"):
            data["sig_text"] = sub["signature_text"]
            st["data"] = data
            st["step"] = "ask_include_sig"
            kb = {
                "keyboard": [
                    [make_kb_btn("✅ بله، امضا اضافه شود", style="success"), make_kb_btn("❌ نه، بدون امضا", style="danger")],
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
    # اگر اشتراک فعال → انتخاب روش ارسال
    if is_sub_active(uid):
        st["step"] = "choose_send_method"
        kb = {
            "keyboard": [
                [make_kb_btn("📤 ارسال مستقیم در کانال", style="success")],
                [make_kb_btn("⌨️ ارسال با دستور")],
                [make_kb_btn("🔙 بازگشت")],
            ],
            "resize_keyboard": True,
        }
        send_message(chat_id, "روش ارسال را انتخاب کنید:", reply_markup=kb)
        return
    do_direct_send(chat_id, uid)


def do_direct_send(chat_id, uid):
    st = get_state_proxy(uid)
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


def do_command_send(chat_id, uid):
    st = get_state_proxy(uid)
    data = apply_signature_if_needed(dict(st["data"]))
    code = save_pending_post(uid, data)
    clear_state(uid)
    send_message(
        chat_id,
        "✅ پست ذخیره شد.\n\n"
        "در کانال یا گروهی که ربات عضو است این دستور را بفرستید:\n\n"
        f"`/start {code}`\n\n"
        "ربات همان پست را ارسال می‌کند (و در صورت امکان پیام دستور را پاک می‌کند).",
        reply_markup=main_kb(),
    )


def show_account(chat_id, uid, user):
    sub = get_sub(uid)
    name = user.get("first_name") or "—"
    uname = ("@" + user["username"]) if user.get("username") else "—"
    active = is_sub_active(uid)
    plan = (sub or {}).get("plan") or "—"
    rem = remaining_text((sub or {}).get("expires_at")) if sub else "ندارد"
    exp_j = to_jalali((sub or {}).get("expires_at")) if sub and sub.get("expires_at") else "—"
    if uid == ADMIN_ID:
        plan = "lifetime"
        rem = "همیشگی"
        exp_j = "—"
    ch = (sub or {}).get("channel_id") or "—"
    sig = "دارد" if (sub or {}).get("signature_text") else "ندارد"
    refs = (db.execute("SELECT ref_count FROM star_users WHERE user_id=?", (uid,), fetch="one") or {}).get("ref_count") or 0
    text = (
        "👤 *حساب کاربری*\n\n"
        f"🆔 آیدی عددی: `{uid}`\n"
        f"📛 نام: {name}\n"
        f"🔗 یوزرنیم: {uname}\n\n"
        f"📦 وضعیت اشتراک: {'✅ فعال' if active else '❌ غیرفعال'}\n"
        f"🗓 پلن: {plan}\n"
        f"⏳ مانده: {rem}\n"
        f"📅 تاریخ اتمام (شمسی): {exp_j}\n"
        f"📢 کانال امضا: {ch}\n"
        f"✍️ امضا: {sig}\n\n"
        f"🔗 دعوت‌های موفق: *{refs}*"
    )
    send_message(chat_id, text, reply_markup=main_kb())


def show_help(chat_id):
    text = (
        "📖 *راهنمای استار*\n\n"
        "1️⃣ ساخت پست: مطلب (متن/عکس/فیلم/فایل) را بفرستید.\n"
        "2️⃣ نوع دکمه را انتخاب کنید (دستوری / با ➕ / بدون دکمه).\n"
        "3️⃣ پیش‌نمایش را تأیید کنید و کانال مقصد را بفرستید.\n"
        "4️⃣ پست مستقیم در کانال ارسال می‌شود.\n"
        "5️⃣ اگر اشتراک فعال باشد، گزینه «ارسال با دستور» هم دارید.\n\n"
        "🎨 *دکمه رنگی*\n"
        "اول متن دکمه بگذارید:\n"
        "🔴 قرمز | 🔵 سبز کم‌رنگ | 🟢 سبز تیره\n"
        "مثال: `🔴 عضویت کانال`\n\n"
        "📋 *دکمه کپی*\n"
        "لینک را بین دو `%` بگذارید:\n"
        "مثال: `%کد-تخفیف%`\n\n"
        "✍️ امضا: با اشتراک فعال، کانال و متن امضا را تنظیم کنید.\n"
        "🔗 دعوت: هر ۳ دعوت موفق = ۱ ماه اشتراک (تا ۱۲ ماه).\n"
        "🏆 لیدربورد: بیشترین دعوت‌ها (فقط آیدی عددی).\n"
        "🎫 پشتیبانی: از دکمه تیکت استفاده کنید.\n\n"
        "دستورات: /start — /restart\n"
        "⚠️ برای دیدن رنگ دکمه‌ها آخرین نسخه بله را از bale.ai نصب کنید."
    )
    send_message(chat_id, text, reply_markup=main_kb())


def show_other_bots(chat_id):
    text = (
        "🤖 *ربات‌های دیگر ما*\n\n"
        "🎭 ربات شبیه‌ساز زندگی\n@Shabihsaz_zendegi_bot\n\n"
        "🧮 ماشین حساب مهندسی\n@Calculator5bot\n\n"
        "🛠 ربات‌ساز باتینو\n@Botino_roBot"
    )
    send_message(chat_id, text, reply_markup=main_kb())


def show_reviews(chat_id):
    text = (
        "⭐ *ثبت نظر*\n\n"
        "از طریق یکی از لینک‌های زیر برای ربات استار نظر ثبت کنید:\n\n"
        "🏋️ دامبل\n"
        "https://ble.ir/dumbbellbot?start=kit_glass_star_bot\n\n"
        "🛒 بازو استور\n"
        "https://ble.ir/BazooStoreBot?start=profile_Glass_star_bot"
    )
    kb = inline(
        [
            [{"text": "🏋️ دامبل", "url": "https://ble.ir/dumbbellbot?start=kit_glass_star_bot", "style": "primary"}],
            [{"text": "🛒 بازو استور", "url": "https://ble.ir/BazooStoreBot?start=profile_Glass_star_bot", "style": "success"}],
        ]
    )
    send_message(chat_id, text, reply_markup=kb)
    send_message(chat_id, "منوی اصلی:", reply_markup=main_kb())


def show_invite(chat_id, uid):
    refs = (db.execute("SELECT ref_count FROM star_users WHERE user_id=?", (uid,), fetch="one") or {}).get("ref_count") or 0
    link = f"https://ble.ir/{BOT_USERNAME}?start=ref_{uid}"
    text = (
        "🔗 *دعوت دوستان*\n\n"
        f"لینک اختصاصی شما:\n`{link}`\n\n"
        f"دعوت‌های موفق: *{refs}*\n"
        "هر ۳ دعوت موفق = ۱ ماه اشتراک رایگان (تا سقف ۱۲ ماه)."
    )
    send_message(chat_id, text, reply_markup=main_kb())


def show_ticket_menu(chat_id, uid):
    st = get_state_proxy(uid)
    st["step"] = "ticket_menu"
    kb = {
        "keyboard": [
            [make_kb_btn("💬 پیوی"), make_kb_btn("🤖 از داخل ربات", style="success")],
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
    sub = get_sub(uid)
    if sub and sub.get("signature_text"):
        kb = {
            "keyboard": [
                [make_kb_btn("✏️ ویرایش متن امضا"), make_kb_btn("📢 تغییر کانال")],
                [make_kb_btn("🔙 بازگشت")],
            ],
            "resize_keyboard": True,
        }
        send_message(
            chat_id,
            f"✍️ امضای شما فعال است.\n\n📢 کانال: {sub.get('channel_id')}\nمتن:\n{sub.get('signature_text')}",
            reply_markup=kb,
        )
        st = get_state_proxy(uid)
        st["step"] = "sig_menu"
        return
    st = get_state_proxy(uid)
    st["step"] = "sig_wait_channel"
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
            "اطلاع رسانی ربات\n"
            "فعال کردن اشتراک: `برای ID اشتراک 1m/3m/1y فعال کن`\n"
            "تیکت‌های باز: `تیکت های باز`\n"
            "بستن: `بستن تیکت ST...` یا ریپلای `تیکت ببند`\n"
            "مشاهده: `تیکت ST...`\n\n"
            "📦 *بک‌آپ*\n"
            "`آپلود` — ارسال فایل دیتابیس به کانال بک‌آپ و پیوی ادمین\n"
            "`بازیابی` — سپس فایل `.db` یا `.json` بک‌آپ را بفرستید (یا ریپلای روی فایل)",
            reply_markup=main_kb(),
        )
        return True
    if t in ("آپلود", "/backup", "backup"):
        send_message(chat_id, "⏳ در حال ساخت و ارسال بک‌آپ...")
        ok = do_backup_and_send(
            targets=[BACKUP_CHAT_ID, ADMIN_ID, chat_id],
            caption_prefix="📦 بک‌آپ دستی (آپلود)",
        )
        send_message(chat_id, "✅ بک‌آپ ارسال شد." if ok else "❌ ارسال بک‌آپ ناموفق بود.")
        return True
    if t in ("بازیابی", "/restore", "restore"):
        # ریپلای روی فایل بک‌آپ
        doc = None
        prev = msg.get("reply_to_message") or {}
        if prev.get("document"):
            doc = prev["document"]
        if doc and doc.get("file_id"):
            send_message(chat_id, "⏳ در حال بازیابی...")
            dest = f"/tmp/restore_{secrets.token_hex(4)}"
            name = (doc.get("file_name") or "").lower()
            if name.endswith(".json"):
                dest += ".json"
            else:
                dest += ".db"
            ok_dl, err = download_bale_file(doc["file_id"], dest)
            if not ok_dl:
                send_message(chat_id, f"❌ دانلود فایل: {err}")
                return True
            ok_r, msg_r = restore_from_file(dest)
            try:
                os.remove(dest)
            except Exception:
                pass
            send_message(chat_id, ("✅ " if ok_r else "❌ ") + msg_r, reply_markup=main_kb())
            return True
        st = get_state_proxy(uid)
        st["step"] = "admin_restore_wait"
        send_message(
            chat_id,
            "فایل بک‌آپ را بفرستید (`.db` برای SQLite یا `.json` برای Postgres).\n"
            "می‌توانید روی پیام فایل قبلی هم ریپلای کنید و بنویسید بازیابی.",
            reply_markup=back_kb(),
        )
        return True
    if t == "اطلاع رسانی ربات":
        st = get_state_proxy(uid)
        st["step"] = "admin_broadcast"
        send_message(chat_id, "پیام خود را بفرستید (متن/عکس/فایل/فوروارد):", reply_markup=back_kb())
        return True
    if t in ("تیکت های باز", "تیکت‌های باز", "تیکتهای باز"):
        rows = db.execute("SELECT * FROM star_tickets WHERE status='open' ORDER BY id DESC LIMIT 30", fetch="all") or []
        if not rows:
            send_message(chat_id, "تیکت بازی وجود ندارد.")
            return True
        lines = [f"🎫 تیکت‌های باز ({len(rows)}):"]
        for r in rows:
            lines.append(f"`{r['tracking']}` — کاربر `{r['user_id']}`")
        send_message(chat_id, "\n".join(lines))
        return True
    m = re.match(r"برای\s+(\d+)\s+اشتراک\s+(1m|3m|1y|lifetime)\s+فعال\s*کن", t, re.I)
    if m:
        target = int(m.group(1))
        plan = m.group(2).lower()
        if plan == "lifetime":
            far = (datetime.utcnow() + timedelta(days=36500)).isoformat()
            row = get_sub(target)
            if row:
                db.execute("UPDATE star_subs SET plan=?, expires_at=? WHERE user_id=?", ("lifetime", far, target))
            else:
                db.execute(
                    "INSERT INTO star_subs (user_id, plan, expires_at, channel_id, signature_text, can_edit) VALUES (?,?,?,?,?,?)",
                    (target, "lifetime", far, None, None, 0),
                )
            exp = far
        else:
            exp = activate_sub(target, plan)
        send_message(chat_id, f"✅ اشتراک {plan} برای `{target}` فعال شد.\nاتمام: {to_jalali(exp)}")
        send_message(target, f"✅ اشتراک شما ({plan}) فعال شد.\nاز منوی «✍️ امضا زیر پیام» ادامه دهید.")
        return True
    if t.startswith("بستن تیکت "):
        tr = t.replace("بستن تیکت ", "").strip()
        close_ticket(tr)
        send_message(chat_id, f"تیکت `{tr}` بسته شد.")
        return True
    if t.startswith("تیکت "):
        tr = t.replace("تیکت ", "").strip()
        tk = get_ticket_by_tracking(tr)
        if not tk:
            send_message(chat_id, "پیدا نشد.")
            return True
        msgs = db.execute(
            "SELECT * FROM star_ticket_msgs WHERE ticket_id=? ORDER BY id",
            (tk["id"],),
            fetch="all",
        ) or []
        lines = [f"تیکت `{tr}` — کاربر `{tk['user_id']}` — {tk['status']}"]
        for mrow in msgs:
            who = "ادمین" if mrow["from_admin"] else "کاربر"
            lines.append(f"[{who}] {mrow['text']}")
        send_message(chat_id, "\n".join(lines)[:3500])
        return True
    # ریپلای تیکت ببند
    if msg.get("reply_to_message") and "تیکت ببند" in t:
        # ساده: از متن پیام قبلی tracking را پیدا کن
        prev = msg["reply_to_message"].get("text") or ""
        found = re.search(r"(ST\d+)", prev)
        if found:
            tr = found.group(1)
            close_ticket(tr)
            send_message(chat_id, f"تیکت `{tr}` بسته شد.")
            tk = get_ticket_by_tracking(tr)
            if tk:
                send_message(tk["user_id"], f"🔒 تیکت `{tr}` بسته شد.")
        return True
    return False


# ───────────────────────── پردازش پیام ─────────────────────────
def process_message(msg):
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    user = msg.get("from") or {}
    uid = user.get("id")
    text = (msg.get("text") or "").strip()
    is_private = chat.get("type") == "private"

    # /start code برای ارسال پست ذخیره‌شده (در گروه/کانال/خصوصی)
    if text.startswith("/start "):
        arg = text.split(maxsplit=1)[1].strip()
        if arg.startswith("ref_"):
            if is_private:
                try:
                    ref_id = int(arg.replace("ref_", ""))
                except Exception:
                    ref_id = None
                is_new = ensure_user(user, referred_by=ref_id if ref_id and ref_id != uid else None)
                if is_new and ref_id and ref_id != uid:
                    apply_referral_reward(ref_id)
                send_message(
                    chat_id,
                    f"سلام {user.get('first_name') or ''} 👋\nبه ربات *استار* خوش آمدید.\nاز دکمه‌های پایین استفاده کنید.",
                    reply_markup=main_kb(),
                )
            return
        # کد پست
        pending = get_pending_post(arg)
        if pending:
            payload = pending["payload"]
            r = send_post_payload(chat_id, payload)
            try:
                delete_message(chat_id, msg.get("message_id"))
            except Exception:
                pass
            if is_private and uid:
                send_message(uid, "✅ پست با دستور ارسال شد." if r.get("ok") else "❌ ارسال ناموفق.")
            return

    if text in ("/start", "/restart", "شروع"):
        if is_private:
            ensure_user(user)
            clear_state(uid)
            send_message(
                chat_id,
                f"سلام {user.get('first_name') or ''} 👋\nبه ربات *استار* خوش آمدید.\nاز دکمه‌های پایین استفاده کنید.",
                reply_markup=main_kb(),
            )
        return

    if not is_private and not text.startswith("/"):
        return

    if not uid:
        return

    ensure_user(user)
    st = get_state_proxy(uid)
    step = st.get("step")

    if text in ("🔙 بازگشت", "بازگشت"):
        clear_state(uid)
        send_message(chat_id, "منوی اصلی:", reply_markup=main_kb())
        return

    # منوی اصلی (بدون پیشوند رنگی)
    if text in ("📝 ساخت پست", "ساخت پست", "🟢 📝 ساخت پست"):
        start_create_post(chat_id, uid)
        return
    if text in ("👤 حساب کاربری", "حساب کاربری", "🔵 👤 حساب کاربری"):
        show_account(chat_id, uid, user)
        return
    if text in ("✍️ امضا زیر پیام", "امضا زیر پیام", "🔵 ✍️ امضا زیر پیام"):
        show_signature_menu(chat_id, uid)
        return
    if text in ("🏆 لیدربورد", "لیدربورد", "🟢 🏆 لیدربورد"):
        send_message(chat_id, leaderboard_text(), reply_markup=main_kb())
        return
    if text in ("🔗 دعوت دوستان", "دعوت دوستان", "🔵 🔗 دعوت دوستان"):
        show_invite(chat_id, uid)
        return
    if text in ("🎫 تیکت و پشتیبانی", "تیکت و پشتیبانی", "🔵 🎫 تیکت و پشتیبانی"):
        show_ticket_menu(chat_id, uid)
        return
    if text in ("🤖 ربات‌های دیگر", "ربات‌های دیگر ما", "🔵 🤖 ربات‌های دیگر"):
        show_other_bots(chat_id)
        return
    if text in ("⭐ ثبت نظر", "ثبت نظر"):
        show_reviews(chat_id)
        return
    if text in ("📖 راهنما", "راهنما", "🔵 📖 راهنما"):
        show_help(chat_id)
        return

    if uid == ADMIN_ID and text and handle_admin_text(chat_id, uid, text, msg):
        return

    if step == "admin_restore_wait" and uid == ADMIN_ID:
        doc = msg.get("document")
        if not doc and (msg.get("reply_to_message") or {}).get("document"):
            doc = msg["reply_to_message"]["document"]
        if not doc or not doc.get("file_id"):
            send_message(chat_id, "یک فایل `.db` یا `.json` بفرستید.", reply_markup=back_kb())
            return
        send_message(chat_id, "⏳ در حال بازیابی...")
        dest = f"/tmp/restore_{secrets.token_hex(4)}"
        name = (doc.get("file_name") or "").lower()
        dest += ".json" if name.endswith(".json") else ".db"
        ok_dl, err = download_bale_file(doc["file_id"], dest)
        if not ok_dl:
            send_message(chat_id, f"❌ دانلود فایل: {err}", reply_markup=back_kb())
            return
        ok_r, msg_r = restore_from_file(dest)
        try:
            os.remove(dest)
        except Exception:
            pass
        clear_state(uid)
        send_message(chat_id, ("✅ " if ok_r else "❌ ") + msg_r, reply_markup=main_kb())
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
        if text in ("💬 پیوی", "پیوی", "🔵 💬 پیوی"):
            clear_state(uid)
            send_message(chat_id, f"برای پشتیبانی در پیوی پیام دهید:\n{SUPPORT_USER}", reply_markup=main_kb())
            return
        if text in ("🤖 از داخل ربات", "از داخل ربات", "🟢 🤖 از داخل ربات"):
            st["step"] = "ticket_wait"
            send_message(chat_id, "لطفاً پیام خودتان را بفرستید:", reply_markup=back_kb())
            return

    if step == "ticket_wait" and (text or msg.get("photo") or msg.get("document")):
        body = text or "[رسانه]"
        tracking, tid = create_ticket(uid, body)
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
        send_message(ADMIN_ID, f"🎫 *تیکت جدید*\n\n🔢 `{tracking}`\n🆔 `{uid}`\n👤 {uname}\n\n{body}", reply_markup=kb)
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
        send_message(tk["user_id"], f"📩 پاسخ پشتیبانی (تیکت `{tr}`):\n\n{text}", reply_markup=kb)
        send_message(chat_id, "ارسال شد.")
        return

    if step and step.startswith("user_reply_ticket:") and text:
        tr = step.split(":", 1)[1]
        tk = get_ticket_by_tracking(tr)
        if not tk or tk.get("status") != "open":
            send_message(chat_id, "تیکت باز نیست.", reply_markup=main_kb())
            clear_state(uid)
            return
        add_ticket_msg(tk["id"], False, text)
        clear_state(uid)
        kb = inline([[
            {"text": "💬 پاسخ", "callback_data": f"treply:{tr}", "style": "primary"},
            {"text": "🗑 بستن تیکت", "callback_data": f"tclose:{tr}", "style": "danger"},
        ]])
        send_message(ADMIN_ID, f"📩 پاسخ کاربر تیکت `{tr}`:\n🆔 `{uid}`\n\n{text}", reply_markup=kb)
        send_message(chat_id, "پیام شما ارسال شد.", reply_markup=main_kb())
        return

    # امضا
    if step == "sig_menu":
        if "ویرایش" in text:
            st["step"] = "sig_wait_text"
            send_message(chat_id, "متن جدید امضا را بفرستید:", reply_markup=back_kb())
            return
        if "تغییر کانال" in text or "کانال" in text:
            st["step"] = "sig_wait_channel"
            send_message(chat_id, "آیدی کانال جدید را بفرستید:", reply_markup=back_kb())
            return

    if step == "sig_wait_channel" and text:
        ch = text.strip()
        ok, err = check_channel_access(ch, uid)
        if not ok:
            send_message(chat_id, err, reply_markup=back_kb())
            return
        data = dict(st.get("data") or {})
        data["sig_channel"] = ch
        st["data"] = data
        st["step"] = "sig_wait_edit_perm"
        kb = {
            "keyboard": [
                [make_kb_btn("✅ بله، اجازه ویرایش دارد", style="success"), make_kb_btn("❌ خیر")],
                [make_kb_btn("🔙 بازگشت")],
            ],
            "resize_keyboard": True,
        }
        send_message(chat_id, "آیا ربات اجازه *ویرایش پیام* در این کانال را دارد؟", reply_markup=kb)
        return

    if step == "sig_wait_edit_perm":
        can = 1 if ("بله" in text or "✅" in text) else 0
        data = dict(st.get("data") or {})
        data["sig_can_edit"] = can
        st["data"] = data
        st["step"] = "sig_wait_text"
        send_message(chat_id, "متن امضا را بفرستید:", reply_markup=back_kb())
        return

    if step == "sig_wait_text" and text:
        ch = st["data"].get("sig_channel")
        can = st["data"].get("sig_can_edit", 0)
        sub = get_sub(uid)
        if sub:
            db.execute(
                "UPDATE star_subs SET channel_id=?, signature_text=?, can_edit=? WHERE user_id=?",
                (ch or sub.get("channel_id"), text, can, uid),
            )
        else:
            far = (datetime.utcnow() + timedelta(days=30)).isoformat()
            db.execute(
                "INSERT INTO star_subs (user_id, plan, expires_at, channel_id, signature_text, can_edit) VALUES (?,?,?,?,?,?)",
                (uid, "gift", far, ch, text, can),
            )
        clear_state(uid)
        send_message(chat_id, "✅ امضا ذخیره شد.", reply_markup=main_kb())
        return

    # ساخت پست
    if step == "wait_content":
        content = extract_content_from_message(msg)
        if not content.get("text") and not content.get("file_id"):
            send_message(chat_id, "مطلب معتبر بفرستید.", reply_markup=back_kb())
            return
        data = dict(st.get("data") or {})
        data["content"] = content
        st["data"] = data
        st.save()
        after_content(chat_id, uid)
        return

    if step == "choose_btn_mode":
        return

    if step == "wait_cmd_buttons" and text:
        rows = parse_command_buttons(text)
        if not rows:
            send_message(chat_id, "فرمت نادرست است. دوباره بفرستید.", reply_markup=back_kb())
            return
        data = dict(st.get("data") or {})
        data["buttons"] = rows
        st["data"] = data
        st.save()
        show_preview(chat_id, uid)
        return

    if step == "plus_text" and text:
        data = dict(st.get("data") or {})
        data["_btn_text"] = text
        st["data"] = data
        st["step"] = "plus_link"
        send_message(chat_id, "لینک دکمه را بفرستید:\n(برای کپی: `%متن%`)", reply_markup=back_kb())
        return

    if step == "plus_link" and text:
        data = dict(st.get("data") or {})
        btn = store_button(data.get("_btn_text") or "دکمه", text)
        mode = data.get("_row_mode") or "same"
        buttons = list(data.get("buttons") or [])
        current = list(data.get("current_row") or [])
        if mode == "new":
            if current:
                buttons.append(current)
            current = [btn]
        else:
            current.append(btn)
        data["buttons"] = buttons
        data["current_row"] = current
        data.pop("_btn_text", None)
        st["data"] = data
        st["step"] = "plus_menu"
        send_message(chat_id, "دکمه اضافه شد ✅\nادامه دهید یا تمام را بزنید.", reply_markup=plus_editor_markup(buttons, current))
        send_message(chat_id, "برای انصراف: 🔙 بازگشت", reply_markup=back_kb())
        return

    if step == "preview":
        if "درست" in text or "✅" in text:
            ask_channel(chat_id, uid)
            return
        if "اصلاح" in text or "✏️" in text:
            start_create_post(chat_id, uid)
            return

    if step == "wait_channel" and text:
        ch = text.strip()
        ok, err = check_channel_access(ch, uid)
        if not ok:
            send_message(chat_id, err, reply_markup=back_kb())
            return
        data = dict(st.get("data") or {})
        data["channel_id"] = ch
        st["data"] = data
        st.save()
        ask_send_method(chat_id, uid)
        return

    if step == "choose_send_method":
        if "مستقیم" in text or "📤" in text:
            do_direct_send(chat_id, uid)
            return
        if "دستور" in text or "⌨️" in text:
            do_command_send(chat_id, uid)
            return

    if step == "ask_include_sig":
        data = dict(st.get("data") or {})
        if "بله" in text or "✅" in text:
            data["include_sig"] = True
        elif "نه" in text or "بدون" in text or "❌" in text:
            data["include_sig"] = False
        else:
            return
        st["data"] = data
        st.save()
        if is_sub_active(uid):
            st["step"] = "choose_send_method"
            kb = {
                "keyboard": [
                    [make_kb_btn("📤 ارسال مستقیم در کانال", style="success")],
                    [make_kb_btn("⌨️ ارسال با دستور")],
                    [make_kb_btn("🔙 بازگشت")],
                ],
                "resize_keyboard": True,
            }
            send_message(chat_id, "روش ارسال را انتخاب کنید:", reply_markup=kb)
        else:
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
        st = get_state_proxy(uid)
        d = dict(st.get("data") or {})
        if mode == "cmd":
            st["data"] = d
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
            d["buttons"] = []
            d["current_row"] = []
            st["data"] = d
            st["step"] = "plus_menu"
            send_message(
                chat_id,
                "حالت ➕ فعال شد.\nروی ➕ بزنید.\nرنگ: اول متن 🔴 / 🔵 / 🟢\nکپی: لینک را %متن% بفرستید.",
                reply_markup=plus_editor_markup([], []),
            )
            send_message(chat_id, "برای انصراف: 🔙 بازگشت", reply_markup=back_kb())
        elif mode == "none":
            d["buttons"] = []
            st["data"] = d
            st.save()
            show_preview(chat_id, uid)
        return
    if data.startswith("plus:"):
        action = data.split(":", 1)[1]
        st = get_state_proxy(uid)
        d = dict(st.get("data") or {})
        if action == "same":
            d["_row_mode"] = "same"
            st["data"] = d
            st["step"] = "plus_text"
            send_message(chat_id, "متن دکمه را بفرستید:\n(برای رنگ اولش 🔴 یا 🔵 یا 🟢 بگذارید)", reply_markup=back_kb())
        elif action == "new":
            d["_row_mode"] = "new"
            st["data"] = d
            st["step"] = "plus_text"
            send_message(chat_id, "متن دکمه (ردیف جدید) را بفرستید:", reply_markup=back_kb())
        elif action == "done":
            buttons = list(d.get("buttons") or [])
            current = list(d.get("current_row") or [])
            if current:
                buttons.append(current)
            d["buttons"] = buttons
            d["current_row"] = []
            st["data"] = d
            st.save()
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
        st = get_state_proxy(uid)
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
        st = get_state_proxy(uid)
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


# ───────────────────────── HTTP + Keep-Alive ─────────────────────────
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


def keep_alive_ping(urls, interval=600):
    urls = [u for u in (urls or []) if u]
    if not urls:
        return

    def worker():
        while True:
            for url in urls:
                try:
                    requests.get(url, timeout=10)
                    log.info("keep-alive ping ok: %s", url)
                except Exception as e:
                    log.warning("keep-alive ping fail %s: %s", url, e)
            time.sleep(interval)

    t = threading.Thread(target=worker, daemon=True)
    t.start()


def main():
    try:
        db.init()
        log.info("db ready kind=%s", db.kind)
    except Exception as e:
        db.degraded = True
        log.exception("db init failed: %s", e)
        try:
            send_message(ADMIN_ID, f"⚠️ راه‌اندازی دیتابیس ناموفق بود.\n`{str(e)[:300]}`\nربات بدون دیتابیس ادامه می‌دهد.")
        except Exception:
            pass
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
    if KEEP_ALIVE_URLS:
        keep_alive_ping(KEEP_ALIVE_URLS, interval=600)
        log.info("keep-alive every 10m -> %s", KEEP_ALIVE_URLS)
    threading.Thread(target=backup_worker, daemon=True).start()
    threading.Thread(target=degraded_notify_worker, daemon=True).start()
    log.info(
        "star bot polling, db=%s backup_chat=%s every %ss",
        "postgres" if db.kind == "pg" else DB_PATH,
        BACKUP_CHAT_ID,
        BACKUP_INTERVAL_SEC,
    )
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
