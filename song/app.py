# -*- coding: utf-8 -*-
"""SONG - منصة روابط مقفولة. التسجيل والدخول بديسكورد فقط. كل الكود بايثون."""
import csv
import hmac
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import secrets
import sqlite3
import struct
import sys
import tempfile
import threading
import time
from functools import wraps
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

from flask import (Flask, Response, abort, flash, g, jsonify, make_response, redirect,
                   render_template, request, send_from_directory, session, url_for)
from cryptography.fernet import Fernet, InvalidToken
from itsdangerous import URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from i18n import LANGS, TEXT

BASE = os.path.dirname(os.path.abspath(__file__))


def load_env():
    """يقرأ ملف .env جنب app.py (KEY=VALUE)."""
    path = os.path.join(BASE, ".env")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    v = v.strip()
                    if v[:1] not in ('"', "'"):  # شيل التعليق اللي بعد القيمة (  # ...)
                        v = re.split(r"(?:^|\s+)#", v, maxsplit=1)[0].strip()
                    os.environ.setdefault(k.strip(), v.strip('"').strip("'"))


ENV_PATH = os.path.join(BASE, ".env")
load_env()
DATA = os.environ.get("SONG_DATA", os.path.join(BASE, "data"))
UPLOADS = os.path.join(DATA, "uploads")
PROOFS = os.path.join(DATA, "proofs")  # إثباتات الدفع (خاصة)
os.makedirs(UPLOADS, exist_ok=True)
os.makedirs(PROOFS, exist_ok=True)
DB_PATH = os.path.join(DATA, "song.db")
HTTPS = os.environ.get("SONG_HTTPS") == "1"
MAX_IMG = 3 * 1024 * 1024


def load_secret():
    path = os.path.join(DATA, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    with open(path) as f:
        return f.read().strip()


def load_admin_path():
    """مسار سري لدخول الطوارئ بالباسورد (للأونر الأساسي)."""
    env = os.environ.get("SONG_ADMIN_PATH", "").strip("/")
    if env:
        path = env
    else:
        p = os.path.join(DATA, "admin_path.txt")
        if not os.path.exists(p):
            with open(p, "w") as f:
                f.write("panel-" + secrets.token_hex(6))
        with open(p) as f:
            path = f.read().strip()
    if not re.match(r"^[A-Za-z0-9_-]{6,60}$", path) or path in ("app", "login", "static", "l", "u", "auth", "verify", "proof"):
        raise SystemExit("SONG_ADMIN_PATH غير صالح (6-60 حرف/رقم/-/_)")
    return path


AP = load_admin_path()
ADMIN = "/" + AP

app = Flask(__name__)
app.secret_key = load_secret()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=HTTPS,
    SESSION_COOKIE_NAME="__Host-song" if HTTPS else "session",
    PERMANENT_SESSION_LIFETIME=8 * 3600,
    MAX_CONTENT_LENGTH=MAX_IMG + 512 * 1024,
)
if os.environ.get("SONG_PROXY") == "1":
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

DISCORD_ID = os.environ.get("SONG_DISCORD_CLIENT_ID")
DISCORD_SECRET = os.environ.get("SONG_DISCORD_CLIENT_SECRET")
BOT_TOKEN = os.environ.get("SONG_DISCORD_BOT_TOKEN")        # لإرسال كود التأكيد على الخاص
LOG_WEBHOOK = os.environ.get("SONG_LOG_WEBHOOK", "")        # لوج الموقع على سيرفرك
OWNER_DISCORD_ID = (os.environ.get("SONG_OWNER_DISCORD_ID") or "").strip()
PAYMENTS_CHANNEL = (os.environ.get("SONG_PAYMENTS_CHANNEL_ID") or "").strip()   # روم طلبات الدفع (قبول بالريأكشن)
ALLOWED_HOSTS = [h.strip().lower() for h in os.environ.get("SONG_ALLOWED_HOSTS", "").split(",") if h.strip()]
ADMIN_IPS = {h.strip() for h in os.environ.get("SONG_ADMIN_IPS", "").split(",") if h.strip()}
UPLOAD_ENDPOINTS = {"link_new", "link_edit", "pay"}
UNL = URLSafeTimedSerializer(app.secret_key, salt="song-unlocked-v1")
VT = URLSafeTimedSerializer(app.secret_key, salt="song-view-v1")   # توكن المشاهدة المحتسبة
BOT_RE = re.compile(r"(bot|crawl|spider|slurp|curl|wget|python|requests|httpx|aiohttp|scrapy|headless|phantom|selenium|"
                    r"puppeteer|playwright|postman|java/|go-http|libwww|monitor|preview|fetch)", re.I)

# ---------------------------------------------------------------- الأنواع
YT = ("youtube.com", "youtu.be")
TT = ("tiktok.com",)
DC = ("discord.gg", "discord.com", "discordapp.com")
ACTIONS = {  # النوع: (الدومينات المسموحة, أيقونة, كلاس اللون)
    "yt_subscribe": (YT, "▶", "yt"), "yt_like": (YT, "▶", "yt"), "yt_watch": (YT, "▶", "yt"),
    "yt_bell_only": (YT, "▶", "yt"), "yt_comment": (YT, "▶", "yt"), "yt_bell": (YT, "▶", "yt"),
    "yt_like_comment": (YT, "▶", "yt"),
    "tt_follow": (TT, "♪", "tt"), "tt_like": (TT, "♪", "tt"), "tt_watch": (TT, "♪", "tt"),
    "discord": (DC, "◆", "dc"), "discord_bot": (DC, "◆", "dc"),
    "visit": (None, "↗", "web"),
    "ad": ("ad", "★", "ad"),
}
GROUPS = [  # مجموعات الأزرار في صفحة إنشاء الرابط
    ("yt", ["yt_subscribe", "yt_like", "yt_watch", "yt_bell_only", "yt_comment", "yt_bell", "yt_like_comment"]),
    ("tt", ["tt_follow", "tt_like", "tt_watch"]),
    ("dc", ["discord", "discord_bot"]),
    ("other", ["visit", "ad"]),
]
PLANS = {
    "free": dict(rank=0, steps=2, links=5, bg=False, brand=True, payout_h=168),
    "medium": dict(rank=1, steps=3, links=25, bg=True, brand=True, payout_h=48),
    "high": dict(rank=2, steps=4, links=100, bg=True, brand=False, payout_h=12),
}
PERMS = ("payments", "payouts", "gifts", "bans")  # صلاحيات الإداري اللي الأونر بيديها
STAFF = ("owner", "admin")
UPLOAD_RE = re.compile(r"^[a-f0-9]{32}\.(png|jpg|gif|webp)$")
MIME = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
CODE_RE = re.compile(r"^SONG(-[A-Z0-9]{4}){3}$")
DID_RE = re.compile(r"^[0-9]{15,25}$")
MIN_PW = 10

