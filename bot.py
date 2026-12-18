import os
import io
import csv
import sys
import html
import json
import asyncio
import logging
from urllib.parse import quote
from datetime import datetime, timezone
from aiohttp import web
import libsql_client
from telegram import Update, ReplyKeyboardMarkup, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ConversationHandler, ContextTypes, filters,
)

# ---------------------------------------------------------
# ۱. تنظیمات پایه، لاگ‌گیری و متغیرهای محیطی
# ---------------------------------------------------------
logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO, stream=sys.stdout)
for noisy in ("httpx", "telegram", "aiohttp"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
TURSO_DATABASE_URL = os.environ.get("TURSO_DATABASE_URL", "").strip()
TURSO_AUTH_TOKEN = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
ADMIN_ID = int(os.environ.get("ADMIN_ID", "0") or "0")
SUPPORT_ID = "@Reza_saadatpour"
RENDER_EXTERNAL_URL = os.environ.get("RENDER_EXTERNAL_URL", "https://soroush-bot-w2q5.onrender.com").strip()
PORT = int(os.environ.get("PORT", "8080") or "8080")
PAGE_SIZE = 5

SUPPORT_HINT = f"\n\n💬 اگر در این مرحله به مشکلی برخوردید، به آیدی {SUPPORT_ID} پیام دهید تا مشکل شما حل شود."
BACK_BTN = "🔙 بازگشت به منوی اصلی"
PREV_BTN = "⬅️ مرحله قبل"
SKIP_VIEW_BTN = "⏭ فعلاً رد کردن (بعداً اضافه می‌کنم)"
ADMIN_EDIT_TH_BTN = "✏️ ویرایش درمانگران"

MENU_BUTTONS = {
    BACK_BTN, PREV_BTN, SKIP_VIEW_BTN, ADMIN_EDIT_TH_BTN,
    "👤 من مراجع هستم", "🩺 من درمانگر هستم", "🧭 راهنمای انتخاب آگاهانه درمانگر",
    "📊 پنل مدیریت و تاییدها", "📈 آمار ریزش و بازخوردها", "📥 دریافت فایل پشتیبان (Backup)",
    "🔍 جستجوی درمانگر", "✍️ ثبت تجربه (متنی یا صوتی)", "📝 ثبت اطلاعات و پروفایل درمانگر",
}

NEIGHBORHOODS = [
    "بلوار سجاد", "وکیل‌آباد", "احمدآباد", "فلسطین و ملک‌آباد",
    "هاشمیه", "کوهسنگی", "معلم و دانشجو", "قاسم‌آباد و الهیه", "سایر مناطق مشهد",
]
DOMAINS = [
    "فردی بزرگسال", "زوج‌درمانی", "خانواده درمانی", "کودک و نوجوان",
    "گروه درمانی", "مشاوره پیش از ازدواج", "تحصیلی و شغلی", "سایر حوزه‌ها",
]
DEFAULT_APPROACHES = [
    "انسان‌گرا", "وجودی", "شناختی-رفتاری (CBT)", "طرحواره‌درمانی",
    "متمرکز بر هیجان (EFT)", "روان‌پویشی کوتاه‌مدت", "پذیرش و تعهد (ACT)", "روانکاوی و تحلیلی",
]
MASHHAD_CLINICS = [
    ("کلینیک هیمان", "مشهد - بلوار هاشمیه، هاشمیه ۱۱", "05138844050"),
    ("کلینیک پناه", "مشهد - بلوار سجاد، بزرگمهر جنوبی", "05137608090"),
    ("پلی‌کلینیک دانشگاه فردوسی", "مشهد - پردیس دانشگاه فردوسی، دانشکده علوم تربیتی و روانشناسی", "05138805868"),
    ("کلینیک آذر", "مشهد - بلوار ملک‌آباد، خیابان فرهاد", "05137615544"),
    ("کلینیک ماهور", "مشهد - بلوار وکیل‌آباد، هنرستان", "05138689010"),
    ("خانه طرحواره‌درمانی مشهد", "مشهد - بلوار سجاد، حامد جنوبی", "05136094520"),
    ("کلینیک راه نو", "مشهد - بلوار احمدآباد، خیابان عارف", "05138443210"),
    ("کلینیک آرامش", "مشهد - بلوار معلم، بین معلم ۲۲ و ۲۴", "05136041122"),
    ("کلینیک سپهر", "مشهد - بلوار کوهسنگی، کوهسنگی ۶", "05138594030"),
    ("کلینیک مهرآفرین", "مشهد - قاسم‌آباد، بلوار شاهد", "05136624510"),
    ("کلینیک باران", "مشهد - بلوار صارمی، صارمی ۲۳", "05138672211"),
    ("کلینیک طلوع", "مشهد - بلوار فلسطین، فلسطین ۱۲", "05137651980"),
]

GUIDE_TEXTS = {
    "اخلاق": (
        "⚖️ <b>اخلاق حرفه‌ای و خطوط قرمز در اتاق درمان</b>\n\n"
        "🔒 <b>رازداری مطلق:</b> تمام صحبت‌های شما کاملاً محرمانه است.\n"
        "🚧 <b>مرزبندی حرفه‌ای:</b> درمانگر متعهد رابطه دوستی، عاطفی یا مالی خارج از جلسه برقرار نمی‌کند.\n"
        "🤝 <b>احترام و عدم قضاوت:</b> اتاق درمان جای سرزنش یا تحمیل عقاید شخصی نیست.\n"
        "📋 <b>شفافیت در روند و هزینه:</b> مدت جلسه، هزینه و قواعد کنسلی از جلسه اول روشن است."
    ),
    "چک‌لیست": (
        "🎓 <b>چک‌لیست انتخاب یک درمانگر حرفه‌ای</b>\n\n"
        "🪪 <b>۱. پروانه اشتغال تخصصی:</b> دارای مدرک مرتبط و کد نظام روانشناسی معتبر باشد.\n"
        "🎯 <b>۲. تناسب تخصص:</b> در حوزه دغدغه شما آموزش تخصصی دیده باشد.\n"
        "💚 <b>۳. احساس امنیت (اتحاد درمانی):</b> مهم‌ترین عامل موفقیت درمان، همدلی در جلسات اول است.\n"
        "⏳ <b>۴. پرهیز از وعده معجزه:</b> تغییر روانی فرآیندی تدریجی و مشترک است."
    ),
    "رویکرد": (
        "🧠 <b>رویکردهای درمانی به زبان ساده</b>\n\n"
        "🌱 <b>انسان‌گرا و وجودی:</b> رشد فردی، شناخت خود واقعی، معنا و تجربه «اینجا و اکنون».\n"
        "🧩 <b>شناختی-رفتاری (CBT):</b> اصلاح خطاهای فکری و رفتاری (ساختارمند و تمرین‌محور).\n"
        "🪤 <b>طرحواره‌درمانی:</b> ریشه‌یابی تله‌های زندگی و الگوهای تکراری از کودکی.\n"
        "❤️ <b>متمرکز بر هیجان (EFT):</b> تنظیم هیجان‌های عمیق و ترمیم دلبستگی.\n"
        "🌊 <b>روان‌پویشی و تحلیلی:</b> کاوش در تعارض‌های ناخودآگاه و ریشه‌های هیجانی.\n"
        "🧭 <b>پذیرش و تعهد (ACT):</b> پذیرش هیجان‌های دشوار و حرکت به سمت ارزش‌های زندگی."
    ),
    "نحوه کار": (
        f"📖 <b>سروش چطور به شما کمک می‌کند؟</b>\n\n"
        "✍️ <b>ثبت تجربه ناشناس (متنی یا صوتی):</b> بدون ثبت هویت شما تا چراغ راه دیگران باشد.\n"
        "🩺 <b>معرفی درمانگران دارای مجوز:</b> با کد نظام، آدرس، تلفن، نقشه و بخش «من و اتاق درمان».\n"
        "🔍 <b>جستجوی خلوت و ترکیبی:</b> فیلتر همزمان بر اساس حوزه و محله.\n\n"
        f"📞 <b>پشتیبانی مستقیم:</b> {SUPPORT_ID}"
    ),
}

EDIT_LABELS = {
    "full_name": "نام و نام خانوادگی جدید (برای رفع غلط املایی)",
    "license_number": "شماره نظام روانشناسی جدید",
    "clinic_address": "آدرس جدید کلینیک اصلی",
    "clinic_phone": "شماره تماس جدید کلینیک اصلی",
    "therapy_domain": "حوزه‌های تخصصی جدید (با ویرگول جدا کنید)",
    "approach": "رویکردهای درمانی جدید (با ویرگول جدا کنید)",
    "bio": "متن جدید معرفی و سوابق",
    "therapy_view": "متن بخش «من و اتاق درمان» (۲ تا ۳ خط از فضا و حال‌وهوا در جلسات)",
}

DROP_REASONS = {
    "drop_no_clinic_info": "اطلاعات کلینیک/تلفن را نداشتم",
    "drop_too_long": "مراحل کمی طولانی بود",
    "drop_just_testing": "فقط در حال تست ربات بودم",
    "drop_tech_issue": "مشکل فنی پیش آمد",
}

def esc(val) -> str:
    return html.escape(str(val)) if val is not None else ""

def maps_url(clinic_name: str, address: str) -> str:
    q = f"مشهد {clinic_name or ''} {address if address and address != 'ثبت نشده' else ''}".strip()
    return f"https://www.google.com/maps/search/?api=1&query={quote(q)}"

def format_admin_contact(uid, uname) -> str:
    parts = []
    if uname and uname != "ندارد":
        parts.append(esc(uname if str(uname).startswith("@") else f"@{uname}"))
    if uid:
        parts.append(f'<a href="tg://user?id={esc(uid)}">💬 شروع چت مستقیم</a>')
    return " | ".join(parts) if parts else "ثبت نشده (پروفایل قدیمی)"

# ---------------------------------------------------------
# ۲. لایه دیتابیس Turso (اتصال پایدار برای حذف تأخیر شبکه‌ای)
# ---------------------------------------------------------
_db_client = None
BOT_USERNAME = ""

async def get_db():
    global _db_client
    if _db_client is None:
        _db_client = libsql_client.create_client(
            url=TURSO_DATABASE_URL.replace("libsql://", "https://"),
            auth_token=TURSO_AUTH_TOKEN,
        )
    return _db_client

async def ensure_columns(client, table: str, cols: list[str]):
    for col in cols:
        try:
            await client.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
        except Exception:
            pass

async def init_db():
    if not TURSO_DATABASE_URL:
        return logger.error("TURSO_DATABASE_URL is missing!")
    try:
        client = await get_db()
        await client.execute("""CREATE TABLE IF NOT EXISTS experiences (
            id INTEGER PRIMARY KEY AUTOINCREMENT, therapist_name TEXT NOT NULL, clinic_name TEXT,
            clinic_address TEXT, clinic_phone TEXT, neighborhood TEXT, therapy_domain TEXT,
            approach TEXT, experience_text TEXT, voice_file_id TEXT, status TEXT DEFAULT 'pending',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP)""")
        await ensure_columns(client, "experiences", ["clinic_name", "clinic_address", "clinic_phone", "neighborhood", "therapy_domain", "approach", "voice_file_id", "status"])

        await client.execute("""CREATE TABLE IF NOT EXISTS therapists (
            id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL, license_number TEXT,
            clinic_name TEXT, clinic_address TEXT, clinic_phone TEXT, neighborhood TEXT,
            therapy_domain TEXT, approach TEXT, bio TEXT, therapy_view TEXT,
            owner_user_id TEXT, owner_username TEXT, extra_locations TEXT,
            status TEXT DEFAULT 'pending', created_at DATETIME DEFAULT CURRENT_TIMESTAMP)""")
        await ensure_columns(client, "therapists", ["license_number", "clinic_name", "clinic_address", "clinic_phone", "neighborhood", "therapy_domain", "approach", "bio", "therapy_view", "owner_user_id", "owner_username", "extra_locations", "status"])

        await client.execute("""CREATE TABLE IF NOT EXISTS clinics (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, address TEXT, phone TEXT, status TEXT DEFAULT 'approved')""")
        await ensure_columns(client, "clinics", ["address", "phone", "status"])
        await client.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_clinics_name ON clinics(name)")

        await client.execute("CREATE TABLE IF NOT EXISTS approaches (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL)")
        for ap in DEFAULT_APPROACHES:
            await client.execute("INSERT OR IGNORE INTO approaches (name) VALUES (?)", [ap])

        await client.execute("""CREATE TABLE IF NOT EXISTS user_journey (
            user_id INTEGER PRIMARY KEY, role TEXT, last_step TEXT, status TEXT DEFAULT 'in_progress',
            updated_at INTEGER, followup_sent INTEGER DEFAULT 0, drop_reason TEXT)""")
        await ensure_columns(client, "user_journey", ["role"])

        for name, addr, phone in MASHHAD_CLINICS:
            await client.execute("INSERT OR IGNORE INTO clinics (name, address, phone, status) VALUES (?, ?, ?, 'approved')", [name, addr, phone])
        logger.info("Database initialized successfully.")
    except Exception as e:
        logger.exception(f"Database init error: {e}")

async def get_approaches(include_unsure: bool = True) -> list[str]:
    try:
        client = await get_db()
        rs = await client.execute("SELECT name FROM approaches ORDER BY id ASC")
        items = [r[0] for r in rs.rows] or list(DEFAULT_APPROACHES)
    except Exception:
        items = list(DEFAULT_APPROACHES)
    if include_unsure and "مطمئن نیستم / نمی‌دانم" not in items:
        items.append("مطمئن نیستم / نمی‌دانم")
    return items

async def get_approved_clinics() -> list[str]:
    try:
        client = await get_db()
        rs = await client.execute("SELECT name FROM clinics WHERE status = 'approved' ORDER BY id ASC")
        return [r[0] for r in rs.rows]
    except Exception:
        return []

async def track_step(user_id: int, step_name: str, role: str = "مراجع", status: str = "in_progress"):
    if not user_id or user_id == ADMIN_ID:
        return
    now_ts = int(datetime.now(timezone.utc).timestamp())
    try:
        client = await get_db()
        if status == "completed":
            await client.execute(
                "INSERT INTO user_journey (user_id, role, last_step, status, updated_at, followup_sent) VALUES (?, ?, ?, 'completed', ?, 0) "
                "ON CONFLICT(user_id) DO UPDATE SET role=excluded.role, last_step=excluded.last_step, status='completed', updated_at=excluded.updated_at",
                [user_id, role, step_name, now_ts],
            )
        else:
            await client.execute(
                "INSERT INTO user_journey (user_id, role, last_step, status, updated_at, followup_sent) VALUES (?, ?, ?, 'in_progress', ?, 0) "
                "ON CONFLICT(user_id) DO UPDATE SET role=excluded.role, last_step=excluded.last_step, status='in_progress', updated_at=excluded.updated_at, followup_sent=0",
                [user_id, role, step_name, now_ts],
            )
    except Exception as e:
        logger.error(f"track_step error: {e}")

# ---------------------------------------------------------
# ۳. سازنده‌های کیبورد (Keyboard Builders)
# ---------------------------------------------------------
def grid_kb(items: list[str], extra_rows: list[list[str]] = None) -> ReplyKeyboardMarkup:
    rows = [items[i:i+2] for i in range(0, len(items), 2)]
    if extra_rows:
        rows.extend(extra_rows)
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

def start_kb(uid: int) -> ReplyKeyboardMarkup:
    rows = [["👤 من مراجع هستم", "🩺 من درمانگر هستم"], ["🧭 راهنمای انتخاب آگاهانه درمانگر"]]
    if uid == ADMIN_ID:
        rows += [["📊 پنل مدیریت و تاییدها", ADMIN_EDIT_TH_BTN], ["📈 آمار ریزش و بازخوردها", "📥 دریافت فایل پشتیبان (Backup)"]]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

CLIENT_KB = ReplyKeyboardMarkup([["🔍 جستجوی درمانگر", "✍️ ثبت تجربه (متنی یا صوتی)"], ["🧭 راهنمای انتخاب آگاهانه درمانگر"], [BACK_BTN]], resize_keyboard=True)
TH_MENU_KB = ReplyKeyboardMarkup([["📝 ثبت اطلاعات و پروفایل درمانگر"], ["🧭 راهنمای انتخاب آگاهانه درمانگر"], [BACK_BTN]], resize_keyboard=True)
GUIDE_KB = ReplyKeyboardMarkup([
    ["⚖️ اخلاق حرفه‌ای و خطوط قرمز درمانگر"], ["🎓 چک‌لیست انتخاب درمانگر حرفه‌ای"],
    ["🧠 رویکردهای درمانی به زبان ساده"], ["📖 نحوه کار با ربات"], [BACK_BTN]
], resize_keyboard=True)
SEARCH_TYPE_KB = ReplyKeyboardMarkup([
    ["🎯 + 📍 جستجوی ترکیبی (حوزه و محله)"],
    ["👤 جستجو با نام درمانگر", "🏥 جستجو با کلینیک"],
    ["🎯 جستجو با حوزه درمان", "🧠 جستجو با رویکرد"],
    ["📍 جستجو با محله", "📋 آخرین تجربه‌ها و درمانگران"], [BACK_BTN]
], resize_keyboard=True)
NEIGHBORHOOD_KB = grid_kb(NEIGHBORHOODS, [[PREV_BTN, BACK_BTN]])

def multiselect_kb(items: list[str], selected: set[int], prefix: str, allow_add: bool = False) -> InlineKeyboardMarkup:
    btns = []
    for i in range(0, len(items), 2):
        btns.append([
            InlineKeyboardButton(f"{'✅' if j in selected else '⬜'} {items[j]}", callback_data=f"{prefix}_tog_{j}")
            for j in range(i, min(i + 2, len(items)))
        ])
    if allow_add:
        btns.append([InlineKeyboardButton("➕ افزودن رویکرد جدید (دستی)", callback_data=f"{prefix}_add")])
    btns.append([InlineKeyboardButton(f"✅ تایید و ادامه ({len(selected)} مورد)", callback_data=f"{prefix}_done")])
    btns.append([InlineKeyboardButton(PREV_BTN, callback_data=f"{prefix}_prev")])
    return InlineKeyboardMarkup(btns)

async def clinics_kb(add_new: bool = True, prev: bool = True) -> ReplyKeyboardMarkup:
    extra = [["➕ ثبت کلینیک جدید", "مطب شخصی / نامشخص"]] if add_new else []
    extra.append([PREV_BTN, BACK_BTN] if prev else [BACK_BTN])
    return grid_kb(await get_approved_clinics(), extra)

# ---------------------------------------------------------
# ۴. مراحل یکپارچه گفتگو و Deep Linkها (th_ و claim_)
# ---------------------------------------------------------
(
    ST_NAME, ST_LICENSE, ST_CLINIC, ST_NEW_CLINIC, ST_ADDR, ST_PHONE,
    ST_CONFIRM_CLINIC, ST_NEIGHBORHOOD, ST_DOMAIN, ST_APPROACH,
    ST_NEW_APPROACH, ST_CONTENT_OR_BIO, ST_THERAPY_VIEW,
    ST_SEARCH_TYPE, ST_SEARCH_QUERY, ST_COMBO_NEIGHBORHOOD, ST_GUIDE,
) = range(17)

def is_th(context: ContextTypes.DEFAULT_TYPE) -> bool:
    return context.user_data.get("flow_role") == "th"

async def get_bot_username(bot) -> str:
    global BOT_USERNAME
    if not BOT_USERNAME:
        BOT_USERNAME = (await bot.get_me()).username
    return BOT_USERNAME

async def build_therapist_detail_payload(bot_username: str, item_id: str | int):
    client = await get_db()
    rs = await client.execute(
        "SELECT t.full_name, t.license_number, t.clinic_name, COALESCE(NULLIF(t.clinic_address,'ثبت نشده'), c.address, 'ثبت نشده'), "
        "COALESCE(NULLIF(t.clinic_phone,'ثبت نشده'), c.phone, 'ثبت نشده'), t.neighborhood, t.therapy_domain, t.approach, t.bio, t.therapy_view, t.extra_locations "
        "FROM therapists t LEFT JOIN clinics c ON t.clinic_name = c.name WHERE t.id = ?", [item_id]
    )
    if not rs.rows:
        return None, None
    r = rs.rows[0]
    exp_cnt = (await client.execute("SELECT COUNT(*) FROM experiences WHERE status='approved' AND therapist_name LIKE ?", [f"%{r[0]}%"])).rows[0][0]
    share_link = f"https://t.me/{bot_username}?start=th_{item_id}"
    extra = f"\n➕ <b>سایر محل‌های فعالیت:</b>\n{esc(r[10])}" if r[10] else ""
    view = f"\n\n🛋 <b>من و اتاق درمان:</b>\n{esc(r[9])}" if r[9] else ""
    txt = (
        f"🩺 <b>درمانگر:</b> {esc(r[0])} (نظام: <code>{esc(r[1])}</code>)\n"
        f"🏥 <b>کلینیک:</b> {esc(r[2])} (📍 {esc(r[5])})\n"
        f"🗺 {esc(r[3])}\n☎️ <code>{esc(r[4])}</code>{extra}\n"
        f"🎯 {esc(r[6])}\n🧠 {esc(r[7])}\n📋 {esc(r[8])}{view}\n\n"
        f"🔗 <b>لینک اشتراک‌گذاری:</b> {share_link}"
    )
    btns = []
    if exp_cnt > 0:
        btns.append([InlineKeyboardButton(f"💬 مشاهده تجربه‌های مراجعان ({exp_cnt} تجربه)", callback_data=f"thexps_{item_id}")])
    btns.append([
        InlineKeyboardButton("🗺 موقعیت روی نقشه", url=maps_url(r[2], r[3])),
        InlineKeyboardButton("⚠️ گزارش تغییر اطلاعات", callback_data=f"rep_th_{item_id}"),
    ])
    return txt, InlineKeyboardMarkup(btns)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    # ۱. لینک اختصاصی مشاهده پروفایل درمانگر (/start th_12)
    if context.args and context.args[0].startswith("th_"):
        tid = context.args[0].replace("th_", "")
        txt, kb = await build_therapist_detail_payload(await get_bot_username(context.bot), tid)
        if txt:
            await update.message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=kb)
            return ConversationHandler.END

    # ۲. لینک یک‌کلیکه اتصال پروفایل قبلی به اکانت تلگرام درمانگر (/start claim_12)
    if context.args and context.args[0].startswith("claim_"):
        tid = context.args[0].replace("claim_", "")
        user = update.effective_user
        uid, uname = str(user.id), (f"@{user.username}" if user.username else "ندارد")
        client = await get_db()
        rs = await client.execute("SELECT full_name FROM therapists WHERE id = ?", [tid])
        if rs.rows:
            tname = rs.rows[0][0]
            await client.execute(
                "UPDATE therapists SET owner_user_id = ?, owner_username = ? WHERE id = ?",
                [uid, uname, tid],
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("✏️ ویرایش پروفایل من (نام، سوابق، اتاق درمان، رویکرد...)", callback_data=f"editth_menu_{tid}")],
                [InlineKeyboardButton("➕ افزودن کلینیک / مطب دوم", callback_data=f"editth_addloc_{tid}")],
            ])
            await update.message.reply_text(
                f"✅ {esc(tname)} گرامی، پروفایل شما با موفقیت به حساب تلگرام‌تان متصل شد.\n"
                "از این پس با زدن «🩺 من درمانگر هستم» یا دکمه‌های زیر می‌توانید اطلاعات خود را ویرایش کنید:",
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            return ConversationHandler.END

    txt = (
        "سلام! به «سروش» خوش آمدید 🌱✨\n\n"
        "«سروش» پلتفرم جامع معرفی درمانگران و اشتراک تجربه‌های واقعی مراجعان در <b>مشهد</b> است.\n"
        "• <b>مراجعان:</b> جستجوی هوشمند درمانگر و ثبت تجربه ناشناس (متنی یا صوتی)\n"
        "• <b>درمانگران:</b> ثبت و مدیریت پروفایل حرفه‌ای با لینک اشتراک‌گذاری اختصاصی\n\n"
        f"💬 پشتیبانی و راهنمایی: {SUPPORT_ID}\n\n👇 نقش خود را انتخاب کنید:"
    )
    await update.message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=start_kb(update.effective_user.id))
    return ConversationHandler.END

