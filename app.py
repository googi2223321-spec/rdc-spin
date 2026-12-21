import os, secrets, sqlite3, time, hmac, hashlib, shutil
from functools import wraps
from datetime import datetime
from flask import Flask, request, session, redirect, url_for, render_template_string, flash, abort, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

APP_SECRET = os.environ.get("APP_SECRET", "")
if len(APP_SECRET) < 32:
    raise RuntimeError("Set APP_SECRET to a random secret of at least 32 characters.")
# Keep user data in a separate data folder, outside the application source files.
# Production hosts should set DATABASE_PATH to a persistent disk path.
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(APP_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
LEGACY_DB = os.path.join(APP_DIR, "lucky_spin.sqlite3")
DEFAULT_DB = os.path.join(DATA_DIR, "lucky_spin.sqlite3")
DB = os.path.abspath(os.environ.get("DATABASE_PATH", DEFAULT_DB))
# One-time migration: preserve an existing database from older project versions.
# This runs only when no explicit DATABASE_PATH is set and the new data file is absent.
if "DATABASE_PATH" not in os.environ and not os.path.exists(DB) and os.path.isfile(LEGACY_DB):
    shutil.copy2(LEGACY_DB, DB)
os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
app = Flask(__name__)
app.secret_key = APP_SECRET
# Render serves the public site over HTTPS. Keep cookies secure by default;
# set COOKIE_SECURE=0 only for local plain-HTTP development.
app.config.update(
    # A unique cookie name prevents collisions with another Flask app hosted
    # on the same custom domain. The cookie remains host-only (no Domain set).
    SESSION_COOKIE_NAME="radmail_spin_auth_v3_7f31c9",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "1") == "1",
    SESSION_COOKIE_PATH="/",
    PERMANENT_SESSION_LIFETIME=60*60*12,  # 12 hours
)