TABLES = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, dname TEXT,
  pw_hash TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'user',
  active INTEGER NOT NULL DEFAULT 1, discord_id TEXT, avatar TEXT,
  plan TEXT DEFAULT 'free', plan_until INTEGER DEFAULT 0, perms TEXT DEFAULT '',
  created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS links(
  id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
  dest_url TEXT NOT NULL, bg TEXT, actions TEXT NOT NULL,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  active INTEGER NOT NULL DEFAULT 1, views INTEGER NOT NULL DEFAULT 0,
  unlocks INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, link_id INTEGER NOT NULL REFERENCES links(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, ts INTEGER NOT NULL, ip TEXT);
CREATE INDEX IF NOT EXISTS ev_ts ON events(ts);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS ads(
  id INTEGER PRIMARY KEY, url TEXT NOT NULL, label TEXT, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, username TEXT, action TEXT, detail TEXT, ip TEXT);
CREATE TABLE IF NOT EXISTS login_attempts(
  id INTEGER PRIMARY KEY, ip TEXT, username TEXT, ok INTEGER, ts INTEGER);
CREATE TABLE IF NOT EXISTS bans(ip TEXT PRIMARY KEY, reason TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS banned_discord(discord_id TEXT PRIMARY KEY, name TEXT, reason TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS pending_discord(
  discord_id TEXT PRIMARY KEY, name TEXT, avatar TEXT, code_hash TEXT NOT NULL,
  expires INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS payments(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  plan TEXT NOT NULL, amount INTEGER NOT NULL, phone TEXT NOT NULL, proof TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', note TEXT, created INTEGER NOT NULL,
  reviewed_by TEXT, reviewed_at INTEGER, dmsg TEXT);
CREATE TABLE IF NOT EXISTS earnings(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, day TEXT NOT NULL,
  micro INTEGER NOT NULL DEFAULT 0, views INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id, day));
CREATE TABLE IF NOT EXISTS view_dedupe(
  link_id INTEGER NOT NULL, k TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY(link_id, k, day));
CREATE TABLE IF NOT EXISTS ip_daily(
  k TEXT NOT NULL, day TEXT NOT NULL, owner_id INTEGER NOT NULL, n INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(k, day, owner_id));
CREATE TABLE IF NOT EXISTS payouts(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  method TEXT NOT NULL, account TEXT NOT NULL, amount_micro INTEGER NOT NULL, egp REAL, rate REAL,
  status TEXT NOT NULL DEFAULT 'pending', note TEXT, txref TEXT, created INTEGER NOT NULL,
  due INTEGER NOT NULL, reviewed_by TEXT, reviewed_at INTEGER);
CREATE TABLE IF NOT EXISTS gift_codes(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, plan TEXT NOT NULL, days INTEGER NOT NULL,
  max_uses INTEGER NOT NULL DEFAULT 1, uses INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
  note TEXT, created_by TEXT, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS gift_redeems(
  id INTEGER PRIMARY KEY, code_id INTEGER NOT NULL REFERENCES gift_codes(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, ts INTEGER NOT NULL,
  UNIQUE(code_id, user_id));
"""
INDEXES = """
CREATE UNIQUE INDEX IF NOT EXISTS u_discord ON users(discord_id) WHERE discord_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS pay_txid ON payments(txid) WHERE txid IS NOT NULL;
CREATE INDEX IF NOT EXISTS pay_hash ON payments(proof_hash);
CREATE INDEX IF NOT EXISTS ev_link ON events(link_id, kind, ts);
CREATE INDEX IF NOT EXISTS po_user ON payouts(user_id, status);
"""
DEFAULTS = {"site_name": "SONG", "wait_seconds": "8", "discord_invite": "", "site_visits": "0",
            "vodafone_number": "", "price_medium": "150", "price_high": "250", "plan_days": "30",
            "update_title": "", "update_text": "", "update_ts": "0", "blocked_domains": "",
            "rate_per_1000": "2", "hold_days": "3", "min_payout": "5", "usd_egp": "50",
            "binance_pay_id": "", "binance_address": "", "binance_network": "TRC20",
            "ip_daily_cap": "40", "owner_ip_cap": "10", "velocity_limit": "300"}
MIGRATIONS = {
    "users": [("dname", "TEXT"), ("discord_id", "TEXT"), ("avatar", "TEXT"), ("plan", "TEXT DEFAULT 'free'"),
              ("plan_until", "INTEGER DEFAULT 0"), ("perms", "TEXT DEFAULT ''"), ("ipkey", "TEXT"),
              ("adjust", "INTEGER DEFAULT 0")],
    "links": [("bg", "TEXT"), ("valid_views", "INTEGER DEFAULT 0"), ("earn_micro", "INTEGER DEFAULT 0"),
              ("earn_off", "INTEGER DEFAULT 0")],
    "payments": [("dmsg", "TEXT"), ("method", "TEXT DEFAULT 'vodafone'"), ("txid", "TEXT"), ("proof_hash", "TEXT")],
    "audit": [("prev", "TEXT"), ("h", "TEXT")],
}
DUMMY_HASH = generate_password_hash("dummy-password-for-timing")


# ---------------------------------------------------------------- قاعدة البيانات
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def get_setting(key, default=None):
    row = db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else DEFAULTS.get(key, default)


def set_setting(key, value):
    db().execute("INSERT INTO settings(key,value) VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(TABLES)
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, ddl in cols:
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    conn.executescript(INDEXES)
    conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('site_visits','0')")
    if not conn.execute("SELECT 1 FROM users WHERE role='owner'").fetchone():
        name = os.environ.get("SONG_OWNER_USER", "owner").lower()
        pw = os.environ.get("SONG_OWNER_PASS")
        generated = pw is None
        if generated:
            pw = secrets.token_urlsafe(12)
        conn.execute("INSERT INTO users(username,dname,pw_hash,role,created) VALUES(?,?,?,?,?)",
                     (name, name, generate_password_hash(pw), "owner", int(time.time())))
        print("=" * 56)
        print(f" حساب الأونر الاحتياطي  |  user: {name}")
        if generated:
            print(f" الباسورد (بيظهر مرة واحدة بس): {pw}")
        print("=" * 56)
    conn.commit()
    conn.close()
    print(f" دخول الطوارئ بالباسورد (سري): {ADMIN}/login")
    print(f" ملف .env: {'موجود' if os.path.exists(ENV_PATH) else 'مش موجود! لازم يكون هنا: ' + ENV_PATH}")
    print(" الدخول بديسكورد:", "مفعّل" if (DISCORD_ID and DISCORD_SECRET) else "مقفول (SONG_DISCORD_CLIENT_ID أو SECRET ناقص)")
    print(" كود الخاص:", "مفعّل" if BOT_TOKEN else "مقفول", "| اللوج:", "مفعّل" if LOG_WEBHOOK else "مقفول",
          "| ID الأونر:", "متضبط" if OWNER_DISCORD_ID else "فاضي")


# ---------------------------------------------------------------- أدوات
_hits = {}


def rate_limited(key, limit, window):
    now = time.time()
    if len(_hits) > 20000:
        _hits.clear()
    q = [t for t in _hits.get(key, []) if now - t < window]
    if len(q) >= limit:
        _hits[key] = q
        return True
    q.append(now)
    _hits[key] = q
    return False


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def clean_url(raw, hosts=None, https_only=False):
    raw = (raw or "").strip()
    if not raw or len(raw) > 2000 or re.search(r"\s", raw):
        return None
    try:
        p = urlparse(raw)
        host = p.hostname
        ok_scheme = ("https",) if https_only else ("http", "https")
        if p.scheme not in ok_scheme or not host or p.username or p.password:
            return None
    except ValueError:
        return None
    if hosts and not any(host == h or host.endswith("." + h) for h in hosts):
        return None
    return raw


_fernet = None


def fernet():
    """مفتاح تشفير الحقول الحساسة (أرقام المحافظ وحسابات السحب). ملف data/field.key (سري)."""
    global _fernet
    if _fernet is None:
        path = os.path.join(DATA, "field.key")
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(Fernet.generate_key())
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        with open(path, "rb") as f:
            _fernet = Fernet(f.read().strip())
    return _fernet


def enc(text):
    return "f1:" + fernet().encrypt(str(text).encode()).decode() if text else ""


def dec(text):
    if not text:
        return ""
    if text.startswith("f1:"):
        try:
            return fernet().decrypt(text[3:].encode()).decode()
        except InvalidToken:
            return "؟"
    return text


def mask(text, keep=3):
    text = str(text or "")
    return "*" * max(0, len(text) - keep) + text[-keep:]


def ip_key(ip):
    """IP متشفر (HMAC) عشان نحسب المشاهدات من غير ما نخزّن IP حقيقي."""
    try:
        a = ipaddress.ip_address(ip)
        if a.version == 6:
            ip = str(ipaddress.ip_network(f"{ip}/64", strict=False).network_address)
    except ValueError:
        pass
    return hmac.new(app.secret_key.encode(), ("ip:" + str(ip)).encode(), hashlib.sha256).hexdigest()[:24]


def audit_insert(conn, ts, username, action, detail, ip):
    """سجل عمليات متسلسل (كل سطر hash للي قبله): أي تعديل أو حذف بيتكشف بأمر verify-audit."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    row = conn.execute("SELECT h FROM audit WHERE h IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    prev = row[0] if row else "genesis"
    detail = str(detail)[:200]
    h = hmac.new(app.secret_key.encode(), f"{prev}|{ts}|{username}|{action}|{detail}|{ip}".encode(),
                 hashlib.sha256).hexdigest()
    conn.execute("INSERT INTO audit(ts,username,action,detail,ip,prev,h) VALUES(?,?,?,?,?,?,?)",
                 (ts, username, action, detail, ip, prev, h))


def audit(action, detail=""):
    name = g.user["username"] if g.get("user") else "-"
    audit_insert(db(), int(time.time()), name, action, detail, request.remote_addr)


def shown(u):
    return (u["dname"] or u["username"]) if u else "-"


def http_json(url, data=None, headers=None, body=None):
    h = {"User-Agent": "DiscordBot (song, 1.0)", "Accept": "application/json"}
    h.update(headers or {})
    raw = None
    if body is not None:
        raw = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    elif data is not None:
        raw = urlencode(data).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    with urlopen(Request(url, data=raw, headers=h), timeout=10) as r:
        txt = r.read(100000)
    return json.loads(txt) if txt else {}


ROLE_AR = {"owner": "👑 أونر", "admin": "🛡️ إداري", "user": "👤 مستخدم"}
PLAN_AR = {"free": "مجاني", "medium": "متوسط", "high": "عالي"}


def rank_text(u):
    name, _ = eff_plan(u)
    txt = f"{ROLE_AR.get(u['role'], u['role'])} · {PLAN_AR[name]}"
    if name != "free":
        txt += f" (ينتهي <t:{int(u['plan_until'])}:D>)"
    return txt


def actor_embed(embed, u):
    """بيضيف للـ embed: اسم وصورة الشخص + Discord ID + الرتبة."""
    av = u["avatar"]
    embed["author"] = {"name": shown(u)[:80]}
    if av:
        embed["author"]["icon_url"] = av
        embed["thumbnail"] = {"url": av}
    return [("Discord ID", f"`{u['discord_id'] or '-'}`"), ("الرتبة", rank_text(u))]


def log_discord(title, fields=None, color=0x5865F2, actor=None):
    """لوج الموقع على سيرفر ديسكورد (Webhook): الشخص + ID + صورة + رتبة + الوقت. مفيهوش باسوردات."""
    now = int(time.time())
    embed = {"title": title[:200], "color": color, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))}
    flds = []
    if actor is not None:
        try:
            flds += actor_embed(embed, actor)
        except Exception:  # noqa
            pass
    flds.append(("الوقت", f"<t:{now}:F> · <t:{now}:R>"))
    flds += list((fields or {}).items())
    embed["fields"] = [{"name": str(k)[:80], "value": (str(v)[:900] or "-"), "inline": True} for k, v in flds][:25]
    payload = {"username": "SONG Logs", "allowed_mentions": {"parse": []}, "embeds": [embed]}
    url = LOG_WEBHOOK

    def run():
        if not url:
            print("[LOG]", title, fields or "")
            return
        if not re.match(r"^https://(discord|discordapp)\.com/api/webhooks/\d+/[\w-]+$", url):
            print("SONG_LOG_WEBHOOK غير صالح")
            return
        try:
            http_json(url, body=payload)
        except Exception as e:  # noqa
            print("log error:", e)
    threading.Thread(target=run, daemon=True).start()


def sec_log(key, title, fields=None):
    """تنبيه أمني على ديسكورد (مرة واحدة كل 10 دقايق لنفس السبب عشان ما يتكررش)."""
    if not rate_limited("sec:" + key, 1, 600):
        log_discord(title, fields, 0xED4245)


def discord_bot(method, path, payload=None):
    req = Request("https://discord.com/api/v10" + path, method=method,
                  data=json.dumps(payload).encode() if payload is not None else None,
                  headers={"Authorization": "Bot " + str(BOT_TOKEN), "Content-Type": "application/json",
                           "User-Agent": "DiscordBot (song, 1.0)"})
    with urlopen(req, timeout=10) as r:
        txt = r.read(100000)
    return json.loads(txt) if txt else {}


def discord_bot_file(path, payload, filename, filedata, mime):
    """رفع رسالة فيها صورة (multipart) بالبوت."""
    b = secrets.token_hex(16)
    body = (f'--{b}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n'
            f'{json.dumps(payload)}\r\n--{b}\r\nContent-Disposition: form-data; name="files[0]"; filename="{filename}"\r\n'
            f'Content-Type: {mime}\r\n\r\n').encode() + filedata + f"\r\n--{b}--\r\n".encode()
    req = Request("https://discord.com/api/v10" + path, data=body, method="POST",
                  headers={"Authorization": "Bot " + str(BOT_TOKEN), "Content-Type": f"multipart/form-data; boundary={b}",
                           "User-Agent": "DiscordBot (song, 1.0)"})
    with urlopen(req, timeout=20) as r:
        txt = r.read(100000)
    return json.loads(txt) if txt else {}


def payment_embed(pay, user, status="pending", approver=None):
    ext = pay["proof"].rsplit(".", 1)[1]
    embed = {"title": f"💳 طلب دفع #{pay['id']}", "image": {"url": f"attachment://proof.{ext}"},
             "color": {"pending": 0xFEE75C, "approved": 0x57F287, "rejected": 0xED4245}[status]}
    flds = actor_embed(embed, user)
    byn = (pay["method"] or "vodafone") == "binance"
    flds += [("الباقة المطلوبة", PLAN_AR.get(pay["plan"], pay["plan"])), ("المبلغ", f"{pay['amount']} ج"),
             ("الطريقة", "بينانس (USDT)" if byn else "فودافون كاش"),
             ("TXID" if byn else "المحفظة", f"`{(pay['txid'] or '-')[:60]}`" if byn else f"`{mask(dec(pay['phone']))}`"),
             ("وقت الطلب", f"<t:{pay['created']}:F> · <t:{pay['created']}:R>")]
    if status == "pending":
        flds.append(("الحالة", "⏳ قيد المراجعة"))
        embed["footer"] = {"text": "اضغط ✅ للقبول أو ❌ للرفض (للإداريين اللي معاهم صلاحية المدفوعات)"}
    else:
        flds.append(("الحالة", ("✅ تم القبول بواسطة **" if status == "approved" else "❌ تم الرفض بواسطة **") + f"{approver}**"))
    embed["fields"] = [{"name": k, "value": str(v)[:900], "inline": True} for k, v in flds]
    return embed


def post_payment_message(pid):
    """بيبعت طلب الدفع (مع الصورة) لروم الإدارة ويحط ✅ ❌ . بيشتغل في thread."""
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        pay = conn.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
        user = conn.execute("SELECT * FROM users WHERE id=?", (pay["user_id"],)).fetchone()
        with open(os.path.join(PROOFS, pay["proof"]), "rb") as fh:
            data = fh.read()
        ext = pay["proof"].rsplit(".", 1)[1]
        msg = discord_bot_file(f"/channels/{PAYMENTS_CHANNEL}/messages",
                               {"embeds": [payment_embed(pay, user)], "allowed_mentions": {"parse": []}},
                               f"proof.{ext}", data, MIME[ext])
        mid = str(msg["id"])
        conn.execute("UPDATE payments SET dmsg=? WHERE id=?", (mid, pid))
        conn.commit()
        for emoji in ("✅", "❌"):
            discord_bot("PUT", f"/channels/{PAYMENTS_CHANNEL}/messages/{mid}/reactions/{quote(emoji)}/@me")
            time.sleep(0.6)
        conn.close()
    except Exception as e:  # noqa
        print("payment message error:", e)


def update_payment_message(pay, user, status, approver):
    if not (BOT_TOKEN and PAYMENTS_CHANNEL and pay.get("dmsg")):
        return
    try:
        discord_bot("PATCH", f"/channels/{PAYMENTS_CHANNEL}/messages/{pay['dmsg']}",
                    {"embeds": [payment_embed(pay, user, status, approver)]})
        try:
            discord_bot("DELETE", f"/channels/{PAYMENTS_CHANNEL}/messages/{pay['dmsg']}/reactions")
        except Exception:  # noqa
            pass
    except Exception as e:  # noqa
        print("payment update error:", e)


def process_payment(conn, pid, op, approver, note="", ip="-"):
    """قبول/رفض دفع (من الموقع أو من ديسكورد). بيتنفذ مرة واحدة بس. بيرجع (دفع, مستخدم) أو None."""
    now = int(time.time())
    status = "approved" if op == "approve" else "rejected"
    cur = conn.execute("UPDATE payments SET status=?, note=?, reviewed_by=?, reviewed_at=? "
                       "WHERE id=? AND status='pending'", (status, note[:120], approver, now, pid))
    if not cur.rowcount:
        conn.commit()
        return None
    pay = conn.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
    if op == "approve":
        row = conn.execute("SELECT value FROM settings WHERE key='plan_days'").fetchone()
        try:
            days = int(row[0]) if row else 30
        except ValueError:
            days = 30
        apply_plan(pay["user_id"], pay["plan"], days, conn)
    audit_insert(conn, now, approver, "payment_" + op, f"#{pid} {pay['plan']}", ip)
    conn.commit()
    user = conn.execute("SELECT * FROM users WHERE id=?", (pay["user_id"],)).fetchone()
    log_discord("✅ قبول دفع" if op == "approve" else "❌ رفض دفع",
                {"الباقة": PLAN_AR.get(pay["plan"]), "المبلغ": f"{pay['amount']} ج",
                 ("قُبل بواسطة" if op == "approve" else "رُفض بواسطة"): approver},
                0x57F287 if op == "approve" else 0xED4245, actor=user)
    threading.Thread(target=update_payment_message, args=(dict(pay), dict(user), status, approver), daemon=True).start()
    return pay, user


def poll_payments_once():
    """بيشوف ريأكشن ✅/❌ على رسايل الدفع. بس إداريين المدفوعات المربوطين بحساباتهم بيتحسبوا."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        for p in conn.execute("SELECT * FROM payments WHERE status='pending' AND dmsg IS NOT NULL "
                              "ORDER BY id LIMIT 15").fetchall():
            for emoji, op in (("✅", "approve"), ("❌", "reject")):
                users = discord_bot("GET", f"/channels/{PAYMENTS_CHANNEL}/messages/{p['dmsg']}/reactions/"
                                           f"{quote(emoji)}?limit=50")
                for u in users if isinstance(users, list) else []:
                    if u.get("bot") or not DID_RE.match(str(u.get("id", ""))):
                        continue
                    st = conn.execute("SELECT * FROM users WHERE discord_id=? AND active=1 AND role IN ('owner','admin')",
                                      (str(u["id"]),)).fetchone()
                    if st and (st["role"] == "owner" or "payments" in (st["perms"] or "").split(",")):
                        process_payment(conn, p["id"], op, shown(st) + " (ديسكورد)", "", "discord")
                        break
                else:
                    continue
                break
    finally:
        conn.close()


def payments_poller():
    while True:
        time.sleep(8)
        try:
            poll_payments_once()
        except Exception as e:  # noqa
            print("poller error:", e)


def send_dm(discord_id, text):
    """بيبعت رسالة خاصة بالبوت. بيرجع True لو نجحت."""
    try:
        ch = discord_bot("POST", "/users/@me/channels", {"recipient_id": discord_id})
        discord_bot("POST", f"/channels/{ch['id']}/messages", {"content": text})
        return True
    except Exception as e:  # noqa
        print("dm error:", e)
        return False


def is_admin_session():
    return bool(g.get("user") and g.user["role"] in STAFF and session.get("adm"))


def has_perm(perm):
    u = g.get("user")
    if not u or u["role"] not in STAFF or not session.get("adm"):
        return False
    return u["role"] == "owner" or perm in (u["perms"] or "").split(",")


def login_required(fn):
    @wraps(fn)
    def wrap(*a, **kw):
        if not g.user:
            return redirect(url_for("user_login"))
        return fn(*a, **kw)
    return wrap


def admin_required(fn):
    @wraps(fn)
    def wrap(*a, **kw):
        if not is_admin_session():
            return redirect(url_for("user_login"))
        return fn(*a, **kw)
    return wrap


def perm_required(perm):
    def deco(fn):
        @wraps(fn)
        @admin_required
        def wrap(*a, **kw):
            if not has_perm(perm):
                abort(404)
            return fn(*a, **kw)
        return wrap
    return deco


def owner_required(fn):
    @wraps(fn)
    @admin_required
    def wrap(*a, **kw):
        if g.user["role"] != "owner":
            abort(404)
        return fn(*a, **kw)
    return wrap


def make_slug():
    alphabet = "abcdefghijkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(7))


def unique_username(base):
    base = re.sub(r"[^a-z0-9_]", "", (base or "").lower())[:16] or "user"
    if len(base) < 3:
        base += "user"
    name = base
    while db().execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
        name = f"{base}{secrets.randbelow(10000)}"
    return name


def eff_plan(u):
    name = u["plan"] if u and u["plan"] in PLANS else "free"
    if name != "free" and (u["plan_until"] or 0) < time.time():
        name = "free"
    return name, PLANS[name]


def plan_price(name):
    try:
        return int(get_setting("price_" + name, "0"))
    except ValueError:
        return 0


def apply_plan(uid, plan, days, conn=None):
    """بيفعّل/يجدد باقة. نفس الباقة المفعّلة بتتجدد على المدة الحالية."""
    d = conn or db()
    u = d.execute("SELECT plan, plan_until FROM users WHERE id=?", (uid,)).fetchone()
    now = int(time.time())
    base = u["plan_until"] if (u["plan"] == plan and (u["plan_until"] or 0) > now) else now
    until = base + days * 86400
    d.execute("UPDATE users SET plan=?, plan_until=? WHERE id=?", (plan, until, uid))
    return until


def sniff_image(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def img_dims(data, ext):
    """أبعاد الصورة من الهيدر (عشان قنابل الصور)."""
    try:
        if ext == "png":
            return struct.unpack(">II", data[16:24])
        if ext == "gif":
            return struct.unpack("<HH", data[6:10])
        if ext == "webp":
            if data[12:16] == b"VP8X":
                return (1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little"))
            return (1, 1)
        i = 2
        while i + 9 < len(data):  # jpg
            if data[i] != 0xFF:
                i += 1
                continue
            m = data[i + 1]
            if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                i += 2
                continue
            if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return (w, h)
            i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    except Exception:  # noqa
        pass
    return (0, 0)


def blocked_dest(url):
    """وجهة ممنوعة: IP مباشر/localhost أو دومين في قائمة الأونر."""
    host = (urlparse(url).hostname or "").lower()
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        return True
    bl = [x for x in re.split(r"[,\s]+", get_setting("blocked_domains", "").lower()) if x]
    return any(host == b or host.endswith("." + b) for b in bl)


def save_upload(f, folder=None):
    folder = folder or UPLOADS
    data = f.read(MAX_IMG + 1)
    ext = sniff_image(data) if len(data) <= MAX_IMG else None
    if ext:
        w, h = img_dims(data, ext)
        if w < 1 or h < 1 or w > 6000 or h > 6000 or w * h > 25_000_000:
            ext = None
    if not ext:
        return None, "img_bad"
    name = secrets.token_hex(16) + "." + ext
    with open(os.path.join(folder, name), "wb") as out:
        out.write(data)
    return name, None


def delete_upload(name, folder=None):
    if name and UPLOAD_RE.match(name):
        try:
            os.remove(os.path.join(folder or UPLOADS, name))
        except OSError:
            pass


def tr(key, lang=None):
    lang = lang or g.get("lang", "ar")
    return TEXT.get(lang, {}).get(key) or TEXT["en"].get(key, key)


def code_hash(did, code):
    return hmac.new(app.secret_key.encode(), f"{did}:{code}".encode(), hashlib.sha256).hexdigest()


@app.template_filter("date")
def fmt_date(ts):
    return time.strftime("%Y-%m-%d", time.gmtime(ts or 0))


@app.template_filter("datetime")
def fmt_datetime(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts or 0))


@app.template_filter("usd")
def fmt_usd(micro):
    return f"${(micro or 0) / 1_000_000:,.3f}"


@app.template_filter("usd2")
def fmt_usd2(micro):
    return f"${(micro or 0) / 1_000_000:,.2f}"


@app.template_filter("dec")
def dec_filter(v):
    return dec(v)


@app.template_filter("mask")
def mask_filter(v):
    return mask(v)


@app.template_filter("shown")
def shown_filter(u):
    return shown(u)


# ---------------------------------------------------------------- قبل/بعد الطلب
def ua_hash():
    return hashlib.sha256((request.headers.get("User-Agent", "")[:200]).encode()).hexdigest()[:16]


@app.before_request
def before():
    g.nonce = secrets.token_urlsafe(16)
    lang = request.cookies.get("lang")
    g.lang = lang if lang in LANGS else "ar"
    g.user = None
    if request.endpoint == "static":
        return
    ip = request.remote_addr or "0"
    now = int(time.time())
    if ALLOWED_HOSTS and request.host.split(":")[0].lower() not in ALLOWED_HOSTS:
        sec_log("host:" + ip, "⚠️ Host غير مسموح", {"Host": request.host[:80]})
        abort(400)
    d = db()
    ban = d.execute("SELECT ts, reason FROM bans WHERE ip=?", (ip,)).fetchone()
    if ban and ban["reason"] == "auto" and now - ban["ts"] > 86400:  # الحظر التلقائي ينتهي بعد 24 ساعة
        d.execute("DELETE FROM bans WHERE ip=?", (ip,))
        d.commit()
        ban = None
    if ban:
        abort(403)
    if rate_limited("g:" + ip, 240, 60):
        abort(429)
    if (request.method == "POST" and request.endpoint not in UPLOAD_ENDPOINTS
            and (request.content_length or 0) > 100_000):
        abort(413)
    uid = session.get("uid")
    if uid:
        u = d.execute("SELECT * FROM users WHERE id=? AND active=1", (uid,)).fetchone()
        if u and session.get("ua") and session["ua"] != ua_hash():  # الجلسة اتسرقت لمتصفح تاني؟
            u = None
        if u:
            g.user = u
            if session.get("adm"):  # جلسة الإدارة بتنتهي بعد ساعة من عدم النشاط
                if now - session.get("t", now) > 3600:
                    session.pop("adm", None)
                else:
                    session["t"] = now
        else:
            session.clear()
    if (request.method == "GET" and not session.get("sv")
            and not request.path.startswith((ADMIN, "/u/", "/auth"))):
        session["sv"] = 1
        session.permanent = True
        d.execute("UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='site_visits'")
        d.commit()
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if origin and urlparse(origin).netloc.lower() != request.host.lower():
            sec_log("origin:" + ip, "⚠️ طلب POST من Origin غريب", {"Origin": origin[:80], "المسار": request.path[:60]})
            abort(400)
        tok = request.headers.get("X-CSRF") or request.form.get("csrf") or ""
        good = session.get("csrf")
        if not good or not hmac.compare_digest(tok, good):
            abort(400)


@app.after_request
def after(resp):
    n = g.get("nonce", "")
    csp = (f"default-src 'self'; script-src 'self' 'nonce-{n}'; "
           "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
           "img-src 'self' data: blob: https:; connect-src 'self'; frame-ancestors 'none'; "
           "base-uri 'none'; form-action 'self'; object-src 'none'")
    resp.headers["Content-Security-Policy"] = csp + ("; upgrade-insecure-requests" if HTTPS else "")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    resp.headers["X-Permitted-Cross-Domain-Policies"] = "none"
    resp.headers["Server"] = "SONG"
    if HTTPS:
        resp.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
    if request.path.startswith((ADMIN, "/l/", "/app", "/login", "/verify", "/auth", "/proof")):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def site_update():
    rows = db().execute("SELECT key,value FROM settings WHERE key IN ('update_title','update_text','update_ts')").fetchall()
    m = {r["key"]: r["value"] for r in rows}
    if not (m.get("update_text") or "").strip():
        return None
    return dict(title=m.get("update_title", ""), text=m["update_text"], ts=int(m.get("update_ts") or 0))


@app.context_processor
def inject():
    lang = g.get("lang", "ar")
    name, info = eff_plan(g.get("user"))
    return dict(t=lambda k: tr(k, lang), lang=lang, nonce=g.get("nonce", ""), user=g.get("user"),
                csrf=csrf_token, site_name=get_setting("site_name", "SONG"),
                discord_on=bool(DISCORD_ID and DISCORD_SECRET), can=has_perm,
                plan_name=name, plan_info=info, site_update=site_update())


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(429)
def err(e):
    code = getattr(e, "code", 500)
    if request.path.startswith("/l/") and request.method == "POST":
        return jsonify(error=code), code
    return render_template("error.html", code=code), code


# ---------------------------------------------------------------- صفحات عامة
@app.route("/")
def home():
    d = db()
    row = d.execute("SELECT COUNT(*) n, COALESCE(SUM(unlocks),0) u FROM links").fetchone()
    stats = dict(visitors=int(get_setting("site_visits", "0")), links=row["n"], unlocks=row["u"],
                 users=d.execute("SELECT COUNT(*) c FROM users WHERE role='user'").fetchone()["c"])
    return render_template("home.html", stats=stats, rate=get_setting("rate_per_1000", "2"))


@app.route("/lang/<code>")
def set_lang(code):
    if code not in LANGS:
        abort(404)
    nxt = request.args.get("next", "/")
    if not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt:
        nxt = "/"
    resp = redirect(nxt)
    resp.set_cookie("lang", code, max_age=31536000, samesite="Lax", secure=HTTPS)
    return resp


@app.route("/u/<name>")
def upload(name):
    if not UPLOAD_RE.match(name):
        abort(404)
    return send_from_directory(UPLOADS, name, mimetype=MIME[name.rsplit(".", 1)[1]], max_age=86400)


# ---------------------------------------------------------------- صفحة القفل (الزائر)
def prog_for(slug):
    p = session.get("p") or {}
    new = slug not in p
    if new:
        if len(p) >= 8:
            p.pop(next(iter(p)))
        p[slug] = {"s": {}, "d": [], "u": 0}
        session["p"] = p
    session.permanent = True
    return p[slug], new


def unlocked_ids():
    raw = request.cookies.get("song_unl")
    if not raw:
        return []
    try:
        ids = UNL.loads(raw, max_age=365 * 86400)
        return [int(x) for x in ids][-250:] if isinstance(ids, list) else []
    except Exception:  # noqa
        return []


def with_unlocked(resp, link_id):
    ids = [i for i in unlocked_ids() if i != link_id] + [link_id]
    resp.set_cookie("song_unl", UNL.dumps(ids[-250:]), max_age=365 * 86400, httponly=True,
                    samesite="Lax", secure=HTTPS)
    return resp


def active_link(slug):
    row = db().execute("SELECT * FROM links WHERE slug=? AND active=1", (slug,)).fetchone()
    if not row:
        abort(404)
    return row


def wait_seconds():
    try:
        return max(3, min(60, int(get_setting("wait_seconds", "8"))))
    except ValueError:
        return 8


def record(link_id, kind):
    d = db()
    col = "views" if kind == "view" else "unlocks"
    d.execute(f"UPDATE links SET {col}={col}+1 WHERE id=?", (link_id,))
    d.execute("INSERT INTO events(link_id,kind,ts,ip) VALUES(?,?,?,?)",
              (link_id, kind, int(time.time()), ip_key(request.remote_addr or "0")))
    d.commit()


def stage_lock(actions, done):
    """أول إعلان لسه ما اتعملش: كل الخطوات اللي بعده مخفية لحد ما الزائر يخلّص الإعلان."""
    for i, a in enumerate(actions):
        if a["type"] == "ad" and i not in done:
            return i
    return None


def gate_ok(actions, done, idx):
    return all(not (actions[j]["type"] == "ad" and j not in done) for j in range(idx))


@app.route("/l/<slug>")
def locker(slug):
    link = active_link(slug)
    prog, new = prog_for(slug)
    if new:
        record(link["id"], "view")
        link = active_link(slug)
    actions = json.loads(link["actions"])
    total = len(actions)
    already = link["id"] in unlocked_ids()  # فتحه قبل كده: ما يعيدش الخطوات
    done_set = set(range(total)) if already else set(prog["d"])
    lock_at = stage_lock(actions, done_set)
    items, hidden = [], 0
    for i, a in enumerate(actions):
        if lock_at is not None and i > lock_at:
            hidden += 1
            continue
        _, icon, cls = ACTIONS[a["type"]]
        items.append(dict(idx=i, type=a["type"], icon=icon, cls=cls, done=i in done_set))
    owner = db().execute("SELECT plan, plan_until FROM users WHERE id=?", (link["owner_id"],)).fetchone()
    _, oplan = eff_plan(owner)
    session["vn"] = session.get("vn") or secrets.token_hex(8)
    vt = VT.dumps({"l": link["id"], "n": session["vn"]})
    resp = make_response(render_template("locker.html", link=link, items=items, done=len(done_set), total=total,
                                         hidden=hidden, vt=vt, bg=link["bg"] if oplan["bg"] else None,
                                         brand=oplan["brand"]))
    if not re.match(r"^[0-9a-f]{32}$", request.cookies.get("song_vid", "")):
        resp.set_cookie("song_vid", secrets.token_hex(16), max_age=365 * 86400, httponly=True,
                        samesite="Lax", secure=HTTPS)
    return resp


@app.route("/l/<slug>/go/<int:idx>", methods=["POST"])
def locker_go(slug, idx):
    if rate_limited("go:" + (request.remote_addr or "0"), 60, 60):
        abort(429)
    link = active_link(slug)
    actions = json.loads(link["actions"])
    if idx >= len(actions):
        abort(404)
    a = actions[idx]
    prog, _ = prog_for(slug)
    if not gate_ok(actions, set(prog["d"]), idx):  # مينفعش يتخطى الإعلان
        abort(403)
    now = int(time.time())
    if a["type"] == "ad":
        row = None
        if a.get("ad"):
            row = db().execute("SELECT url FROM ads WHERE id=? AND active=1", (a["ad"],)).fetchone()
        if not row:
            ads = db().execute("SELECT url FROM ads WHERE active=1").fetchall()
            row = secrets.choice(ads) if ads else None
        if not row:
            prog["s"][str(idx)] = now - 3600
            session.modified = True
            return jsonify(url=None, wait=0)
        url = row["url"]
    else:
        url = a.get("url") or get_setting("discord_invite") or None
    prog["s"][str(idx)] = now
    session.modified = True
    return jsonify(url=url, wait=wait_seconds())


@app.route("/l/<slug>/done/<int:idx>", methods=["POST"])
def locker_done(slug, idx):
    link = active_link(slug)
    actions = json.loads(link["actions"])
    total = len(actions)
    prog, _ = prog_for(slug)
    started = prog["s"].get(str(idx))
    if started is None or idx >= total or not gate_ok(actions, set(prog["d"]), idx):
        abort(400)
    left = wait_seconds() - (int(time.time()) - started)
    if left > 1:
        return jsonify(remaining=left), 409
    if idx not in prog["d"]:
        prog["d"].append(idx)
    session.modified = True
    return jsonify(done=len(prog["d"]), total=total, reload=actions[idx]["type"] == "ad")


# ---------------------------------------------------------------- المشاهدات المحتسبة (ضد التزوير)
def micro_per_view():
    try:
        return max(0, int(round(float(get_setting("rate_per_1000", "2")) * 1000)))
    except ValueError:
        return 2000


def setting_int(key, default):
    try:
        return int(float(get_setting(key, str(default))))
    except ValueError:
        return default


def count_valid_view(link):
    """مشاهدة محتسبة = زائر حقيقي (توكن موقّع + وقت + كوكي) وفريد لكل رابط/يوم (بالـ IP وبالكوكي)،
    مع سقف يومي لكل IP، وبدون مشاهدات صاحب الرابط. بيرجع True لو اتحسبت."""
    d = db()
    now = int(time.time())
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    owner = d.execute("SELECT * FROM users WHERE id=?", (link["owner_id"],)).fetchone()
    if not owner or not owner["active"] or link["earn_off"]:
        return False
    if g.user and g.user["id"] == owner["id"]:
        return False
    ik = ip_key(request.remote_addr or "0")
    if owner["ipkey"] and owner["ipkey"] == ik:  # صاحب الرابط بنفس الـ IP
        return False
    vid = request.cookies.get("song_vid", "")
    if not re.match(r"^[0-9a-f]{32}$", vid):
        return False
    ck = hmac.new(app.secret_key.encode(), ("c:" + vid).encode(), hashlib.sha256).hexdigest()[:24]
    try:
        d.execute("INSERT INTO view_dedupe(link_id,k,day) VALUES(?,?,?)", (link["id"], "i:" + ik, day))
        d.execute("INSERT INTO view_dedupe(link_id,k,day) VALUES(?,?,?)", (link["id"], "c:" + ck, day))
    except sqlite3.IntegrityError:
        d.rollback()
        return False
    per_owner = d.execute("SELECT n FROM ip_daily WHERE k=? AND day=? AND owner_id=?", (ik, day, owner["id"])).fetchone()
    total = d.execute("SELECT COALESCE(SUM(n),0) FROM ip_daily WHERE k=? AND day=?", (ik, day)).fetchone()[0]
    if (per_owner and per_owner["n"] >= setting_int("owner_ip_cap", 10)) or total >= setting_int("ip_daily_cap", 40):
        d.rollback()
        return False
    micro = micro_per_view()
    d.execute("INSERT INTO ip_daily(k,day,owner_id,n) VALUES(?,?,?,1) ON CONFLICT(k,day,owner_id) DO UPDATE SET n=n+1",
              (ik, day, owner["id"]))
    d.execute("INSERT INTO earnings(user_id,day,micro,views) VALUES(?,?,?,1) "
              "ON CONFLICT(user_id,day) DO UPDATE SET micro=micro+excluded.micro, views=views+1",
              (owner["id"], day, micro))
    d.execute("UPDATE links SET valid_views=valid_views+1, earn_micro=earn_micro+? WHERE id=?", (micro, link["id"]))
    d.execute("INSERT INTO events(link_id,kind,ts,ip) VALUES(?,?,?,?)", (link["id"], "valid", now, ik))
    d.commit()
    recent = d.execute("SELECT COUNT(*) FROM events WHERE link_id=? AND kind='valid' AND ts>?",
                       (link["id"], now - 3600)).fetchone()[0]
    if recent > setting_int("velocity_limit", 300):  # سرعة غير طبيعية: نجمّد أرباح الرابط للمراجعة
        d.execute("UPDATE links SET earn_off=1 WHERE id=?", (link["id"],))
        d.commit()
        sec_log(f"vel:{link['id']}", "🚨 سرعة مشاهدات غير طبيعية (اتجمّدت أرباح الرابط)",
                {"الرابط": f"{request.host_url}l/{link['slug']}", "مشاهدات/ساعة": recent}) 
    return True


@app.route("/l/<slug>/view", methods=["POST"])
def locker_view(slug):
    """بيوصل هنا الـ JS بعد ما الزائر يقعد وقت ويتفاعل. الرد دايماً نفسه (ما نكشفش اتحسبت ولا لأ)."""
    ip = request.remote_addr or "0"
    if rate_limited("vw:" + ip, 30, 60):
        abort(429)
    link = active_link(slug)
    ok = jsonify(ok=True)
    try:
        data, ts = VT.loads(request.headers.get("X-VT", ""), max_age=1800, return_timestamp=True)
    except Exception:  # noqa
        return ok
    if data.get("l") != link["id"] or data.get("n") != session.get("vn") or time.time() - ts.timestamp() < 5:
        return ok
    ua = request.headers.get("User-Agent", "")
    if not ua or BOT_RE.search(ua):
        return ok
    count_valid_view(link)
    return ok


@app.route("/l/<slug>/unlock", methods=["POST"])
def locker_unlock(slug):
    if rate_limited("ul:" + (request.remote_addr or "0"), 20, 60):
        abort(429)
    link = active_link(slug)
    total = len(json.loads(link["actions"]))
    prog, _ = prog_for(slug)
    already = link["id"] in unlocked_ids()
    if not already and len(set(prog["d"])) < total:
        abort(403)
    if not prog["u"] and not already:
        prog["u"] = 1
        session.modified = True
        record(link["id"], "unlock")
    return with_unlocked(jsonify(url=link["dest_url"]), link["id"])


# ---------------------------------------------------------------- الدخول بديسكورد
def start_login(user_row):
    session.clear()
    session["uid"] = user_row["id"]
    session["csrf"] = secrets.token_urlsafe(32)
    session["ua"] = ua_hash()
    session.permanent = True
    try:
        db().execute("UPDATE users SET ipkey=? WHERE id=?", (ip_key(request.remote_addr or "0"), user_row["id"]))
        db().commit()
    except Exception:  # noqa
        pass
    if user_row["role"] in STAFF:  # الإدارة بتدخل لوحتها تلقائي بعد دخول ديسكورد
        session["adm"] = True
        session["t"] = int(time.time())


@app.route("/login")
def user_login():
    if g.user:
        return redirect(url_for("a_dashboard" if is_admin_session() else "dashboard"))
    return render_template("login.html", invite=get_setting("discord_invite", ""))


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    return redirect(url_for("home"))


def redirect_uri():
    return os.environ.get("SONG_DISCORD_REDIRECT") or url_for("discord_cb", _external=True)


@app.route("/auth/discord")
def discord_login():
    if not (DISCORD_ID and DISCORD_SECRET):
        abort(404)
    state = secrets.token_urlsafe(24)
    session["os"] = state
    q = urlencode(dict(client_id=DISCORD_ID, redirect_uri=redirect_uri(), response_type="code",
                       scope="identify", state=state, prompt="none"))
    return redirect("https://discord.com/oauth2/authorize?" + q)


def create_account(did, name, avatar, role="user"):
    d = db()
    cur = d.execute("INSERT INTO users(username,dname,role,discord_id,avatar,created) VALUES(?,?,?,?,?,?)",
                    (unique_username(name), (name or "user")[:40], role, did, avatar, int(time.time())))
    d.commit()
    row = d.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
    log_discord("🆕 حساب جديد", {}, 0x57F287, actor=row)
    return row


@app.route("/auth/discord/callback")
def discord_cb():
    if not (DISCORD_ID and DISCORD_SECRET):
        abort(404)
    state = session.pop("os", "")
    got = request.args.get("state", "")
    code = request.args.get("code", "")
    if not state or not code or not hmac.compare_digest(state, got):
        flash("oauth_error", "err")
        return redirect(url_for("user_login"))
    try:
        tok = http_json("https://discord.com/api/oauth2/token", data=dict(
            client_id=DISCORD_ID, client_secret=DISCORD_SECRET, grant_type="authorization_code",
            code=code, redirect_uri=redirect_uri()))
        me = http_json("https://discord.com/api/users/@me",
                       headers={"Authorization": "Bearer " + str(tok["access_token"])})
        did = str(me["id"])
        if not DID_RE.match(did):
            raise ValueError("bad id")
    except Exception:  # noqa
        flash("oauth_error", "err")
        return redirect(url_for("user_login"))
    name = str(me.get("global_name") or me.get("username") or "user")[:40]
    av = str(me.get("avatar") or "")
    avatar = (f"https://cdn.discordapp.com/avatars/{did}/{av}.png?size=128"
              if re.match(r"^[a-zA-Z0-9_]{1,40}$", av) else None)
    d = db()
    if d.execute("SELECT 1 FROM banned_discord WHERE discord_id=?", (did,)).fetchone():
        flash("banned", "err")
        return redirect(url_for("user_login"))
    row = d.execute("SELECT * FROM users WHERE discord_id=?", (did,)).fetchone()
    if not row and OWNER_DISCORD_ID and did == OWNER_DISCORD_ID:  # ربط حساب الأونر الأساسي
        row = d.execute("SELECT * FROM users WHERE role='owner' AND discord_id IS NULL ORDER BY id").fetchone()
        if row:
            d.execute("UPDATE users SET discord_id=? WHERE id=?", (did, row["id"]))
        else:
            row = create_account(did, name, avatar, "owner")
    if row:
        if not row["active"]:
            flash("banned", "err")
            return redirect(url_for("user_login"))
        d.execute("UPDATE users SET avatar=?, dname=? WHERE id=?", (avatar, name, row["id"]))
        d.commit()
        row = d.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
        start_login(row)
        if row["role"] in STAFF:
            log_discord("🛡️ دخول إدارة", {}, 0xFEE75C, actor=row)
        return redirect(url_for("a_dashboard" if row["role"] in STAFF else "dashboard"))
    # حساب جديد
    if BOT_TOKEN:  # كود تأكيد على الخاص
        if rate_limited("dm:" + (request.remote_addr or "0"), 6, 3600):
            sec_log("dm:" + (request.remote_addr or "0"), "⚠️ طلبات كتير لحسابات جديدة", {"IP": request.remote_addr})
            abort(429)
        old = d.execute("SELECT created FROM pending_discord WHERE discord_id=?", (did,)).fetchone()
        if not (old and time.time() - old["created"] < 60):
            if not send_new_code(did, name, avatar):
                flash("dm_failed", "err")
                return redirect(url_for("user_login"))
        session.clear()
        session["pending_did"] = did
        session["csrf"] = secrets.token_urlsafe(32)
        return redirect(url_for("verify"))
    start_login(create_account(did, name, avatar))
    return redirect(url_for("dashboard"))


def send_new_code(did, name, avatar):
    code = f"{secrets.randbelow(10 ** 6):06d}"
    site = get_setting("site_name", "SONG")
    if not send_dm(did, tr("dm_code_msg").format(site=site, code=code)):
        return False
    d = db()
    d.execute("INSERT OR REPLACE INTO pending_discord(discord_id,name,avatar,code_hash,expires,attempts,created) "
              "VALUES(?,?,?,?,?,0,?)", (did, name, avatar, code_hash(did, code),
                                        int(time.time()) + 600, int(time.time())))
    d.commit()
    return True


@app.route("/verify", methods=["GET", "POST"])
def verify():
    did = session.get("pending_did")
    if not did:
        return redirect(url_for("user_login"))
    d = db()
    if request.method == "POST":
        if rate_limited("vf:" + (request.remote_addr or "0"), 20, 600):
            abort(429)
        row = d.execute("SELECT * FROM pending_discord WHERE discord_id=?", (did,)).fetchone()
        code = re.sub(r"\D", "", request.form.get("code", ""))[:6]
        if not row or row["expires"] < time.time() or row["attempts"] >= 5:
            d.execute("DELETE FROM pending_discord WHERE discord_id=?", (did,))
            d.commit()
            session.pop("pending_did", None)
            flash("code_expired", "err")
            return redirect(url_for("user_login"))
        if not hmac.compare_digest(row["code_hash"], code_hash(did, code)):
            d.execute("UPDATE pending_discord SET attempts=attempts+1 WHERE discord_id=?", (did,))
            d.commit()
            flash("code_bad", "err")
        else:
            if d.execute("SELECT 1 FROM banned_discord WHERE discord_id=?", (did,)).fetchone():
                abort(403)
            if d.execute("SELECT 1 FROM users WHERE discord_id=?", (did,)).fetchone():
                abort(400)
            d.execute("DELETE FROM pending_discord WHERE discord_id=?", (did,))
            d.commit()
            user_row = create_account(did, row["name"], row["avatar"])
            start_login(user_row)
            return redirect(url_for("dashboard"))
    return render_template("verify.html")


@app.route("/verify/resend", methods=["POST"])
def verify_resend():
    did = session.get("pending_did")
    row = db().execute("SELECT * FROM pending_discord WHERE discord_id=?", (did,)).fetchone() if did else None
    if not row:
        return redirect(url_for("user_login"))
    if time.time() - row["created"] < 60 or rate_limited("rs:" + (request.remote_addr or "0"), 5, 3600):
        flash("code_wait", "err")
    elif send_new_code(did, row["name"], row["avatar"]):
        flash("code_sent", "ok")
    else:
        flash("dm_failed", "err")
    return redirect(url_for("verify"))


# ---------------------------------------------------------------- دخول الطوارئ بالباسورد (مسار سري)
@app.route(f"{ADMIN}/login", methods=["GET", "POST"])
def admin_login():
    ip = request.remote_addr or "0"
    if ADMIN_IPS and ip not in ADMIN_IPS:  # لو حددت IPs مسموحة، غيرهم يشوف 404
        abort(404)
    if is_admin_session():
        return redirect(url_for("a_dashboard"))
    if request.method == "POST":
        ident = request.form.get("ident", "").strip().lower()[:60]
        pw = request.form.get("password", "")[:200]
        d = db()
        now = int(time.time())
        if d.execute("SELECT COUNT(*) c FROM login_attempts WHERE ok=0 AND ts>? AND ip=?",
                     (now - 3600, ip)).fetchone()["c"] >= 10:  # 10 محاولات فاشلة في ساعة = حظر تلقائي 24 ساعة
            d.execute("INSERT OR REPLACE INTO bans(ip,reason,ts) VALUES(?,?,?)", (ip, "auto", now))
            d.commit()
            sec_log("autoban:" + ip, "🚨 حظر تلقائي لـ IP (محاولات دخول طوارئ فاشلة)", {"IP": ip})
            abort(403)
        since = now - 900
        by_ip = d.execute("SELECT COUNT(*) c FROM login_attempts WHERE ok=0 AND ts>? AND ip=?",
                          (since, ip)).fetchone()["c"]
        by_id = d.execute("SELECT COUNT(*) c FROM login_attempts WHERE ok=0 AND ts>? AND username=?",
                          (since, ident)).fetchone()["c"]
        if by_ip >= 5 or by_id >= 15:
            sec_log("lock:" + ip, "🔒 قفل دخول الطوارئ بعد محاولات فاشلة", {"IP": ip, "الحساب": ident[:30]})
            flash("locked", "err")
            return render_template("admin_login.html"), 429
        u = d.execute("SELECT * FROM users WHERE username=? AND active=1 AND role IN ('owner','admin') "
                      "AND pw_hash!=''", (ident,)).fetchone()
        ok = check_password_hash(u["pw_hash"] if u else DUMMY_HASH, pw) and bool(u)
        d.execute("INSERT INTO login_attempts(ip,username,ok,ts) VALUES(?,?,?,?)", (ip, ident, int(ok), now))
        d.commit()
        if ok:
            start_login(u)
            g.user = u
            audit("admin_login_password")
            d.commit()
            log_discord("🔑 دخول طوارئ بالباسورد", {"IP": ip}, 0xED4245, actor=u)
            return redirect(url_for("a_dashboard"))
        flash("invalid_login", "err")
    return render_template("admin_login.html")


# ---------------------------------------------------------------- إحصائيات
def stats_block(owner_id=None):
    d = db()
    sc, sp = ("", ()) if owner_id is None else (" AND l.owner_id=?", (owner_id,))
    tot = d.execute(f"SELECT COUNT(*) n, COALESCE(SUM(views),0) v, COALESCE(SUM(unlocks),0) u "
                    f"FROM links l WHERE 1=1{sc}", sp).fetchone()
    now = int(time.time())
    days = [time.strftime("%Y-%m-%d", time.gmtime(now - i * 86400)) for i in range(13, -1, -1)]
    rows = d.execute(f"SELECT date(e.ts,'unixepoch') d, e.kind k, COUNT(*) c FROM events e "
                     f"JOIN links l ON l.id=e.link_id WHERE e.ts>=?{sc} GROUP BY d,k",
                     (now - 14 * 86400,) + sp).fetchall()
    cnt = {(r["d"], r["k"]): r["c"] for r in rows}
    chart = dict(labels=[x[5:] for x in days],
                 views=[cnt.get((x, "view"), 0) for x in days],
                 unlocks=[cnt.get((x, "unlock"), 0) for x in days])
    top = d.execute(f"SELECT l.* FROM links l WHERE 1=1{sc} ORDER BY views DESC LIMIT 5", sp).fetchall()
    stats = dict(links=tot["n"], views=tot["v"], unlocks=tot["u"],
                 conv=round(tot["u"] * 100 / tot["v"]) if tot["v"] else 0)
    return stats, chart, top


# ---------------------------------------------------------------- لوحة المستخدم /app
@app.route("/app")
@login_required
def dashboard():
    stats, chart, top = stats_block(g.user["id"])
    return render_template("dashboard.html", stats=stats, chart=chart, top=top, bal=balances(g.user["id"]))


def parse_link_form():
    f = request.form
    title = f.get("title", "").strip()[:80]
    dest = clean_url(f.get("dest_url"))
    if not title or not dest:
        return None, "msg_invalid"
    if blocked_dest(dest):
        return None, "dest_blocked"
    try:
        raw = json.loads(f.get("actions", "[]"))
    except ValueError:
        return None, "msg_invalid"
    if not isinstance(raw, list) or not 1 <= len(raw) <= 8:
        return None, "msg_invalid"
    actions = []
    for a in raw:
        typ = a.get("type") if isinstance(a, dict) else None
        if typ not in ACTIONS:
            return None, "msg_invalid"
        hosts = ACTIONS[typ][0]
        if hosts == "ad":
            try:
                adid = int(a.get("ad") or 0)
            except (TypeError, ValueError):
                adid = 0
            if adid and not db().execute("SELECT 1 FROM ads WHERE id=? AND active=1", (adid,)).fetchone():
                return None, "msg_invalid"
            actions.append({"type": typ, "ad": adid})
            continue
        url = (a.get("url") or "").strip()
        if not url and typ == "discord":
            actions.append({"type": typ, "url": ""})
            continue
        url = clean_url(url, hosts)
        if not url:
            return None, "msg_invalid"
        if typ == "visit" and blocked_dest(url):
            return None, "dest_blocked"
        actions.append({"type": typ, "url": url})
    return dict(title=title, dest=dest,
                actions=json.dumps(actions, ensure_ascii=False), n=len(actions)), None


def form_actions(link):
    if request.method == "POST":
        try:
            raw = json.loads(request.form.get("actions", "[]"))
            ok = [a for a in raw if isinstance(a, dict) and a.get("type") in ACTIONS][:8]
            if ok:
                return [{"type": a["type"], "url": str(a.get("url") or "")[:2000],
                         "ad": a.get("ad") if isinstance(a.get("ad"), int) else 0} for a in ok]
        except ValueError:
            pass
    return json.loads(link["actions"]) if link else [{"type": "yt_subscribe", "url": ""}]


PH = {"yt_subscribe": "ph_channel", "yt_bell": "ph_channel", "yt_bell_only": "ph_channel", "yt_like": "ph_video",
      "yt_watch": "ph_video", "yt_comment": "ph_video", "yt_like_comment": "ph_video", "tt_follow": "ph_tt_profile",
      "tt_like": "ph_tt_video", "tt_watch": "ph_tt_video", "discord": "ph_invite", "discord_bot": "ph_bot",
      "visit": "ph_url"}


def link_ui():
    """بيانات واجهة الأزرار (يوتيوب/تيك توك/ديسكورد) اللي الـ JS بيرسمها."""
    ads = [[r["id"], r["label"] or f"#{r['id']}"] for r in db().execute("SELECT id,label FROM ads WHERE active=1")]
    groups = [{"id": gid, "label": tr("grp_" + gid),
               "types": [{"type": t, "label": tr("p_" + t), "cls": ACTIONS[t][2],
                          "ph": tr(PH[t]) if t in PH else ""} for t in types]} for gid, types in GROUPS]
    strings = {k: tr(k) for k in ("f_remove", "random_ad", "move_up", "move_down", "ad_after_hint", "pick_ad")}
    return dict(groups=groups, ads=ads, strings=strings)


def own_link(link_id):
    row = db().execute("SELECT * FROM links WHERE id=? AND owner_id=?", (link_id, g.user["id"])).fetchone()
    if not row:
        abort(404)
    return row


def handle_link_post(existing):
    d = db()
    _, plan = eff_plan(g.user)
    if not existing and d.execute("SELECT COUNT(*) c FROM links WHERE owner_id=?",
                                  (g.user["id"],)).fetchone()["c"] >= plan["links"]:
        flash("plan_links", "err")
        return False
    data, error = parse_link_form()
    if error:
        flash(error, "err")
        return False
    if data["n"] > plan["steps"]:
        flash("plan_steps", "err")
        return False
    old_bg = existing["bg"] if existing else None
    new_slug = None
    new_file = None
    up = request.files.get("bg")
    if up and up.filename:
        if not plan["bg"]:
            flash("plan_bg", "err")
            return False
        new_file, err_key = save_upload(up)
        if err_key:
            flash(err_key, "err")
            return False
    remove = request.form.get("remove_bg") == "1"
    final_bg = new_file or (None if remove else old_bg)
    try:
        if existing:
            d.execute("UPDATE links SET title=?,dest_url=?,bg=?,actions=? WHERE id=?",
                      (data["title"], data["dest"], final_bg, data["actions"], existing["id"]))
        else:
            slug = make_slug()
            while d.execute("SELECT 1 FROM links WHERE slug=?", (slug,)).fetchone():
                slug = make_slug()
            d.execute("INSERT INTO links(slug,title,dest_url,bg,actions,owner_id,created) VALUES(?,?,?,?,?,?,?)",
                      (slug, data["title"], data["dest"], final_bg, data["actions"],
                       g.user["id"], int(time.time())))
            new_slug = slug
        d.commit()
    except sqlite3.IntegrityError:
        delete_upload(new_file)
        flash("msg_invalid", "err")
        return False
    if old_bg and old_bg != final_bg:
        delete_upload(old_bg)
    if new_slug:
        log_discord("🔗 رابط جديد", {"العنوان": data["title"], "الرابط": f"{request.host_url}l/{new_slug}",
                                      "الخطوات": data["n"], "الوجهة": f"`{data['dest'][:150]}`"},
                    0x57F287, actor=g.user)
    return True


@app.route("/app/links")
@login_required
def links():
    q = request.args.get("q", "").strip()[:50]
    sql = "SELECT * FROM links WHERE owner_id=?"
    params = (g.user["id"],)
    if q:
        sql += " AND (title LIKE ? OR slug LIKE ?)"
        params += (f"%{q}%", f"%{q}%")
    rows = db().execute(sql + " ORDER BY id DESC", params).fetchall()
    return render_template("links.html", rows=rows, q=q)


@app.route("/app/links/new", methods=["GET", "POST"])
@login_required
def link_new():
    if request.method == "POST" and handle_link_post(None):
        flash("msg_created", "ok")
        return redirect(url_for("links"))
    return render_template("link_form.html", link=None, f=request.form if request.method == "POST" else None,
                           actions=form_actions(None), ui=link_ui())


@app.route("/app/links/<int:link_id>/edit", methods=["GET", "POST"])
@login_required
def link_edit(link_id):
    link = own_link(link_id)
    if request.method == "POST" and handle_link_post(link):
        flash("msg_updated", "ok")
        return redirect(url_for("links"))
    return render_template("link_form.html", link=link, f=request.form if request.method == "POST" else None,
                           actions=form_actions(link), ui=link_ui())


@app.route("/app/links/<int:link_id>/toggle", methods=["POST"])
@login_required
def link_toggle(link_id):
    own_link(link_id)
    db().execute("UPDATE links SET active=1-active WHERE id=?", (link_id,))
    db().commit()
    return redirect(url_for("links"))


@app.route("/app/links/<int:link_id>/delete", methods=["POST"])
@login_required
def link_delete(link_id):
    link = own_link(link_id)
    db().execute("DELETE FROM links WHERE id=?", (link_id,))
    db().commit()
    delete_upload(link["bg"])
    flash("msg_deleted", "ok")
    return redirect(url_for("links"))


def csv_safe(v):
    v = str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v


@app.route("/app/export.csv")
@login_required
def export_csv():
    rows = db().execute("SELECT * FROM links WHERE owner_id=? ORDER BY id", (g.user["id"],)).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["title", "slug", "views", "unlocks", "created"])
    for r in rows:
        w.writerow([csv_safe(r["title"]), r["slug"], r["views"], r["unlocks"], fmt_date(r["created"])])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=song-links.csv"})


@app.route("/app/profile")
@login_required
def profile():
    return render_template("profile.html", until=g.user["plan_until"] or 0)


# ---------------------------------------------------------------- الأرباح والسحب
BINANCE_RE = re.compile(r"^([0-9]{6,12}|T[1-9A-HJ-NP-Za-km-z]{33}|0x[a-fA-F0-9]{40})$")


def balances(uid):
    """الرصيد: إجمالي، معلّق (فترة مراجعة)، متاح للسحب، مدفوع، وتحت المراجعة."""
    d = db()
    hold = min(30, max(0, setting_int("hold_days", 3)))
    cutoff = time.strftime("%Y-%m-%d", time.gmtime(time.time() - hold * 86400))
    r = d.execute("SELECT COALESCE(SUM(micro),0) t, COALESCE(SUM(views),0) v, "
                  "COALESCE(SUM(CASE WHEN day<=? THEN micro ELSE 0 END),0) a FROM earnings WHERE user_id=?",
                  (cutoff, uid)).fetchone()
    adj = d.execute("SELECT COALESCE(adjust,0) FROM users WHERE id=?", (uid,)).fetchone()[0]
    st = {x["status"]: x["s"] for x in d.execute(
        "SELECT status, COALESCE(SUM(amount_micro),0) s FROM payouts WHERE user_id=? GROUP BY status", (uid,))}
    paid, review = st.get("paid", 0), st.get("pending", 0)
    return dict(views=r["v"], total=r["t"] + adj, held=r["t"] - r["a"],
                available=max(0, r["a"] + adj - paid - review), paid=paid, review=review)


def usd_egp_rate():
    try:
        return float(get_setting("usd_egp", "50")) or 50.0
    except ValueError:
        return 50.0


@app.route("/app/earnings")
@login_required
def earnings():
    d = db()
    rows = d.execute("SELECT * FROM links WHERE owner_id=? ORDER BY earn_micro DESC", (g.user["id"],)).fetchall()
    po = d.execute("SELECT * FROM payouts WHERE user_id=? ORDER BY id DESC LIMIT 20", (g.user["id"],)).fetchall()
    cfg = dict(rate=float(get_setting("rate_per_1000", "2")), minp=float(get_setting("min_payout", "5")),
               egp=usd_egp_rate(), hold=setting_int("hold_days", 3), sla=eff_plan(g.user)[1]["payout_h"])
    return render_template("earnings.html", bal=balances(g.user["id"]), rows=rows, po=po, cfg=cfg,
                           pending=any(x["status"] == "pending" for x in po))


@app.route("/app/earnings/payout", methods=["POST"])
@login_required
def payout_request():
    f = request.form
    method = f.get("method", "")
    account = re.sub(r"\s", "", f.get("account", ""))
    if rate_limited("po:" + str(g.user["id"]), 40, 86400):  # حماية من التخمين، مش بتحسب الطلبات الفعلية
        abort(429)
    ok = (method == "vodafone" and re.match(r"^01[0-9]{9}$", account)) or (method == "binance" and BINANCE_RE.match(account))
    try:
        amount = round(float(f.get("amount", "")), 2)
    except ValueError:
        amount = 0.0
    minp = float(get_setting("min_payout", "5"))
    if not ok or not math.isfinite(amount) or amount < minp or amount > 100000:
        flash("payout_bad", "err")
        return redirect(url_for("earnings"))
    d = db()
    if not d.in_transaction:
        d.execute("BEGIN IMMEDIATE")  # بيمنع سحبين في نفس اللحظة (سباق)
    micro = int(round(amount * 1_000_000))
    if d.execute("SELECT 1 FROM payouts WHERE user_id=? AND status='pending'", (g.user["id"],)).fetchone():
        d.rollback()
        flash("payout_pending", "err")
        return redirect(url_for("earnings"))
    now = int(time.time())
    if d.execute("SELECT COUNT(*) FROM payouts WHERE user_id=? AND created>?", (g.user["id"], now - 86400)).fetchone()[0] >= 3:
        d.rollback()
        flash("payout_limit", "err")  # 3 طلبات فعلية كحد أقصى في اليوم
        return redirect(url_for("earnings"))
    if micro > balances(g.user["id"])["available"]:
        d.rollback()
        flash("payout_low", "err")
        return redirect(url_for("earnings"))
    sla = eff_plan(g.user)[1]["payout_h"]
    rate = usd_egp_rate() if method == "vodafone" else None
    egp = round(amount * rate, 2) if rate else None
    d.execute("INSERT INTO payouts(user_id,method,account,amount_micro,egp,rate,created,due) VALUES(?,?,?,?,?,?,?,?)",
              (g.user["id"], method, enc(account), micro, egp, rate, now, now + sla * 3600))
    d.commit()
    log_discord("💸 طلب سحب أرباح", {"الطريقة": "فودافون كاش" if method == "vodafone" else "بينانس",
                                       "المبلغ": f"${amount:.2f}" + (f" (~{egp} ج)" if egp else ""),
                                       "الاستلام خلال": f"{sla} ساعة"}, 0xFEE75C, actor=g.user)
    flash("payout_sent", "ok")
    return redirect(url_for("earnings"))


# ---------------------------------------------------------------- الباقات والدفع والهدايا
@app.route("/app/plans")
@login_required
def plans():
    d = db()
    pay = d.execute("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 10", (g.user["id"],)).fetchall()
    prices = {k: plan_price(k) for k in ("medium", "high")}
    return render_template("plans.html", plans=PLANS, prices=prices, payments=pay,
                           until=g.user["plan_until"] or 0,
                           pending=any(x["status"] == "pending" for x in pay))


def pay_config():
    return dict(number=get_setting("vodafone_number", ""), bpid=get_setting("binance_pay_id", ""),
                baddr=get_setting("binance_address", ""), bnet=get_setting("binance_network", "TRC20"))


def plan_usd(plan):
    try:
        rate = float(get_setting("usd_egp", "50")) or 50
    except ValueError:
        rate = 50
    return round(plan_price(plan) / rate, 2)


@app.route("/app/plans/<plan>/pay", methods=["GET", "POST"])
@login_required
def pay(plan):
    if plan not in ("medium", "high"):
        abort(404)
    d = db()
    cfg = pay_config()
    if d.execute("SELECT 1 FROM payments WHERE user_id=? AND status='pending'", (g.user["id"],)).fetchone():
        flash("pay_pending", "err")
        return redirect(url_for("plans"))
    if request.method == "POST":
        method = request.form.get("method", "")
        up = request.files.get("proof")
        err_key, txid, ref = None, None, "-"
        if method == "vodafone":
            ref = re.sub(r"\s", "", request.form.get("phone", ""))
            if not cfg["number"]:
                err_key = "pay_unavailable"
            elif not re.match(r"^01[0-9]{9}$", ref):
                err_key = "pay_phone_bad"
        elif method == "binance":
            txid = re.sub(r"\s", "", request.form.get("txid", ""))
            ref = re.sub(r"\s", "", request.form.get("binance_uid", ""))[:40] or "-"
            if not (cfg["bpid"] or cfg["baddr"]):
                err_key = "pay_unavailable"
            elif not re.match(r"^[A-Za-z0-9]{8,100}$", txid):
                err_key = "txid_bad"
            elif ref != "-" and not re.match(r"^[A-Za-z0-9_.@-]{3,40}$", ref):
                err_key = "msg_invalid"
        else:
            err_key = "msg_invalid"
        if not err_key and (not up or not up.filename):
            err_key = "img_bad"
        if not err_key and rate_limited("pay:" + str(g.user["id"]), 5, 3600):
            abort(429)
        if not err_key:
            name, err_key = save_upload(up, PROOFS)
            if not err_key:
                with open(os.path.join(PROOFS, name), "rb") as fh:
                    phash = hashlib.sha256(fh.read()).hexdigest()
                if d.execute("SELECT 1 FROM payments WHERE proof_hash=?", (phash,)).fetchone():
                    delete_upload(name, PROOFS)  # نفس الصورة اتستخدمت قبل كده (مستخدم تاني أو نفس الشخص)
                    err_key = "proof_dup"
                else:
                    try:
                        cur = d.execute("INSERT INTO payments(user_id,plan,amount,phone,proof,created,method,txid,proof_hash) "
                                        "VALUES(?,?,?,?,?,?,?,?,?)",
                                        (g.user["id"], plan, plan_price(plan), enc(ref), name, int(time.time()),
                                         method, txid, phash))
                        pid_new = cur.lastrowid
                        d.commit()
                    except sqlite3.IntegrityError:  # TXID اتستخدم قبل كده
                        d.rollback()
                        delete_upload(name, PROOFS)
                        err_key = "txid_used"
        if err_key:
            flash(err_key, "err")
        else:
            amt = f"{plan_price(plan)} ج" + (f" (~{plan_usd(plan)} USDT)" if method == "binance" else "")
            log_discord("💳 طلب دفع جديد", {"الباقة": PLAN_AR[plan], "المبلغ": amt,
                                              "الطريقة": "فودافون كاش" if method == "vodafone" else "بينانس"},
                        0xFEE75C, actor=g.user)
            if BOT_TOKEN and PAYMENTS_CHANNEL:  # يتبعت لروم الإدارة عشان يتقبل بالريأكشن
                threading.Thread(target=post_payment_message, args=(pid_new,), daemon=True).start()
            flash("pay_sent", "ok")
            return redirect(url_for("plans"))
    return render_template("pay.html", plan=plan, amount=plan_price(plan), usd=plan_usd(plan), cfg=cfg)


@app.route("/proof/<name>")
@login_required
def proof(name):
    if not UPLOAD_RE.match(name):
        abort(404)
    row = db().execute("SELECT user_id FROM payments WHERE proof=?", (name,)).fetchone()
    if not row or not ((is_admin_session() and has_perm("payments")) or row["user_id"] == g.user["id"]):
        abort(404)
    resp = send_from_directory(PROOFS, name, mimetype=MIME[name.rsplit(".", 1)[1]], max_age=0)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@app.route("/app/redeem", methods=["POST"])
@login_required
def redeem():
    if rate_limited("rd:u" + str(g.user["id"]), 8, 3600) or rate_limited("rd:" + (request.remote_addr or "0"), 15, 3600):
        abort(429)
    d = db()
    code = re.sub(r"\s", "", request.form.get("code", "")).upper()[:30]
    row = d.execute("SELECT * FROM gift_codes WHERE code=? AND active=1", (code,)).fetchone() if CODE_RE.match(code) else None
    if not row or row["uses"] >= row["max_uses"]:
        flash("gift_bad", "err")
    elif d.execute("SELECT 1 FROM gift_redeems WHERE code_id=? AND user_id=?", (row["id"], g.user["id"])).fetchone():
        flash("gift_used_by_you", "err")
    elif eff_plan(g.user)[1]["rank"] > PLANS[row["plan"]]["rank"]:
        flash("gift_lower", "err")
    else:
        cur = d.execute("UPDATE gift_codes SET uses=uses+1 WHERE id=? AND active=1 AND uses<max_uses", (row["id"],))
        if not cur.rowcount:
            flash("gift_bad", "err")
        else:
            d.execute("INSERT INTO gift_redeems(code_id,user_id,ts) VALUES(?,?,?)",
                      (row["id"], g.user["id"], int(time.time())))
            apply_plan(g.user["id"], row["plan"], row["days"])
            d.commit()
            log_discord("🎁 استرداد كود هدية", {"الباقة": PLAN_AR[row["plan"]], "المدة": f"{row['days']} يوم",
                                                 "الكود": f"`…{code[-4:]}`"}, 0xEB459E,
                        actor=d.execute("SELECT * FROM users WHERE id=?", (g.user["id"],)).fetchone())
            flash("gift_ok", "ok")
    d.commit()
    return redirect(url_for("plans"))


# ---------------------------------------------------------------- لوحة الإدارة
@app.route(ADMIN)
@admin_required
def a_dashboard():
    d = db()
    stats, chart, top = stats_block(None)
    stats["users"] = d.execute("SELECT COUNT(*) c FROM users WHERE role='user'").fetchone()["c"]
    stats["visitors"] = int(get_setting("site_visits", "0"))
    stats["valid"] = d.execute("SELECT COALESCE(SUM(valid_views),0) FROM links").fetchone()[0]
    pp = d.execute("SELECT COUNT(*), COALESCE(SUM(amount_micro),0) FROM payouts WHERE status='pending'").fetchone()
    stats["po_n"], stats["po_sum"] = pp[0], pp[1]
    if g.user["role"] == "owner":
        stats["admins"] = d.execute("SELECT COUNT(*) c FROM users WHERE role='admin'").fetchone()["c"]
        stats["failed"] = d.execute("SELECT COUNT(*) c FROM login_attempts WHERE ok=0 AND ts>?",
                                    (int(time.time()) - 86400,)).fetchone()["c"]
    return render_template("admin_dashboard.html", stats=stats, chart=chart, top=top)


@app.route(f"{ADMIN}/links")
@admin_required
def a_links():
    q = request.args.get("q", "").strip()[:50]
    sql = "SELECT l.*, u.username owner, u.dname FROM links l JOIN users u ON u.id=l.owner_id WHERE 1=1"
    params = ()
    if q:
        sql += " AND (l.title LIKE ? OR l.slug LIKE ? OR u.username LIKE ? OR u.dname LIKE ?)"
        params = (f"%{q}%",) * 4
    rows = db().execute(sql + " ORDER BY l.id DESC LIMIT 300", params).fetchall()
    return render_template("admin_links.html", rows=rows, q=q)


@app.route(f"{ADMIN}/links/<int:link_id>/<op>", methods=["POST"])
@admin_required
def a_link_op(link_id, op):
    link = db().execute("SELECT * FROM links WHERE id=?", (link_id,)).fetchone()
    if not link or op not in ("toggle", "delete", "earn"):
        abort(404)
    if op == "toggle":
        db().execute("UPDATE links SET active=1-active WHERE id=?", (link_id,))
    elif op == "earn":  # تجميد/تفعيل أرباح الرابط (للمراجعة)
        db().execute("UPDATE links SET earn_off=1-COALESCE(earn_off,0) WHERE id=?", (link_id,))
    else:
        db().execute("DELETE FROM links WHERE id=?", (link_id,))
        delete_upload(link["bg"])
    audit("link_" + op, link["slug"])
    db().commit()
    log_discord("🔗 إجراء على رابط", {"الإجراء": op, "الكود": link["slug"], "بواسطة": shown(g.user)}, 0xFEE75C)
    return redirect(request.referrer and urlparse(request.referrer).path or url_for("a_links"))


def primary_owner_id():
    row = db().execute("SELECT MIN(id) m FROM users WHERE role='owner'").fetchone()
    return row["m"]


def manageable(target):
    """الأونر يتحكم في الكل ماعدا نفسه والأونر الأساسي. الإداري في المستخدمين العاديين بس."""
    if not target or target["id"] == g.user["id"] or target["id"] == primary_owner_id():
        return False
    return g.user["role"] == "owner" or target["role"] == "user"


@app.route(f"{ADMIN}/accounts")
@admin_required
def a_accounts():
    d = db()
    q = request.args.get("q", "").strip()[:50]
    sql = "SELECT u.*, (SELECT COUNT(*) FROM links WHERE owner_id=u.id) n FROM users u WHERE 1=1"
    params = ()
    if q:
        sql += " AND (u.username LIKE ? OR u.dname LIKE ? OR u.discord_id LIKE ?)"
        params = (f"%{q}%",) * 3
    rows = d.execute(sql + " ORDER BY u.id DESC LIMIT 300", params).fetchall()
    banned = d.execute("SELECT * FROM banned_discord ORDER BY ts DESC LIMIT 200").fetchall()
    return render_template("accounts.html", rows=rows, q=q, banned=banned, primary=primary_owner_id(),
                           perms=PERMS)


@app.route(f"{ADMIN}/accounts/<int:uid>")
@admin_required
def a_account(uid):
    d = db()
    target = d.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not target:
        abort(404)
    tl = d.execute("SELECT * FROM links WHERE owner_id=? ORDER BY id DESC", (uid,)).fetchall()
    tp = d.execute("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall()
    pname, _ = eff_plan(target)
    return render_template("account.html", t_user=target, t_links=tl, t_pay=tp, t_plan=pname,
                           can_manage=manageable(target), perms=PERMS, primary=primary_owner_id(),
                           bal=balances(uid))


def ban_discord(did, name, reason=""):
    db().execute("INSERT OR REPLACE INTO banned_discord(discord_id,name,reason,ts) VALUES(?,?,?,?)",
                 (did, name, reason[:80], int(time.time())))


@app.route(f"{ADMIN}/accounts/<int:uid>/<op>", methods=["POST"])
@perm_required("bans")
def a_account_op(uid, op):
    d = db()
    target = d.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not manageable(target) or op not in ("toggle", "delete"):
        abort(404)
    tname = shown(target)
    if op == "toggle":
        d.execute("UPDATE users SET active=1-active WHERE id=?", (uid,))
        if target["discord_id"]:
            if target["active"]:  # كان شغال، يبقى اتحظر
                ban_discord(target["discord_id"], tname, request.form.get("reason", ""))
            else:
                d.execute("DELETE FROM banned_discord WHERE discord_id=?", (target["discord_id"],))
        action = "فك الحظر" if not target["active"] else "حظر"
    else:
        for r in d.execute("SELECT bg FROM links WHERE owner_id=?", (uid,)).fetchall():
            delete_upload(r["bg"])
        for r in d.execute("SELECT proof FROM payments WHERE user_id=?", (uid,)).fetchall():
            delete_upload(r["proof"], PROOFS)
        d.execute("DELETE FROM users WHERE id=?", (uid,))
        flash("msg_deleted", "ok")
        action = "حذف حساب"
    audit("account_" + op, tname)
    d.commit()
    log_discord("⚙️ إجراء على حساب", {"الإجراء": action, "الحساب": tname,
                                       "بواسطة": shown(g.user)}, 0xED4245)
    return redirect(url_for("a_accounts"))


@app.route(f"{ADMIN}/ban", methods=["POST"])
@perm_required("bans")
def a_ban_id():
    """حظر بالاسم أو بالـ Discord ID (حتى لو الشخص لسه ما سجّلش)."""
    d = db()
    ident = request.form.get("ident", "").strip()[:60]
    reason = request.form.get("reason", "").strip()[:80]
    target = None
    if DID_RE.match(ident):
        did = ident
        target = d.execute("SELECT * FROM users WHERE discord_id=?", (did,)).fetchone()
    else:
        target = d.execute("SELECT * FROM users WHERE lower(username)=lower(?) OR lower(dname)=lower(?) LIMIT 1",
                           (ident, ident)).fetchone()
        did = target["discord_id"] if target else None
    if not did or (target and not manageable(target)):
        flash("msg_invalid", "err")
        return redirect(url_for("a_accounts"))
    ban_discord(did, shown(target) if target else "-", reason)
    if target:
        d.execute("UPDATE users SET active=0 WHERE id=?", (target["id"],))
    audit("ban_id", did)
    d.commit()
    log_discord("🚫 حظر", {"الاسم": shown(target) if target else "-", "Discord ID": f"`{did}`",
                           "السبب": reason or "-", "بواسطة": shown(g.user)}, 0xED4245)
    return redirect(url_for("a_accounts"))


@app.route(f"{ADMIN}/unban", methods=["POST"])
@perm_required("bans")
def a_unban_id():
    did = request.form.get("did", "")
    if not DID_RE.match(did):
        abort(404)
    d = db()
    d.execute("DELETE FROM banned_discord WHERE discord_id=?", (did,))
    d.execute("UPDATE users SET active=1 WHERE discord_id=? AND role='user'", (did,))
    audit("unban_id", did)
    d.commit()
    log_discord("✅ فك حظر", {"Discord ID": f"`{did}`", "بواسطة": shown(g.user)}, 0x57F287)
    return redirect(url_for("a_accounts"))


@app.route(f"{ADMIN}/accounts/<int:uid>/role", methods=["POST"])
@owner_required
def a_account_role(uid):
    """الأونر بس: يخلّي حد مستخدم/إداري/أونر ويحدد صلاحيات الإداري."""
    d = db()
    target = d.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    role = request.form.get("role", "")
    if not manageable(target) or role not in ("user", "admin", "owner"):
        abort(404)
    if role != "user" and not target["discord_id"]:
        flash("msg_invalid", "err")  # لازم حساب ديسكورد عشان يدخل
        return redirect(url_for("a_account", uid=uid))
    perms = ",".join(p for p in PERMS if request.form.get("perm_" + p)) if role == "admin" else ""
    d.execute("UPDATE users SET role=?, perms=? WHERE id=?", (role, perms, uid))
    audit("role", f"{shown(target)} -> {role} [{perms}]")
    d.commit()
    log_discord("👑 تغيير صلاحيات", {"الحساب": shown(target), "النوع": role,
                                      "الصلاحيات": perms or "-", "بواسطة": shown(g.user)}, 0xFEE75C)
    flash("saved", "ok")
    return redirect(url_for("a_account", uid=uid))


@app.route(f"{ADMIN}/accounts/<int:uid>/grant", methods=["POST"])
@perm_required("payments")
def a_account_grant(uid):
    d = db()
    target = d.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    plan = request.form.get("plan", "")
    try:
        days = int(request.form.get("days", ""))
    except ValueError:
        days = 0
    if not target or plan not in ("medium", "high") or not 1 <= days <= 365:
        flash("msg_invalid", "err")
        return redirect(url_for("a_account", uid=uid))
    apply_plan(uid, plan, days)
    audit("grant_plan", f"{shown(target)} {plan} {days}d")
    d.commit()
    log_discord("🎁 منح باقة", {"الحساب": shown(target), "الباقة": plan, "المدة": f"{days} يوم",
                                "بواسطة": shown(g.user)}, 0xEB459E)
    flash("saved", "ok")
    return redirect(url_for("a_account", uid=uid))


# ---------------------------------------------------------------- المدفوعات
@app.route(f"{ADMIN}/payments")
@perm_required("payments")
def a_payments():
    rows = db().execute(
        "SELECT p.*, u.username, u.dname FROM payments p JOIN users u ON u.id=p.user_id "
        "ORDER BY (p.status='pending') DESC, p.id DESC LIMIT 200").fetchall()
    return render_template("admin_payments.html", rows=rows)


@app.route(f"{ADMIN}/payments/<int:pid>/<op>", methods=["POST"])
@perm_required("payments")
def a_payment_op(pid, op):
    if op not in ("approve", "reject") or not db().execute("SELECT 1 FROM payments WHERE id=?", (pid,)).fetchone():
        abort(404)
    process_payment(db(), pid, op, shown(g.user), request.form.get("note", "").strip(), request.remote_addr or "-")
    return redirect(url_for("a_payments"))


# ---------------------------------------------------------------- طلبات السحب (إدارة)
def process_payout(conn, pid, op, approver, note="", txref="", ip="-"):
    """تحويل/رفض طلب سحب. بيتنفذ مرة واحدة بس. بيرجع (طلب, مستخدم) أو None."""
    now = int(time.time())
    status = "paid" if op == "paid" else "rejected"
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    cur = conn.execute("UPDATE payouts SET status=?, note=?, txref=?, reviewed_by=?, reviewed_at=? "
                       "WHERE id=? AND status='pending'", (status, note[:120], txref[:100], approver, now, pid))
    if not cur.rowcount:
        conn.commit()
        return None
    po = conn.execute("SELECT * FROM payouts WHERE id=?", (pid,)).fetchone()
    audit_insert(conn, now, approver, "payout_" + op, f"#{pid} {po['method']} ${po['amount_micro'] / 1e6:.2f}", ip)
    conn.commit()
    user = conn.execute("SELECT * FROM users WHERE id=?", (po["user_id"],)).fetchone()
    log_discord("✅ تم تحويل أرباح" if op == "paid" else "❌ رفض طلب سحب",
                {"الطريقة": "فودافون كاش" if po["method"] == "vodafone" else "بينانس",
                 "المبلغ": f"${po['amount_micro'] / 1e6:.2f}", ("حوّلها" if op == "paid" else "رفضها"): approver},
                0x57F287 if op == "paid" else 0xED4245, actor=user)
    if BOT_TOKEN and user["discord_id"]:
        msg = (f"✅ تم تحويل أرباحك (${po['amount_micro'] / 1e6:.2f}) عن طريق "
               f"{'فودافون كاش' if po['method'] == 'vodafone' else 'بينانس'}." if op == "paid" else
               f"❌ اترفض طلب السحب (${po['amount_micro'] / 1e6:.2f}). الرصيد رجع لحسابك." + (f"\nالسبب: {note[:120]}" if note else ""))
        threading.Thread(target=send_dm, args=(user["discord_id"], msg), daemon=True).start()
    return po, user


@app.route(f"{ADMIN}/payouts")
@perm_required("payouts")
def a_payouts():
    rows = db().execute(
        "SELECT p.*, u.username, u.dname, u.discord_id, u.plan, u.plan_until FROM payouts p "
        "JOIN users u ON u.id=p.user_id ORDER BY (p.status='pending') DESC, "
        "CASE WHEN p.status='pending' THEN p.due END ASC, p.id DESC LIMIT 200").fetchall()
    return render_template("admin_payouts.html", rows=rows, now=int(time.time()))


@app.route(f"{ADMIN}/payouts/<int:pid>/<op>", methods=["POST"])
@perm_required("payouts")
def a_payout_op(pid, op):
    if op not in ("paid", "reject") or not db().execute("SELECT 1 FROM payouts WHERE id=?", (pid,)).fetchone():
        abort(404)
    process_payout(db(), pid, op, shown(g.user), request.form.get("note", "").strip(),
                   request.form.get("txref", "").strip(), request.remote_addr or "-")
    return redirect(url_for("a_payouts"))


@app.route(f"{ADMIN}/accounts/<int:uid>/adjust", methods=["POST"])
@perm_required("payouts")
def a_account_adjust(uid):
    """خصم/إضافة على رصيد أرباح مستخدم (مثلاً بعد اكتشاف تزوير) مع سبب إجباري."""
    d = db()
    target = d.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    try:
        amount = round(float(request.form.get("amount", "")), 2)
    except ValueError:
        amount = 0.0
    reason = request.form.get("reason", "").strip()[:80]
    if not target or not math.isfinite(amount) or amount == 0 or abs(amount) > 10000 or not reason:
        flash("msg_invalid", "err")
        return redirect(url_for("a_account", uid=uid))
    d.execute("UPDATE users SET adjust=COALESCE(adjust,0)+? WHERE id=?", (int(round(amount * 1_000_000)), uid))
    audit("earn_adjust", f"{shown(target)} {amount:+.2f}$ {reason}")
    d.commit()
    log_discord("💰 تعديل رصيد أرباح", {"المبلغ": f"{amount:+.2f}$", "السبب": reason, "بواسطة": shown(g.user)},
                0xFEE75C, actor=target)
    flash("saved", "ok")
    return redirect(url_for("a_account", uid=uid))


# ---------------------------------------------------------------- أكواد الهدايا
def new_gift_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "SONG-" + "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))


@app.route(f"{ADMIN}/gifts", methods=["GET", "POST"])
@perm_required("gifts")
def a_gifts():
    d = db()
    if request.method == "POST":
        f = request.form
        plan = f.get("plan", "")
        try:
            days, uses, count = int(f.get("days", "")), int(f.get("uses", "")), int(f.get("count", ""))
        except ValueError:
            days = uses = count = 0
        if plan not in ("medium", "high") or not 1 <= days <= 365 or not 1 <= uses <= 1000 or not 1 <= count <= 20:
            flash("msg_invalid", "err")
            return redirect(url_for("a_gifts"))
        codes = []
        for _ in range(count):
            code = new_gift_code()
            d.execute("INSERT INTO gift_codes(code,plan,days,max_uses,note,created_by,created) VALUES(?,?,?,?,?,?,?)",
                      (code, plan, days, uses, f.get("note", "").strip()[:60], shown(g.user), int(time.time())))
            codes.append(code)
        audit("gift_create", f"{count}x {plan} {days}d")
        d.commit()
        log_discord("🎟️ إنشاء أكواد هدايا", {"العدد": count, "الباقة": PLAN_AR[plan], "المدة": f"{days} يوم",
                                              "مرات الاستخدام": uses, "ملاحظة": f.get("note", "").strip()[:60] or "-"},
                    0xEB459E, actor=g.user)
        session["new_codes"] = codes
        return redirect(url_for("a_gifts"))
    new_codes = session.pop("new_codes", [])
    rows = d.execute("SELECT * FROM gift_codes ORDER BY id DESC LIMIT 200").fetchall()
    used = {}
    for r in d.execute("SELECT r.code_id, u.username, u.dname FROM gift_redeems r JOIN users u ON u.id=r.user_id").fetchall():
        used.setdefault(r["code_id"], []).append(r["dname"] or r["username"])
    return render_template("gifts.html", rows=rows, new_codes=new_codes, used=used)


@app.route(f"{ADMIN}/gifts/<int:gid>/<op>", methods=["POST"])
@perm_required("gifts")
def a_gift_op(gid, op):
    if op == "toggle":
        db().execute("UPDATE gift_codes SET active=1-active WHERE id=?", (gid,))
    elif op == "delete":
        db().execute("DELETE FROM gift_codes WHERE id=?", (gid,))
    else:
        abort(404)
    audit("gift_" + op, str(gid))
    db().commit()
    return redirect(url_for("a_gifts"))


# ---------------------------------------------------------------- الإعلانات والإعدادات والأمان (أونر)
@app.route(f"{ADMIN}/ads", methods=["GET", "POST"])
@owner_required
def ads():
    d = db()
    if request.method == "POST":
        url = clean_url(request.form.get("url"))
        if not url:
            flash("msg_invalid", "err")
        else:
            d.execute("INSERT INTO ads(url,label) VALUES(?,?)",
                      (url, request.form.get("label", "").strip()[:60]))
            audit("ad_add", url[:100])
            d.commit()
            flash("msg_created", "ok")
        return redirect(url_for("ads"))
    return render_template("ads.html", rows=d.execute("SELECT * FROM ads ORDER BY id DESC").fetchall())


@app.route(f"{ADMIN}/ads/<int:ad_id>/<op>", methods=["POST"])
@owner_required
def ad_op(ad_id, op):
    if op == "toggle":
        db().execute("UPDATE ads SET active=1-active WHERE id=?", (ad_id,))
    elif op == "delete":
        db().execute("DELETE FROM ads WHERE id=?", (ad_id,))
    else:
        abort(404)
    audit("ad_" + op, str(ad_id))
    db().commit()
    return redirect(url_for("ads"))


@app.route(f"{ADMIN}/settings", methods=["GET", "POST"])
@owner_required
def settings():
    if request.method == "POST":
        f = request.form
        name = f.get("site_name", "").strip()[:40]
        invite = f.get("discord_invite", "").strip()
        number = re.sub(r"\s", "", f.get("vodafone_number", ""))
        try:
            wait = int(f.get("wait_seconds", ""))
            pm, ph, days = int(f.get("price_medium", "")), int(f.get("price_high", "")), int(f.get("plan_days", ""))
        except ValueError:
            wait = pm = ph = days = 0
        if invite:
            invite = clean_url(invite, DC) or ""
        utitle = f.get("update_title", "").strip()[:80]
        utext = f.get("update_text", "").strip()[:600]
        doms = [x for x in re.split(r"[,\s]+", f.get("blocked_domains", "").lower()) if x]
        if any(not re.match(r"^[a-z0-9.-]{3,100}$", x) for x in doms) or len(doms) > 200:
            flash("msg_invalid", "err")
            return redirect(url_for("settings"))
        def num(key, lo, hi, cast=float):
            try:
                v = cast(f.get(key, ""))
            except ValueError:
                return None
            return v if lo <= v <= hi else None
        rate, hold, minp = num("rate_per_1000", 0.1, 100), num("hold_days", 0, 30, int), num("min_payout", 1, 1000)
        egp_rate, capi, capo = num("usd_egp", 1, 1000), num("ip_daily_cap", 5, 500, int), num("owner_ip_cap", 1, 100, int)
        vel = num("velocity_limit", 20, 100000, int)
        bpid, baddr = f.get("binance_pay_id", "").strip(), f.get("binance_address", "").strip()
        bnet = f.get("binance_network", "TRC20")
        if (None in (rate, hold, minp, egp_rate, capi, capo, vel) or bnet not in ("TRC20", "BEP20")
                or (bpid and not re.match(r"^[0-9]{6,12}$", bpid))
                or (baddr and not re.match(r"^(T[1-9A-HJ-NP-Za-km-z]{33}|0x[a-fA-F0-9]{40})$", baddr))):
            flash("msg_invalid", "err")
            return redirect(url_for("settings"))
        bad = ((f.get("discord_invite", "").strip() and not invite) or not name or not 3 <= wait <= 60
               or not 1 <= pm <= 100000 or not 1 <= ph <= 100000 or not 1 <= days <= 365
               or (number and not re.match(r"^01[0-9]{9}$", number)))
        if bad:
            flash("msg_invalid", "err")
            return redirect(url_for("settings"))
        old_update = (get_setting("update_title", ""), get_setting("update_text", ""))
        for k, v in (("site_name", name), ("wait_seconds", wait), ("discord_invite", invite),
                     ("vodafone_number", number), ("price_medium", pm), ("price_high", ph), ("plan_days", days),
                     ("update_title", utitle), ("update_text", utext), ("blocked_domains", "\n".join(doms)),
                     ("rate_per_1000", rate), ("hold_days", hold), ("min_payout", minp), ("usd_egp", egp_rate),
                     ("ip_daily_cap", capi), ("owner_ip_cap", capo), ("velocity_limit", vel),
                     ("binance_pay_id", bpid), ("binance_address", baddr), ("binance_network", bnet)):
            set_setting(k, str(v))
        if (utitle, utext) != old_update:
            set_setting("update_ts", str(int(time.time())))
            if utext:
                log_discord("📢 تحديث جديد للموقع", {"العنوان": utitle or "-", "النص": utext[:800]}, 0x5865F2,
                            actor=g.user)
        audit("settings")
        db().commit()
        flash("saved", "ok")
        return redirect(url_for("settings"))
    return render_template("settings.html", cfg={k: get_setting(k) for k in DEFAULTS})


@app.route(f"{ADMIN}/security", methods=["GET", "POST"])
@owner_required
def security():
    d = db()
    if request.method == "POST":
        try:
            ip = str(ipaddress.ip_address(request.form.get("ip", "").strip()))
        except ValueError:
            flash("msg_invalid", "err")
            return redirect(url_for("security"))
        if ip == request.remote_addr:
            flash("msg_invalid", "err")
            return redirect(url_for("security"))
        d.execute("INSERT OR REPLACE INTO bans(ip,reason,ts) VALUES(?,?,?)",
                  (ip, request.form.get("reason", "").strip()[:80], int(time.time())))
        audit("ban", ip)
        d.commit()
        return redirect(url_for("security"))
    return render_template(
        "security.html",
        bans=d.execute("SELECT * FROM bans ORDER BY ts DESC").fetchall(),
        failed=d.execute("SELECT * FROM login_attempts WHERE ok=0 ORDER BY id DESC LIMIT 30").fetchall(),
        logs=d.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 100").fetchall())


@app.route(f"{ADMIN}/security/unban", methods=["POST"])
@owner_required
def unban():
    ip = request.form.get("ip", "")
    db().execute("DELETE FROM bans WHERE ip=?", (ip,))
    audit("unban", ip)
    db().commit()
    return redirect(url_for("security"))


@app.route(f"{ADMIN}/backup", methods=["POST"])
@owner_required
def backup():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    src, dst = sqlite3.connect(DB_PATH), sqlite3.connect(tmp.name)
    src.backup(dst)
    dst.close()
    src.close()
    with open(tmp.name, "rb") as fh:
        data = fh.read()
    os.remove(tmp.name)
    audit("backup")
    db().commit()
    return Response(data, mimetype="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename=song-backup-{time.strftime('%Y%m%d')}.db"})


init_db()
if BOT_TOKEN and PAYMENTS_CHANNEL and os.environ.get("SONG_NO_POLLER") != "1":
    threading.Thread(target=payments_poller, daemon=True).start()
    print(" قبول الدفع من ديسكورد: مفعّل (روم", PAYMENTS_CHANNEL + ")")


def cli():
    """python app.py info | python app.py reset-owner [باسورد-جديد]"""
    cmd = sys.argv[1]
    if cmd == "info":
        print(f"دخول الطوارئ بالباسورد: {ADMIN}/login")
    elif cmd == "reset-owner":
        pw = sys.argv[2] if len(sys.argv) > 2 else secrets.token_urlsafe(12)
        if len(pw) < MIN_PW:
            raise SystemExit(f"الباسورد لازم {MIN_PW} أحرف على الأقل")
        conn = sqlite3.connect(DB_PATH)
        row = conn.execute("SELECT username FROM users WHERE role='owner' ORDER BY id").fetchone()
        conn.execute("UPDATE users SET pw_hash=?, active=1 WHERE id=(SELECT MIN(id) FROM users WHERE role='owner')",
                     (generate_password_hash(pw),))
        conn.commit()
        conn.close()
        print(f"تم. اسم المستخدم: {row[0]}  |  الباسورد الجديد: {pw}")
    elif cmd == "verify-audit":
        conn = sqlite3.connect(DB_PATH)
        prev, n, bad = "genesis", 0, 0
        for r in conn.execute("SELECT id, ts, username, action, detail, ip, prev, h FROM audit ORDER BY id"):
            if not r[7]:
                continue
            n += 1
            exp = hmac.new(app.secret_key.encode(), f"{prev}|{r[1]}|{r[2]}|{r[3]}|{r[4]}|{r[5]}".encode(),
                           hashlib.sha256).hexdigest()
            if r[6] != prev or r[7] != exp:
                print("❌ سطر متعدّل أو ناقص قبله:", r[0], r[3])
                bad += 1
            prev = r[7]
        print(f"فُحص {n} سطر | مشاكل: {bad}" + (" ✅ السجل سليم" if not bad else " ⚠️"))
    elif cmd == "bans":
        conn = sqlite3.connect(DB_PATH)
        for r in conn.execute("SELECT ip, reason, ts FROM bans"):
            print(r[0], r[1] or "-", time.strftime("%Y-%m-%d %H:%M", time.gmtime(r[2])))
    elif cmd == "unban-ip" and len(sys.argv) > 2:
        conn = sqlite3.connect(DB_PATH)
        conn.execute("DELETE FROM bans WHERE ip=?", (sys.argv[2],))
        conn.commit()
        print("تم فك الحظر عن", sys.argv[2])
    else:
        raise SystemExit("أوامر متاحة: info | reset-owner [باسورد] | bans | unban-ip IP | verify-audit")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli()
    else:
        app.run(host=os.environ.get("HOST", "127.0.0.1"),
                port=int(os.environ.get("PORT", "5000")), debug=False)