async def enter_client_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        f"👤 <b>بخش مراجعان</b>\n\n• با «🔍 جستجوی درمانگر» پروفایل‌ها و تجربه‌ها را ببینید.\n• با «✍️ ثبت تجربه» تجربه خود را ناشناس ثبت کنید.\n\n💬 پشتیبانی: {SUPPORT_ID}",
        parse_mode=ParseMode.HTML, reply_markup=CLIENT_KB
    )
    return ConversationHandler.END

async def enter_therapist_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = str(update.effective_user.id)
    client = await get_db()
    rs = await client.execute("SELECT id, full_name, clinic_name, status FROM therapists WHERE owner_user_id = ? ORDER BY id DESC LIMIT 1", [uid])
    if rs.rows:
        tid, name, clinic, st = rs.rows[0]
        share_link = f"https://t.me/{await get_bot_username(context.bot)}?start=th_{tid}"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✏️ ویرایش پروفایل من (نام، سوابق، اتاق درمان، رویکرد...)", callback_data=f"editth_menu_{tid}")],
            [InlineKeyboardButton("➕ افزودن کلینیک / مطب دوم به همین پروفایل", callback_data=f"editth_addloc_{tid}")],
        ])
        await update.message.reply_text(
            f"🩺 <b>پروفایل شما ثبت است:</b>\n👤 <b>نام:</b> {esc(name)}\n🏥 <b>کلینیک:</b> {esc(clinic)}\n"
            f"📌 <b>وضعیت:</b> {'تایید شده ✅' if st == 'approved' else 'در انتظار تایید ⏳'}\n"
            f"🔗 <b>لینک اختصاصی پروفایل شما:</b>\n{share_link}\n\n"
            "برای جلوگیری از نمایش تکراری، از دکمه‌های زیر استفاده کنید:",
            parse_mode=ParseMode.HTML, reply_markup=kb
        )
        return ConversationHandler.END
    await update.message.reply_text(
        f"🩺 <b>بخش همکاران و درمانگران مشهد</b>\n\nبا ثبت مشخصات حرفه‌ای خود، به مراجعان کمک کنید انتخاب آگاهانه‌تری داشته باشند.\n💬 پشتیبانی همکاران: {SUPPORT_ID}",
        parse_mode=ParseMode.HTML, reply_markup=TH_MENU_KB
    )
    return ConversationHandler.END