def db():
    con=sqlite3.connect(DB)
    con.row_factory=sqlite3.Row
    return con

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
          password_hash TEXT NOT NULL, balance INTEGER NOT NULL DEFAULT 0,
          is_admin INTEGER NOT NULL DEFAULT 0, is_banned INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS prizes(
          id INTEGER PRIMARY KEY, label TEXT NOT NULL, amount INTEGER NOT NULL DEFAULT 0,
          multiplier REAL NOT NULL DEFAULT 0,
          weight INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS promo(
          id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, amount INTEGER NOT NULL,
          max_uses INTEGER NOT NULL, uses INTEGER NOT NULL DEFAULT 0,
          active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS promo_uses(
          user_id INTEGER NOT NULL, promo_id INTEGER NOT NULL,
          PRIMARY KEY(user_id,promo_id));
        CREATE TABLE IF NOT EXISTS spins(
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, prize_label TEXT NOT NULL,
          amount INTEGER NOT NULL, stake INTEGER NOT NULL DEFAULT 0,
          created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS coinflips(
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, stake INTEGER NOT NULL,
          won INTEGER NOT NULL, side TEXT NOT NULL, chosen_side TEXT NOT NULL DEFAULT 'red',
          created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS online_visitors(
          visitor_id TEXT PRIMARY KEY, last_seen INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS chat_messages(
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, message TEXT NOT NULL,
          created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS gift_transfers(
          id INTEGER PRIMARY KEY, sender_id INTEGER NOT NULL, recipient_id INTEGER NOT NULL,
          amount INTEGER NOT NULL, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS crash_rounds(
          id INTEGER PRIMARY KEY, crash_at REAL NOT NULL, started_at REAL NOT NULL,
          status TEXT NOT NULL DEFAULT 'running');
        CREATE TABLE IF NOT EXISTS crash_bets(
          id INTEGER PRIMARY KEY, round_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
          stake INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'playing',
          payout INTEGER NOT NULL DEFAULT 0, cashout_multiplier REAL,
          created_at INTEGER NOT NULL, UNIQUE(round_id,user_id));
        CREATE TABLE IF NOT EXISTS pig_runs(
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, mode TEXT NOT NULL,
          stake INTEGER NOT NULL, steps INTEGER NOT NULL, payout INTEGER NOT NULL,
          status TEXT NOT NULL, created_at INTEGER NOT NULL);
        """)
        if c.execute("SELECT COUNT(*) FROM prizes").fetchone()[0] == 0:
            c.executemany("INSERT INTO prizes(label,amount,multiplier,weight) VALUES(?,?,?,?)",
                [("x0",0,0,20),("x1",0,1,25),("x1.5",0,1.5,20),
                 ("x2",0,2,20),("x3",0,3,10),("x5",0,5,5)])
        # Migrate existing databases to multiplier-based wheel sectors.
        prize_cols={row["name"] for row in c.execute("PRAGMA table_info(prizes)").fetchall()}
        if "multiplier" not in prize_cols:
            c.execute("ALTER TABLE prizes ADD COLUMN multiplier REAL NOT NULL DEFAULT 0")
            c.execute("""UPDATE prizes SET multiplier=CASE
                WHEN amount=0 THEN 0
                WHEN amount=50 THEN 1
                WHEN amount=100 THEN 2
                WHEN amount=250 THEN 3
                WHEN amount=500 THEN 5
                WHEN amount=1000 THEN 10
                ELSE 1 END""")
        spin_cols={row["name"] for row in c.execute("PRAGMA table_info(spins)").fetchall()}
        if "stake" not in spin_cols:
            c.execute("ALTER TABLE spins ADD COLUMN stake INTEGER NOT NULL DEFAULT 0")
        coin_cols={row["name"] for row in c.execute("PRAGMA table_info(coinflips)").fetchall()}
        if "chosen_side" not in coin_cols:
            c.execute("ALTER TABLE coinflips ADD COLUMN chosen_side TEXT NOT NULL DEFAULT 'red'")
        # Safe migration for existing databases.
        user_cols={row["name"] for row in c.execute("PRAGMA table_info(users)").fetchall()}
        if "is_banned" not in user_cols:
            c.execute("ALTER TABLE users ADD COLUMN is_banned INTEGER NOT NULL DEFAULT 0")
        # The reserved radmail account is always marked as an administrator.
        c.execute("UPDATE users SET is_admin=1 WHERE lower(username)='radmail'")
        # Optional first-admin bootstrap for hosts without shell access (e.g. free instances).
        admin_name=os.environ.get("ADMIN_USERNAME","").strip()
        admin_password=os.environ.get("ADMIN_PASSWORD","")
        if len(admin_name)>=3 and len(admin_password)>=14:
            existing=c.execute("SELECT id FROM users WHERE username=?",(admin_name,)).fetchone()
            if existing:
                # Keep the configured account as admin and sync its password
                # with the current Render environment variables.
                c.execute("UPDATE users SET is_admin=1, password_hash=? WHERE id=?",
                          (generate_password_hash(admin_password), existing["id"]))
            else:
                c.execute("INSERT INTO users(username,password_hash,balance,is_admin,created_at) VALUES(?,?,0,1,?)",
                          (admin_name,generate_password_hash(admin_password),int(time.time())))

# CSRF tokens are signed independently of the browser session. This avoids
# false token mismatches when a host/proxy changes or drops session cookies.
_csrf_serializer = URLSafeTimedSerializer(app.secret_key, salt="radmail-spin-csrf-v1")

def csrf_token():
    return _csrf_serializer.dumps(secrets.token_urlsafe(32))
app.jinja_env.globals["csrf_token"] = csrf_token


@app.template_filter("datefmt")
def datefmt(value):
    """Format Unix timestamps used in the user's game history."""
    try:
        return datetime.fromtimestamp(int(value)).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError, OSError, OverflowError):
        return "—"

@app.before_request
def csrf_check():
    if request.method == "POST":
        sent = request.form.get("_csrf", "")
        if not sent:
            abort(400, "Invalid CSRF token. Refresh the page and try again.")
        try:
            _csrf_serializer.loads(sent, max_age=3600)
        except (BadSignature, SignatureExpired):
            abort(400, "Invalid CSRF token. Refresh the page and try again.")
    if session.get("uid") is not None and request.endpoint not in ("login", "logout", "static"):
        u=current_user()
        if u and u["is_banned"]:
            session.clear()
            flash("Твой аккаунт заблокирован администратором.")
            return redirect(url_for("login"))

def current_user():
    uid=session.get("uid")
    if uid is None:
        return None
    # Reject malformed/stale session identities instead of ever falling back
    # to another account (for example, the first row in the users table).
    try:
        uid=int(uid)
    except (TypeError, ValueError):
        session.clear()
        return None
    with db() as c:
        user=c.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone()
    if user is None:
        session.clear()
    return user


@app.after_request
def prevent_private_page_caching(response):
    # Avoid a shared browser/proxy cache displaying a previous player's
    # authenticated page on a different device or browser profile.
    response.headers["Cache-Control"]="no-store, no-cache, must-revalidate, private, max-age=0"
    response.headers["Pragma"]="no-cache"
    response.headers["Expires"]="0"
    response.headers["Vary"]="Cookie"
    return response

def login_required(fn):
    @wraps(fn)
    def w(*a,**k):
        u=current_user()
        if not u: return redirect(url_for("login"))
        if u["is_banned"]:
            session.clear()
            flash("Твой аккаунт заблокирован администратором.")
            return redirect(url_for("login"))
        return fn(*a,**k)
    return w

def admin_required(fn):
    @wraps(fn)
    def w(*a,**k):
        u=current_user()
        if not u: return redirect(url_for("login"))
        if not u["is_admin"]: abort(403)
        return fn(*a,**k)
    return w

CSS = """
:root{color-scheme:dark;--bg:#080710;--panel:#151020;--line:#3a2854;--purple:#a855f7;--pink:#ec72e8;--muted:#b7a8c9;--text:#fbf8ff;--cyan:#78e7ff}
*{box-sizing:border-box}html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;min-height:100vh;background:radial-gradient(ellipse at 12% 0%,#56207866 0%,transparent 34%),radial-gradient(ellipse at 90% 18%,#252a6a55 0%,transparent 30%),linear-gradient(145deg,#080710,#100a1b 52%,#090711);color:var(--text);font:15px/1.65 Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif}
body:before{content:"";position:fixed;inset:0;pointer-events:none;opacity:.16;background-image:radial-gradient(#fff 0.6px,transparent .6px);background-size:27px 27px;mask-image:linear-gradient(to bottom,#000,transparent 75%)}
a{color:#e2c5ff;text-decoration:none;transition:color .18s ease,transform .18s ease}a:hover{color:#fff}button,input{font:inherit}
.wrap{position:relative;width:min(1160px,100%);margin:0 auto;padding:30px 24px 42px}
.nav{display:flex;justify-content:space-between;align-items:center;gap:18px;margin-bottom:30px;padding:14px 19px;border:1px solid #65428a80;background:linear-gradient(110deg,#171024ed,#100d1de8);backdrop-filter:blur(18px);border-radius:18px;box-shadow:0 15px 48px #0007,inset 0 1px #ffffff0d}
.brand{font-weight:950;letter-spacing:2px;font-size:clamp(18px,2.4vw,24px);color:#fff;white-space:nowrap;text-shadow:0 0 25px #b85cff66}.brand b{color:#e08aff;text-shadow:0 0 18px #b34dffb0}
.navlinks{display:flex;gap:17px;align-items:center;flex-wrap:wrap}.navlinks a{font-size:13px;font-weight:750;color:#d9c9eb}.navlinks a:hover{color:#fff;text-shadow:0 0 12px #d58cff}
.panel{min-width:0;position:relative;overflow:hidden;background:linear-gradient(145deg,#20162ff2,#110d1df5 70%);border:1px solid #54366d;border-radius:24px;padding:clamp(19px,3vw,29px);box-shadow:0 18px 58px #0007,inset 0 1px #ffffff0b}
.panel:before{content:"";position:absolute;left:0;right:0;top:0;height:1px;background:linear-gradient(90deg,transparent,#d88aff88,transparent)}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:19px}
.balance{font-size:clamp(34px,5vw,48px);font-weight:950;letter-spacing:-1.8px;color:#fff;text-shadow:0 0 28px #a855f766;overflow-wrap:anywhere;line-height:1.2;margin:5px 0 14px}
.muted{color:var(--muted)}section,aside{min-width:0}form{max-width:100%}
h1,h2,h3{line-height:1.2;letter-spacing:-.55px;margin:0 0 13px}h1{font-size:clamp(27px,4vw,38px);font-weight:900}h2{font-size:clamp(20px,2.5vw,24px);font-weight:850}h3{font-size:18px}
p{margin:9px 0 15px}
.btn,button{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:47px;border:1px solid #e3a1ff66;border-radius:14px;padding:12px 21px;background:linear-gradient(110deg,#8b35d7,#c43acb 58%,#8c4de9);color:#fff;font-weight:850;cursor:pointer;box-shadow:0 8px 27px #a855f74a;transition:transform .18s ease,filter .18s ease,box-shadow .18s ease}
.btn:hover,button:hover{color:#fff;transform:translateY(-2px);filter:brightness(1.13);box-shadow:0 12px 35px #a855f777}.btn:active,button:active{transform:translateY(0)}
.btn.secondary,button.secondary{background:linear-gradient(110deg,#2c2140,#211a32);border:1px solid #604477;box-shadow:none}
.field{display:block;width:100%;min-width:0;min-height:48px;padding:12px 15px;border:1px solid #57416e;background:#0d0a16;color:white;border-radius:13px;margin:7px 0 15px;outline:none;transition:border-color .18s,box-shadow .18s}
.field:focus{border-color:#d28aff;box-shadow:0 0 0 3px #a855f72b,0 0 22px #a855f71c}label{font-weight:750}
.wheelbox{text-align:center}.wheel{width:min(340px,72vw);aspect-ratio:1;border-radius:50%;margin:18px auto 22px;border:9px solid #f1dcff;box-shadow:0 0 0 5px #5b21b6,0 0 55px #a855f7a6,inset 0 0 25px #fff3;background:conic-gradient(#7e22ce 0 60deg,#2e1065 60deg 120deg,#c026d3 120deg 180deg,#4c1d95 180deg 240deg,#9333ea 240deg 300deg,#581c87 300deg);display:grid;place-items:center;position:relative}
.wheel:after{content:'✦';font-size:50px;color:white;text-shadow:0 0 18px white;background:radial-gradient(circle,#38204e,#160d25);border:3px solid #f0d7ff;border-radius:50%;width:86px;height:86px;display:grid;place-items:center}
.wheel{transform:rotate(0deg);will-change:transform}
.wheel.spinning{transition:transform 5.2s cubic-bezier(.10,.72,.12,1)}
.wheel-label{position:absolute;left:50%;top:50%;z-index:1;min-width:42px;text-align:center;
  color:#fff;font-size:clamp(15px,3.8vw,22px);font-weight:950;letter-spacing:-.4px;
  line-height:1;text-shadow:0 2px 5px #16052b,0 0 9px #fff8;pointer-events:none;
  transform:translate(-50%,-50%) rotate(var(--angle)) translateY(calc(-1 * var(--radius, 112px))) rotate(calc(-1 * var(--angle)))}
.wheel-result{font-size:20px;font-weight:900;color:#f5c5ff;text-shadow:0 0 16px #c46aff;margin:5px 0 12px;min-height:31px}
.pointer{position:relative;z-index:2}
.coin-stage{display:grid;place-items:center;min-height:190px;margin:12px auto}
.coin{width:142px;height:142px;border-radius:50%;display:grid;place-items:center;font-size:26px;font-weight:950;color:#fff;border:8px ridge #f5d78b;box-shadow:0 12px 30px #0008,inset 0 0 18px #fff7;backface-visibility:hidden}
.coin.red{background:radial-gradient(circle at 35% 30%,#ff8b8b,#d7193f 58%,#70091e)}
.coin.green{background:radial-gradient(circle at 35% 30%,#8df5b0,#159447 58%,#075326)}
.coin.flipping{animation:coinflip 2.15s cubic-bezier(.18,.72,.18,1)}
@keyframes coinflip{0%{transform:rotateY(0) rotateZ(0) translateY(0) scale(1)}18%{transform:rotateY(720deg) rotateZ(10deg) translateY(-24px) scale(1.08)}42%{transform:rotateY(1620deg) rotateZ(-9deg) translateY(-38px) scale(1.12)}68%{transform:rotateY(2520deg) rotateZ(5deg) translateY(-20px) scale(1.06)}88%{transform:rotateY(3060deg) rotateZ(-2deg) translateY(-5px) scale(1.02)}100%{transform:rotateY(3240deg) rotateZ(0) translateY(0) scale(1)}}
.side-choice{display:flex;justify-content:center;gap:12px;flex-wrap:wrap;margin:15px 0}
.side-choice label{display:flex;align-items:center;gap:9px;padding:12px 18px;border:1px solid #72518e;border-radius:14px;background:#100b1b;cursor:pointer}
.side-choice input{accent-color:#c46aff;width:18px;height:18px}
.pointer{color:#f0abfc;font-size:32px;line-height:1;text-shadow:0 0 15px #e879f9}
.flash{background:linear-gradient(100deg,#321b46,#21152f);border:1px solid #a855f7;padding:13px 17px;border-radius:14px;margin-bottom:15px;overflow-wrap:anywhere;box-shadow:0 8px 25px #0003}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.table{width:100%;border-collapse:collapse;min-width:520px}
.table td,.table th{padding:13px 11px;border-bottom:1px solid #382a4a;text-align:left;white-space:nowrap}.table th{color:#e2cef5;font-size:12px;text-transform:uppercase;letter-spacing:.7px}.table tr:hover td{background:#ffffff06}
.small{font-size:13px}.footer{margin-top:27px;color:#9485a7;font-size:12px;text-align:center}
.grid a.panel{display:block;text-align:center;transition:transform .2s,border-color .2s,box-shadow .2s}.grid a.panel:hover{transform:translateY(-4px);border-color:#bd72ef;box-shadow:0 22px 65px #8b35d744}
.grid a.panel>div:first-child{filter:drop-shadow(0 0 14px #c46aff66)}
hr{border:0;border-top:1px solid #3b2b4d}
@media(min-width:900px){.wrap{padding-top:36px}.grid a.panel{min-height:230px;display:flex!important;flex-direction:column;align-items:center;justify-content:center}}
@media(max-width:720px){.wrap{padding:14px 13px 28px}.nav{align-items:flex-start;flex-direction:column;gap:10px;margin-bottom:18px;padding:13px 15px}.navlinks{width:100%;gap:10px 15px}.navlinks a{font-size:13px}.grid{grid-template-columns:1fr;gap:14px}.panel{border-radius:19px;padding:18px}.wheel{width:min(285px,70vw);border-width:7px}.wheel:after{width:70px;height:70px;font-size:40px}.row form{max-width:100%}.row .field{flex:1 1 150px}.table{min-width:480px}}
@media(max-width:420px){body{font-size:14px}.wrap{padding-left:10px;padding-right:10px}.navlinks{gap:8px 12px}.navlinks a{font-size:12px}.panel{padding:15px}.btn,button{width:100%;padding:12px 14px}.wheel{width:68vw}.balance{font-size:34px}.row{align-items:stretch}.row>button{width:auto}.table td,.table th{padding:9px 8px}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{scroll-behavior:auto!important;transition:none!important}}
/* Compact admin workspace with clear sub-sections */
.admin-subnav{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 16px;padding:10px;border:1px solid #ffffff18;border-radius:16px;background:#100d1d}
.admin-subnav a{display:inline-flex;align-items:center;justify-content:center;padding:11px 16px;border-radius:12px;background:#27203c;color:#eee2ff;text-decoration:none;font-weight:800;font-size:13px;border:1px solid #a77bdc35}
.admin-subnav a:hover{background:#49306b}
.admin-grid{grid-template-columns:minmax(0,1.15fr) minmax(280px,.85fr);gap:13px}
.admin-panel{padding:16px}.admin-stat{padding:13px 15px}.admin-stats{gap:9px;margin-bottom:14px}
.admin-section-title{margin-bottom:8px}.sector-row{padding:9px 0;gap:7px}.sector-main{gap:8px}
.admin-subpanel{padding:13px;margin-top:12px}.promo-row{padding:8px 0}
.admin-panel button,.admin-panel .chance-edit button,.admin-panel .sector-actions button{min-height:44px;padding:10px 17px;font-size:13px;font-weight:850}
.admin-panel .field{min-height:43px;padding:10px 12px}
.admin-subnav a{min-height:43px}
.user-actions summary{cursor:pointer;display:inline-flex;align-items:center;justify-content:center;min-height:42px;padding:8px 15px;border-radius:11px;background:#30234a;border:1px solid #9b74d1;color:#f2e7ff;font-weight:800;list-style:none}
.user-actions summary::-webkit-details-marker{display:none}
.balance-editor{display:grid;gap:8px;min-width:190px;padding:12px;margin-top:8px;border:1px solid #a77bdc35;border-radius:13px;background:#110d20}
.balance-editor .field{margin:0}.admin-balance-note{padding:11px 13px;border-radius:12px;background:#8b5cf61b;border:1px solid #a77bdc35;color:#e8d5ff;font-size:13px;margin:10px 0}
.admin-panel .table{font-size:12px}.admin-panel .table th,.admin-panel .table td{padding:8px 7px}
@media(min-width:900px){.admin-panel button{min-height:48px;padding:12px 20px;font-size:14px}.admin-panel .chance-edit button,.admin-panel .sector-actions button{min-height:46px}}
@media(max-width:850px){.admin-grid{grid-template-columns:1fr}}
@media(max-width:650px){.admin-subnav{display:grid;grid-template-columns:1fr 1fr}.admin-subnav a{padding:10px 8px;font-size:12px}.admin-panel{padding:13px}}
\n/* Admin dashboard */
.admin-head{display:flex;align-items:center;justify-content:space-between;gap:18px;margin:12px 0 22px}
.admin-mark{width:72px;height:72px;display:grid;place-items:center;border-radius:22px;background:linear-gradient(145deg,#7041d8,#bd45bd);font-size:34px;box-shadow:0 12px 34px #8b35d755}
.admin-stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px;margin:0 0 20px}
.admin-stat{padding:18px;border:1px solid #a77bdc38;border-radius:19px;background:linear-gradient(145deg,#241a3c,#151a30);display:flex;flex-direction:column;gap:5px}
.admin-stat span,.admin-stat small{color:#aaa0c0;font-size:12px}.admin-stat b{font-size:29px;letter-spacing:-1px}
.admin-grid{display:grid;grid-template-columns:1.2fr .8fr;gap:18px;align-items:start}.admin-panel{min-width:0}
.admin-section-title{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px}
.admin-section-title>div{display:flex;align-items:center;gap:10px}.admin-section-title h2{margin:0}
.admin-icon{width:38px;height:38px;display:grid;place-items:center;border-radius:12px;background:#a855f72b;font-size:19px}
.admin-chip,.chance-pill{display:inline-flex;padding:6px 10px;border-radius:999px;background:#8b5cf629;border:1px solid #b78aff44;color:#e8d5ff;font-size:11px;font-weight:800;white-space:nowrap}
.sector-row{padding:13px 0;border-bottom:1px solid #ffffff14;display:grid;gap:9px}
.sector-main{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.sector-x{font-size:20px;color:#e8c5ff}
.chance-edit{display:flex;align-items:center;gap:9px;flex-wrap:wrap}.chance-edit label{font-size:12px;color:#aaa0c0}.chance-edit .field{width:100px;margin:0;min-height:39px;padding:8px 10px}.chance-edit button,.sector-actions button{min-height:38px;padding:8px 12px;font-size:12px}
.sector-actions{gap:8px}.danger{background:linear-gradient(110deg,#8e294a,#b33b58);border-color:#ff8ca466;box-shadow:none}
.admin-subpanel{margin-top:18px;padding:16px;border:1px solid #a77bdc30;border-radius:18px;background:#0d0b19a8}.admin-subpanel h3{margin:0 0 13px}
.admin-form{display:grid;gap:7px}.admin-form .field{margin:3px 0 9px}.form-two{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.admin-subtitle{margin-top:24px}.promo-row{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:11px 0;border-bottom:1px solid #ffffff14}
@media(max-width:850px){.admin-grid{grid-template-columns:1fr}.admin-stats{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:480px){.admin-head{align-items:flex-start}.admin-mark{width:54px;height:54px;font-size:26px}.admin-stat{padding:13px}.admin-stat b{font-size:24px}.form-two{grid-template-columns:1fr}.chance-pill{white-space:normal}}
/* RADMAIL SPIN visual refresh */
body{background:radial-gradient(ellipse at 12% 0%,#38205d 0,transparent 34%),radial-gradient(ellipse at 90% 18%,#162d55 0,transparent 32%),linear-gradient(145deg,#090813,#100d1c 52%,#090b16);color:#f8f5ff}
.wrap{max-width:1120px}.nav{background:rgba(17,13,31,.82);border:1px solid #ffffff18;box-shadow:0 12px 40px #0005;backdrop-filter:blur(18px);border-radius:20px}
.brand{letter-spacing:1.5px}.brand b{color:#d8a4ff}
.panel{background:linear-gradient(145deg,rgba(32,24,52,.94),rgba(17,19,37,.96));border:1px solid #b68bdf35;border-radius:24px;box-shadow:0 18px 55px #0005,inset 0 1px #ffffff0b}
.btn,button{background:linear-gradient(115deg,#7041d8,#a13bd1 55%,#d04cae);border:1px solid #e8c5ff66;box-shadow:0 9px 28px #853bd34d}
.btn.secondary,button.secondary{background:linear-gradient(120deg,#25213b,#18263a);border-color:#7e75a866}
.field{background:#0d1020;border-color:#55466f}.table td,.table th{border-bottom-color:#ffffff16}
.wheel{border:8px solid #f4eaff;box-shadow:0 0 0 5px #7945d5,0 0 65px #a855f788,inset 0 0 28px #fff3;overflow:visible}
.wheel.spinning{transition:transform 5.2s cubic-bezier(.10,.72,.12,1)}.wheel.spinning.fast{transition-duration:1.35s}
.wheel-label{font-size:clamp(13px,3.3vw,20px);min-width:36px;text-shadow:0 2px 6px #16052b,0 0 12px #fff9}
.wheel-result{font-size:clamp(19px,3vw,25px);color:#fff;text-shadow:0 0 20px #c084fc;min-height:34px}
.flash{background:linear-gradient(100deg,#252044,#18243a);border-color:#8b6bc9}.pointer{filter:drop-shadow(0 0 10px #d879ff)}
.footer{color:#9e96b4}/* RADMAIL ADMIN 2.0 */
.adm-shell{display:grid;grid-template-columns:235px minmax(0,1fr);gap:22px;max-width:1320px;margin:12px auto;align-items:start}
.adm-sidebar{position:sticky;top:18px;min-height:calc(100vh - 36px);padding:20px 14px;border:1px solid #ffffff15;border-radius:22px;background:linear-gradient(180deg,#17132aee,#101626ee);box-shadow:0 20px 60px #0005;display:flex;flex-direction:column}
.adm-brand{display:flex;align-items:center;gap:11px;padding:4px 8px 26px;border-bottom:1px solid #ffffff13}.adm-brand-icon{width:39px;height:39px;border-radius:13px;display:grid;place-items:center;background:linear-gradient(140deg,#8a4ce0,#d34cae);font-size:22px;color:white}.adm-brand b{display:block;font-size:15px;letter-spacing:1.6px}.adm-brand small{display:block;color:#9e94b8;font-size:9px;letter-spacing:1.8px;margin-top:3px}
.adm-nav-caption{font-size:10px;font-weight:900;letter-spacing:1.6px;color:#7f7898;padding:22px 10px 9px}.adm-nav{display:flex;align-items:center;gap:12px;padding:12px 13px;margin:3px 0;border-radius:12px;text-decoration:none;color:#b9b2ca;font-size:13px;font-weight:750;transition:.18s}.adm-nav span{width:23px;text-align:center;font-size:18px}.adm-nav:hover,.adm-nav.active{color:#fff;background:linear-gradient(100deg,#7544bd55,#a43da633);box-shadow:inset 3px 0 #c18cff}.adm-sidebar-foot{margin-top:auto;padding:17px 8px 3px;border-top:1px solid #ffffff13;color:#928aa7;font-size:11px}.adm-online-dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:#58d69a;margin-right:8px;box-shadow:0 0 10px #58d69a}
.adm-main{min-width:0}.adm-topbar{display:flex;align-items:center;justify-content:space-between;margin:4px 0 22px}.adm-eyebrow{font-size:10px;font-weight:900;letter-spacing:1.8px;color:#b38be9}.adm-topbar h1{font-size:29px;margin:7px 0 3px;letter-spacing:-.7px}.adm-topbar p{margin:0;color:#a49bb7;font-size:13px}.adm-avatar{width:43px;height:43px;border-radius:15px;display:grid;place-items:center;background:linear-gradient(140deg,#7944cf,#bd4eaa);font-weight:900;box-shadow:0 8px 24px #a24ed044}
.adm-welcome{position:relative;overflow:hidden;padding:28px 30px;border:1px solid #b98ce63b;border-radius:22px;background:radial-gradient(circle at 85% 20%,#7441a94d,transparent 35%),linear-gradient(115deg,#251b3d,#172038);margin-bottom:17px}.adm-welcome-tag{font-size:10px;letter-spacing:1.8px;color:#c5a4f5;font-weight:900}.adm-welcome h2{font-size:23px;margin:10px 0}.adm-welcome p{max-width:620px;color:#bcb3cf;font-size:13px;line-height:1.6;margin:0}.adm-welcome-art{position:absolute;right:55px;top:10px;font-size:110px;color:#d7b6ff22}
.adm-metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:0 0 24px}.adm-metric{position:relative;overflow:hidden;padding:17px;border-radius:17px;border:1px solid #ffffff17;background:linear-gradient(145deg,#211b34,#151a2d)}.adm-metric span,.adm-metric small{display:block;color:#a9a0bb;font-size:11px}.adm-metric b{display:block;font-size:28px;margin:9px 0 3px;letter-spacing:-1px}.adm-metric i{position:absolute;right:15px;top:14px;font-style:normal;color:#d3a8ff;font-size:20px}
.adm-section-heading{font-size:16px;margin:0 0 12px}.adm-quick-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.adm-quick{position:relative;display:grid;gap:6px;padding:17px 45px 17px 17px;border:1px solid #ffffff17;border-radius:16px;background:#1a172b;text-decoration:none;color:#f6f1ff;transition:.18s}.adm-quick:hover{transform:translateY(-2px);border-color:#b68ce677;background:#241b39}.adm-quick>span{width:32px;height:32px;border-radius:10px;background:#a855f72b;color:#e5c7ff;display:grid;place-items:center;font-size:18px}.adm-quick b{font-size:13px}.adm-quick small{font-size:11px;color:#a8a0b9}.adm-quick em{position:absolute;right:18px;top:45%;font-style:normal;font-size:20px;color:#c9a1f2}
.adm-card{padding:21px;margin:0 0 15px;border:1px solid #ffffff17;border-radius:19px;background:linear-gradient(145deg,#1d1930,#141a2b);box-shadow:0 14px 40px #0003}.adm-card h2{font-size:18px;margin:0 0 5px}.adm-card p{font-size:12px;color:#a9a1ba;margin:0 0 15px}.adm-card-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:12px}.adm-count,.adm-status{font-size:10px;padding:7px 10px;border-radius:999px;color:#dec8ff;background:#9c61db24;border:1px solid #bd8cff38;white-space:nowrap}
.adm-sector{display:grid;grid-template-columns:minmax(150px,1fr) minmax(220px,auto) auto;align-items:center;gap:14px;padding:14px 0;border-top:1px solid #ffffff12}.adm-sector-name{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.adm-sector-name b{font-size:18px;color:#e4c5ff}.adm-sector-name span{font-size:12px;color:#c3bbd1}.adm-sector-name small{display:block;width:100%;padding-left:2px;color:#8f86a5;font-size:10px}.adm-inline-form{display:flex;align-items:center;gap:8px}.adm-inline-form label,.adm-form label{font-size:11px;color:#aaa1bb}.adm-inline-form .field{width:90px;min-height:39px;margin:0;padding:8px 10px}.adm-actions{display:flex;gap:7px}.adm-actions form{margin:0}
.adm-btn{display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:9px 14px;border-radius:10px;font-size:11px;font-weight:850;cursor:pointer;border:1px solid transparent}.adm-btn-primary{color:white;background:linear-gradient(110deg,#7043ce,#b144bd);border-color:#d6a5ff55;box-shadow:0 7px 18px #8d43ca33}.adm-btn-soft{color:#e5d7f8;background:#2b2540;border-color:#8870aa55}.adm-btn-danger{color:#ffd9e2;background:#56243a;border-color:#a34b6b66}.adm-btn:hover{filter:brightness(1.13)}
.adm-form{display:grid;gap:8px;max-width:560px}.adm-form .field{margin:0 0 7px;min-height:43px}.adm-form-row{display:grid;grid-template-columns:1fr 1fr;gap:12px}.adm-form-row>div{display:grid;gap:7px}.adm-form-card .adm-btn{justify-self:start;margin-top:5px}.adm-empty{padding:18px;text-align:center;color:#968da9}
.adm-promo-row{display:flex;justify-content:space-between;align-items:center;padding:13px 0;border-top:1px solid #ffffff12}.adm-promo-row b{font-size:13px}.adm-promo-row small,.adm-table small{display:block;color:#938ba6;font-size:10px;margin-top:4px}
.adm-table-wrap{overflow:auto}.adm-table{width:100%;border-collapse:collapse;min-width:650px;font-size:12px}.adm-table th{text-align:left;color:#9189a5;font-size:10px;text-transform:uppercase;letter-spacing:.7px;padding:12px;border-bottom:1px solid #ffffff1b}.adm-table td{padding:13px 12px;border-bottom:1px solid #ffffff10;color:#e9e3f2}.adm-table tr:last-child td{border-bottom:0}.adm-balance-form{display:flex;align-items:center;gap:8px;min-width:260px}.adm-balance-form .field{width:135px;margin:0;min-height:40px;padding:8px 10px}
@media(max-width:980px){.adm-shell{grid-template-columns:190px minmax(0,1fr);gap:14px}.adm-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.adm-sector{grid-template-columns:1fr 1fr}.adm-actions{grid-column:1/-1}}
@media(max-width:700px){.adm-shell{display:block}.adm-sidebar{position:static;min-height:0;margin-bottom:18px;padding:12px}.adm-brand{padding-bottom:12px}.adm-nav-caption,.adm-sidebar-foot{display:none}.adm-sidebar{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px}.adm-brand{grid-column:1/-1}.adm-nav{margin:0;padding:10px}.adm-topbar h1{font-size:24px}.adm-welcome{padding:22px}.adm-welcome-art{right:12px;font-size:80px}.adm-quick-grid{grid-template-columns:1fr}.adm-sector{grid-template-columns:1fr}.adm-inline-form{flex-wrap:wrap}.adm-actions{grid-column:auto}.adm-form-row{grid-template-columns:1fr}.adm-card{padding:16px}}

/* HOME EXPERIENCE — refreshed layout */
.online-pill{position:fixed;right:20px;bottom:20px;z-index:9999;display:flex;align-items:center;gap:9px;padding:11px 15px;border:1px solid #ffffff20;border-radius:14px;background:linear-gradient(145deg,rgba(25,23,48,.96),rgba(12,18,34,.96));backdrop-filter:blur(16px);box-shadow:0 12px 35px #0007;color:#b9b5ce;font:800 9px/1.2 system-ui;letter-spacing:1px}
.online-pill b{font-size:15px;color:#f5f1ff;letter-spacing:0;margin-left:3px;font-variant-numeric:tabular-nums}.online-dot{width:8px;height:8px;border-radius:50%;background:#45e39a;box-shadow:0 0 0 4px #45e39a20,0 0 14px #45e39a;animation:onlinePulse 2s infinite}
@keyframes onlinePulse{50%{box-shadow:0 0 0 7px #45e39a08,0 0 17px #45e39a}}
.home-hero{position:relative;display:flex;align-items:center;justify-content:space-between;overflow:hidden;min-height:320px;padding:clamp(28px,5vw,55px);border:1px solid #a68bdb35;border-radius:27px;background:radial-gradient(ellipse at 82% 45%,#7442bd55,transparent 36%),linear-gradient(115deg,#1d1933,#171d36 58%,#172846);box-shadow:0 22px 65px #0005,inset 0 1px #ffffff12;margin-bottom:30px}
.hero-copy{position:relative;z-index:2;max-width:570px}.hero-kicker,.home-overline{font-size:10px;letter-spacing:2px;font-weight:900;color:#bca2ec}.hero-kicker{display:flex;align-items:center;gap:9px}.hero-kicker-dot{width:7px;height:7px;border-radius:50%;background:#c78aff;box-shadow:0 0 12px #c78aff}
.hero-copy h1{font-size:clamp(34px,5vw,55px);line-height:1.04;letter-spacing:-2px;margin:20px 0 14px}.hero-copy h1 span{background:linear-gradient(90deg,#d9b8ff,#a78bfa 55%,#86c5ff);background-clip:text;color:transparent}.hero-copy>p{max-width:430px;color:#b9b6cb;font-size:14px;line-height:1.7}
.hero-balance{display:inline-flex;align-items:center;gap:13px;margin-top:18px;padding:12px 19px 12px 12px;border:1px solid #ffffff20;border-radius:16px;background:#ffffff0b;backdrop-filter:blur(12px)}.hero-balance-icon{width:43px;height:43px;border-radius:13px;display:grid;place-items:center;background:linear-gradient(145deg,#8b5bd4,#5543a7);font-size:23px;font-weight:900;box-shadow:0 8px 20px #8155ca55}.hero-balance small{display:block;color:#a9a4bd;font-size:9px;letter-spacing:1.1px;font-weight:850}.hero-balance b{display:block;color:#fff;font-size:22px;line-height:1.3}
.hero-orbit{position:absolute;width:340px;height:280px;right:5%;top:50%;transform:translateY(-50%);display:grid;place-items:center}.orbit{position:absolute;border:1px solid #c5a6ff2e;border-radius:50%;transform:rotate(-25deg)}.orbit-one{width:290px;height:180px}.orbit-two{width:235px;height:245px;transform:rotate(48deg);border-color:#8cc9ff25}.hero-star{position:relative;z-index:2;width:112px;height:112px;border-radius:34px;display:grid;place-items:center;background:linear-gradient(145deg,#a77be9,#6048bd 60%,#3b5b9c);font-size:58px;color:#fff;box-shadow:0 0 80px #9a6bff77,inset 0 2px #ffffff77;transform:rotate(12deg)}.hero-glow{position:absolute;width:190px;height:190px;border-radius:50%;background:#9e6dff30;filter:blur(45px)}
.home-section-head{display:flex;align-items:end;justify-content:space-between;margin:0 2px 14px}.home-section-head h2{font-size:24px;margin:5px 0 0}.home-mini-tag{padding:7px 11px;border:1px solid #ffffff1b;border-radius:999px;color:#b9b1ce;font-size:9px;letter-spacing:1px;font-weight:900}
.game-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:17px}.game-card{position:relative;display:flex;flex-direction:column;justify-content:space-between;min-height:355px;overflow:hidden;padding:20px 22px;border:1px solid #ffffff20;border-radius:23px;text-decoration:none;color:#fff;background:linear-gradient(145deg,#211b38,#151c32);box-shadow:0 16px 45px #0004;transition:transform .22s,border-color .22s,box-shadow .22s}.game-card:hover{transform:translateY(-5px);border-color:#bd9aff77;box-shadow:0 24px 55px #0006,0 0 35px #9d68ff19}.wheel-card{background:radial-gradient(ellipse at 50% 54%,#6f3eb52b,transparent 44%),linear-gradient(145deg,#211a3a,#151b31)}.coin-card{background:radial-gradient(ellipse at 55% 52%,#267d7530,transparent 43%),linear-gradient(145deg,#1d2639,#14232f)}
.game-card-top{display:flex;justify-content:space-between;align-items:center}.game-tag{font-size:9px;letter-spacing:1.4px;color:#b8a9d2;font-weight:900}.game-arrow{width:33px;height:33px;display:grid;place-items:center;border-radius:11px;background:#ffffff0d;color:#d9c8f7;font-size:17px}.game-card-bottom{display:flex;justify-content:space-between;align-items:end;gap:15px}.game-card-bottom h3{font-size:19px;margin:0 0 6px}.game-card-bottom p{max-width:310px;margin:0;color:#a9a6bb;font-size:12px;line-height:1.55}.game-play{display:flex;align-items:center;gap:12px;white-space:nowrap;padding:10px 13px;border-radius:12px;background:#ffffff0d;border:1px solid #ffffff1a;font-size:11px;font-weight:850}.game-play b{font-size:17px;color:#d4b6ff}
.wheel-art{position:relative;display:grid;place-items:center;height:210px}.wheel-art-image{width:205px;height:205px;object-fit:contain;border-radius:22px;filter:drop-shadow(0 0 24px #a855f788);animation:wheelFloat 5s ease-in-out infinite}.wheel-mini-image{width:28px;height:28px;object-fit:cover;border-radius:7px;vertical-align:middle}.wheel-art-ring{position:relative;width:175px;height:175px;border-radius:50%;border:7px solid #f4eaff;background:conic-gradient(#9b4de2 0 60deg,#30155e 60deg 120deg,#c13fc9 120deg 180deg,#43217d 180deg 240deg,#8245d2 240deg 300deg,#27144d 300deg);box-shadow:0 0 0 4px #7f4ad8,0 0 38px #a855f788,inset 0 0 25px #fff5;animation:wheelFloat 5s ease-in-out infinite}.wheel-art-ring:before{content:"";position:absolute;inset:10px;border:1px solid #ffffff54;border-radius:50%}.wheel-art-core{position:absolute;inset:0;margin:auto;width:55px;height:55px;border-radius:50%;display:grid;place-items:center;background:radial-gradient(circle,#65518a,#21152f 70%);border:3px solid #f2ddff;color:white;font-size:26px;box-shadow:0 0 20px #fff5}.wheel-art-pointer{position:absolute;top:3px;z-index:2;color:#f0b5ff;font-size:25px;filter:drop-shadow(0 0 9px #dc8aff)}@keyframes wheelFloat{50%{transform:rotate(8deg) scale(1.025)}}
.coin-art-wrap{position:relative;display:grid;place-items:center;height:210px;perspective:700px}.coin-art-shadow{position:absolute;bottom:19px;width:132px;height:22px;border-radius:50%;background:#0008;filter:blur(12px);animation:coinShadow 2.8s ease-in-out infinite}.coin-art{position:relative;width:150px;height:150px;border-radius:50%;padding:8px;background:linear-gradient(135deg,#fff1ad,#b77b35 17%,#ffe8a0 33%,#875021 49%,#f8d77e 67%,#9a612c 83%,#fff0ad);box-shadow:0 18px 30px #0008,0 0 45px #79e7c333,inset 0 2px 4px #fff9;transform:rotate(-13deg);animation:coinHover 3s ease-in-out infinite}.coin-art:after{content:"";position:absolute;inset:4px;border-radius:50%;border:1px solid #fff9}.coin-art-rim{width:100%;height:100%;padding:5px;border-radius:50%;background:linear-gradient(145deg,#f8e9ae,#98612e 45%,#f9d982);box-shadow:inset 0 2px 4px #6b3b1e,inset 0 -2px 5px #fff8}.coin-art-face{width:100%;height:100%;border-radius:50%;border:2px solid #f6dc91;display:flex;flex-direction:column;align-items:center;justify-content:center;color:#fff4c9;background:radial-gradient(circle at 35% 25%,#48bca0,#167b71 45%,#0a3f4b);box-shadow:inset 0 0 0 4px #fff2,inset 0 0 22px #052d3d;text-shadow:0 2px 5px #063d46}.coin-art-star{font-size:52px;line-height:1;filter:drop-shadow(0 0 8px #fff8)}.coin-art-word{font-size:10px;letter-spacing:3px;font-weight:950;margin-top:3px}.coin-spark{position:absolute;color:#d9fff3;text-shadow:0 0 12px #8affdc}.spark-a{top:26px;left:25%}.spark-b{right:23%;top:48px;font-size:19px}.spark-c{left:31%;bottom:37px;font-size:30px}@keyframes coinHover{50%{transform:translateY(-9px) rotate(0deg)}}@keyframes coinShadow{50%{transform:scale(.8);opacity:.55}}
.home-lower-grid{display:grid;grid-template-columns:.9fr 1.1fr;gap:17px;margin-top:18px}.home-panel{padding:20px;border:1px solid #ffffff19;border-radius:20px;background:linear-gradient(145deg,#1d1a31,#141a2b);box-shadow:0 14px 38px #0003}.promo-panel{display:grid;grid-template-columns:43px 1fr;gap:12px;align-content:start}.home-panel-icon{width:42px;height:42px;border-radius:13px;display:grid;place-items:center;background:#a855f72a;color:#e5c4ff;font-size:23px}.home-panel h3{font-size:16px;margin:2px 0 4px}.home-panel p{font-size:11px;color:#a7a1b8;margin:0}.promo-inline{grid-column:1/-1;display:flex;gap:8px;margin-top:7px}.promo-inline .field{margin:0;min-height:44px}.promo-inline button{min-height:44px;padding:9px 13px;font-size:11px;white-space:nowrap}.recent-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:10px}.recent-icon{width:34px;height:34px;display:grid;place-items:center;border-radius:11px;background:#ffffff0c;color:#cdb4f2}.recent-list{display:grid}.recent-item{display:flex;align-items:center;gap:10px;padding:10px 0;border-top:1px solid #ffffff12}.recent-game-icon{width:33px;height:33px;display:grid;place-items:center;border-radius:10px;font-size:17px}.wheel-mini{background:#a855f72a;color:#dfbaff}.coin-mini{background:#36bfa52b;color:#9cf4df}.recent-desc{flex:1;min-width:0}.recent-desc b{display:block;font-size:11px}.recent-desc small{display:block;color:#948da6;font-size:9px}.recent-positive,.recent-negative{font-size:11px;white-space:nowrap}.recent-positive{color:#7ee6b4}.recent-negative{color:#ff9eae}
.wheel-layout{display:block;max-width:790px;margin:0 auto}.wheel-layout .wheelbox{width:100%;padding:clamp(22px,4vw,38px)}.wheel-layout .wheel{width:min(390px,74vw);margin:22px auto 25px}.wheel-layout .wheel-label{--radius:130px}.wheel-layout .wheel-result{margin-top:10px}.wheel-layout .wheelbox>p.small{max-width:560px;margin:14px auto 0}
.coin{position:relative;width:166px;height:166px;border:0;padding:9px;border-radius:50%;background:linear-gradient(135deg,#fff0a8,#a9682c 18%,#ffe7a0 34%,#805020 51%,#f7d477 68%,#9b5e28 84%,#fff0a8);box-shadow:0 18px 34px #0009,0 0 35px #e4c07835,inset 0 2px 4px #fff9;color:white;font-size:0}
.coin:before{content:"";position:absolute;inset:4px;border-radius:50%;border:1px solid #fff9;pointer-events:none}.coin:after{content:"✦";position:absolute;inset:15px;border-radius:50%;display:grid;place-items:center;border:2px solid #f8e3a0;color:#fff7d1;font-size:48px;text-shadow:0 2px 8px #0008;background:radial-gradient(circle at 32% 25%,#ff9999,#cb2448 50%,#64162d);box-shadow:inset 0 0 0 5px #ffffff18,inset 0 0 25px #0008}.coin.green:after{background:radial-gradient(circle at 32% 25%,#a1f4bd,#178b61 50%,#064633)}
.coin.flipping{animation:coinflip 2.2s cubic-bezier(.16,.76,.14,1)}.coin-stage{min-height:215px}
@media(max-width:820px){.home-hero{min-height:290px}.hero-orbit{right:-75px;opacity:.65}.home-lower-grid{grid-template-columns:1fr}}
@media(max-width:600px){.home-hero{padding:25px 21px;min-height:300px}.hero-orbit{right:-150px;opacity:.35}.hero-copy h1{font-size:39px}.hero-copy>p{max-width:290px}.game-grid{grid-template-columns:1fr}.game-card{min-height:330px}.home-lower-grid{grid-template-columns:1fr}.promo-inline{flex-direction:column}.online-pill{right:10px;bottom:10px;padding:9px 11px;font-size:8px}.online-pill b{font-size:13px}.wheel-layout .wheel{width:min(310px,75vw)}.wheel-layout .wheel-label{--radius:105px}}

/* Precision motion + centered wheel */
.wheel-layout{display:flex!important;justify-content:center;align-items:center;width:100%;max-width:100%;margin:0 auto}
.wheel-layout>.wheelbox{width:min(100%,850px);max-width:850px;margin:0 auto!important;justify-self:center}
.wheel-layout .wheel{margin:22px auto 25px;transform-origin:50% 50%;will-change:transform}
.wheel.spinning{will-change:transform}
.coin{transform-style:preserve-3d;perspective:900px;position:relative;overflow:visible}
.coin:before{inset:5px;border:2px solid #fff9;box-shadow:inset 0 0 0 5px #0002,inset 0 0 15px #fff8}
.coin:after{inset:13px;font-size:50px;backface-visibility:hidden;transform:translateZ(2px);text-shadow:0 2px 3px #351019,0 0 14px #fff9}
.coin.flipping{animation:coinflipPremium 2.2s cubic-bezier(.12,.78,.12,1) both}
@keyframes coinflipPremium{
  0%{transform:translateY(0) rotateX(0deg) rotateZ(-8deg) scale(1)}
  12%{transform:translateY(-28px) rotateX(540deg) rotateZ(9deg) scale(1.09)}
  28%{transform:translateY(-52px) rotateX(1260deg) rotateZ(-8deg) scale(1.14)}
  48%{transform:translateY(-43px) rotateX(2160deg) rotateZ(7deg) scale(1.12)}
  68%{transform:translateY(-25px) rotateX(2880deg) rotateZ(-5deg) scale(1.08)}
  84%{transform:translateY(-8px) rotateX(3240deg) rotateZ(2deg) scale(1.03)}
  94%{transform:translateY(2px) rotateX(3420deg) rotateZ(-1deg) scale(.99)}
  100%{transform:translateY(0) rotateX(3600deg) rotateZ(0) scale(1)}
}
.coin-stage{perspective:1000px;min-height:230px}
@media(min-width:900px){.wheel-layout .wheelbox{padding:38px 48px}.wheel-layout .wheel{width:390px}}
@media(prefers-reduced-motion:reduce){.coin.flipping{animation-duration:.01ms}.online-dot{animation:none}}

/* Final wheel alignment and spin controls */
.wheel-layout{display:flex!important;justify-content:center!important;align-items:flex-start!important;width:100%!important;max-width:none!important;margin:0 auto!important}
.wheel-layout>.wheelbox{display:block;width:min(100%,850px)!important;max-width:850px!important;margin:0 auto!important;float:none!important}
.wheel-layout .wheel{margin-left:auto!important;margin-right:auto!important;transform-origin:50% 50%;will-change:transform}
.wheel-layout #speed-up{min-width:190px;min-height:44px;border-radius:13px;font-weight:850;cursor:pointer}
.wheel-layout #speed-up:disabled{opacity:.8;cursor:default}

/* Viewport-safe wheel sizing: never let the wheel spill outside the game panel */
.wheel-layout{width:100%;min-width:0;padding:0 10px;box-sizing:border-box}
.wheel-layout>.wheelbox{box-sizing:border-box;width:min(850px,100%);min-width:0;padding:clamp(14px,3vw,38px)}
.wheel-layout .wheel{box-sizing:border-box;width:min(390px,calc(100vw - 112px),100%);max-width:100%;height:auto;aspect-ratio:1;margin:18px auto 22px}
.wheel-layout .wheel-label{--radius:min(31vw,155px)!important;max-width:24%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:clamp(11px,2.4vw,20px)}
@media(max-width:720px){
 .wheel-layout{padding:0 2px}
 .wheel-layout>.wheelbox{padding:16px 12px}
 .wheel-layout .wheel{width:min(340px,calc(100vw - 64px),100%);border-width:7px}
 .wheel-layout .wheel-label{--radius:min(31vw,125px)!important;font-size:clamp(10px,3vw,16px);min-width:0}
}
@media(max-width:380px){
 .wheel-layout .wheel{width:calc(100vw - 58px);border-width:6px}
 .wheel-layout .wheel-label{--radius:29vw!important;font-size:10px}
}
/* Two real coin faces: red on the front, green on the reverse (and vice versa). */
.coin:before,.coin:after{content:"✦";position:absolute;inset:13px;border-radius:50%;display:grid;place-items:center;border:2px solid #f8e3a0;color:#fff7d1;font-size:50px;text-shadow:0 2px 8px #0008;box-shadow:inset 0 0 0 5px #ffffff18,inset 0 0 25px #0008;backface-visibility:hidden}
.coin:after{background:radial-gradient(circle at 32% 25%,#ff9999,#cb2448 50%,#64162d);transform:translateZ(2px)}
.coin:before{background:radial-gradient(circle at 32% 25%,#a1f4bd,#178b61 50%,#064633);transform:rotateY(180deg) translateZ(2px)}
.coin.green:after{background:radial-gradient(circle at 32% 25%,#a1f4bd,#178b61 50%,#064633)}
.coin.green:before{background:radial-gradient(circle at 32% 25%,#ff9999,#cb2448 50%,#64162d)}
.coin.flipping{animation:coinflipTwoSided 2.2s cubic-bezier(.12,.78,.12,1) both}
@keyframes coinflipTwoSided{
 0%{transform:translateY(0) rotateY(0deg) rotateZ(-8deg) scale(1)}
 18%{transform:translateY(-34px) rotateY(900deg) rotateZ(9deg) scale(1.12)}
 42%{transform:translateY(-48px) rotateY(1980deg) rotateZ(-8deg) scale(1.15)}
 68%{transform:translateY(-27px) rotateY(2880deg) rotateZ(6deg) scale(1.09)}
 88%{transform:translateY(-7px) rotateY(3420deg) rotateZ(-2deg) scale(1.02)}
 100%{transform:translateY(0) rotateY(3600deg) rotateZ(0) scale(1)}
}

/* Desktop: keep the wheel full size and make only its surrounding panel compact. */
@media(min-width:900px){
 .wheel-layout>.wheelbox{width:min(100%,660px)!important;max-width:660px!important;padding:28px 30px!important}
 .wheel-layout .wheel{width:390px!important;max-width:100%!important}
 .wheel-layout .wheel-label{--radius:145px!important;max-width:25%!important;font-size:clamp(12px,1.25vw,18px)!important;white-space:nowrap;overflow:visible;text-overflow:clip}
}
/* Keep multiplier labels inside the wheel and readable on smaller screens too. */
.wheel-layout .wheel-label{font-variant-numeric:tabular-nums;max-width:27%;}


/* Responsive wheel: keep the complete circle and every multiplier inside the game panel */
.wheel-layout,
.wheel-layout *{box-sizing:border-box}
.wheel-layout{width:100%;min-width:0;padding:0 8px;overflow:visible}
.wheel-layout>.wheelbox{width:min(760px,100%);max-width:760px;min-width:0;margin-inline:auto;padding:clamp(14px,2.5vw,28px)}
.wheel-layout .wheel{container-type:inline-size;width:min(360px,calc(100vw - 72px),100%);max-width:100%;height:auto;aspect-ratio:1;margin:18px auto 22px;border-width:clamp(5px,1.3vw,8px)}
.wheel-layout .wheel-label{--radius:32cqi!important;max-width:28%;min-width:0;white-space:nowrap;overflow:visible;text-overflow:clip;font-size:clamp(11px,3.8cqi,19px);letter-spacing:-.3px}
.wheel-layout .wheel:after{width:22%;height:22%;font-size:clamp(25px,12cqi,46px)}
@media(max-width:720px){
 .wheel-layout{padding:0 2px}
 .wheel-layout>.wheelbox{padding:14px 10px}
 .wheel-layout .wheel{width:min(340px,calc(100vw - 52px),100%);margin:14px auto 18px}
 .wheel-layout .wheel-label{--radius:32cqi!important;font-size:clamp(10px,3.8cqi,16px)}
}
@media(max-width:380px){
 .wheel-layout>.wheelbox{padding:12px 7px}
 .wheel-layout .wheel{width:min(300px,calc(100vw - 38px),100%)}
 .wheel-layout .wheel-label{font-size:10px}
}

/* Compact game panel: preserve wheel diameter, reduce the surrounding window */
.wheel-layout{width:100%;max-width:100%;margin:0 auto;padding:0!important;align-items:flex-start}
.wheel-layout>.wheelbox{
  width:min(620px,100%)!important;
  max-width:620px!important;
  padding:12px 18px 16px!important;
  margin:0 auto!important;
  border-radius:20px;
}
.wheel-layout .wheel{
  width:390px!important;
  max-width:390px!important;
  height:390px!important;
  margin:10px auto 12px!important;
  border-width:8px;
}
.wheel-layout .wheel-label{--radius:130px!important}
.wheel-layout .wheelbox h1,
.wheel-layout .wheelbox h2{margin-bottom:7px}
.wheel-layout .wheelbox .balance{margin:0 0 7px;line-height:1.05}
.wheel-layout .wheel-result{min-height:24px;margin:2px 0 6px;font-size:18px}
.wheel-layout .wheelbox p{margin:5px 0 8px}
.wheel-layout .wheelbox .btn,
.wheel-layout .wheelbox button{min-height:40px;padding:9px 16px}
.wheel-layout .wheelbox .field{min-height:42px;margin:5px 0 9px;padding:9px 13px}
@media(min-width:721px) and (max-height:900px){
 .wheel-layout>.wheelbox{padding-top:8px!important;padding-bottom:10px!important}
 .wheel-layout .wheel{margin-top:5px!important;margin-bottom:7px!important}
 .wheel-layout .wheelbox h1,
 .wheel-layout .wheelbox h2{font-size:clamp(23px,3vw,30px);margin-bottom:5px}
 .wheel-layout .wheel-result{min-height:20px;margin:0 0 4px}
 .wheel-layout .wheelbox p{margin:3px 0 6px}
}
@media(max-width:720px){
 .wheel-layout>.wheelbox{width:100%!important;max-width:100%!important;padding:12px 10px 14px!important}
 .wheel-layout .wheel{width:min(390px,calc(100vw - 42px))!important;height:auto!important;aspect-ratio:1}
 .wheel-layout .wheel-label{--radius:32cqi!important}
}

/* RADMAIL SPIN polish: compact wheel, premium coin, clearer navigation */
.wheel-layout>.wheelbox{width:min(100%,700px)!important;max-width:700px!important;padding:20px 24px!important}
.wheel-layout .wheel{width:min(270px,calc(100vw - 72px))!important;height:auto!important;aspect-ratio:1;margin:10px auto 13px!important}
.wheel-layout .wheel-label{--radius:37cqi!important;font-size:clamp(10px,3.2cqi,15px)}
.online-pill{left:16px!important;right:auto!important;top:14px!important;bottom:auto!important;padding:10px 14px!important}
@media(max-width:600px){
 .online-pill{top:8px!important;left:8px!important;padding:7px 10px!important;font-size:8px!important}
 .wheel-layout>.wheelbox{padding:14px 10px!important}
 .wheel-layout .wheel-label{--radius:36cqi!important;font-size:clamp(9px,3.4cqi,13px)}
 .wheel-layout .wheel{width:min(245px,calc(100vw - 64px))!important}
}
.coin{width:154px!important;height:154px!important;border:0!important;border-radius:50%;position:relative;isolation:isolate;
 background:radial-gradient(circle at 34% 26%,#fff5cf 0 3%,#f8d77e 12%,#b87825 39%,#60320d 72%,#e6b64e 100%)!important;
 box-shadow:0 0 0 5px #f7d88a,0 0 0 9px #8d5b22,0 12px 35px #000b,0 0 32px #e6b64e88,inset 0 0 0 3px #fff8!important;
 color:#fff!important;font-size:0!important;
}
.coin:before{content:"";position:absolute;inset:10px!important;border:2px solid #fff9!important;border-radius:50%;box-shadow:inset 0 0 0 3px #5b330a88,inset 0 0 18px #fff8!important;background:linear-gradient(145deg,#ffffff22,#00000022);z-index:0}
.coin:after{content:"✦";position:absolute;inset:19px!important;border:2px solid #fff9;border-radius:50%;display:grid;place-items:center;font-size:54px!important;font-weight:900;color:#fff9;text-shadow:0 2px 4px #351019,0 0 15px #fff;z-index:1;backface-visibility:hidden;transform:translateZ(2px)}
.coin.red{background:radial-gradient(circle at 32% 24%,#ffb4c0 0%,#ed456a 20%,#b71943 55%,#5a102c 100%)!important}
.coin.green{background:radial-gradient(circle at 32% 24%,#c2ffd9 0%,#51d58d 20%,#13824c 55%,#06452e 100%)!important}
.coin.red:after{content:"R"}
.coin.green:after{content:"G"}
.coin-stage{min-height:250px!important;display:grid;place-items:center}
.home-hero{border:1px solid #ffffff20;box-shadow:0 24px 70px #0006}
.game-card{transition:transform .2s ease,border-color .2s ease,box-shadow .2s ease}
.game-card:hover{transform:translateY(-4px);border-color:#b86cff88;box-shadow:0 18px 45px #0007}
.adm-sidebar{position:sticky;top:16px;align-self:start}
.adm-nav{transition:background .18s ease,border-color .18s ease}
.adm-nav:hover{background:#a855f71c;border-color:#a855f755}
.adm-table-wrap{overflow-x:auto}
.adm-table{min-width:720px}
@media(prefers-reduced-motion:reduce){.game-card,.adm-nav{transition:none}}
.account-chip{display:inline-flex;align-items:center;gap:6px;padding:7px 11px;border:1px solid #a78bfa55;border-radius:999px;background:#8b5cf622;color:#e9ddff;font-size:12px;font-weight:850;letter-spacing:.2px;box-shadow:inset 0 1px #ffffff12}
.navlinks a{transition:color .18s,background .18s}.navlinks a:hover{color:#fff;background:#ffffff0c}
.coin-outcome{margin:12px auto;padding:13px 16px;max-width:430px;border:1px solid #8ce7bb66;border-radius:14px;background:#0e9f6e20;color:#b9ffda;font-weight:850;text-align:center}


/* RADMAIL 2026 — complete visual refresh */
:root{--bg:#080d18;--panel:#111b2c;--line:#263b55;--purple:#4de0c1;--pink:#70a8ff;--muted:#9aacc3;--text:#f4f8ff;--cyan:#62e8d0}
html{background:#080d18}
body{background:radial-gradient(ellipse at 8% -10%,#146b7050 0,transparent 36%),radial-gradient(ellipse at 100% 0%,#315ca744 0,transparent 34%),linear-gradient(155deg,#080d18 0%,#0b1423 52%,#080d18 100%);color:#f4f8ff;font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif}
body:before{opacity:.12;background-size:32px 32px}
.wrap{width:min(1240px,100%);padding:24px clamp(14px,3vw,34px) 48px}
.nav{position:relative;display:flex;align-items:center;justify-content:space-between;padding:13px 18px;margin-bottom:28px;border:1px solid #29435c;border-radius:17px;background:#0d1928ef;backdrop-filter:blur(20px);box-shadow:0 12px 35px #0005,inset 0 1px #ffffff0b}
.brand{font-size:23px;letter-spacing:2.4px;text-shadow:none}.brand b{color:#55e2c5;text-shadow:0 0 18px #42d9c477}
.navlinks{gap:8px}.navlinks a{padding:9px 12px;border-radius:10px;color:#c1d0e3;font-size:13px}.navlinks a:hover{background:#193149;color:#72f0d4;text-shadow:none}
.panel{background:linear-gradient(145deg,#142238f5,#0e1929f7 76%);border:1px solid #29435e;border-radius:19px;padding:clamp(18px,2.7vw,28px);box-shadow:0 18px 48px #0005,inset 0 1px #ffffff0c}
.panel:before{background:linear-gradient(90deg,transparent,#58dfc577,transparent)}
.grid{gap:18px}h1,h2,h3{letter-spacing:-.7px;color:#f5f8ff}h1{font-size:clamp(27px,4vw,39px);font-weight:900}h2{font-size:clamp(20px,2.5vw,25px)}
p{color:#c1cfe0}.muted{color:#9aacc3}.balance{color:#65e8cc;text-shadow:0 0 24px #31c9a52c}
.btn,button{min-height:46px;padding:11px 20px;border:1px solid #70f1d2;border-radius:12px;background:linear-gradient(110deg,#159b87,#36c9a9);color:#061a1b;font-weight:900;box-shadow:0 8px 24px #16a08538}
.btn:hover,button:hover{color:#061a1b;filter:brightness(1.09);box-shadow:0 12px 30px #16a08555}
.btn.secondary,button.secondary{color:#dce9f7;background:#1a2b41;border:1px solid #38536e;box-shadow:none}
.field{min-height:47px;border:1px solid #304963;background:#091525;color:#f4f8ff;border-radius:11px;padding:11px 14px}
.field:focus{border-color:#55ddbf;box-shadow:0 0 0 3px #55ddbf20}
a{color:#6ee6cc}a:hover{color:#c5fff2}
.game-card{border:1px solid #2b4862!important;border-radius:18px!important;background:linear-gradient(145deg,#172941,#101c2e)!important;box-shadow:0 14px 36px #0004!important}
.game-card:hover{transform:translateY(-3px);border-color:#54d9bf!important;box-shadow:0 18px 42px #0006!important}
.home-hero{border:1px solid #2e5368!important;border-radius:22px!important;background:radial-gradient(ellipse at 88% 5%,#1b7c7444,transparent 40%),linear-gradient(130deg,#142b3c,#101b2c 70%)!important;box-shadow:0 24px 60px #0006!important}
.account-chip,.online-pill{border:1px solid #3b8f82;background:#103b3b;color:#8ef3d8;box-shadow:none;border-radius:999px}
.adm-sidebar{border:1px solid #29435e;border-radius:17px;background:#101d2e;padding:12px}
.adm-nav{border-radius:10px}.adm-nav:hover{background:#1b3d4c;border-color:#4cd9bc}
.adm-table-wrap{border:1px solid #2a435d;border-radius:13px}.adm-table th{background:#172a40;color:#a8f4e3}.adm-table td{border-color:#263d54}
.wheel{border-color:#d6fff5;box-shadow:0 0 0 5px #176e68,0 0 42px #30d9b866,inset 0 0 25px #fff3}
.wheel:after{background:radial-gradient(circle,#244a50,#102331);border-color:#c8fff0}
.wheel-result{color:#83f2d9;text-shadow:0 0 14px #35c9a966}
.coin-outcome{border-color:#4baf91;background:#0b5b4b38;color:#a5f8df}
hr{border:0;border-top:1px solid #294158}table{color:#dce8f6}input[type=checkbox]{accent-color:#36c9a9}::selection{background:#35c9a966;color:white}
@media(max-width:720px){.wrap{padding:12px 12px 34px}.nav{align-items:flex-start;flex-direction:column;gap:10px;padding:12px 14px;margin-bottom:18px}.navlinks{width:100%;gap:5px}.navlinks a{padding:8px 9px;font-size:12px}.panel{border-radius:16px;padding:17px}.grid{grid-template-columns:1fr}.btn,button{width:100%}}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{scroll-behavior:auto!important;animation-duration:.01ms!important;transition-duration:.01ms!important}}


/* HOME SCREEN — RADMAIL dashboard redesign */
.dashboard-hero{position:relative;overflow:hidden;padding:clamp(22px,4vw,42px);border:1px solid #326477;border-radius:25px;background:radial-gradient(ellipse at 86% 8%,#28c5a52b,transparent 36%),linear-gradient(125deg,#142c40,#0e1b2c 62%,#102b36);box-shadow:0 24px 60px #0006}
.dashboard-hero:after{content:"";position:absolute;width:310px;height:310px;right:-110px;top:-150px;border:1px solid #70e8d322;border-radius:50%;box-shadow:0 0 0 28px #70e8d20a,0 0 0 58px #70e8d208;pointer-events:none}
.dash-hero-top{display:flex;justify-content:space-between;align-items:center;gap:20px;position:relative;z-index:1}
.dash-eyebrow,.dash-overline{font-size:10px;font-weight:950;letter-spacing:1.8px;color:#7fe8d3}
.dash-eyebrow{display:flex;align-items:center;gap:9px}
.dash-live-dot{width:7px;height:7px;border-radius:50%;background:#57e2bd;box-shadow:0 0 12px #57e2bd}
.dashboard-hero h1{font-size:clamp(30px,5vw,52px);line-height:1.06;margin:18px 0 12px;letter-spacing:-1.7px}
.dashboard-hero h1 em{font-style:normal;color:#66e4cb}
.dashboard-hero p{color:#b4c7d9;max-width:520px;margin:0}
.dash-hero-mark{width:112px;height:112px;flex:0 0 112px;border:1px solid #69e4cd77;border-radius:30px;display:grid;place-items:center;position:relative;transform:rotate(8deg);background:linear-gradient(145deg,#1d5960,#102b40);box-shadow:0 0 55px #4bd8ba24,inset 0 1px #ffffff30}
.dash-hero-mark span{font-size:66px;font-weight:1000;line-height:1;color:#9cf5e1;text-shadow:0 4px 20px #2dd5b588}
.dash-hero-mark i{position:absolute;right:9px;top:7px;color:#fff;font-style:normal;font-size:19px}
.dash-stats{display:flex;align-items:end;justify-content:space-between;gap:16px;margin-top:30px;position:relative;z-index:1}
.dash-balance-card{padding:15px 19px;border:1px solid #477b7d88;border-radius:15px;background:#081b2b99;min-width:min(100%,290px)}
.dash-stat-label{display:block;color:#9bb7c8;font-size:10px;font-weight:900;letter-spacing:1.4px}
.dash-balance-card strong{display:block;font-size:clamp(29px,4vw,39px);line-height:1.25;color:#8cf0d9;letter-spacing:-1px;margin:3px 0}
.dash-balance-card strong small{font-size:17px}
.dash-stat-note{font-size:11px;color:#8ca8ba}
.dash-profile-link{font-size:12px;font-weight:850;color:#c5f9ee;border:1px solid #4e8d8a;border-radius:11px;padding:11px 14px;background:#0d3440}
.dash-profile-link b{margin-left:10px;color:#71e6ce}
.dash-games-section{margin-top:32px}
.dash-section-title{display:flex;justify-content:space-between;align-items:end;gap:12px;margin-bottom:15px}
.dash-section-title h2{margin:5px 0 0;font-size:25px}
.dash-count{border:1px solid #34546b;border-radius:8px;padding:6px 9px;color:#a6c5d6;font-size:10px;font-weight:900;letter-spacing:1px}
.dash-game-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:17px}
.dash-game{position:relative;display:flex;flex-direction:column;min-width:0;min-height:320px;overflow:hidden;border:1px solid #2b5066;border-radius:19px;padding:17px 19px 18px;background:linear-gradient(145deg,#152b42,#101c2e);color:#f5fbff;box-shadow:0 16px 38px #0004;transition:transform .2s,border-color .2s,box-shadow .2s}
.dash-game:hover{color:white;transform:translateY(-4px);border-color:#5bd9bd;box-shadow:0 20px 46px #0006}
.dash-wheel{background:radial-gradient(ellipse at 50% 48%,#673bb02c,transparent 45%),linear-gradient(145deg,#1b2445,#111b31)}
.dash-coin{background:radial-gradient(ellipse at 50% 48%,#24a98b26,transparent 45%),linear-gradient(145deg,#143b42,#101e30)}
.dash-game-meta{display:flex;justify-content:space-between;align-items:center;color:#91aabd;font-size:10px;font-weight:950;letter-spacing:1.3px}
.dash-game-meta b{font-size:20px;color:#75e8d0}
.dash-wheel-visual,.dash-coin-visual{height:190px;display:grid;place-items:center;position:relative;overflow:hidden}
.dash-wheel-ring{width:142px;height:142px;border-radius:50%;display:grid;place-items:center;position:relative;background:conic-gradient(#67e7d0 0 45deg,#3277a0 45deg 90deg,#9d72ed 90deg 135deg,#234d77 135deg 180deg,#54d7bb 180deg 225deg,#58449b 225deg 270deg,#76a9ed 270deg 315deg,#1a6a72 315deg);border:7px solid #d4fff4;box-shadow:0 0 0 5px #254d67,0 0 42px #58d9c477;animation:dash-wheel-idle 18s linear infinite}
.dash-wheel-ring:before{content:"";position:absolute;inset:10px;border:1px solid #ffffff99;border-radius:50%}
.dash-wheel-core{width:53px;height:53px;border-radius:50%;display:grid;place-items:center;background:radial-gradient(circle,#31616b,#102b3d);border:3px solid #e1fff7;color:#eafffa;font-size:28px;box-shadow:0 0 18px #fff7}
.dash-orbit-dot{position:absolute;width:11px;height:11px;border-radius:50%;background:#a7fff0;box-shadow:0 0 20px #8affeb;transform:translate(78px,-62px)}
@keyframes dash-wheel-idle{to{transform:rotate(360deg)}}
.dash-coin-shadow{position:absolute;width:126px;height:23px;border-radius:50%;background:#0007;filter:blur(8px);transform:translateY(62px)}
.dash-coin-disc{width:126px;height:126px;border-radius:50%;display:grid;place-items:center;background:radial-gradient(circle at 30% 23%,#e5fff7,#6ce0c7 22%,#187c7a 58%,#092c3d 100%);border:8px ridge #c8fff0;box-shadow:0 0 0 5px #285e66,0 16px 28px #0008,0 0 35px #48d6bd55;transform:rotate(-12deg)}
.dash-coin-disc span{width:81px;height:81px;border:2px solid #d7fff4;border-radius:50%;display:grid;place-items:center;color:#effffb;font-size:43px;font-weight:1000;text-shadow:0 3px 8px #063a3a}
.dash-coin-spark{position:absolute;color:#a9ffed;font-size:25px;font-style:normal;text-shadow:0 0 15px #8affeb}
.dash-coin-spark.one{top:32px;left:25%}.dash-coin-spark.two{right:22%;bottom:32px}
.dash-game-copy{display:flex;align-items:end;justify-content:space-between;gap:12px;margin-top:auto}
.dash-game-copy h3{margin:0 0 6px;font-size:19px}.dash-game-copy p{margin:0;color:#9fb4c8;font-size:12px;line-height:1.5;max-width:270px}
.dash-enter{white-space:nowrap;color:#83ead4;font-size:10px;font-weight:950;letter-spacing:1px}.dash-enter b{font-size:17px;margin-left:4px}
.dash-bottom-grid{display:grid;grid-template-columns:minmax(0,.9fr) minmax(0,1.1fr);gap:17px;margin-top:18px}
.dash-widget{min-width:0;border:1px solid #2b465e;border-radius:17px;padding:18px;background:linear-gradient(145deg,#142338,#0f1b2b)}
.dash-widget-heading{display:flex;align-items:center;gap:12px}.dash-widget-heading h3{font-size:17px;margin:3px 0 0}
.dash-widget-icon{width:39px;height:39px;flex:0 0 39px;border:1px solid #3e827e;border-radius:12px;background:#123b40;color:#8cf0d9;display:grid;place-items:center;font-size:21px;font-weight:900}
.dash-widget>p{font-size:12px;color:#9db1c4;margin:13px 0}
.dash-promo-form{display:flex;gap:8px;align-items:center}.dash-promo-form .field{margin:0;min-width:0;flex:1;font-size:12px}.dash-promo-form button{white-space:nowrap;padding:10px 13px;font-size:11px;min-height:44px}
.dash-activity-list{margin-top:13px}.dash-activity-row{display:flex;align-items:center;gap:10px;padding:10px 0;border-top:1px solid #263d53;min-width:0}
.dash-activity-symbol{width:31px;height:31px;flex:0 0 31px;border-radius:10px;display:grid;place-items:center;background:#282c53;color:#c8b9ff}
.dash-activity-symbol.coin-symbol{background:#123d3d;color:#80ebd3}
.dash-activity-row>div{min-width:0;flex:1}.dash-activity-row b{display:block;font-size:12px;color:#e7f0fa}.dash-activity-row small{display:block;color:#8ea5b9;font-size:10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dash-activity-row strong{font-size:12px;white-space:nowrap}.dash-empty{font-size:12px;color:#8ea5b9;margin:17px 0 3px}
@media(max-width:720px){.dash-hero-top{align-items:flex-start}.dash-hero-mark{width:76px;height:76px;flex-basis:76px;border-radius:22px}.dash-hero-mark span{font-size:46px}.dash-stats{align-items:stretch;flex-direction:column;margin-top:22px}.dash-profile-link{text-align:center}.dash-game-grid,.dash-bottom-grid{grid-template-columns:1fr}.dash-game{min-height:300px}.dash-game-copy{align-items:flex-start;flex-direction:column}.dash-promo-form{align-items:stretch;flex-direction:column}.dash-promo-form button{width:100%}.dash-section-title h2{font-size:22px}}
@media(prefers-reduced-motion:reduce){.dash-wheel-ring{animation:none}}

/* Crash mini-game */
.dash-game-grid{grid-template-columns:repeat(3,minmax(0,1fr))}
.dash-crash{background:radial-gradient(ellipse at 50% 48%,#168b7a30,transparent 52%),linear-gradient(145deg,#123b3d,#101c2e)}
.dash-crash-visual{height:190px;display:grid;place-items:center}
.crash-mini-chart{position:relative;width:90%;max-width:250px;height:120px;padding:8px;border:1px solid #326b68;border-radius:14px;background:linear-gradient(145deg,#092a32,#0d2532);box-shadow:0 0 35px #39c7a522}
.crash-mini-chart svg{width:100%;height:100%}.crash-mini-chart strong{position:absolute;left:15px;top:10px;color:#7df0d1;font-size:23px;text-shadow:0 0 15px #43d5b6}
.crash-panel{max-width:850px;margin:0 auto}.crash-topline{display:flex;justify-content:space-between;color:#91b8c5;font-size:11px;font-weight:950;letter-spacing:1.5px;margin-bottom:16px}
.crash-live{color:#77e9c9}.crash-screen{height:330px;position:relative;overflow:hidden;border:1px solid #2c5964;border-radius:17px;background:linear-gradient(180deg,#0b2031,#071725);margin:18px 0;padding:16px}
.crash-grid{position:absolute;inset:0;background-image:linear-gradient(#2c607333 1px,transparent 1px),linear-gradient(90deg,#2c607333 1px,transparent 1px);background-size:35px 35px;mask-image:linear-gradient(to top,#000,transparent 90%)}
.crash-status{position:absolute;top:15px;left:18px;color:#9bb6c7;font-size:10px;font-weight:950;letter-spacing:1.4px}
.crash-multiplier{position:absolute;top:42%;left:0;right:0;text-align:center;transform:translateY(-50%);font-size:clamp(46px,10vw,76px);font-weight:1000;letter-spacing:-3px;color:#7af0d2;text-shadow:0 0 28px #41d5b477}
.crash-chart{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
#crash-line{fill:none;stroke:#72f1d0;stroke-width:5;stroke-linecap:round;filter:drop-shadow(0 0 8px #55e8c5)}
#crash-area{fill:#4be0bc22}
.crash-rocket{position:absolute;left:2%;bottom:7%;font-size:25px;color:#a6fff0;transform:rotate(-35deg);text-shadow:0 0 15px #5be8cc}
.crashed .crash-multiplier{color:#ff7189}
.crash-controls{display:flex;align-items:center;justify-content:space-between;gap:12px}
.crash-stake-info{color:#a7bacb}.crash-controls button{min-width:220px}
.crash-start-form{display:grid;grid-template-columns:1fr auto;align-items:end;gap:10px;max-width:520px}
.crash-start-form label{grid-column:1/-1;color:#9bb6c7;font-size:11px;font-weight:900;letter-spacing:1px}
.crash-start-form .field{margin:0}.crash-start-form button{white-space:nowrap}
@media(max-width:720px){.dash-game-grid{grid-template-columns:1fr}.dash-game{min-height:290px}}
@media(max-width:600px){.crash-screen{height:260px}.crash-controls{align-items:stretch;flex-direction:column}.crash-controls button{width:100%;min-width:0}.crash-start-form{grid-template-columns:1fr}.crash-start-form label{grid-column:auto}.crash-start-form button{width:100%}}
"""


CSS += r"""
/* Shared chat docked on the left on desktop */
.site-chat{position:fixed;z-index:50;right:18px;left:auto;top:50%;transform:translateY(-50%);width:292px;height:min(570px,76vh);display:flex;flex-direction:column;background:#0b1c2b;border:1px solid #31566a;border-radius:17px;box-shadow:0 18px 55px #0008;overflow:hidden;color:#effaff}
.site-chat-head{display:flex;align-items:center;justify-content:space-between;padding:13px 14px;background:linear-gradient(120deg,#15364a,#102538);border-bottom:1px solid #29485b}
.site-chat-head b{display:block;font-size:14px}.site-chat-head small{display:block;color:#8daabd;font-size:10px;margin-top:3px}
.site-chat-head button{border:0;background:#234356;color:white;border-radius:8px;width:28px;height:26px;font-size:17px;cursor:pointer}
.site-chat-messages{padding:12px;display:flex;flex-direction:column;gap:9px;overflow:auto;flex:1;min-height:0}
.site-chat-msg{padding:8px 10px;background:#142b3b;border:1px solid #23475a;border-radius:10px;overflow-wrap:anywhere;font-size:12px}
.site-chat-msg b{display:block;color:#78dfca;font-size:11px;margin-bottom:3px}.chat-nick-gift{border:0;padding:0;background:transparent;color:#78dfca;font:inherit;font-weight:900;cursor:pointer;text-decoration:underline;text-decoration-style:dotted;text-underline-offset:3px}.chat-nick-gift:hover{color:#fff}.site-chat-msg time{display:block;color:#7895a8;font-size:9px;margin-top:4px}
.site-chat-empty{color:#8daabd;font-size:12px;text-align:center;margin:auto}
.site-chat-form{display:flex;gap:6px;padding:10px;border-top:1px solid #29485b;background:#102638}
.site-chat-form input{min-width:0;flex:1;background:#091724;color:white;border:1px solid #31566a;border-radius:9px;padding:10px;font:inherit;font-size:12px}
.chat-admin-tag{display:inline-block;margin-left:5px;padding:2px 5px;border-radius:5px;background:#7f1d1d;color:#fecaca;font-size:9px;font-weight:900;letter-spacing:.5px;vertical-align:1px}.site-chat-form button{width:38px;border:0;border-radius:9px;background:#39bda8;color:#06231f;font-weight:900;cursor:pointer}
.site-chat.is-collapsed{height:auto}.site-chat.is-collapsed .site-chat-messages,.site-chat.is-collapsed .site-chat-form{display:none}
.player-profile-backdrop{position:fixed;inset:0;z-index:1000;background:#020914cc;display:none;align-items:center;justify-content:center;padding:16px}
.player-profile-backdrop.open{display:flex}.player-profile{width:min(480px,100%);max-height:85vh;overflow:auto;background:linear-gradient(145deg,#102b40,#081725);border:1px solid #3b657b;border-radius:20px;padding:20px;color:#effaff;box-shadow:0 24px 80px #000b}
.player-profile-head{display:flex;align-items:center;justify-content:space-between;gap:12px}.player-profile-head h2{margin:0;font-size:21px}.player-profile-close{border:0;border-radius:9px;background:#25475b;color:white;padding:7px 11px;font-size:18px;cursor:pointer}
.player-profile-balance{margin:14px 0;padding:14px;border-radius:13px;background:#0a1c2b;border:1px solid #24465b}.player-profile-balance small{display:block;color:#9bb5c7;font-size:10px;letter-spacing:1px}.player-profile-balance strong{font-size:25px;color:#78dfca}
.player-profile-history{display:flex;flex-direction:column;gap:7px;max-height:250px;overflow:auto;margin-top:12px}.player-profile-game{display:flex;justify-content:space-between;gap:10px;padding:9px 10px;border-radius:10px;background:#142b3b;font-size:12px}.player-profile-game small{display:block;color:#9bb5c7;margin-top:3px}.player-profile-gift{display:flex;gap:8px;margin-top:15px}.player-profile-gift input{min-width:0;flex:1;background:#071522;color:white;border:1px solid #31566a;border-radius:9px;padding:11px}.player-profile-gift button{border:0;border-radius:9px;padding:0 14px;background:#42c7b1;color:#06231f;font-weight:900;cursor:pointer}.player-profile-note{color:#9bb5c7;font-size:11px;margin:9px 0 0}

@media(min-width:761px){.wrap{width:calc(100% - 360px);max-width:1100px;margin-left:auto;margin-right:320px;padding-left:24px;padding-right:24px;box-sizing:border-box}.site-chat{width:280px;right:14px;left:auto}.crash-panel{margin-left:0;margin-right:auto}}
@media(max-width:760px){.site-chat{left:10px;right:10px;bottom:10px;top:auto;transform:none;width:auto;height:270px;max-height:42vh}.site-chat.is-collapsed{width:180px;right:10px;left:auto;bottom:10px}.wrap{margin:0 auto;width:100%}}
"""
BASE = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{{ title or 'RADMAIL SPIN' }}</title><link rel="icon" type="image/png" href="{{ url_for('static', filename='favicon.png') }}?v=2"><link rel="shortcut icon" href="{{ url_for('static', filename='favicon.ico') }}?v=2"><style>""" + CSS + """</style></head><body><main class="wrap"><header class="nav"><a class="brand" href="/">RADMAIL <b>SPIN</b></a><div class="navlinks">{% if user %}<span class="account-chip" title="Вы вошли в этот аккаунт на данном устройстве">👤 {{user['username']}}</span><a href="/">Игра</a><a href="/leaderboard">Топ игроков</a>{% if user['is_admin'] %}<a href="/admin">Админ-панель</a>{% endif %}<a href="/logout">Выйти</a>{% else %}<a href="/login">Войти</a><a href="/register">Регистрация</a>{% endif %}</div></header>{% with messages=get_flashed_messages() %}{% for m in messages %}<div class="flash">{{m}}</div>{% endfor %}{% endwith %}{{ body|safe }}<div class="footer">RADMAIL SPIN · виртуальные ₽, без депозитов и вывода денег.</div></main>{% if user %}<aside id="site-chat" class="site-chat"><div class="site-chat-head"><div><b>Общий чат</b><small>Сообщения всех игроков</small></div><button type="button" id="site-chat-toggle" aria-label="Свернуть чат">—</button></div><div id="site-chat-messages" class="site-chat-messages"><p class="site-chat-empty">Загружаем сообщения…</p></div><form id="site-chat-form" class="site-chat-form"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input name="message" maxlength="300" autocomplete="off" placeholder="Написать сообщение…" required><button type="submit">➤</button></form></aside>{% endif %}{% if user %}<div id="player-profile-backdrop" class="player-profile-backdrop" role="dialog" aria-modal="true" aria-label="Профиль игрока"><section class="player-profile"><div class="player-profile-head"><h2 id="player-profile-name">Профиль игрока</h2><button class="player-profile-close" id="player-profile-close" type="button">×</button></div><div id="player-profile-content"><p class="muted">Загрузка профиля…</p></div><form id="player-profile-gift" class="player-profile-gift"><input type="number" name="amount" min="1" max="1000000" step="1" placeholder="Сумма подарка, ₽" required><button type="submit">Подарить</button></form><p class="player-profile-note" id="player-profile-note">Подарок спишется с твоего баланса и поступит игроку.</p></section></div><script>
(()=>{const modal=document.getElementById('player-profile-backdrop'),content=document.getElementById('player-profile-content'),title=document.getElementById('player-profile-name'),gift=document.getElementById('player-profile-gift'),note=document.getElementById('player-profile-note');let target='';
window.openPlayerProfile=async username=>{target=username;modal.classList.add('open');title.textContent=username;content.innerHTML='<p class="muted">Загрузка профиля…</p>';gift.style.display=username==={{user['username']|tojson}}?'none':'flex';note.textContent='Подарок спишется с твоего баланса и поступит игроку.';try{const r=await fetch('/profile/'+encodeURIComponent(username),{cache:'no-store'});const d=await r.json();if(!r.ok)throw Error(d.error||'Профиль не найден');title.textContent=d.username;content.innerHTML='<div class="player-profile-balance"><small>БАЛАНС ИГРОКА</small><strong>'+Number(d.balance).toLocaleString('ru-RU')+' ₽</strong><small>В игре с '+d.joined+'</small></div><b>История игр</b><div class="player-profile-history">'+(d.games.length?d.games.map(g=>'<div class="player-profile-game"><div><b>'+g.title+'</b><small>'+g.detail+' · '+g.date+'</small></div><strong style="color:'+(g.positive?'#83baff':'#ff8296')+'">'+g.result+'</strong></div>').join(''):'<p class="muted">Пока нет сыгранных игр.</p>')+'</div>';}catch(e){content.textContent=e.message;gift.style.display='none';}};
document.getElementById('player-profile-close').addEventListener('click',()=>modal.classList.remove('open'));modal.addEventListener('click',e=>{if(e.target===modal)modal.classList.remove('open');});document.addEventListener('keydown',e=>{if(e.key==='Escape')modal.classList.remove('open');});
gift.addEventListener('submit',async e=>{e.preventDefault();const amount=gift.elements.amount.value;if(!target||!amount)return;const data=new URLSearchParams();data.set('recipient',target);data.set('amount',amount);data.set('_csrf',document.querySelector('#site-chat-form [name="_csrf"]').value);const button=gift.querySelector('button');button.disabled=true;try{const r=await fetch('/chat/gift',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:data.toString()});const d=await r.json();note.textContent=d.message||'Не удалось отправить подарок.';if(r.ok)gift.reset();}catch(e){note.textContent='Ошибка соединения. Попробуй ещё раз.';}finally{button.disabled=false;}});
})();
</script>{% endif %}<div id="online-pill" class="online-pill" title="Количество активных посетителей за последние 70 секунд"><span class="online-dot"></span><span>СЕЙЧАС НА САЙТЕ</span><b id="online-count">{{ online }}</b></div><script>
(()=>{let busy=false;async function refreshOnline(){if(busy||document.visibilityState==='hidden')return;busy=true;try{const r=await fetch('/online-ping',{cache:'no-store',credentials:'same-origin'});if(r.ok){const d=await r.json();const n=document.getElementById('online-count');if(n)n.textContent=d.online;}}catch(e){}finally{busy=false;}}
refreshOnline();setInterval(refreshOnline,20000);document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')refreshOnline();});
})();
(()=>{const box=document.getElementById('site-chat');if(!box)return;const list=document.getElementById('site-chat-messages'),form=document.getElementById('site-chat-form'),toggle=document.getElementById('site-chat-toggle');let last=0,busy=false;
const esc=v=>String(v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function add(m){if(m.id<=last)return;last=Math.max(last,m.id);const el=document.createElement('div');el.className='site-chat-msg';const d=new Date(m.created_at*1000);el.innerHTML='<b><button type="button" class="chat-nick-gift" data-username="'+esc(m.username)+'" title="Нажми, чтобы подарить деньги">'+esc(m.username)+'</button>'+(m.is_admin?' <span class="chat-admin-tag">АДМИН</span>':'')+'</b>'+esc(m.message)+'<time>'+d.toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'})+'</time>';list.appendChild(el);while(list.children.length>100)list.removeChild(list.firstChild);list.scrollTop=list.scrollHeight;}
async function poll(){if(busy||document.visibilityState==='hidden')return;busy=true;try{const r=await fetch('/chat/messages?after='+last,{cache:'no-store'});if(r.ok){const d=await r.json();if(d.messages.length){if(list.querySelector('.site-chat-empty'))list.innerHTML='';d.messages.forEach(add);}}}catch(e){}finally{busy=false;}}
toggle.addEventListener('click',()=>{box.classList.toggle('is-collapsed');toggle.textContent=box.classList.contains('is-collapsed')?'+':'—';});list.addEventListener('click',async e=>{const nick=e.target.closest('.chat-nick-gift');if(!nick)return;openPlayerProfile(nick.dataset.username);});
form.addEventListener('submit',async e=>{e.preventDefault();const input=form.elements.message,value=input.value.trim();if(!value)return;const data=new URLSearchParams();data.set('message',value);data.set('_csrf',form.elements._csrf.value);input.disabled=true;try{const r=await fetch('/chat/send',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:data.toString()});const d=await r.json();if(r.ok&&d.ok){add(d.message);input.value='';}}catch(e){}finally{input.disabled=false;input.focus();}});
poll();setInterval(poll,2500);document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')poll();});
})();</script></body></html>"""

def touch_online():
    visitor_id=session.get("online_visitor_id")
    if not visitor_id:
        visitor_id=secrets.token_urlsafe(24)
        session["online_visitor_id"]=visitor_id
    now=int(time.time())
    with db() as c:
        c.execute("INSERT INTO online_visitors(visitor_id,last_seen) VALUES(?,?) "
                  "ON CONFLICT(visitor_id) DO UPDATE SET last_seen=excluded.last_seen",
                  (visitor_id,now))
        c.execute("DELETE FROM online_visitors WHERE last_seen<?",(now-180,))

def online_count():
    now=int(time.time())
    with db() as c:
        return c.execute("SELECT COUNT(*) FROM online_visitors WHERE last_seen>=?",(now-70,)).fetchone()[0]

@app.before_request
def track_online_visitors():
    if request.endpoint != "static":
        touch_online()



@app.route("/profile-view/<int:user_id>")
def player_profile_view(user_id):
    """Public read-only player profile; does not change the viewer's login identity."""
    with db() as c:
        player = c.execute(
            "SELECT id,username,balance,created_at FROM users WHERE id=? AND is_banned=0",
            (user_id,)
        ).fetchone()
        if not player:
            abort(404)
        games = []
        for row in c.execute(
            "SELECT prize_label,amount,created_at FROM spins WHERE user_id=? ORDER BY id DESC LIMIT 12",
            (user_id,)
        ).fetchall():
            games.append((row["created_at"], "Колесо", row["prize_label"],
                          ("+" if row["amount"] >= 0 else "") + str(row["amount"]) + " ₽"))
        for row in c.execute(
            "SELECT stake,won,created_at FROM coinflips WHERE user_id=? ORDER BY id DESC LIMIT 12",
            (user_id,)
        ).fetchall():
            result = "+" + str(row["stake"] * 2) + " ₽" if row["won"] else "−" + str(row["stake"]) + " ₽"
            games.append((row["created_at"], "Монетка", "Ставка " + str(row["stake"]) + " ₽", result))
        for row in c.execute(
            """SELECT b.stake,b.status,b.payout,b.created_at,r.id AS round_id
               FROM crash_bets b JOIN crash_rounds r ON r.id=b.round_id
               WHERE b.user_id=? ORDER BY b.id DESC LIMIT 12""",
            (user_id,)
        ).fetchall():
            result = "+" + str(row["payout"]) + " ₽" if row["status"] == "won" else "Проигрыш −" + str(row["stake"]) + " ₽"
            games.append((row["created_at"], "Crash", "Раунд #" + str(row["round_id"]), result))
    games.sort(key=lambda item: item[0], reverse=True)
    return page(render_template_string("""
      <section class="panel" style="max-width:760px;margin:auto">
        <p><a href="/leaderboard">← К таблице лидеров</a></p>
        <h1>Профиль игрока: {{ player['username'] }}</h1>
        <div class="adm-card" style="margin:16px 0;padding:18px">
          <small>БАЛАНС ИГРОКА</small>
          <h2>{{ '{:,}'.format(player['balance']).replace(',', ' ') }} ₽</h2>
          <small>В игре с {{ player['created_at']|datefmt }}</small>
        </div>
        <h2>История игр</h2>
        {% for game in games %}
          <div style="display:flex;justify-content:space-between;gap:12px;padding:12px 0;border-bottom:1px solid #ffffff20">
            <div><b>{{ game[1] }}</b><div class="muted">{{ game[2] }} · {{ game[0]|datefmt }}</div></div>
            <b>{{ game[3] }}</b>
          </div>
        {% else %}
          <p class="muted">Пока нет сыгранных игр.</p>
        {% endfor %}
      </section>
    """, player=player, games=games), "Профиль игрока")


@app.route("/profile/<username>")
@login_required
def player_profile(username):
    with db() as c:
        player=c.execute("SELECT id,username,balance,created_at FROM users WHERE lower(username)=lower(?)",(username,)).fetchone()
        if not player:return jsonify(error="Игрок не найден."),404
        games=[]
        for row in c.execute("SELECT prize_label,amount,created_at FROM spins WHERE user_id=? ORDER BY id DESC LIMIT 12",(player["id"],)).fetchall():
            games.append(dict(ts=row["created_at"],title="Колесо",detail=row["prize_label"],result=(("+" if row["amount"]>=0 else "")+str(row["amount"])+" ₽"),positive=row["amount"]>=0))
        for row in c.execute("SELECT stake,won,side,chosen_side,created_at FROM coinflips WHERE user_id=? ORDER BY id DESC LIMIT 12",(player["id"],)).fetchall():
            games.append(dict(ts=row["created_at"],title="Монетка",detail="Ставка "+str(row["stake"])+" ₽",result=("+"+str(row["stake"]*2)+" ₽" if row["won"] else "−"+str(row["stake"])+" ₽"),positive=bool(row["won"])))
        for row in c.execute("SELECT b.stake,b.status,b.payout,b.cashout_multiplier,b.created_at,r.id AS round_id FROM crash_bets b JOIN crash_rounds r ON r.id=b.round_id WHERE b.user_id=? ORDER BY b.id DESC LIMIT 12",(player["id"],)).fetchall():
            games.append(dict(ts=row["created_at"],title="Crash",detail="Раунд #"+str(row["round_id"])+" · ставка "+str(row["stake"])+" ₽",result=("+"+str(row["payout"])+" ₽" if row["status"]=="won" else "Проигрыш −"+str(row["stake"])+" ₽"),positive=row["status"]=="won"))
        games.sort(key=lambda x:x["ts"],reverse=True)
        for g in games:
            g["date"]=time.strftime("%d.%m.%Y %H:%M",time.localtime(g["ts"]))
        return jsonify(username=player["username"],balance=player["balance"],joined=time.strftime("%d.%m.%Y",time.localtime(player["created_at"])),games=games[:20])

@app.route("/chat/messages")
@login_required
def chat_messages():
    after=max(0,request.args.get("after",0,type=int))
    with db() as c:
        rows=c.execute("SELECT m.id,m.message,m.created_at,u.username,u.is_admin FROM chat_messages m JOIN users u ON u.id=m.user_id WHERE m.id>? ORDER BY m.id DESC LIMIT 60",(after,)).fetchall()
    return jsonify(messages=[dict(id=x["id"],message=x["message"],created_at=x["created_at"],username=x["username"],is_admin=bool(x["is_admin"])) for x in reversed(rows)])

@app.route("/chat/gift",methods=["POST"])
@login_required
def chat_gift():
    sender=current_user()
    recipient_name=request.form.get("recipient","").strip()
    try:
        amount=int(request.form.get("amount","0"))
    except (TypeError,ValueError):
        amount=0
    if amount<1 or amount>1000000:
        return jsonify(ok=False,message="Сумма должна быть от 1 до 1 000 000 ₽."),400
    with db() as c:
        recipient=c.execute("SELECT id,username FROM users WHERE lower(username)=lower(?)",(recipient_name,)).fetchone()
        if not recipient:
            return jsonify(ok=False,message="Игрок не найден."),404
        if recipient["id"]==sender["id"]:
            return jsonify(ok=False,message="Нельзя подарить деньги самому себе."),400
        debit=c.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?",(amount,sender["id"],amount))
        if debit.rowcount!=1:
            return jsonify(ok=False,message="Недостаточно средств."),400
        c.execute("UPDATE users SET balance=balance+? WHERE id=?",(amount,recipient["id"]))
        c.execute("INSERT INTO gift_transfers(sender_id,recipient_id,amount,created_at) VALUES(?,?,?,?)",(sender["id"],recipient["id"],amount,int(time.time())))
    return jsonify(ok=True,message="Подарок "+str(amount)+" ₽ отправлен игроку "+recipient["username"]+"!")

@app.route("/chat/send",methods=["POST"])
@login_required
def chat_send():
    message=" ".join(request.form.get("message","").split()).strip()
    if not message or len(message)>300:
        return jsonify(ok=False,error="Сообщение должно содержать от 1 до 300 символов."),400
    with db() as c:
        cur=c.execute("INSERT INTO chat_messages(user_id,message,created_at) VALUES(?,?,?)",(current_user()["id"],message,int(time.time())))
        row=c.execute("SELECT m.id,m.message,m.created_at,u.username,u.is_admin FROM chat_messages m JOIN users u ON u.id=m.user_id WHERE m.id=?",(cur.lastrowid,)).fetchone()
    return jsonify(ok=True,message=dict(id=row["id"],message=row["message"],created_at=row["created_at"],username=row["username"],is_admin=bool(row["is_admin"])))

@app.route("/online-ping")
def online_ping():
    touch_online()
    return {"online": online_count()}

def page(body,title="RADMAIL SPIN"):
    return render_template_string(BASE,body=body,title=title,user=current_user(),online=online_count())

@app.route("/")
@login_required
def home():
    u=current_user()
    with db() as c:
        spins=c.execute("SELECT * FROM spins WHERE user_id=? ORDER BY id DESC LIMIT 8",(u["id"],)).fetchall()
        flips=c.execute("SELECT * FROM coinflips WHERE user_id=? ORDER BY id DESC LIMIT 8",(u["id"],)).fetchall()
        gifts=c.execute("""SELECT g.*,s.username AS sender_name,r.username AS recipient_name
                          FROM gift_transfers g JOIN users s ON s.id=g.sender_id
                          JOIN users r ON r.id=g.recipient_id
                          WHERE g.sender_id=? OR g.recipient_id=?
                          ORDER BY g.id DESC LIMIT 6""",(u["id"],u["id"])).fetchall()
    return page(render_template_string("""
    <section class="dashboard-hero">
      <div class="dash-hero-top">
        <div>
          <div class="dash-eyebrow"><span class="dash-live-dot"></span> RADMAIL SPIN / ЛИЧНЫЙ КАБИНЕТ</div>
          <h1>Играй. <em>Испытай удачу.</em></h1>
          <p>Выбирай режим, следи за балансом и сохраняй лучшие моменты.</p>
        </div>
        <div class="dash-hero-mark" aria-hidden="true"><span>R</span><i>✦</i></div>
      </div>
      <div class="dash-stats">
        <div class="dash-balance-card">
          <span class="dash-stat-label">ТВОЙ БАЛАНС</span>
          <strong>{{'{:,}'.format(user['balance']).replace(',',' ')}} <small>₽</small></strong>
          <span class="dash-stat-note">Виртуальные средства аккаунта</span>
        </div>
        <a class="dash-profile-link" href="/wheel">Перейти к играм <b>↗</b></a>
      </div>
    </section>

    <section class="dash-games-section">
      <div class="dash-section-title">
        <div><span class="dash-overline">ВЫБЕРИ СВОЮ ИГРУ</span><h2>Игровая зона</h2></div>
        <span class="dash-count">03 ИГРЫ</span>
      </div>
      <div class="dash-game-grid">
        <a class="dash-game dash-wheel" href="/wheel">
          <div class="dash-game-meta"><span>01 / МНОЖИТЕЛИ</span><b>↗</b></div>
          <div class="dash-wheel-visual"><div class="dash-wheel-ring"><div class="dash-wheel-core">✦</div></div><span class="dash-orbit-dot"></span></div>
          <div class="dash-game-copy"><div><h3>Колесо удачи</h3><p>Запусти колесо и узнай свой множитель.</p></div><span class="dash-enter">ОТКРЫТЬ <b>→</b></span></div>
        </a>
        <a class="dash-game dash-coin" href="/coinflip">
          <div class="dash-game-meta"><span>02 / 50 НА 50</span><b>↗</b></div>
          <div class="dash-coin-visual"><div class="dash-coin-shadow"></div><div class="dash-coin-disc"><span>R</span></div><i class="dash-coin-spark one">✧</i><i class="dash-coin-spark two">✦</i></div>
          <div class="dash-game-copy"><div><h3>Красная или зелёная</h3><p>Выбери сторону и проверь удачу.</p></div><span class="dash-enter">ОТКРЫТЬ <b>→</b></span></div>
        </a>
        <a class="dash-game dash-crash" href="/crash">
          <div class="dash-game-meta"><span>03 / CRASH</span><b>↗</b></div>
          <div class="dash-crash-visual"><div class="crash-mini-chart"><svg viewBox="0 0 220 100"><path d="M5 92 C55 90 75 78 100 70 S145 35 215 8" fill="none" stroke="#78f0d1" stroke-width="5" stroke-linecap="round"/><path d="M5 92 C55 90 75 78 100 70 S145 35 215 8 L215 100 L5 100Z" fill="#42c7a322"/></svg><strong>2.48x</strong></div></div>
          <div class="dash-game-copy"><div><h3>Crash</h3><p>Лови растущий множитель и забирай до краша.</p></div><span class="dash-enter">ОТКРЫТЬ <b>→</b></span></div>
        </a>
      </div>
    </section>
    <section class="dash-bottom-grid">
      <div class="dash-widget dash-promo">
        <div class="dash-widget-heading"><span class="dash-widget-icon">%</span><div><span class="dash-overline">БОНУСЫ</span><h3>Есть промокод?</h3></div></div>
        <p>Введи код, чтобы активировать виртуальный бонус.</p>
        <form method="post" action="/promo" class="dash-promo-form">
          <input type="hidden" name="_csrf" value="{{csrf_token()}}">
          <input class="field" name="code" placeholder="ТВОЙ ПРОМОКОД" maxlength="40" required>
          <button>Активировать <b>→</b></button>
        </form>
      </div>
      <div class="dash-widget dash-gift">
        <div class="dash-widget-heading"><span class="dash-widget-icon">♡</span><div><span class="dash-overline">ПЕРЕВОДЫ</span><h3>Подарить деньги</h3></div></div>
        <p>Отправь виртуальные рубли другому игроку по его логину.</p>
        <form method="post" action="/gift" class="dash-promo-form">
          <input type="hidden" name="_csrf" value="{{csrf_token()}}">
          <input class="field" name="recipient" placeholder="ЛОГИН ИГРОКА" maxlength="30" required>
          <input class="field" type="number" name="amount" placeholder="СУММА ₽" min="1" max="1000000" step="1" required>
          <button type="submit">Подарить <b>→</b></button>
        </form>
        {% if gifts %}
          <div class="dash-activity-list" style="margin-top:12px">
          {% for g in gifts %}
            <div class="dash-activity-row"><span class="dash-activity-symbol">♡</span><div><b>{% if g['sender_id']==user['id'] %}Ты → {{g['recipient_name']}}{% else %}{{g['sender_name']}} → тебе{% endif %}</b><small>{{g['created_at']|datefmt}}</small></div><strong class="{{'recent-negative' if g['sender_id']==user['id'] else 'recent-positive'}}">{{'−' if g['sender_id']==user['id'] else '+'}}{{g['amount']}} ₽</strong></div>
          {% endfor %}
          </div>
        {% endif %}
      </div>
      <div class="dash-widget dash-activity">
        <div class="dash-widget-heading"><span class="dash-widget-icon">↗</span><div><span class="dash-overline">ИСТОРИЯ</span><h3>Последняя активность</h3></div></div>
        {% if spins or flips %}
          <div class="dash-activity-list">
          {% for x in spins[:3] %}<div class="dash-activity-row"><span class="dash-activity-symbol">✦</span><div><b>Колесо удачи</b><small>{{x['prize_label']}} · {{x['created_at']|datefmt}}</small></div><strong class="recent-positive">+{{x['amount']}} ₽</strong></div>{% endfor %}
          {% for x in flips[:3] %}<div class="dash-activity-row"><span class="dash-activity-symbol coin-symbol">◉</span><div><b>Красная или зелёная</b><small>{{'Победа' if x['won'] else 'Проигрыш'}} · {{x['created_at']|datefmt}}</small></div><strong class="{{'recent-positive' if x['won'] else 'recent-negative'}}">{{'+' if x['won'] else '−'}}{{x['stake']}} ₽</strong></div>{% endfor %}
          </div>
        {% else %}<p class="dash-empty">Пока нет сыгранных раундов. Твоя история появится здесь.</p>{% endif %}
      </div>
    </section>
    """,user=u,spins=spins,flips=flips,gifts=gifts))


def crash_round_state(c):
    import math
    rnd=c.execute("SELECT * FROM crash_rounds WHERE status IN ('waiting','running') ORDER BY id DESC LIMIT 1").fetchone()
    now=time.time()
    if rnd and rnd["status"] == "waiting" and now >= rnd["started_at"]:
        c.execute("UPDATE crash_rounds SET status='running' WHERE id=? AND status='waiting'",(rnd["id"],))
        rnd=c.execute("SELECT * FROM crash_rounds WHERE id=?",(rnd["id"],)).fetchone()
    if rnd and rnd["status"] == "running" and math.exp(max(0,now-rnd["started_at"])*0.16)>=rnd["crash_at"]:
        c.execute("UPDATE crash_rounds SET status='crashed' WHERE id=? AND status='running'",(rnd["id"],))
        c.execute("UPDATE crash_bets SET status='lost' WHERE round_id=? AND status='playing'",(rnd["id"],))
        rnd=None
    return rnd

@app.route("/crash", methods=["GET","POST"])
@login_required
def crash():
    u=current_user()
    with db() as c:
        rnd=crash_round_state(c)
        if request.method=="POST":
            try: stake=int(request.form.get("stake",""))
            except (TypeError,ValueError): stake=0
            if stake<1 or stake>1000000000: flash("Ставка должна быть от 1 до 1 000 000 000 виртуальных ₽.")
            else:
                existing=c.execute("SELECT id FROM crash_bets WHERE round_id=? AND user_id=?",(rnd["id"],u["id"])).fetchone() if rnd else None
                if existing:
                    flash("Ты уже участвовал в этом раунде.")
                elif rnd and rnd["status"] != "waiting":
                    flash("Приём ставок на этот раунд уже закрыт. Дождись следующего.")
                else:
                    cur=c.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?",(stake,u["id"],stake))
                    if cur.rowcount != 1: flash("Недостаточно средств на балансе.")
                    else:
                        if rnd is None:
                            import secrets
                            r=secrets.randbelow(999999)/1000000
                            crash_at=min(100.0,max(1.01,round(0.99/(1-r),2)))
                            # Ten-second shared betting window; started_at is the exact shared start moment.
                            c.execute("INSERT INTO crash_rounds(crash_at,started_at,status) VALUES(?,?, 'waiting')",(crash_at,time.time()+15))
                            rnd=c.execute("SELECT * FROM crash_rounds WHERE id=last_insert_rowid()").fetchone()
                        c.execute("INSERT INTO crash_bets(round_id,user_id,stake,status,created_at) VALUES(?,?,?,'playing',?)",(rnd["id"],u["id"],stake,int(time.time())))
                        return redirect(url_for("crash"))
        rnd=crash_round_state(c)
        my_bet=c.execute("SELECT * FROM crash_bets WHERE round_id=? AND user_id=?",(rnd["id"],u["id"])).fetchone() if rnd else None
        bets=c.execute("SELECT b.*,u.username FROM crash_bets b JOIN users u ON u.id=b.user_id WHERE b.round_id=? ORDER BY b.id DESC",(rnd["id"],)).fetchall() if rnd else []
        history=c.execute("SELECT b.*,u.username,r.id AS round_id FROM crash_bets b JOIN users u ON u.id=b.user_id JOIN crash_rounds r ON r.id=b.round_id WHERE r.status='crashed' ORDER BY r.id DESC,b.id DESC LIMIT 30").fetchall()
        u=c.execute("SELECT * FROM users WHERE id=?",(u["id"],)).fetchone()
        round_data=dict(rnd) if rnd else None; bet_data=dict(my_bet) if my_bet else None; bet_list=[dict(x) for x in bets]; history_list=[dict(x) for x in history]
    return page(render_template_string(CRASH_TEMPLATE,user=u,rnd=round_data,my_bet=bet_data,bets=bet_list,history=history_list))

CRASH_TEMPLATE = r'''
<style>
.crash-layout{display:grid;grid-template-columns:minmax(0,1fr) 285px;gap:16px;align-items:start}
.crash-bets{border:1px solid #2c5964;border-radius:16px;background:#0b1c2b;padding:15px;min-width:0}
.crash-bets h3{margin:0 0 12px;font-size:15px}.crash-bet-list{display:flex;flex-direction:column;gap:9px;max-height:390px;overflow:auto}
.crash-bet-row{display:flex;justify-content:space-between;gap:8px;align-items:center;padding:9px 10px;border-radius:10px;background:#142b3b;font-size:12px}
.crash-bet-row small{display:block;color:#8da9bb;margin-top:3px}.crash-bet-row strong{white-space:nowrap}
.crash-state-playing{color:#7af0d2}.crash-state-lost{color:#ff8296}.crash-state-won{color:#83baff}.crash-row-lost{background:#4b1825!important;border:1px solid #d94d68}.crash-row-won{background:#142f55!important;border:1px solid #438bd8}.crash-countdown{position:absolute;z-index:2;top:48%;left:0;right:0;text-align:center;color:#fff;font-size:clamp(34px,7vw,54px);font-weight:950;text-shadow:0 0 20px #58d9c4}.crash-countdown:empty{display:none}
 .crash-history{margin-top:18px;border:1px solid #2c5964;border-radius:17px;background:linear-gradient(145deg,#10283a,#0a1928);padding:16px}
.crash-history h3{margin:0 0 12px;font-size:16px}.crash-history-list{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;max-height:360px;overflow:auto}
.crash-history-row{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:10px 12px;border-radius:11px;font-size:12px;background:#172b3b;border:1px solid #29445a}
.crash-history-row.crash-row-lost{background:#451a29!important;border-color:#d94d68}.crash-history-row.crash-row-won{background:#142f55!important;border-color:#438bd8}
.crash-history-row small{display:block;color:#9bb2c4;margin-top:3px}.crash-panel.crash-page-hit{background:linear-gradient(145deg,#481322,#1c101d)!important;box-shadow:0 0 0 5px #ef345044,0 0 70px #ef345066}.crash-screen.crash-hit{background:linear-gradient(180deg,#7e1428,#350b18)!important;border-color:#ff425e;box-shadow:0 0 0 4px #ff314755,0 0 55px #ff1d3d99;animation:crash-red-pulse .65s ease-in-out 3}
.crash-screen.crash-hit .crash-grid{background-image:linear-gradient(#ffb1bd33 1px,transparent 1px),linear-gradient(90deg,#ffb1bd33 1px,transparent 1px)}
@keyframes crash-red-pulse{50%{filter:brightness(1.7)}}
@media(max-width:760px){.crash-layout{grid-template-columns:1fr}.crash-bets{order:2}.crash-history-list{grid-template-columns:1fr}}
</style>
<p><a href="/">← Все игры</a></p>
<section class="panel crash-panel">
 <div class="crash-topline"><span>RADMAIL / CRASH</span><span class="crash-live">● ОБЩИЙ РАУНД ДЛЯ ВСЕХ</span></div>
 <div class="muted">ТВОЙ БАЛАНС</div><div class="balance">{{'{:,}'.format(user['balance']).replace(',',' ')}} ₽</div>
 <div class="crash-layout"><div>
  <div class="crash-screen" id="crash-screen"><div class="crash-grid"></div><div class="crash-status" id="crash-status">{% if rnd and rnd.status=='waiting' %}СТАРТ ЧЕРЕЗ 15 СЕКУНД{% elif rnd %}РАУНД ИДЁТ{% else %}ОЖИДАНИЕ СТАВОК{% endif %}</div><div class="crash-countdown" id="crash-countdown">{% if rnd and rnd.status=='waiting' %}15{% endif %}</div><div class="crash-multiplier" id="crash-multiplier">1.00x</div>
   <svg class="crash-chart" viewBox="0 0 700 260" preserveAspectRatio="none"><path id="crash-area" d="M0 250 L0 250 Z"></path><path id="crash-line" d="M0 250"></path></svg><div class="crash-rocket" id="crash-rocket">➤</div>
  </div>
  {% if my_bet and my_bet.status=='playing' and rnd and rnd.status=='running' %}
   <div class="crash-controls"><div class="crash-stake-info">Твоя ставка: <b>{{my_bet.stake}} ₽</b></div><button id="crash-cashout" type="button">ЗАБРАТЬ ВЫПЛАТУ</button></div>
   <form method="post" action="/crash/cashout" id="crash-cashout-form"><input type="hidden" name="_csrf" value="{{csrf_token()}}"></form>
  {% elif my_bet and rnd and rnd.status=='waiting' %}<p class="muted" id="crash-waiting-note">Твоя ставка: {{my_bet.stake}} ₽. Приём ставок открыт, общий старт через 15 секунд.</p>
  {% elif my_bet %}<p class="muted">Твоя ставка в этом раунде: {{my_bet.stake}} ₽ — {{'выплата получена' if my_bet.status=='won' else 'ставка проиграла'}}.</p>
  {% else %}
   <form method="post" class="crash-start-form"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><label for="crash-stake">СТАВКА, ₽</label><input class="field" id="crash-stake" type="number" name="stake" min="1" max="1000000000" value="10" required><button {% if user['balance']<1 or (rnd and rnd.status!='waiting') %}disabled{% endif %}>ПОСТАВИТЬ В ОБЩИЙ РАУНД ↗</button></form>
   <p class="muted small">Когда первая ставка создана, у всех игроков есть 15 секунд, чтобы присоединиться. После старта приём ставок закрывается.</p>
  {% endif %}
 </div>
 <aside class="crash-bets"><h3>Ставки игроков <span id="crash-bet-count">{{bets|length}}</span></h3><div class="crash-bet-list" id="crash-bet-list">
  {% for b in bets %}<div class="crash-bet-row crash-row-{{b.status}}"><div><b>{{b.username}}</b><small class="crash-state-{{b.status}}">{{'Играет' if b.status=='playing' else ('Забрал' if b.status=='won' else 'Проиграл')}}</small></div><strong>{{b.stake}} ₽{% if b.status=='won' %}<small>→ {{b.payout}} ₽</small>{% endif %}</strong></div>{% else %}<p class="muted small">Пока никто не поставил.</p>{% endfor %}
 </div></aside></div>
 <section class="crash-history"><h3>История игр <span class="muted">· последние 30 ставок</span></h3><div class="crash-history-list" id="crash-history-list">
 {% for h in history %}<div class="crash-history-row crash-row-{{h.status}}"><div><b>{{h.username}}</b><small>Раунд #{{h.round_id}} · {{'Забрал' if h.status=='won' else 'Проиграл'}}{% if h.cashout_multiplier %} · {{'%.2f'|format(h.cashout_multiplier)}}x{% endif %}</small></div><strong>{{h.stake}} ₽{% if h.status=='won' %} → {{h.payout}} ₽{% endif %}</strong></div>{% else %}<p class="muted small">История появится после первого завершённого раунда.</p>{% endfor %}
 </div></section>
</section>
<script>
(()=>{const roundId={{rnd.id if rnd else 'null'}},started={{rnd.started_at if rnd else 'null'}},crashAt={{rnd.crash_at if rnd else 'null'}},roundStatus={{(rnd.status|tojson) if rnd else 'null'}};
const mult=document.getElementById('crash-multiplier'),line=document.getElementById('crash-line'),area=document.getElementById('crash-area'),rocket=document.getElementById('crash-rocket'),status=document.getElementById('crash-status'),cash=document.getElementById('crash-cashout'),countdown=document.getElementById('crash-countdown');
const esc=v=>String(v).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])).replace(/"/g,'&quot;').replace(/'/g,'&#39;');
let ended=false, observedRound=roundId, observedStatus=roundStatus, transitionHandled=false, polling=false, lastBetsKey='', lastHistoryKey='', countdownFrameId=0;
function renderBets(items){const list=document.getElementById('crash-bet-list');if(!list)return;list.innerHTML=items.map(b=>`<div class="crash-bet-row crash-row-${b.status}"><div><b>${esc(b.username)}</b><small class="crash-state-${b.status}">${b.status==='playing'?'Играет':b.status==='won'?'Забрал':'Проиграл'}</small></div><strong>${b.stake} ₽${b.status==='won'?`<small>→ ${b.payout} ₽</small>`:''}</strong></div>`).join('')||'<p class="muted small">Пока никто не поставил.</p>';const count=document.getElementById('crash-bet-count');if(count)count.textContent=items.length;}
function renderHistory(items){const hist=document.getElementById('crash-history-list');if(!hist)return;hist.innerHTML=items.map(h=>`<div class="crash-history-row crash-row-${h.status}"><div><b>${esc(h.username)}</b><small>Раунд #${h.round_id} · ${h.status==='won'?'Забрал':'Проиграл'}${h.multiplier?' · '+Number(h.multiplier).toFixed(2)+'x':''}</small></div><strong>${h.stake} ₽${h.status==='won'?' → '+h.payout+' ₽':''}</strong></div>`).join('')||'<p class="muted small">История появится после первого раунда.</p>';}
async function refreshShared(){
 if(polling||document.visibilityState==='hidden')return;polling=true;
 try{
  const r=await fetch('/crash/state',{cache:'no-store'});if(!r.ok)return;const d=await r.json();
  const betsKey=JSON.stringify(d.bets||[]),historyKey=JSON.stringify(d.history||[]);
  if(betsKey!==lastBetsKey){renderBets(d.bets||[]);lastBetsKey=betsKey;}
  if(historyKey!==lastHistoryKey){renderHistory(d.history||[]);lastHistoryKey=historyKey;}
  if(d.running&&d.status==='waiting'){
   observedRound=d.round_id;observedStatus='waiting';const st=document.getElementById('crash-status');if(st)st.textContent='СТАВКИ ПРИНИМАЮТСЯ';
   startSmoothCountdown(Number(d.started_at),Number(d.server_now));
  }else if(d.running&&d.status==='running'){
   if(!transitionHandled&&(observedStatus==='waiting'||observedRound!==d.round_id)){transitionHandled=true;location.reload();return;}
  }else if(observedRound!==null&&!transitionHandled){transitionHandled=true;location.reload();return;}
 }catch(e){}finally{polling=false;}
}
let countdownStartedAt=null, serverClockOffset=0, lastCountdownTenths=-1;
function startSmoothCountdown(serverStartedAt,serverNow){
 if(!Number.isFinite(serverStartedAt))return;
 if(countdownStartedAt!==serverStartedAt){
  countdownStartedAt=serverStartedAt;
  lastCountdownTenths=-1;
 }
 if(Number.isFinite(serverNow))serverClockOffset=serverNow-Date.now()/1000;
 if(countdownFrameId)return;
 const tick=()=>{
  countdownFrameId=0;
  if(ended)return;
  if(document.visibilityState==='hidden')return;
  const now=Date.now()/1000+serverClockOffset;
  const left=Math.max(0,countdownStartedAt-now);
  const tenths=Math.ceil(left*10);
  if(countdown&&tenths!==lastCountdownTenths){countdown.textContent=(tenths/10).toFixed(1)+'с';lastCountdownTenths=tenths;}
  if(left>0)countdownFrameId=requestAnimationFrame(tick);
 };
 countdownFrameId=requestAnimationFrame(tick);
}
if(roundStatus==='waiting'&&started!==null)startSmoothCountdown(Number(started),null);
refreshShared();const pollId=setInterval(refreshShared,1000);
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible'){if(countdownStartedAt!==null)startSmoothCountdown(countdownStartedAt,Date.now()/1000+serverClockOffset);refreshShared();}});
function draw(){if(ended)return;const elapsed=Math.max(0,Date.now()/1000-started),v=Math.min(crashAt,Math.exp(elapsed*.16)),x=Math.min(690,elapsed*28),y=245-Math.log(v)*38,d='M0 250 Q '+(x*.42)+' '+(245-Math.log(v)*8)+' '+x+' '+Math.max(12,y);mult.textContent=v.toFixed(2)+'x';line.setAttribute('d',d);area.setAttribute('d',d+' L '+x+' 260 L 0 260 Z');rocket.style.left=Math.min(94,x/7)+'%';rocket.style.bottom=Math.max(6,Math.min(83,(250-y)/2.6))+'%';if(v>=crashAt){ended=true;status.textContent='КРАШ!';status.classList.add('crashed');document.getElementById('crash-screen').classList.add('crash-hit');document.querySelector('.crash-panel').classList.add('crash-page-hit');mult.textContent='CRASH';if(cash)cash.disabled=true;setTimeout(()=>location.reload(),1800);return;}requestAnimationFrame(draw);}if(roundStatus==='running')draw();
if(cash)cash.addEventListener('click',()=>{if(ended)return;ended=true;cash.disabled=true;document.getElementById('crash-cashout-form').submit();});

})();
</script>
'''

@app.route("/crash/state")
@login_required
def crash_state():
    with db() as c:
        rnd=crash_round_state(c)
        bets=c.execute("SELECT b.*,u.username FROM crash_bets b JOIN users u ON u.id=b.user_id WHERE b.round_id=? ORDER BY b.id DESC",(rnd["id"],)).fetchall() if rnd else []
        history=c.execute("SELECT b.id,b.stake,b.status,b.payout,b.cashout_multiplier,b.created_at,u.username,r.id AS round_id FROM crash_bets b JOIN users u ON u.id=b.user_id JOIN crash_rounds r ON r.id=b.round_id WHERE r.status='crashed' ORDER BY r.id DESC,b.id DESC LIMIT 30").fetchall()
        return jsonify(server_now=time.time(),running=bool(rnd),round_id=rnd["id"] if rnd else None,status=rnd["status"] if rnd else None,started_at=rnd["started_at"] if rnd else None,crash_at=rnd["crash_at"] if rnd else None,starts_in=max(0,rnd["started_at"]-time.time()) if rnd and rnd["status"]=='waiting' else 0,bets=[dict(username=b["username"],stake=b["stake"],status=b["status"],payout=b["payout"]) for b in bets],history=[dict(username=h["username"],stake=h["stake"],status=h["status"],payout=h["payout"],multiplier=h["cashout_multiplier"],created_at=h["created_at"],round_id=h["round_id"]) for h in history])

@app.route("/crash/cashout", methods=["POST"])
@login_required
def crash_cashout():
    u=current_user(); now=time.time()
    with db() as c:
        rnd=crash_round_state(c)
        if not rnd or rnd["status"] != "running": flash("Раунд ещё не начался или уже завершился."); return redirect(url_for("crash"))
        bet=c.execute("SELECT * FROM crash_bets WHERE round_id=? AND user_id=? AND status='playing'",(rnd["id"],u["id"])).fetchone()
        if not bet: flash("Активная ставка не найдена."); return redirect(url_for("crash"))
        import math
        multiplier=min(100.0,round(math.exp(max(0,now-rnd["started_at"])*.16),2))
        if multiplier>=rnd["crash_at"]: flash("Слишком поздно — произошёл краш."); return redirect(url_for("crash"))
        payout=int(bet["stake"]*multiplier)
        c.execute("UPDATE crash_bets SET status='won',payout=?,cashout_multiplier=? WHERE id=? AND status='playing'",(payout,multiplier,bet["id"]))
        c.execute("UPDATE users SET balance=balance+? WHERE id=?",(payout,u["id"]))
    flash(f"Ты забрал {payout} ₽ при {multiplier:.2f}x!")
    return redirect(url_for("crash"))

@app.route("/wheel")
@login_required
def wheel():
    u=current_user()
    with db() as c:
        prizes=c.execute("SELECT * FROM prizes WHERE active=1 AND weight>0 ORDER BY id").fetchall()
        spins=c.execute("SELECT * FROM spins WHERE user_id=? ORDER BY id DESC LIMIT 8",(u["id"],)).fetchall()
    spin_result=session.get("wheel_spin_result")
    revealed_result=session.pop("wheel_revealed_result",None)
    palette=["#7027c8","#35116f","#b72bd0","#5520a4","#8b2bd0","#4a176f","#9b42df","#26104f"]
    n=max(1,len(prizes))
    stops=[f"{palette[i % len(palette)]} {i*360/n:.4f}deg {(i+1)*360/n:.4f}deg" for i in range(n)]
    wheel_background="conic-gradient("+", ".join(stops)+")"
    return page(render_template_string("""
    <p><a href="/">← Все игры</a></p>
    <div class="wheel-layout">
      <section class="panel wheelbox">
        <div class="muted">ТВОЙ БАЛАНС</div>
        <div class="balance">{{'{:,}'.format(user['balance']).replace(',',' ')}} ₽</div>
        <h1>Колесо множителей</h1>
        <div class="pointer">▼</div>
        <div class="wheel" id="fortune-wheel" style="background:{{ wheel_background }}">
          {% for prize in prizes %}
            <span class="wheel-label" style="--angle:{{ loop.index0 * (360 / (prizes|length)) + (180 / (prizes|length)) }}deg;--radius:{{ 112 if (prizes|length)<=8 else 105 }}px">{{ prize['label'] }}</span>
          {% endfor %}
        </div>
        <div class="wheel-result" id="wheel-result" aria-live="polite">{% if revealed_result %}Выпало {{revealed_result.label}} · выплата {{revealed_result.payout}} ₽{% elif spin_result %}Колесо вращается…{% else %}Выбери ставку и крути!{% endif %}</div>
        <button type="button" class="secondary" id="speed-up" style="margin:0 auto 14px">⚡ Ускорить вращение</button>
        <form method="post" action="/spin" id="wheel-form">
          <input type="hidden" name="_csrf" value="{{csrf_token()}}">
          <label for="stake">Твоя ставка, ₽</label>
          <input class="field" id="stake" name="stake" type="number" min="1" max="100000" step="1" value="3" required>
          <button id="spin-submit" {% if user['balance'] < 1 or not prizes %}disabled{% endif %}>✦ КРУТИТЬ КОЛЕСО</button>
        </form>
        <form method="post" action="/spin/settle" id="settle-form" style="display:none"><input type="hidden" name="_csrf" value="{{csrf_token()}}"></form>
        <p class="muted small">Сектора автоматически соответствуют активным настройкам администратора. Выплата = ставка × выпавший множитель. Результат появится после остановки колеса.</p>
      </section>

    </div>
    <section class="panel" style="margin-top:18px">
      <h2>Последние вращения</h2>
      {% if spins %}
      <table class="table"><tr><th>Результат</th><th>Ставка</th><th>Выплата</th><th>Дата</th></tr>
      {% for s in spins %}<tr><td>{{s['prize_label']}}</td><td>{{s['stake']}} ₽</td><td>{{s['amount']}} ₽</td><td>{{s['created_at']|datefmt}}</td></tr>{% endfor %}
      </table>
      {% else %}<p class="muted">Пока нет вращений.</p>{% endif %}
    </section>
    <script>
    (() => {
      const wheel = document.getElementById('fortune-wheel');
      const result = document.getElementById('wheel-result');
      const speed = document.getElementById('speed-up');
      const settle = document.getElementById('settle-form');
      const data = {{ spin_result|tojson }};
      if (!wheel || !data || !data.label) return;

      let animation = null;
      let accelerated = false;
      let finished = false;
      const sectorCount = Math.max(1, {{ prizes|length }});
      const sectorSize = 360 / sectorCount;
      const selectedCenter = (Number(data.index) + 0.5) * sectorSize;
      const finalAngle = 360 * 9 + (360 - selectedCenter);

      result.textContent = 'Колесо вращается…';
      if (speed) {
        speed.disabled = false;
        speed.textContent = '⚡ Ускорить ×2.8';
        speed.addEventListener('click', () => {
          if (finished || accelerated) return;
          accelerated = true;
          speed.disabled = true;
          speed.textContent = '⚡ Ускоряем…';
          if (animation) {
            // playbackRate is widely supported; updatePlaybackRate is optional.
            animation.playbackRate = 2.8;
            if (typeof animation.updatePlaybackRate === 'function') {
              try { animation.updatePlaybackRate(2.8); } catch (e) {}
            }
          } else {
            const current = getComputedStyle(wheel).transform;
            wheel.style.transition = 'none';
            wheel.style.transform = current;
            void wheel.offsetWidth;
            wheel.style.transition = 'transform 1.8s cubic-bezier(.12,.72,.12,1)';
            wheel.style.transform = 'rotate(' + finalAngle + 'deg)';
          }
          speed.textContent = '⚡ Ускорение включено';
        }, { once: true });
      }

      const finish = () => {
        if (finished) return;
        finished = true;
        wheel.style.transform = 'rotate(' + finalAngle + 'deg)';
        result.textContent = 'Выпало ' + data.label + ' · начисляем ' + data.payout + ' ₽…';
        if (settle) settle.submit();
      };

      if (typeof wheel.animate === 'function') {
        try {
          animation = wheel.animate(
            [{ transform: 'rotate(0deg)' }, { transform: 'rotate(' + finalAngle + 'deg)' }],
            { duration: 9000, easing: 'cubic-bezier(.10,.72,.12,1)', fill: 'forwards' }
          );
          animation.onfinish = finish;
        } catch (e) {
          animation = null;
        }
      }
      if (!animation) {
        wheel.style.transition = 'none';
        wheel.style.transform = 'rotate(0deg)';
        void wheel.offsetWidth;
        wheel.style.transition = 'transform 9s cubic-bezier(.10,.72,.12,1)';
        requestAnimationFrame(() => { wheel.style.transform = 'rotate(' + finalAngle + 'deg)'; });
        wheel.addEventListener('transitionend', finish, { once: true });
        // Safety fallback in case transitionend is not fired by the browser.
        window.setTimeout(finish, 12000);
      }
    })();
    </script>
    """,user=u,prizes=prizes,spins=spins,spin_result=spin_result,revealed_result=revealed_result,wheel_background=wheel_background))

@app.route("/coinflip",methods=["GET","POST"])
@login_required
def coinflip():
    u=current_user()
    if request.method=="POST":
        try: stake=int(request.form.get("stake",""))
        except (TypeError,ValueError): stake=0
        chosen_side=request.form.get("side","red")
        if chosen_side not in ("red","green"): chosen_side="red"
        with db() as c:
            fresh=c.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
        if stake<1 or stake>100000:
            flash("Ставка должна быть от 1 до 100 000 виртуальных ₽.")
        elif not fresh or fresh["balance"]<stake:
            flash("Недостаточно средств на балансе.")
        elif session.get("coin_pending"):
            flash("Сначала заверши предыдущий бросок монетки.")
        else:
            import secrets
            side="red" if secrets.randbelow(2)==0 else "green"
            session["coin_pending"]={"user_id":u["id"],"stake":stake,"side":side,"chosen_side":chosen_side,"won":side==chosen_side}
            return redirect(url_for("coinflip"))
    pending=session.get("coin_pending")
    if pending and pending.get("user_id")!=u["id"]:
        session.pop("coin_pending",None); pending=None
    u=current_user()
    with db() as c:
        history=c.execute("SELECT * FROM coinflips WHERE user_id=? ORDER BY id DESC LIMIT 10",(u["id"],)).fetchall()
    return page(render_template_string("""
    <p><a href="/">← Все игры</a></p>
    <section class="panel wheelbox" style="max-width:650px;margin:auto">
      <div class="muted">ТВОЙ БАЛАНС</div><div class="balance">{{'{:,}'.format(user['balance']).replace(',',' ')}} ₽</div>
      <div class="coin-stage"><div class="coin {{pending.side if pending else 'red'}}" id="game-coin">{{'КРАСНАЯ' if not pending or pending.side=='red' else 'ЗЕЛЁНАЯ'}}</div></div>
      <h1>Красная или зелёная?</h1>
      <p class="muted">Выбери цвет монетки. Результат появится после броска, и только затем баланс обновится.</p>
      <p>При совпадении цвета — чистый плюс равен ставке. Если цвет не совпал — ставка теряется.</p>
      {% if pending %}
        <div class="flash" id="coin-outcome" style="display:none" data-side="{{pending.side}}" data-won="{{1 if pending.won else 0}}" data-stake="{{pending.stake}}">Выпала {{'красная' if pending.side=='red' else 'зелёная'}} монетка! {{'Победа' if pending.won else 'Проигрыш'}}.</div>
        <form method="post" action="{{url_for('coinflip_settle')}}" id="coin-settle"><input type="hidden" name="_csrf" value="{{csrf_token()}}"></form>
        <p id="coin-status" class="muted">Монетка подбрасывается…</p>
      {% else %}
      <form method="post" id="coin-form" style="max-width:430px;margin:auto">
        <input type="hidden" name="_csrf" value="{{csrf_token()}}">
        <div class="side-choice">
          <label><input type="radio" name="side" value="red" checked><span>🔴 Красная</span></label>
          <label><input type="radio" name="side" value="green"><span>🟢 Зелёная</span></label>
        </div>
        <label for="coin-stake">Твоя ставка, ₽</label>
        <input class="field" id="coin-stake" type="number" name="stake" min="1" max="100000" placeholder="Ставка в ₽" required>
        <button id="coin-submit" style="width:100%">Бросить монетку</button>
      </form>
      {% endif %}
      <script>
      (() => {
        const coin=document.getElementById('game-coin'); if(!coin)return;
        const pending=document.getElementById('coin-outcome');
        if(pending){
          const side=pending.dataset.side, won=pending.dataset.won==='1', stake=Number(pending.dataset.stake);
          coin.className='coin '+side+' flipping';
          const finish=()=>{coin.classList.remove('flipping');pending.style.display='block';
            document.getElementById('coin-status').textContent=(won?'Победа!':'Не повезло!')+' Выпала '+(side==='red'?'красная':'зелёная')+' сторона. Обновляем баланс…';
            const f=document.getElementById('coin-settle'); if(f)f.submit();};
          coin.addEventListener('animationend',finish,{once:true});
          window.setTimeout(()=>{if(coin.classList.contains('flipping'))finish();},2600);
          return;
        }
        const form=document.getElementById('coin-form'); if(!form)return;
        form.querySelectorAll('input[name="side"]').forEach(r=>r.addEventListener('change',()=>{coin.className='coin '+r.value;coin.textContent=r.value==='red'?'КРАСНАЯ':'ЗЕЛЁНАЯ';}));
        form.addEventListener('submit',e=>{const b=document.getElementById('coin-submit');if(b.disabled){e.preventDefault();return;}b.disabled=true;b.textContent='Готовим бросок…';});
      })();
      </script>
    </section>
    <section class="panel" style="margin:18px auto 0;max-width:650px"><h2>История 50 на 50</h2>
      {% if history %}<table class="table"><tr><th>Итог</th><th>Сторона</th><th>Ставка</th><th>Дата</th></tr>{% for h in history %}<tr><td>{{'Победа' if h['won'] else 'Проигрыш'}}</td><td>{{'🔴 Красная' if h['side']=='red' else '🟢 Зелёная'}}</td><td>{{h['stake']}} ₽</td><td>{{h['created_at']|datefmt}}</td></tr>{% endfor %}</table>
      {% else %}<p class="muted">Пока нет сыгранных раундов.</p>{% endif %}
    </section>
    """,user=u,history=history,pending=pending),"50 на 50")

@app.route("/coinflip/settle",methods=["POST"])
@login_required
def coinflip_settle():
    u=current_user(); pending=session.get("coin_pending")
    if not pending or pending.get("user_id")!=u["id"]:
        return redirect(url_for("coinflip"))
    # Clear the pending result before applying it, preventing duplicate credits on refresh.
    session.pop("coin_pending",None)
    stake=int(pending["stake"]); won=bool(pending["won"]); side=pending["side"]
    with db() as c:
        fresh=c.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
        if not fresh or fresh["balance"]<stake:
            flash("Не удалось завершить бросок: баланс изменился. Обратись к администратору.")
        else:
            delta=stake if won else -stake
            c.execute("UPDATE users SET balance=balance+? WHERE id=?",(delta,u["id"]))
            c.execute("INSERT INTO coinflips(user_id,stake,won,side,chosen_side,created_at) VALUES(?,?,?,?,?,?)",
                      (u["id"],stake,int(won),side,pending["chosen_side"],int(time.time())))
            side_name="красная" if side=="red" else "зелёная"
            flash(("Победа! Выпала "+side_name+" монетка. Начислено: "+str(stake)+" ₽.") if won else ("Выпала "+side_name+" монетка. Ставка списана: "+str(stake)+" ₽."))
    return redirect(url_for("coinflip"))

@app.route("/spin",methods=["POST"])
@login_required
def spin():
    import random
    u=current_user()
    try:
        stake=int(request.form.get("stake",""))
    except (TypeError,ValueError):
        stake=0
    if stake<1 or stake>100000:
        flash("Ставка должна быть от 1 до 100 000 виртуальных ₽.")
        return redirect("/wheel")
    with db() as c:
        # Re-read balance inside the same transaction to prevent overspending.
        fresh=c.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
        if not fresh or fresh["balance"]<stake:
            flash("Недостаточно средств. Пополни виртуальный баланс промокодом или попроси администратора.")
            return redirect("/wheel")
        ps=c.execute("SELECT * FROM prizes WHERE active=1 AND weight>0 ORDER BY id").fetchall()
        if not ps:
            flash("Администратор ещё не настроил сектора колеса.")
            return redirect("/wheel")
        selected_index=random.choices(range(len(ps)),weights=[x["weight"] for x in ps],k=1)[0]
        p=ps[selected_index]
        multiplier=float(p["multiplier"])
        payout=int(round(stake*multiplier))
        # Reserve/deduct the stake now; prize payout is credited only after the
        # browser reports that the wheel animation has finished.
        c.execute("UPDATE users SET balance=balance-? WHERE id=?",(stake,u["id"]))
        label=("x%g" % multiplier)
    session["wheel_spin_result"]={"label":label,"payout":payout,"stake":stake,"index":selected_index,"user_id":u["id"]}
    return redirect("/wheel")

@app.route("/spin/settle",methods=["POST"])
@login_required
def settle_spin():
    pending=session.get("wheel_spin_result")
    u=current_user()
    if not pending or pending.get("user_id")!=u["id"]:
        return redirect("/wheel")
    payout=int(pending["payout"])
    stake=int(pending["stake"])
    label=str(pending["label"])
    with db() as c:
        c.execute("UPDATE users SET balance=balance+? WHERE id=?",(payout,u["id"]))
        c.execute("INSERT INTO spins(user_id,prize_label,amount,stake,created_at) VALUES(?,?,?,?,?)",
                  (u["id"],label,payout,stake,int(time.time())))
    session.pop("wheel_spin_result",None)
    session["wheel_revealed_result"]={"label":label,"payout":payout,"stake":stake}
    return redirect("/wheel")



@app.route("/promo",methods=["POST"])
@login_required
def promo():
    code=request.form.get("code","").strip().upper()
    u=current_user()
    with db() as c:
        p=c.execute("SELECT * FROM promo WHERE code=? AND active=1",(code,)).fetchone()
        if not p or p["uses"]>=p["max_uses"]:
            flash("Промокод не найден или лимит активаций исчерпан.")
        elif c.execute("SELECT 1 FROM promo_uses WHERE user_id=? AND promo_id=?",(u["id"],p["id"])).fetchone():
            flash("Ты уже активировал этот промокод.")
        else:
            c.execute("INSERT INTO promo_uses(user_id,promo_id) VALUES(?,?)",(u["id"],p["id"]))
            c.execute("UPDATE promo SET uses=uses+1 WHERE id=?",(p["id"],))
            c.execute("UPDATE users SET balance=balance+? WHERE id=?",(p["amount"],u["id"]))
            flash("Промокод активирован! Начислено "+str(p["amount"])+" ₽.")
    return redirect("/")

@app.route("/gift",methods=["POST"])
@login_required
def gift():
    sender=current_user()
    recipient_name=request.form.get("recipient","").strip()
    try:
        amount=int(request.form.get("amount","0"))
    except (TypeError,ValueError):
        amount=0
    if amount<1 or amount>1000000:
        flash("Укажи сумму подарка от 1 до 1 000 000 ₽.")
        return redirect("/")
    with db() as c:
        recipient=c.execute("SELECT id,username FROM users WHERE lower(username)=lower(?)",(recipient_name,)).fetchone()
        fresh=c.execute("SELECT balance FROM users WHERE id=?",(sender["id"],)).fetchone()
        if not recipient:
            flash("Игрок с таким логином не найден.")
        elif recipient["id"]==sender["id"]:
            flash("Нельзя отправить подарок самому себе.")
        elif not fresh or fresh["balance"]<amount:
            flash("Недостаточно средств для подарка.")
        else:
            debit=c.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?",(amount,sender["id"],amount))
            if debit.rowcount!=1:
                flash("Баланс изменился. Обнови страницу и попробуй снова.")
            else:
                c.execute("UPDATE users SET balance=balance+? WHERE id=?",(amount,recipient["id"]))
                c.execute("INSERT INTO gift_transfers(sender_id,recipient_id,amount,created_at) VALUES(?,?,?,?)",
                          (sender["id"],recipient["id"],amount,int(time.time())))
                flash("Подарок отправлен игроку "+recipient["username"]+"!")
    return redirect("/")

@app.route("/register",methods=["GET","POST"])
def register():
    if request.method=="POST":
        name=request.form.get("username","").strip()
        pw=request.form.get("password","")
        if len(name)<3 or len(name)>30 or len(pw)<10:
            flash("Логин: 3–30 символов, пароль: минимум 10 символов.")
        else:
            try:
                with db() as c: c.execute("INSERT INTO users(username,password_hash,balance,created_at) VALUES(?,?,0,?)",(name,generate_password_hash(pw),int(time.time())))
                flash("Аккаунт создан. Войди в него."); return redirect("/login")
            except sqlite3.IntegrityError: flash("Такой логин уже занят.")
    return page(render_template_string("""<section class="panel" style="max-width:460px;margin:auto"><h1>Регистрация</h1><form method="post"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><label>Логин</label><input class="field" name="username" minlength="3" maxlength="30" required><label>Пароль (от 10 символов)</label><input class="field" type="password" name="password" minlength="10" required><button>Создать аккаунт</button></form></section>"""),"Регистрация")
@app.route("/login",methods=["GET","POST"])
def login():
    if request.method=="POST":
        with db() as c: u=c.execute("SELECT * FROM users WHERE username=?",(request.form.get("username","").strip(),)).fetchone()
        if u and check_password_hash(u["password_hash"],request.form.get("password","")):
            if u["is_banned"]:
                flash("Этот аккаунт заблокирован администратором.")
            else:
                session.clear(); session["uid"]=int(u["id"]); session.permanent=True; return redirect("/")
        flash("Неверный логин или пароль.")
    return page(render_template_string("""<section class="panel" style="max-width:460px;margin:auto"><h1>Вход</h1><form method="post"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><label>Логин</label><input class="field" name="username" required><label>Пароль</label><input class="field" type="password" name="password" required><button>Войти</button></form></section>"""),"Вход")
@app.route("/logout")
def logout(): session.clear(); return redirect("/")

@app.route("/admin",methods=["GET","POST"])
@admin_required
def admin():
    if request.method=="POST":
        action=request.form.get("action")
        with db() as c:
            if action=="prize":
                label=request.form.get("label","").strip()[:40]
                try: multiplier=float(request.form.get("multiplier","")); chance=float(request.form.get("chance",""))
                except: multiplier=-1; chance=0
                if label and 0<=multiplier<=1000 and 0.01<=chance<=100:
                    c.execute("INSERT INTO prizes(label,amount,multiplier,weight) VALUES(?,0,?,?)",(label,multiplier,chance)); flash("Сектор добавлен. Шанс учитывается пропорционально шансам остальных активных секторов.")
                else: flash("Проверь название, множитель (0–1000) и шанс (0,01–100).")
            elif action=="chance":
                try: chance=float(request.form.get("chance","")); prize_id=int(request.form.get("id",""))
                except: chance=0; prize_id=0
                if 0.01<=chance<=100:
                    c.execute("UPDATE prizes SET weight=? WHERE id=?",(chance,prize_id)); flash("Шанс сектора обновлён.")
                else: flash("Шанс должен быть от 0,01 до 100.")
            elif action=="toggle":
                c.execute("UPDATE prizes SET active=1-active WHERE id=?",(request.form.get("id"),))
            elif action=="delete":
                c.execute("DELETE FROM prizes WHERE id=?",(request.form.get("id"),))
            elif action=="promo":
                code=request.form.get("code","").strip().upper()
                try: amount=int(request.form.get("amount","")); limit=int(request.form.get("limit",""))
                except: amount=-1; limit=0
                if code and code.isalnum() and 0<=amount<=10000000 and 1<=limit<=1000000:
                    try: c.execute("INSERT INTO promo(code,amount,max_uses) VALUES(?,?,?)",(code,amount,limit)); flash("Промокод создан.")
                    except sqlite3.IntegrityError: flash("Такой промокод уже существует.")
                else: flash("Код — только буквы и цифры; проверь сумму и лимит.")
            elif action=="balance":
                try: amount=int(request.form.get("amount","")); uid=int(request.form.get("uid",""))
                except: amount=0; uid=0
                if -1000000<=amount<=1000000:
                    c.execute("UPDATE users SET balance=MAX(0,balance+?) WHERE id=?",(amount,uid)); flash("Баланс обновлён.")
            elif action in ("ban","unban"):
                try: uid=int(request.form.get("uid",""))
                except: uid=0
                target=c.execute("SELECT id,username,is_admin FROM users WHERE id=?",(uid,)).fetchone()
                if not target:
                    flash("Пользователь не найден.")
                elif target["is_admin"] or uid==current_user()["id"]:
                    flash("Нельзя заблокировать администратора.")
                else:
                    c.execute("UPDATE users SET is_banned=? WHERE id=?",(1 if action=="ban" else 0,uid))
                    flash("Пользователь заблокирован." if action=="ban" else "Блокировка снята.")
    with db() as c:
        prizes=c.execute("SELECT * FROM prizes ORDER BY id").fetchall()
        promos=c.execute("SELECT * FROM promo ORDER BY id DESC").fetchall()
        stats={
            "users": c.execute("SELECT COUNT(*) FROM users").fetchone()[0],
            "active_sectors": c.execute("SELECT COUNT(*) FROM prizes WHERE active=1 AND weight>0").fetchone()[0],
            "promos": c.execute("SELECT COUNT(*) FROM promo").fetchone()[0],
            "spins": c.execute("SELECT COUNT(*) FROM spins").fetchone()[0],
            "coinflips": c.execute("SELECT COUNT(*) FROM coinflips").fetchone()[0],
        }
        chance_total=sum(float(p["weight"]) for p in prizes if p["active"] and float(p["weight"])>0)
        users=c.execute("""
            SELECT u.id,u.username,u.balance,u.is_admin,u.is_banned,
              (SELECT COUNT(*) FROM spins s WHERE s.user_id=u.id) AS wheel_games,
              (SELECT COUNT(*) FROM coinflips f WHERE f.user_id=u.id) AS coinflip_games,
              (SELECT MAX(game_time) FROM (
                  SELECT created_at AS game_time FROM spins WHERE user_id=u.id
                  UNION ALL
                  SELECT created_at AS game_time FROM coinflips WHERE user_id=u.id
              )) AS last_game_at
            FROM users u ORDER BY u.id DESC
        """).fetchall()
        game_history=c.execute("""
            SELECT * FROM (
              SELECT s.id AS game_id, u.username AS username, 'Колесо' AS game,
                     s.prize_label AS outcome, s.stake AS stake, s.amount AS payout,
                     CASE WHEN s.amount>s.stake THEN 'Выигрыш'
                          WHEN s.amount=s.stake THEN 'Возврат' ELSE 'Проигрыш' END AS status,
                     s.created_at AS created_at
              FROM spins s JOIN users u ON u.id=s.user_id
              UNION ALL
              SELECT f.id AS game_id, u.username AS username, 'Монетка' AS game,
                     CASE WHEN f.side='red' THEN 'Красная' ELSE 'Зелёная' END AS outcome,
                     f.stake AS stake, CASE WHEN f.won=1 THEN f.stake*2 ELSE 0 END AS payout,
                     CASE WHEN f.won=1 THEN 'Выигрыш' ELSE 'Проигрыш' END AS status,
                     f.created_at AS created_at
              FROM coinflips f JOIN users u ON u.id=f.user_id
            ) ORDER BY created_at DESC LIMIT 200
        """).fetchall()
    section=request.args.get("section","overview")
    if section not in ("overview","wheel","promos","users","balance","history"):
        section="overview"
    return page(render_template_string("""
    <div class="adm-shell">
      <aside class="adm-sidebar">
        <div class="adm-brand"><span class="adm-brand-icon">✦</span><div><b>RADMAIL</b><small>CONTROL CENTER</small></div></div>
        <div class="adm-nav-caption">РАЗДЕЛЫ</div>
        <a class="adm-nav {% if section=='overview' %}active{% endif %}" href="/admin"><span>⌂</span>Обзор</a>
        <a class="adm-nav {% if section=='wheel' %}active{% endif %}" href="/admin?section=wheel"><span>◉</span>Колесо и шансы</a>
        <a class="adm-nav {% if section=='promos' %}active{% endif %}" href="/admin?section=promos"><span>◇</span>Промокоды</a>
        <a class="adm-nav {% if section=='users' %}active{% endif %}" href="/admin?section=users"><span>♙</span>Пользователи</a>
        <a class="adm-nav {% if section=='history' %}active{% endif %}" href="/admin?section=history"><span>▤</span>История игр</a>
        <a class="adm-nav {% if section=='balance' %}active{% endif %}" href="/admin?section=balance"><span>＋</span>Пополнить баланс</a>
        <div class="adm-sidebar-foot"><span class="adm-online-dot"></span>Панель администратора</div>
      </aside>
      <main class="adm-main">
        <header class="adm-topbar"><div><div class="adm-eyebrow">УПРАВЛЕНИЕ ПЛАТФОРМОЙ</div>
          <h1>{% if section=='overview' %}Обзор{% elif section=='wheel' %}Колесо и шансы{% elif section=='promos' %}Промокоды{% elif section=='users' %}Пользователи{% elif section=='history' %}История игр{% else %}Пополнение баланса{% endif %}</h1>
          <p>Настройки виртуального игрового проекта</p></div><div class="adm-avatar">A</div></header>

        {% if section=='overview' %}
          <div class="adm-welcome"><div><span class="adm-welcome-tag">РАБОЧЕЕ ПРОСТРАНСТВО</span><h2>Добро пожаловать в панель управления</h2><p>Выбери нужный раздел в боковом меню. Все инструменты находятся отдельно, чтобы ничего не мешало обзору.</p></div><div class="adm-welcome-art">✦</div></div>
          <div class="adm-metrics">
            <article class="adm-metric"><span>Пользователи</span><b>{{stats.users}}</b><small>Всего аккаунтов</small><i>♙</i></article>
            <article class="adm-metric"><span>Сектора колеса</span><b>{{stats.active_sectors}}</b><small>Активных секторов</small><i>◉</i></article>
            <article class="adm-metric"><span>Промокоды</span><b>{{stats.promos}}</b><small>Создано кодов</small><i>◇</i></article>
            <article class="adm-metric"><span>Запуски игр</span><b>{{stats.spins + stats.coinflips}}</b><small>Всего раундов</small><i>✧</i></article>
          </div>
          <h3 class="adm-section-heading">Быстрый доступ</h3>
          <div class="adm-quick-grid">
            <a href="/admin?section=wheel" class="adm-quick"><span>◉</span><b>Настроить колесо</b><small>Множители, сектора и шансы</small><em>→</em></a>
            <a href="/admin?section=promos" class="adm-quick"><span>◇</span><b>Управление промокодами</b><small>Создавать и проверять коды</small><em>→</em></a>
            <a href="/admin?section=users" class="adm-quick"><span>♙</span><b>Список пользователей</b><small>Аккаунты и игровая активность</small><em>→</em></a>
            <a href="/admin?section=history" class="adm-quick"><span>▤</span><b>История игр</b><small>Последние 200 раундов на сайте</small><em>→</em></a>
            <a href="/admin?section=balance" class="adm-quick"><span>＋</span><b>Пополнить баланс</b><small>Изменить виртуальный баланс игрока</small><em>→</em></a>
          </div>
        {% elif section=='wheel' %}
          <div class="adm-card">
            <div class="adm-card-head"><div><h2>Сектора колеса</h2><p>Настраивай множители и их относительные шансы.</p></div><span class="adm-count">{{stats.active_sectors}} активны</span></div>
            {% for p in prizes %}
              <div class="adm-sector">
                <div class="adm-sector-name"><b>x{{'%g'|format(p['multiplier'])}}</b><span>{{p['label']}}</span><small>{% if p['active'] and chance_total>0 %}Фактический шанс: {{'%.2f'|format(100*p['weight']/chance_total)}}%{% else %}Отключён{% endif %}</small></div>
                <form method="post" class="adm-inline-form"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="id" value="{{p['id']}}"><input type="hidden" name="action" value="chance"><label>Шанс</label><input class="field" name="chance" type="number" min="0.01" max="100" step="0.01" value="{{'%.2f'|format(p['weight'])}}" required><button class="adm-btn adm-btn-soft">Сохранить</button></form>
                <div class="adm-actions"><form method="post"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="id" value="{{p['id']}}"><button class="adm-btn adm-btn-soft" name="action" value="toggle">{{'Выключить' if p['active'] else 'Включить'}}</button></form><form method="post" onsubmit="return confirm('Удалить сектор?')"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="id" value="{{p['id']}}"><button class="adm-btn adm-btn-danger" name="action" value="delete">Удалить</button></form></div>
              </div>
            {% else %}<p class="adm-empty">Секторов пока нет. Добавь первый ниже.</p>{% endfor %}
          </div>
          <div class="adm-card adm-form-card"><h2>Добавить сектор</h2><p>Шанс задаётся относительно других активных секторов. Например, шанс 20 при сумме 100 означает 20%.</p>
            <form method="post" class="adm-form"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="action" value="prize">
              <label>Название сектора</label><input class="field" name="label" placeholder="Например x4" required>
              <div class="adm-form-row"><div><label>Множитель</label><input class="field" name="multiplier" type="number" min="0" max="1000" step="0.01" placeholder="4" required></div><div><label>Шанс</label><input class="field" name="chance" type="number" min="0.01" max="100" step="0.01" placeholder="10" required></div></div>
              <button class="adm-btn adm-btn-primary">＋ Добавить сектор</button>
            </form>
          </div>
        {% elif section=='promos' %}
          <div class="adm-card adm-form-card"><h2>Создать промокод</h2><p>Настрой сумму виртуального бонуса и лимит активаций.</p>
            <form method="post" class="adm-form"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="action" value="promo">
              <label>Промокод</label><input class="field" name="code" maxlength="40" placeholder="BONUS2026" required>
              <div class="adm-form-row"><div><label>Бонус, виртуальные ₽</label><input class="field" type="number" name="amount" min="0" required></div><div><label>Лимит активаций</label><input class="field" type="number" name="limit" min="1" required></div></div>
              <button class="adm-btn adm-btn-primary">＋ Создать промокод</button>
            </form>
          </div>
          <div class="adm-card"><div class="adm-card-head"><div><h2>Все промокоды</h2><p>Созданные коды и число использований.</p></div><span class="adm-count">{{promos|length}} кодов</span></div>
            {% for p in promos %}<div class="adm-promo-row"><div><b>{{p['code']}}</b><small>{{p['amount']}} виртуальных ₽ · {{p['uses']}} из {{p['max_uses']}}</small></div><span class="adm-status">{{'Активен' if p['active'] else 'Выключен'}}</span></div>{% else %}<p class="adm-empty">Промокодов пока нет.</p>{% endfor %}
          </div>
        {% elif section=='users' %}
          <div class="adm-card"><div class="adm-card-head"><div><h2>Пользователи</h2><p>Список аккаунтов и игровая активность. Управление балансом — в отдельном разделе.</p></div><span class="adm-count">{{users|length}} аккаунтов</span></div>
            <div class="adm-table-wrap"><table class="adm-table"><thead><tr><th>ID</th><th>Пользователь</th><th>Баланс</th><th>Колесо</th><th>Монетка</th><th>Последняя игра</th><th>Статус / управление</th></tr></thead><tbody>
            {% for u in users %}<tr><td>{{u['id']}}</td><td><button type="button" class="leaderboard-player-link" onclick="openPlayerProfile({{u['username']|tojson}})">{{u['username']}}</button>{% if u['is_admin'] %}<small>Администратор</small>{% endif %}</td><td>{{u['balance']}} ₽</td><td>{{u['wheel_games']}}</td><td>{{u['coinflip_games']}}</td><td>{% if u['last_game_at'] %}{{u['last_game_at']|datefmt}}{% else %}—{% endif %}</td><td><form method="post" class="adm-inline-form"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="uid" value="{{u['id']}}">{% if u['is_banned'] %}<span class="adm-status">Заблокирован</span><button class="adm-btn adm-btn-soft" name="action" value="unban">Разбанить</button>{% elif not u['is_admin'] %}<span class="adm-status">Активен</span><button class="adm-btn adm-btn-danger" name="action" value="ban" onclick="return confirm('Заблокировать {{u['username']}}?')">Бан</button>{% else %}<span class="adm-status">Администратор</span>{% endif %}</form></td></tr>{% endfor %}
            </tbody></table></div>
          </div>
        {% elif section=='history' %}
          <div class="adm-card">
            <div class="adm-card-head"><div><h2>История всех игр</h2><p>Последние 200 раундов всех пользователей, от новых к старым.</p></div><span class="adm-count">{{game_history|length}} записей</span></div>
            <div class="adm-table-wrap"><table class="adm-table"><thead><tr><th>Дата</th><th>Игрок</th><th>Игра</th><th>Результат</th><th>Ставка</th><th>Выплата</th><th>Итог</th></tr></thead><tbody>
            {% for g in game_history %}
              <tr><td>{{g['created_at']|datefmt}}</td><td><b>{{g['username']}}</b></td><td>{{g['game']}}</td><td>{{g['outcome']}}</td><td>{{g['stake']}} ₽</td><td>{{g['payout']}} ₽</td><td><span class="adm-status">{{g['status']}}</span></td></tr>
            {% else %}<tr><td colspan="7">Пока нет сыгранных раундов.</td></tr>{% endfor %}
            </tbody></table></div>
          </div>
        {% elif section=='balance' %}
          <div class="adm-card"><h2>Изменение баланса</h2><p>Выбери пользователя и укажи сумму. Положительное число пополняет баланс, отрицательное — уменьшает. Баланс не станет отрицательным.</p>
            <div class="adm-table-wrap"><table class="adm-table"><thead><tr><th>Пользователь</th><th>Текущий баланс</th><th>Пополнение / списание</th></tr></thead><tbody>
            {% for u in users %}<tr><td><b>{{u['username']}}</b><small>ID: {{u['id']}}</small></td><td>{{u['balance']}} ₽</td><td><form method="post" class="adm-balance-form"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="action" value="balance"><input type="hidden" name="uid" value="{{u['id']}}"><input class="field" type="number" name="amount" placeholder="+500 или -100" required><button class="adm-btn adm-btn-primary">Применить</button></form></td></tr>{% endfor %}
            </tbody></table></div>
          </div>
        {% endif %}
      </main>
    </div>
    """,section=section,prizes=prizes,promos=promos,users=users,game_history=game_history,stats=stats,chance_total=chance_total),"Админ-панель")

@app.route("/leaderboard")
@login_required
def leaderboard():
    with db() as c:
        money=c.execute("SELECT id,username,balance FROM users WHERE is_banned=0 ORDER BY balance DESC,id ASC LIMIT 50").fetchall()
        wins=c.execute("""
          SELECT u.id,u.username,
            COALESCE((SELECT SUM(s.amount) FROM spins s WHERE s.user_id=u.id AND s.amount>s.stake),0)
            + COALESCE((SELECT SUM(f.stake*2) FROM coinflips f WHERE f.user_id=u.id AND f.won=1),0)
            + COALESCE((SELECT SUM(b.payout) FROM crash_bets b WHERE b.user_id=u.id AND b.status='won'),0) AS total_winnings
          FROM users u WHERE u.is_banned=0
          ORDER BY total_winnings DESC,u.id ASC LIMIT 50
        """).fetchall()
    return page(render_template_string("""
    <section class="panel"><p><a href="/">← Все игры</a></p><h1>🏆 Таблица лидеров</h1>
      <p class="muted">Рейтинг игроков по виртуальному балансу и общей сумме выплат за выигранные раунды.</p>
      <div class="leaderboard-grid">
        <section class="adm-card"><h2>💰 Богатейшие игроки</h2><div class="adm-table-wrap"><table class="adm-table"><thead><tr><th>Место</th><th>Игрок</th><th>Баланс</th></tr></thead><tbody>
        {% for x in money %}<tr><td>#{{loop.index}}</td><td><a class="leaderboard-player-link" href="/profile-view/{{x['id']}}">{{x['username']}}</a></td><td>{{'{:,}'.format(x['balance']).replace(',',' ')}} ₽</td></tr>{% else %}<tr><td colspan="3">Пока нет игроков.</td></tr>{% endfor %}
        </tbody></table></div></section>
        <section class="adm-card"><h2>🎯 По выигрышам</h2><div class="adm-table-wrap"><table class="adm-table"><thead><tr><th>Место</th><th>Игрок</th><th>Выплаты</th></tr></thead><tbody>
        {% for x in wins %}<tr><td>#{{loop.index}}</td><td><a class="leaderboard-player-link" href="/profile-view/{{x['id']}}">{{x['username']}}</a></td><td>{{'{:,}'.format(x['total_winnings']).replace(',',' ')}} ₽</td></tr>{% else %}<tr><td colspan="3">Пока нет выигрышей.</td></tr>{% endfor %}
        </tbody></table></div></section></div></section>
    <style>.leaderboard-player-link{border:0;background:transparent;color:#79e3d1;font:inherit;font-weight:850;padding:0;cursor:pointer;text-decoration:underline;text-underline-offset:3px}.leaderboard-player-link:hover{color:#fff}.leaderboard-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:18px}.leaderboard-grid .adm-card{min-width:0}@media(max-width:760px){.leaderboard-grid{grid-template-columns:1fr}}</style>
    """,money=money,wins=wins),"Таблица лидеров")

@app.route("/health")
def health(): return {"status":"ok"}

# Initialize schema on startup. For a public deployment, configure a persistent database.
init_db()

if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT","5000")),debug=False)