async def open_guide(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("🧭 <b>راهنمای انتخاب آگاهانه درمانگر</b>\n\nیکی از موضوعات زیر را انتخاب کنید 👇", parse_mode=ParseMode.HTML, reply_markup=GUIDE_KB)
    return ST_GUIDE

async def handle_guide(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    choice = update.message.text.strip()
    if choice == BACK_BTN:
        return await start(update, context)
    text = next((v for k, v in GUIDE_TEXTS.items() if k in choice), "👇 یکی از موضوعات زیر را انتخاب کنید:")
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=GUIDE_KB)
    return ST_GUIDE

# --- شروع مشترک جریان ثبت تجربه یا ثبت‌نام درمانگر ---
async def begin_flow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text
    context.user_data.clear()
    role = "th" if "درمانگر" in text else "exp"
    context.user_data["flow_role"] = role
    label = "درمانگر" if role == "th" else "مراجع"
    await track_step(update.effective_user.id, f"{label}: ۱. وارد کردن نام", role=label)
    prompt = (
        "🩺 <b>ثبت‌نام درمانگر — گام ۱</b>\n\n👤 نام و نام خانوادگی خود را وارد کنید:"
        if role == "th"
        else "📍 <b>ثبت تجربه — گام ۱</b>\n\n👤 نام و نام خانوادگی درمانگر را بنویسید (مثال: علی رضایی):"
    )
    await update.message.reply_text(prompt + SUPPORT_HINT, parse_mode=ParseMode.HTML, reply_markup=ReplyKeyboardMarkup([[BACK_BTN]], resize_keyboard=True))
    return ST_NAME

async def step_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    if len(t) < 3:
        await update.message.reply_text(f"⚠️ لطفاً نام را کامل‌تر وارد کنید:{SUPPORT_HINT}", parse_mode=ParseMode.HTML)
        return ST_NAME
    context.user_data["name"] = t
    if is_th(context):
        await track_step(update.effective_user.id, "درمانگر: ۲. کد نظام", role="درمانگر")
        await update.message.reply_text(
            f"🪪 <b>گام ۲ — شماره نظام روانشناسی</b>\n\nکد عضویت/پروانه اشتغال خود را وارد کنید (مثال: 61126):{SUPPORT_HINT}",
            parse_mode=ParseMode.HTML, reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True)
        )
        return ST_LICENSE
    await track_step(update.effective_user.id, "مراجع: ۲. انتخاب کلینیک", role="مراجع")
    await update.message.reply_text("🏥 کلینیک را از لیست زیر انتخاب کنید:", reply_markup=await clinics_kb())
    return ST_CLINIC

async def step_license(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    if t == PREV_BTN:
        await update.message.reply_text("👤 نام و نام خانوادگی را مجدداً وارد کنید:", reply_markup=ReplyKeyboardMarkup([[BACK_BTN]], resize_keyboard=True))
        return ST_NAME
    context.user_data["license_number"] = t
    await track_step(update.effective_user.id, "درمانگر: ۳. انتخاب کلینیک", role="درمانگر")
    await update.message.reply_text("🏥 کلینیک محل فعالیت در مشهد را انتخاب کنید:", reply_markup=await clinics_kb())
    return ST_CLINIC

async def step_clinic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    if t == PREV_BTN:
        if is_th(context):
            await update.message.reply_text("🪪 کد نظام را وارد کنید:", reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True))
            return ST_LICENSE
        await update.message.reply_text("👤 نام درمانگر را وارد کنید:", reply_markup=ReplyKeyboardMarkup([[BACK_BTN]], resize_keyboard=True))
        return ST_NAME

    if t == "➕ ثبت کلینیک جدید":
        context.user_data["is_new_clinic"] = True
        await update.message.reply_text("🏥 نام کلینیک جدید را بنویسید:", reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True))
        return ST_NEW_CLINIC
    if t == "مطب شخصی / نامشخص":
        context.user_data.update({"clinic_name": "مطب شخصی", "is_new_clinic": False})
        skip = [["⏭ رد کردن آدرس"], [PREV_BTN, BACK_BTN]] if not is_th(context) else [[PREV_BTN, BACK_BTN]]
        await update.message.reply_text("🗺 آدرس مطب شخصی در مشهد را بنویسید:", reply_markup=ReplyKeyboardMarkup(skip, resize_keyboard=True))
        return ST_ADDR
    if t not in await get_approved_clinics():
        await update.message.reply_text(f"⚠️ لطفاً از دکمه‌های زیر انتخاب کنید:{SUPPORT_HINT}", parse_mode=ParseMode.HTML, reply_markup=await clinics_kb())
        return ST_CLINIC

    context.user_data["clinic_name"] = t
    client = await get_db()
    rs = await client.execute("SELECT address, phone FROM clinics WHERE name = ?", [t])
    addr, phone = (rs.rows[0][0], rs.rows[0][1]) if rs.rows else (None, None)
    if (addr and addr != "ثبت نشده") or (phone and phone != "ثبت نشده"):
        context.user_data.update({"clinic_address": addr or "ثبت نشده", "clinic_phone": phone or "ثبت نشده"})
        await update.message.reply_text(
            f"🏥 اطلاعات <b>{esc(t)}</b>:\n🗺 <b>آدرس:</b> {esc(addr or 'ثبت نشده')}\n☎️ <b>تلفن:</b> {esc(phone or 'ثبت نشده')}\n\nآیا تایید می‌کنید؟",
            parse_mode=ParseMode.HTML,
            reply_markup=ReplyKeyboardMarkup([["✅ بله، تایید اطلاعات"], ["✏️ اصلاح آدرس و تلفن"], [PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return ST_CONFIRM_CLINIC

    context.user_data["is_new_clinic"] = True
    await update.message.reply_text(f"🗺 آدرس دقیق <b>{esc(t)}</b> را بنویسید:", parse_mode=ParseMode.HTML, reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True))
    return ST_ADDR

async def step_new_clinic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    if t == PREV_BTN:
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=await clinics_kb())
        return ST_CLINIC
    context.user_data["clinic_name"] = t
    extra = [["⏭ رد کردن آدرس"], [PREV_BTN, BACK_BTN]] if not is_th(context) else [[PREV_BTN, BACK_BTN]]
    await update.message.reply_text(f"🗺 آدرس <b>{esc(t)}</b> را بنویسید:", parse_mode=ParseMode.HTML, reply_markup=ReplyKeyboardMarkup(extra, resize_keyboard=True))
    return ST_ADDR

async def step_addr(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    if t == PREV_BTN:
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=await clinics_kb())
        return ST_CLINIC
    context.user_data["clinic_address"] = "ثبت نشده" if t == "⏭ رد کردن آدرس" else t
    extra = [["⏭ رد کردن شماره تلفن"], [PREV_BTN, BACK_BTN]] if not is_th(context) else [[PREV_BTN, BACK_BTN]]
    await update.message.reply_text("☎️ شماره تلفن پذیرش/نوبت‌دهی را بنویسید:", reply_markup=ReplyKeyboardMarkup(extra, resize_keyboard=True))
    return ST_PHONE

async def step_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    if t == PREV_BTN:
        await update.message.reply_text("🗺 آدرس را بنویسید:", reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True))
        return ST_ADDR
    context.user_data["clinic_phone"] = "ثبت نشده" if t == "⏭ رد کردن شماره تلفن" else t
    await update.message.reply_text("📍 محله کلینیک/مطب در مشهد را انتخاب کنید:", reply_markup=NEIGHBORHOOD_KB)
    return ST_NEIGHBORHOOD

async def step_confirm_clinic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    if t == PREV_BTN:
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=await clinics_kb())
        return ST_CLINIC
    if t == "✏️ اصلاح آدرس و تلفن":
        context.user_data["is_new_clinic"] = True
        await update.message.reply_text("🗺 آدرس جدید را بنویسید:", reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True))
        return ST_ADDR
    await update.message.reply_text("📍 محله کلینیک در مشهد را انتخاب کنید:", reply_markup=NEIGHBORHOOD_KB)
    return ST_NEIGHBORHOOD

async def step_neighborhood(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    if t == PREV_BTN:
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=await clinics_kb())
        return ST_CLINIC
    if t not in NEIGHBORHOODS:
        await update.message.reply_text(f"⚠️ محله را از دکمه‌ها انتخاب کنید:{SUPPORT_HINT}", parse_mode=ParseMode.HTML, reply_markup=NEIGHBORHOOD_KB)
        return ST_NEIGHBORHOOD
    context.user_data.update({"neighborhood": t, "sel_domains": set()})
    await track_step(update.effective_user.id, "انتخاب حوزه‌های درمانی", role="درمانگر" if is_th(context) else "مراجع")
    await update.message.reply_text(
        "🎯 <b>حوزه‌های درمانی (انتخاب چندگزینه‌ای)</b>\nیک یا چند گزینه را تیک بزنید و سپس «✅ تایید و ادامه» را بزنید:",
        parse_mode=ParseMode.HTML, reply_markup=multiselect_kb(DOMAINS, set(), "msdom")
    )
    return ST_DOMAIN

async def cb_domain(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    sel: set = context.user_data.setdefault("sel_domains", set())
    if q.data == "msdom_prev":
        await q.answer()
        await q.message.reply_text("📍 محله را انتخاب کنید:", reply_markup=NEIGHBORHOOD_KB)
        return ST_NEIGHBORHOOD
    if q.data.startswith("msdom_tog_"):
        idx = int(q.data.split("_")[2])
        sel.symmetric_difference_update({idx})
        await q.answer()
        await q.edit_message_reply_markup(reply_markup=multiselect_kb(DOMAINS, sel, "msdom"))
        return ST_DOMAIN
    if not sel:
        await q.answer("⚠️ حداقل یک حوزه انتخاب کنید.", show_alert=True)
        return ST_DOMAIN
    chosen = "، ".join(DOMAINS[i] for i in sorted(sel))
    ap_list = await get_approaches(include_unsure=not is_th(context))
    context.user_data.update({"therapy_domain": chosen, "ap_list": ap_list, "sel_approaches": set()})
    await q.answer()
    await q.edit_message_text(f"✅ <b>حوزه‌ها:</b> {esc(chosen)}", parse_mode=ParseMode.HTML)
    await q.message.reply_text(
        "🧠 <b>رویکردهای درمانی (انتخاب چندگزینه‌ای)</b>\nاگر رویکرد مورد نظرتان نبود دکمه «➕ افزودن رویکرد جدید» را بزنید:",
        parse_mode=ParseMode.HTML, reply_markup=multiselect_kb(ap_list, set(), "msapp", allow_add=True)
    )
    return ST_APPROACH

async def cb_approach(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    sel: set = context.user_data.setdefault("sel_approaches", set())
    ap_list = context.user_data.get("ap_list") or await get_approaches(include_unsure=not is_th(context))
    if q.data == "msapp_prev":
        await q.answer()
        await q.message.reply_text("🎯 حوزه‌ها را اصلاح کنید:", reply_markup=multiselect_kb(DOMAINS, context.user_data.get("sel_domains", set()), "msdom"))
        return ST_DOMAIN
    if q.data == "msapp_add":
        await q.answer()
        await q.message.reply_text("✍️ نام رویکرد جدید را بنویسید (به لیست گزینه‌ها هم اضافه می‌شود):", reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True))
        return ST_NEW_APPROACH
    if q.data.startswith("msapp_tog_"):
        idx = int(q.data.split("_")[2])
        sel.symmetric_difference_update({idx})
        await q.answer()
        await q.edit_message_reply_markup(reply_markup=multiselect_kb(ap_list, sel, "msapp", allow_add=True))
        return ST_APPROACH
    if not sel:
        await q.answer("⚠️ حداقل یک گزینه انتخاب کنید.", show_alert=True)
        return ST_APPROACH

    chosen = "، ".join(ap_list[i] for i in sorted(sel) if i < len(ap_list))
    context.user_data["approach"] = chosen
    await q.answer()
    await q.edit_message_text(f"✅ <b>رویکردها:</b> {esc(chosen)}", parse_mode=ParseMode.HTML)
    msg = (
        f"📝 <b>معرفی کوتاه و سوابق حرفه‌ای</b>\nتحصیلات، دوره‌ها و محورهای کاری خود را بنویسید:{SUPPORT_HINT}"
        if is_th(context)
        else f"📝 <b>شرح تجربه شما (متنی یا صوتی)</b>\nتجربه مثبت خود را بنویسید یا یک پیام صوتی (Voice) ارسال کنید (کاملاً ناشناس):{SUPPORT_HINT}"
    )
    await q.message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True))
    return ST_CONTENT_OR_BIO

async def step_new_approach(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    sel: set = context.user_data.setdefault("sel_approaches", set())
    if t != PREV_BTN and len(t) >= 2:
        client = await get_db()
        await client.execute("INSERT OR IGNORE INTO approaches (name) VALUES (?)", [t])
    ap_list = await get_approaches(include_unsure=not is_th(context))
    context.user_data["ap_list"] = ap_list
    if t in ap_list:
        sel.add(ap_list.index(t))
    await update.message.reply_text("🧠 لیست رویکردها به‌روز شد! موارد دلخواه را تیک بزنید:", reply_markup=multiselect_kb(ap_list, sel, "msapp", allow_add=True))
    return ST_APPROACH

async def upsert_new_clinic(client, data: dict):
    c_name = data.get("clinic_name", "نامشخص")
    if data.get("is_new_clinic") and c_name not in ("مطب شخصی", "نامشخص"):
        await client.execute(
            "INSERT INTO clinics (name, address, phone, status) VALUES (?, ?, ?, 'pending') "
            "ON CONFLICT(name) DO UPDATE SET address=COALESCE(NULLIF(excluded.address,'ثبت نشده'), clinics.address), "
            "phone=COALESCE(NULLIF(excluded.phone,'ثبت نشده'), clinics.phone), status='pending'",
            [c_name, data.get("clinic_address", "ثبت نشده"), data.get("clinic_phone", "ثبت نشده")],
        )

async def step_content_or_bio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message.text:
        t = update.message.text.strip()
        if t == BACK_BTN:
            return await start(update, context)
        if t == PREV_BTN:
            ap_list = context.user_data.get("ap_list") or await get_approaches(include_unsure=not is_th(context))
            await update.message.reply_text("🧠 رویکردها را اصلاح کنید:", reply_markup=multiselect_kb(ap_list, context.user_data.get("sel_approaches", set()), "msapp", allow_add=True))
            return ST_APPROACH
    if is_th(context):
        context.user_data["bio"] = (update.message.text or "").strip()
        await update.message.reply_text(
            "🛋 <b>من و اتاق درمان (اختیاری)</b>\n\n"
            "اگر قرار باشد در ۲ تا ۳ خط بگویید <b>یک مراجع در اتاق درمانِ شما با چه فضا، رویکرد انسانی و حال‌وهوایی روبه‌رو می‌شود</b>، چه می‌گویید؟\n\n"
            "<i>(مثلاً: من اتاق درمان را فضایی امن برای شنیده شدن بدون قضاوت می‌بینم، یا بیشتر به گفت‌وگوی صمیمی و عملی باور دارم.)</i>",
            parse_mode=ParseMode.HTML, reply_markup=ReplyKeyboardMarkup([[SKIP_VIEW_BTN], [PREV_BTN, BACK_BTN]], resize_keyboard=True)
        )
        return ST_THERAPY_VIEW

    voice_id = update.message.voice.file_id if update.message.voice else None
    exp_text = (update.message.caption or "🎤 [تجربه صوتی ضبط‌شده]").strip() if voice_id else (update.message.text or "").strip()
    if not voice_id and not exp_text:
        await update.message.reply_text(f"⚠️ لطفاً متن یا ویس ارسال کنید:{SUPPORT_HINT}", parse_mode=ParseMode.HTML)
        return ST_CONTENT_OR_BIO
    data = context.user_data
    client = await get_db()
    await upsert_new_clinic(client, data)
    res = await client.execute(
        "INSERT INTO experiences (therapist_name, clinic_name, clinic_address, clinic_phone, neighborhood, therapy_domain, approach, experience_text, voice_file_id, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')",
        [data.get("name"), data.get("clinic_name"), data.get("clinic_address", "ثبت نشده"), data.get("clinic_phone", "ثبت نشده"),
         data.get("neighborhood"), data.get("therapy_domain"), data.get("approach"), exp_text, voice_id],
    )
    eid = res.last_insert_rowid or 1
    await track_step(update.effective_user.id, "تکمیل‌شده", role="مراجع", status="completed")
    await update.message.reply_text("✅ <b>تجربه شما با موفقیت و کاملاً ناشناس ثبت شد!</b> پس از تایید منتشر می‌شود 🌱", parse_mode=ParseMode.HTML, reply_markup=start_kb(update.effective_user.id))
    if ADMIN_ID:
        msg = f"🆕 <b>تجربه جدید (#{eid})</b>\n👤 درمانگر: {esc(data.get('name'))}\n🏥 کلینیک: {esc(data.get('clinic_name'))} ({esc(data.get('neighborhood'))})\n🎯 حوزه‌ها: {esc(data.get('therapy_domain'))}\n🧠 رویکردها: {esc(data.get('approach'))}\n📝 {esc(exp_text)}"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ تایید", callback_data=f"exp_approve_{eid}"), InlineKeyboardButton("❌ رد", callback_data=f"exp_reject_{eid}")]])
        if voice_id:
            await context.bot.send_voice(ADMIN_ID, voice_id, caption=msg[:1024], parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await context.bot.send_message(ADMIN_ID, msg, parse_mode=ParseMode.HTML, reply_markup=kb)
    context.user_data.clear()
    return ConversationHandler.END

async def step_therapy_view(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = (update.message.text or "").strip()
    if t == BACK_BTN:
        return await start(update, context)
    if t == PREV_BTN:
        await update.message.reply_text("📝 معرفی و سوابق را مجدداً بفرستید:", reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True))
        return ST_CONTENT_OR_BIO

    view = "" if t == SKIP_VIEW_BTN else t
    data, user = context.user_data, update.effective_user
    uid, uname = str(user.id), (f"@{user.username}" if user.username else "ندارد")
    client = await get_db()
    await upsert_new_clinic(client, data)
    res = await client.execute(
        "INSERT INTO therapists (full_name, license_number, clinic_name, clinic_address, clinic_phone, neighborhood, therapy_domain, approach, bio, therapy_view, owner_user_id, owner_username, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')",
        [data.get("name"), data.get("license_number"), data.get("clinic_name"), data.get("clinic_address", "ثبت نشده"),
         data.get("clinic_phone", "ثبت نشده"), data.get("neighborhood"), data.get("therapy_domain"), data.get("approach"),
         data.get("bio", ""), view, uid, uname],
    )
    tid = res.last_insert_rowid or 1
    await track_step(user.id, "تکمیل‌شده", role="درمانگر", status="completed")
    await update.message.reply_text("✅ <b>پروفایل شما ثبت شد!</b> پس از بررسی کد نظام منتشر خواهد شد و لینک اختصاصی برایتان ارسال می‌شود 🌱", parse_mode=ParseMode.HTML, reply_markup=start_kb(user.id))
    if ADMIN_ID:
        view_blk = f"\n🛋 <b>من و اتاق درمان:</b> {esc(view)}" if view else ""
        msg = (
            f"🩺 <b>درمانگر جدید (#{tid})</b>\n👤 نام: {esc(data.get('name'))} | نظام: <code>{esc(data.get('license_number'))}</code>\n"
            f"📲 ارتباط (ویژه مدیر): {format_admin_contact(uid, uname)}\n🏥 کلینیک: {esc(data.get('clinic_name'))} ({esc(data.get('neighborhood'))})\n"
            f"🎯 حوزه‌ها: {esc(data.get('therapy_domain'))}\n🧠 رویکردها: {esc(data.get('approach'))}\n📋 سوابق: {esc(data.get('bio'))}{view_blk}"
        )
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ تایید پروفایل", callback_data=f"th_approve_{tid}"), InlineKeyboardButton("❌ رد", callback_data=f"th_reject_{tid}")]])
        await context.bot.send_message(ADMIN_ID, msg, parse_mode=ParseMode.HTML, reply_markup=kb)
    context.user_data.clear()
    return ConversationHandler.END

# ---------------------------------------------------------
# ۵. ویرایش، حذف، پاک کردن مکان‌های دیگر و ارسال لینک اتصال یک‌کلیکه درمانگران
# ---------------------------------------------------------
async def admin_list_therapists(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    client = await get_db()
    rs = await client.execute("SELECT id, full_name, license_number, owner_username FROM therapists ORDER BY id DESC LIMIT 30")
    if not rs.rows:
        return await update.message.reply_text("هنوز درمانگری ثبت نشده است.")
    btns = [[InlineKeyboardButton(f"✏️ {r[1]} (نظام: {r[2]}{f' | {r[3]}' if r[3] and r[3]!='ندارد' else ''})", callback_data=f"editth_menu_{r[0]}")] for r in rs.rows]
    await update.message.reply_text("✏️ <b>انتخاب درمانگر برای ویرایش، اتصال یا حذف:</b>", parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(btns))

async def cb_edit_therapist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    parts = q.data.split("_")
    action, tid = parts[1], parts[-1]
    is_admin = update.effective_user.id == ADMIN_ID
    client = await get_db()

    if action == "delconfirm" and is_admin:
        await client.execute("DELETE FROM therapists WHERE id = ?", [tid])
        return await q.edit_message_text(f"🗑 <b>پروفایل (#{tid}) حذف شد.</b>", parse_mode=ParseMode.HTML)

    rs = await client.execute(
        "SELECT full_name, license_number, clinic_name, clinic_address, clinic_phone, neighborhood, therapy_domain, approach, bio, therapy_view, extra_locations, owner_user_id, owner_username FROM therapists WHERE id = ?",
        [tid],
    )
    if not rs.rows:
        return await q.message.reply_text("⚠️ پروفایل یافت نشد.")
    r = rs.rows[0]
    if not is_admin and str(update.effective_user.id) != str(r[11] or ""):
        return await q.message.reply_text("⛔ دسترسی غیرمجاز.")

    if action == "delask" and is_admin:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ بله، حذف شود", callback_data=f"editth_delconfirm_{tid}"), InlineKeyboardButton("❌ انصراف", callback_data=f"editth_menu_{tid}")]])
        return await q.edit_message_text(f"⚠️ پروفایل <b>{esc(r[0])}</b> (#{tid}) حذف شود؟", parse_mode=ParseMode.HTML, reply_markup=kb)

    if action == "shareclaim" and is_admin:
        claim_link = f"https://t.me/{await get_bot_username(context.bot)}?start=claim_{tid}"
        invite_text = (
            f"سلام {r[0]} گرامی، وقت بخیر 🌿\n\n"
            "برای اینکه خودتان بتوانید اطلاعات پروفایلتان (از جمله بخش «من و اتاق درمان» و افزودن کلینیک دوم) را در ربات «سروش» مدیریت و ویرایش کنید، "
            "فقط کافی است روی لینک زیر بزنید و دکمه Start را فشار دهید:\n\n"
            f"🔗 {claim_link}"
        )
        share_url = f"https://t.me/share/url?url={quote(claim_link)}&text={quote(invite_text)}"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📤 انتخاب چت درمانگر و ارسال یک‌کلیکه", url=share_url)],
            [InlineKeyboardButton("🔙 بازگشت به منوی ویرایش", callback_data=f"editth_menu_{tid}")],
        ])
        return await q.message.reply_text(
            f"👇 <b>پیام آماده برای ارسال به {esc(r[0])}:</b>\n\n{esc(invite_text)}",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )

    if action == "addloc":
        context.user_data.update({"editing_th_id": tid, "editing_th_field": "extra_locations"})
        return await q.message.reply_text("➕ اطلاعات <b>کلینیک/مطب دوم</b> را بنویسید (نام - آدرس - تلفن):", parse_mode=ParseMode.HTML)

    if action == "clearloc":
        await client.execute("UPDATE therapists SET extra_locations = '' WHERE id = ?", [tid])
        return await q.message.reply_text("🗑 سایر محل‌های فعالیت پاک شد. حالا می‌توانید دوباره با «➕ افزودن کلینیک/مطب دوم» اطلاعات درست را وارد کنید.")

    if action == "field":
        col = "_".join(parts[2:-1])
        context.user_data.update({"editing_th_id": tid, "editing_th_field": col})
        return await q.message.reply_text(f"✍️ لطفاً <b>{EDIT_LABELS.get(col, col)}</b> را ارسال کنید:", parse_mode=ParseMode.HTML)

    contact = f"\n📲 <b>ارتباط (ویژه مدیر):</b> {format_admin_contact(r[11], r[12])}" if is_admin else ""
    extra = f"\n➕ <b>مکان‌های دیگر:</b>\n{esc(r[10])}" if r[10] else ""
    view = f"\n🛋 <b>من و اتاق درمان:</b> {esc(r[9])}" if r[9] else "\n🛋 <b>من و اتاق درمان:</b> ثبت نشده"
    btns = [
        [InlineKeyboardButton("👤 نام", callback_data=f"editth_field_full_name_{tid}"), InlineKeyboardButton("🪪 کد نظام", callback_data=f"editth_field_license_number_{tid}")],
        [InlineKeyboardButton("🏥 آدرس", callback_data=f"editth_field_clinic_address_{tid}"), InlineKeyboardButton("☎️ تلفن", callback_data=f"editth_field_clinic_phone_{tid}")],
        [
            InlineKeyboardButton("➕ افزودن کلینیک/مطب دوم", callback_data=f"editth_addloc_{tid}"),
            InlineKeyboardButton("🗑 پاک کردن مکان‌های دیگر", callback_data=f"editth_clearloc_{tid}"),
        ],
        [InlineKeyboardButton("🎯 حوزه‌ها", callback_data=f"editth_field_therapy_domain_{tid}"), InlineKeyboardButton("🧠 رویکردها", callback_data=f"editth_field_approach_{tid}")],
        [InlineKeyboardButton("📋 معرفی و سوابق", callback_data=f"editth_field_bio_{tid}"), InlineKeyboardButton("🛋 من و اتاق درمان", callback_data=f"editth_field_therapy_view_{tid}")],
    ]
    if is_admin:
        btns.append([InlineKeyboardButton("📤 ارسال پیام اتصال یک‌کلیکه به درمانگر", callback_data=f"editth_shareclaim_{tid}")])
        btns.append([InlineKeyboardButton("🗑 حذف این پروفایل (تکراری)", callback_data=f"editth_delask_{tid}")])
    await q.message.reply_text(
        f"✏️ <b>ویرایش:</b> {esc(r[0])}{contact}\n🪪 نظام: <code>{esc(r[1])}</code>\n🏥 {esc(r[2])} ({esc(r[5])})\n"
        f"🗺 {esc(r[3])} | ☎️ <code>{esc(r[4])}</code>{extra}\n🎯 {esc(r[6])}\n🧠 {esc(r[7])}\n📋 {esc(r[8])}{view}",
        parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(btns)
    )

async def save_edited_field(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tid, field = context.user_data.pop("editing_th_id", None), context.user_data.pop("editing_th_field", None)
    if not tid or not field:
        return
    val = (update.message.text or "").strip()
    if not val or val in MENU_BUTTONS:
        return
    client = await get_db()
    if field == "extra_locations":
        rs = await client.execute("SELECT extra_locations FROM therapists WHERE id = ?", [tid])
        old = rs.rows[0][0] if (rs.rows and rs.rows[0][0]) else ""
        val = f"{old}\n• {val}".strip() if old else f"• {val}"
    await client.execute(f"UPDATE therapists SET {field} = ? WHERE id = ?", [val, tid])
    await update.message.reply_text("✅ تغییرات ذخیره و در جستجوها به‌روز شد.", reply_markup=start_kb(update.effective_user.id))

# ---------------------------------------------------------
# ۶. جستجوی خلوت، ترکیبی (حوزه + محله) و صفحه‌بندی (Pagination)
# ---------------------------------------------------------
async def start_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("🔍 روش جستجو را انتخاب کنید:", reply_markup=SEARCH_TYPE_KB)
    return ST_SEARCH_TYPE

async def select_search_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    c = update.message.text.strip()
    if c == BACK_BTN:
        return await start(update, context)
    if c == "📋 آخرین تجربه‌ها و درمانگران":
        return await send_search_page(update.message, context, col=None, q_str=None, page=0)
    if c == "🎯 + 📍 جستجوی ترکیبی (حوزه و محله)":
        context.user_data["search_mode"] = "combo"
        await update.message.reply_text("🎯 گام ۱ از ۲ — حوزه درمان مورد نظر را انتخاب کنید:", reply_markup=grid_kb(DOMAINS, [[BACK_BTN]]))
        return ST_COMBO_NEIGHBORHOOD
    context.user_data["search_mode"] = c
    kb_map = {
        "👤 جستجو با نام درمانگر": ("👤 نام درمانگر را بنویسید:", ReplyKeyboardMarkup([[BACK_BTN]], resize_keyboard=True)),
        "🏥 جستجو با کلینیک": ("🏥 کلینیک را انتخاب کنید:", await clinics_kb(add_new=False, prev=False)),
        "🎯 جستجو با حوزه درمان": ("🎯 حوزه درمان را انتخاب کنید:", grid_kb(DOMAINS, [[BACK_BTN]])),
        "🧠 جستجو با رویکرد": ("🧠 رویکرد را انتخاب کنید:", grid_kb(await get_approaches(), [[BACK_BTN]])),
        "📍 جستجو با محله": ("📍 محله را انتخاب کنید:", grid_kb(NEIGHBORHOODS, [[BACK_BTN]])),
    }
    if c in kb_map:
        await update.message.reply_text(kb_map[c][0], reply_markup=kb_map[c][1])
        return ST_SEARCH_QUERY
    return await send_search_page(update.message, context, col="all", q_str=c, page=0)

async def combo_step_neighborhood(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    context.user_data["combo_domain"] = t
    await update.message.reply_text(
        f"✅ حوزه: <b>{esc(t)}</b>\n📍 گام ۲ از ۲ — محله مورد نظر را انتخاب کنید:",
        parse_mode=ParseMode.HTML, reply_markup=grid_kb(NEIGHBORHOODS, [[BACK_BTN]])
    )
    return ST_SEARCH_QUERY

async def perform_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    t = update.message.text.strip()
    if t == BACK_BTN:
        return await start(update, context)
    mode = context.user_data.get("search_mode", "")
    if mode == "combo":
        dom = context.user_data.get("combo_domain", "")
        return await send_search_page(update.message, context, col="combo", q_str=f"{dom}||{t}", page=0)
    col_map = {
        "👤 جستجو با نام درمانگر": "therapist_name", "🏥 جستجو با کلینیک": "clinic_name",
        "🎯 جستجو با حوزه درمان": "therapy_domain", "🧠 جستجو با رویکرد": "approach", "📍 جستجو با محله": "neighborhood",
    }
    return await send_search_page(update.message, context, col=col_map.get(mode, "all"), q_str=t, page=0)

async def send_search_page(target_msg, context: ContextTypes.DEFAULT_TYPE, col: str | None, q_str: str | None, page: int = 0) -> int:
    offset = page * PAGE_SIZE
    client = await get_db()
    if not q_str:
        exp_rs = await client.execute("SELECT id, therapist_name, experience_text, voice_file_id FROM experiences WHERE status='approved' ORDER BY id DESC LIMIT ? OFFSET ?", [PAGE_SIZE, offset])
        th_rs = await client.execute("SELECT id, full_name, bio, license_number FROM therapists WHERE status='approved' ORDER BY id DESC LIMIT ? OFFSET ?", [PAGE_SIZE + 1, offset])
    elif col == "combo":
        dom, nb = q_str.split("||", 1)
        exp_rs = await client.execute("SELECT id, therapist_name, experience_text, voice_file_id FROM experiences WHERE status='approved' AND therapy_domain LIKE ? AND neighborhood LIKE ? ORDER BY id DESC LIMIT ? OFFSET ?", [f"%{dom}%", f"%{nb}%", PAGE_SIZE, offset])
        th_rs = await client.execute("SELECT id, full_name, bio, license_number FROM therapists WHERE status='approved' AND therapy_domain LIKE ? AND neighborhood LIKE ? ORDER BY id DESC LIMIT ? OFFSET ?", [f"%{dom}%", f"%{nb}%", PAGE_SIZE + 1, offset])
    elif col and col != "all":
        q, th_col = f"%{q_str}%", ("full_name" if col == "therapist_name" else col)
        exp_rs = await client.execute(f"SELECT id, therapist_name, experience_text, voice_file_id FROM experiences WHERE status='approved' AND {col} LIKE ? ORDER BY id DESC LIMIT ? OFFSET ?", [q, PAGE_SIZE, offset])
        cond = "(clinic_name LIKE ? OR extra_locations LIKE ?)" if th_col == "clinic_name" else f"{th_col} LIKE ?"
        th_rs = await client.execute(f"SELECT id, full_name, bio, license_number FROM therapists WHERE status='approved' AND {cond} ORDER BY id DESC LIMIT ? OFFSET ?", [q, q, PAGE_SIZE + 1, offset] if th_col == "clinic_name" else [q, PAGE_SIZE + 1, offset])
    else:
        q = f"%{q_str}%"
        exp_rs = await client.execute("SELECT id, therapist_name, experience_text, voice_file_id FROM experiences WHERE status='approved' AND (therapist_name LIKE ? OR clinic_name LIKE ? OR neighborhood LIKE ? OR therapy_domain LIKE ? OR approach LIKE ?) ORDER BY id DESC LIMIT ? OFFSET ?", [q]*5 + [PAGE_SIZE, offset])
        th_rs = await client.execute("SELECT id, full_name, bio, license_number FROM therapists WHERE status='approved' AND (full_name LIKE ? OR clinic_name LIKE ? OR extra_locations LIKE ? OR neighborhood LIKE ? OR therapy_domain LIKE ? OR approach LIKE ?) ORDER BY id DESC LIMIT ? OFFSET ?", [q]*6 + [PAGE_SIZE + 1, offset])

    has_more = len(th_rs.rows) > PAGE_SIZE
    seen, th_rows = set(), []
    for r in th_rs.rows[:PAGE_SIZE]:
        k = (r[3] or "").strip() or (r[1] or "").strip()
        if k not in seen:
            seen.add(k)
            th_rows.append(r)

    if not exp_rs.rows and not th_rows:
        await target_msg.reply_text(f"😔 موردی مطابق جستجوی شما یافت نشد.\nگزینه دیگری را امتحان کنید یا به {SUPPORT_ID} پیام دهید.", reply_markup=CLIENT_KB)
        return ConversationHandler.END

    context.user_data["last_search"] = (col, q_str)
    if page == 0:
        await target_msg.reply_text("🔎 <b>نتایج یافت‌شده</b> (برای مشاهده جزئیات، نقشه و تجربه‌ها روی دکمه زیر هر مورد بزنید):", parse_mode=ParseMode.HTML, reply_markup=CLIENT_KB)
    for tid, name, bio, _ in th_rows:
        await target_msg.reply_text(
            f"🩺 <b>درمانگر:</b> {esc(name)} <i>(پروفایل تاییدشده)</i>\n📋 <b>معرفی:</b> {esc(bio)}",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📋 مشاهده جزئیات کامل، نقشه و لینک اشتراک", callback_data=f"detail_th_{tid}")]]),
        )
    for eid, name, txt, vid in exp_rs.rows:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📋 مشاهده جزئیات کامل و نقشه", callback_data=f"detail_exp_{eid}")]])
        cap = f"👤 <b>درمانگر:</b> {esc(name)}\n💬 <b>تجربه مراجع:</b> {esc(txt)}"
        if vid: await target_msg.reply_voice(vid, caption=cap[:1024], parse_mode=ParseMode.HTML, reply_markup=kb)
        else: await target_msg.reply_text(cap, parse_mode=ParseMode.HTML, reply_markup=kb)

    if has_more:
        await target_msg.reply_text("👇 نتایج بیشتری موجود است:", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("مشاهده نتایج بیشتر ➡️", callback_data=f"spage_{page+1}")]]))
    return ConversationHandler.END

async def cb_search_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    page = int(q.data.split("_")[1])
    col, q_str = context.user_data.get("last_search", (None, None))
    await send_search_page(q.message, context, col, q_str, page=page)

async def cb_detail(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    _, kind, item_id = q.data.split("_")
    if kind == "th":
        txt, kb = await build_therapist_detail_payload(await get_bot_username(context.bot), item_id)
        if not txt: return
        return await q.edit_message_text(text=txt, parse_mode=ParseMode.HTML, reply_markup=kb)

    client = await get_db()
    rs = await client.execute(
        "SELECT e.therapist_name, e.clinic_name, COALESCE(NULLIF(e.clinic_address,'ثبت نشده'), c.address, 'ثبت نشده'), "
        "COALESCE(NULLIF(e.clinic_phone,'ثبت نشده'), c.phone, 'ثبت نشده'), e.neighborhood, e.therapy_domain, e.approach, e.experience_text "
        "FROM experiences e LEFT JOIN clinics c ON e.clinic_name = c.name WHERE e.id = ?", [item_id]
    )
    if not rs.rows: return
    r = rs.rows[0]
    txt = f"👤 <b>درمانگر:</b> {esc(r[0])}\n🏥 <b>کلینیک:</b> {esc(r[1])} (📍 {esc(r[4])})\n🗺 <b>آدرس:</b> {esc(r[2])}\n☎️ <code>{esc(r[3])}</code>\n🎯 {esc(r[5])}\n🧠 {esc(r[6])}\n💬 {esc(r[7])}"
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🗺 موقعیت روی نقشه", url=maps_url(r[1], r[2])), InlineKeyboardButton("⚠️ گزارش خطا", callback_data=f"rep_exp_{item_id}")]])
    if q.message.voice: await q.edit_message_caption(caption=txt[:1024], parse_mode=ParseMode.HTML, reply_markup=kb)
    else: await q.edit_message_text(text=txt, parse_mode=ParseMode.HTML, reply_markup=kb)

async def cb_therapist_exps(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    tid = q.data.split("_")[1]
    client = await get_db()
    tr = await client.execute("SELECT full_name FROM therapists WHERE id = ?", [tid])
    if not tr.rows: return
    tname = tr.rows[0][0]
    rs = await client.execute("SELECT experience_text, voice_file_id FROM experiences WHERE status='approved' AND therapist_name LIKE ? ORDER BY id DESC LIMIT 10", [f"%{tname}%"])
    if not rs.rows:
        return await q.message.reply_text("هنوز تجربه‌ای برای این درمانگر ثبت نشده است.")
    await q.message.reply_text(f"💬 <b>تجربه‌های مراجعان از {esc(tname)}:</b>", parse_mode=ParseMode.HTML)
    for txt, vid in rs.rows:
        if vid: await q.message.reply_voice(vid, caption=esc(txt)[:1024], parse_mode=ParseMode.HTML)
        else: await q.message.reply_text(f"• {esc(txt)}", parse_mode=ParseMode.HTML)

async def cb_report_issue(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("گزارش شما ثبت شد ✅", show_alert=True)
    _, kind, iid = q.data.split("_")
    if ADMIN_ID:
        await context.bot.send_message(
            ADMIN_ID,
            f"⚠️ <b>گزارش خطا / تغییر اطلاعات</b>\n📌 بخش: {'پروفایل درمانگر' if kind=='th' else 'تجربه مراجع'} (کد #{iid})\n"
            f"👤 گزارش‌دهنده: <a href=\"tg://user?id={q.from_user.id}\">مشاهده کاربر</a>",
            parse_mode=ParseMode.HTML,
        )

# ---------------------------------------------------------
# ۷. پنل تایید (با پیام تبریک + لینک اختصاصی)، آمار و خروجی JSON + CSV
# ---------------------------------------------------------
async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    client = await get_db()
    exps = (await client.execute("SELECT id, therapist_name, clinic_name, neighborhood, therapy_domain, approach, experience_text, voice_file_id FROM experiences WHERE status='pending'")).rows
    ths = (await client.execute("SELECT id, full_name, license_number, clinic_name, neighborhood, therapy_domain, approach, bio, therapy_view, owner_user_id, owner_username FROM therapists WHERE status='pending'")).rows
    if not exps and not ths:
        return await update.message.reply_text("🎉 هیچ موردی در صف انتظار نیست!", reply_markup=start_kb(ADMIN_ID))
    for i in exps:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ تایید", callback_data=f"exp_approve_{i[0]}"), InlineKeyboardButton("❌ رد", callback_data=f"exp_reject_{i[0]}")]])
        msg = f"⏳ <b>تجربه (#{i[0]})</b>\n👤 {esc(i[1])} | 🏥 {esc(i[2])} ({esc(i[3])})\n🎯 {esc(i[4])}\n🧠 {esc(i[5])}\n📝 {esc(i[6])}"
        if i[7]: await update.message.reply_voice(i[7], caption=msg[:1024], parse_mode=ParseMode.HTML, reply_markup=kb)
        else: await update.message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=kb)
    for t in ths:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ تایید", callback_data=f"th_approve_{t[0]}"), InlineKeyboardButton("❌ رد", callback_data=f"th_reject_{t[0]}")]])
        v = f"\n🛋 من و اتاق درمان: {esc(t[8])}" if t[8] else ""
        msg = f"⏳ <b>درمانگر (#{t[0]})</b>\n🩺 {esc(t[1])} (نظام: <code>{esc(t[2])}</code>)\n📲 {format_admin_contact(t[9], t[10])}\n🏥 {esc(t[3])} ({esc(t[4])})\n🎯 {esc(t[5])}\n🧠 {esc(t[6])}\n📋 {esc(t[7])}{v}"
        await update.message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=kb)

async def cb_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if update.effective_user.id != ADMIN_ID: return
    kind, action, iid = q.data.split("_")
    table = "experiences" if kind == "exp" else "therapists"
    status = "approved" if action == "approve" else "rejected"
    owner_uid, full_name = None, ""
    client = await get_db()
    if status == "approved":
        rs = await client.execute(f"SELECT clinic_name FROM {table} WHERE id = ?", [iid])
        if rs.rows and rs.rows[0][0]:
            await client.execute("UPDATE clinics SET status='approved' WHERE name=?", [rs.rows[0][0]])
    await client.execute(f"UPDATE {table} SET status=? WHERE id=?", [status, iid])
    if kind == "th" and status == "approved":
        tr = await client.execute("SELECT owner_user_id, full_name FROM therapists WHERE id = ?", [iid])
        if tr.rows:
            owner_uid, full_name = tr.rows[0][0], tr.rows[0][1]

    if kind == "th" and status == "approved" and owner_uid:
        share_link = f"https://t.me/{await get_bot_username(context.bot)}?start=th_{iid}"
        try:
            await context.bot.send_message(
                int(owner_uid),
                f"تبریک {esc(full_name)} گرامی 🌱✨\n\n"
                f"پروفایل حرفه‌ای شما در سامانه <b>سروش</b> تایید و منتشر شد.\n\n"
                f"🔗 <b>لینک اختصاصی پروفایل شما (برای اشتراک‌گذاری با مراجعان و در اینستاگرام):</b>\n{share_link}",
                parse_mode=ParseMode.HTML,
            )
        except Exception as e:
            logger.info(f"Could not notify therapist {owner_uid}: {e}")

    cur = q.message.caption_html or q.message.text_html or ""
    out = cur + ("\n\n✅ <b>تایید و منتشر شد.</b>" if status == "approved" else "\n\n❌ <b>رد شد.</b>")
    if q.message.voice: await q.edit_message_caption(caption=out[:1024], parse_mode=ParseMode.HTML)
    else: await q.edit_message_text(text=out, parse_mode=ParseMode.HTML)

async def show_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    client = await get_db()
    tot = (await client.execute("SELECT COUNT(*) FROM user_journey")).rows[0][0]
    comp = (await client.execute("SELECT COUNT(*) FROM user_journey WHERE status='completed'")).rows[0][0]
    steps = (await client.execute("SELECT last_step, COUNT(*) FROM user_journey WHERE status='in_progress' GROUP BY last_step ORDER BY COUNT(*) DESC")).rows
    reasons = (await client.execute("SELECT drop_reason, COUNT(*) FROM user_journey WHERE drop_reason IS NOT NULL GROUP BY drop_reason ORDER BY COUNT(*) DESC")).rows
    lines = [f"📈 <b>آمار ریزش و بازخوردها</b>\n👥 شروع‌کنندگان: {tot} | ✅ تکمیل: {comp} | ⏸ رهاشده: {tot-comp}\n\n📍 <b>مراحل توقف:</b>"]
    lines += [f"• {esc(s)}: <b>{c} نفر</b>" for s, c in steps] or ["• موردی نیست."]
    lines.append("\n💬 <b>علت‌های اعلام‌شده:</b>")
    lines += [f"• {esc(r)}: <b>{c} نفر</b>" for r, c in reasons] or ["• بازخوردی نیست."]
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=start_kb(ADMIN_ID))

async def export_backup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    client = await get_db()
    data = {t: [list(r) for r in (await client.execute(f"SELECT * FROM {t} ORDER BY id ASC")).rows] for t in ("experiences", "therapists", "clinics", "approaches")}
    data["exported_at"] = datetime.now(timezone.utc).isoformat()
    bio_json = io.BytesIO(json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
    bio_json.name = f"soroush_backup_{stamp}.json"
    await update.message.reply_document(bio_json, caption=f"📦 پشتیبان JSON | تجربه‌ها: {len(data['experiences'])} | درمانگران: {len(data['therapists'])}", reply_markup=start_kb(ADMIN_ID))

    sio = io.StringIO()
    writer = csv.writer(sio)
    writer.writerow(["ID", "Full Name", "License", "Clinic", "Address", "Phone", "Neighborhood", "Domains", "Approaches", "Status"])
    for r in data["therapists"]:
        writer.writerow([r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[-2] if len(r) > 2 else ""])
    bio_csv = io.BytesIO(sio.getvalue().encode("utf-8-sig"))
    bio_csv.name = f"soroush_therapists_{stamp}.csv"
    await update.message.reply_document(bio_csv, caption="📊 فایل اکسل/CSV لیست درمانگران")

async def auto_followup_worker(bot):
    await asyncio.sleep(30)
    while True:
        try:
            cutoff = int(datetime.now(timezone.utc).timestamp()) - 3600
            client = await get_db()
            stale = (await client.execute("SELECT user_id, last_step FROM user_journey WHERE status='in_progress' AND followup_sent=0 AND updated_at<=?", [cutoff])).rows
            kb = InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=key)] for key, label in DROP_REASONS.items()])
            for uid, step in stale:
                try:
                    await bot.send_message(uid, f"سلام 🌱\nفرآیند ثبت اطلاعات شما در مرحله «{step}» نیمه‌کاره ماند.\nاگر گیر کردید مستقیم به {SUPPORT_ID} پیام دهید یا علت را انتخاب کنید (ناشناس):", reply_markup=kb)
                except Exception:
                    pass
                await client.execute("UPDATE user_journey SET followup_sent=1 WHERE user_id=?", [uid])
        except Exception as e:
            logger.error(f"followup worker error: {e}")
        await asyncio.sleep(900)

async def cb_drop_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("سپاس 🌱")
    reason = DROP_REASONS.get(q.data, "نامشخص")
    client = await get_db()
    await client.execute("UPDATE user_journey SET drop_reason=? WHERE user_id=?", [reason, q.from_user.id])
    await q.edit_message_text(f"✅ بازخورد شما («{reason}») ناشناس ثبت شد.\nبرای حل سریع مشکل به {SUPPORT_ID} پیام دهید یا /start بزنید 💚")

# ---------------------------------------------------------
# ۸. اجرای هم‌زمان وب‌سرور و Webhook تلگرام
# ---------------------------------------------------------
async def run_bot_and_server():
    global BOT_USERNAME
    await init_db()
    if not BOT_TOKEN:
        return logger.error("BOT_TOKEN is missing!")
    application = Application.builder().token(BOT_TOKEN).build()

    conv = ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("ثبت تجربه|ثبت اطلاعات و پروفایل درمانگر"), begin_flow),
            MessageHandler(filters.Regex("جستجوی درمانگر"), start_search),
            MessageHandler(filters.Regex("راهنمای انتخاب آگاهانه درمانگر|راهنمای سروش"), open_guide),
        ],
        states={
            ST_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_name)],
            ST_LICENSE: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_license)],
            ST_CLINIC: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_clinic)],
            ST_NEW_CLINIC: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_new_clinic)],
            ST_ADDR: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_addr)],
            ST_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_phone)],
            ST_CONFIRM_CLINIC: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_confirm_clinic)],
            ST_NEIGHBORHOOD: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_neighborhood)],
            ST_DOMAIN: [CallbackQueryHandler(cb_domain, pattern="^msdom_")],
            ST_APPROACH: [CallbackQueryHandler(cb_approach, pattern="^msapp_")],
            ST_NEW_APPROACH: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_new_approach)],
            ST_CONTENT_OR_BIO: [MessageHandler((filters.TEXT | filters.VOICE) & ~filters.COMMAND, step_content_or_bio)],
            ST_THERAPY_VIEW: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_therapy_view)],
            ST_SEARCH_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_search_type)],
            ST_COMBO_NEIGHBORHOOD: [MessageHandler(filters.TEXT & ~filters.COMMAND, combo_step_neighborhood)],
            ST_SEARCH_QUERY: [MessageHandler(filters.TEXT & ~filters.COMMAND, perform_search)],
            ST_GUIDE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_guide)],
        },
        fallbacks=[CommandHandler("start", start), MessageHandler(filters.Regex("بازگشت به منوی اصلی"), start)],
        allow_reentry=True,
    )

    for pat, fn in [
        ("من مراجع هستم", enter_client_mode), ("من درمانگر هستم", enter_therapist_mode),
        ("بازگشت به منوی اصلی", start), ("پنل مدیریت و تاییدها", admin_panel),
        ("ویرایش درمانگران", admin_list_therapists), ("آمار ریزش و بازخوردها", show_stats),
        ("دریافت فایل پشتیبان", export_backup),
        ("اخلاق حرفه‌ای|چک‌لیست انتخاب|رویکردهای درمانی|نحوه کار با ربات", handle_guide),
    ]:
        application.add_handler(MessageHandler(filters.Regex(pat), fn))

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", open_guide))
    application.add_handler(CallbackQueryHandler(cb_detail, pattern="^detail_"))
    application.add_handler(CallbackQueryHandler(cb_search_page, pattern="^spage_"))
    application.add_handler(CallbackQueryHandler(cb_therapist_exps, pattern="^thexps_"))
    application.add_handler(CallbackQueryHandler(cb_report_issue, pattern="^rep_"))
    application.add_handler(CallbackQueryHandler(cb_drop_feedback, pattern="^drop_"))
    application.add_handler(CallbackQueryHandler(cb_edit_therapist, pattern="^editth_"))
    application.add_handler(CallbackQueryHandler(cb_admin, pattern="^(exp|th)_(approve|reject)_"))
    application.add_handler(conv)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, save_edited_field), group=1)

    webhook_path = f"/{BOT_TOKEN}"
    async def telegram_webhook(request):
        try:
            await application.process_update(Update.de_json(await request.json(), application.bot))
        except Exception as e:
            logger.error(f"Webhook error: {e}")
        return web.Response(text="OK", status=200)

    app = web.Application()
    app.router.add_get("/", lambda req: web.Response(text="Soroush Bot is running!", status=200))
    app.router.add_post(webhook_path, telegram_webhook)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    logger.info(f"Web server started on port {PORT}.")

    await application.initialize()
    await application.start()
    BOT_USERNAME = (await application.bot.get_me()).username
    await application.bot.set_webhook(url=f"{RENDER_EXTERNAL_URL.rstrip('/')}{webhook_path}")
    asyncio.create_task(auto_followup_worker(application.bot))
    logger.info(f"Soroush Bot (@{BOT_USERNAME}) webhook set and ready!")
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(run_bot_and_server())
