import os
import io
import sys
import html
import json
import asyncio
import logging
from datetime import datetime, timezone
from aiohttp import web
import libsql_client
from telegram import (
    Update,
    ReplyKeyboardMarkup,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

# ---------------------------------------------------------
# ۱. تنظیمات لاگ‌گیری آنی (بدون بافر و بدون نمایش توکن)
# ---------------------------------------------------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    stream=sys.stdout,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)
logging.getLogger("aiohttp").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------
# ۲. خواندن متغیرهای محیطی از Render
# ---------------------------------------------------------
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
TURSO_DATABASE_URL = os.environ.get("TURSO_DATABASE_URL", "").strip()
TURSO_AUTH_TOKEN = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
ADMIN_ID = int(os.environ.get("ADMIN_ID", "0") or "0")
SUPPORT_ID = "@Reza_saadatpour"
RENDER_EXTERNAL_URL = os.environ.get(
    "RENDER_EXTERNAL_URL", "https://soroush-bot-w2q5.onrender.com"
).strip()
PORT = int(os.environ.get("PORT", "8080") or "8080")

SUPPORT_HINT = (
    f"\n\n💬 اگر در این مرحله به مشکلی برخوردید یا نیاز به راهنمایی دارید، "
    f"به آیدی {SUPPORT_ID} پیام دهید تا مشکل شما حل شود."
)

def esc(val) -> str:
    return html.escape(str(val)) if val is not None else ""

# ---------------------------------------------------------
# ۳. اتصال ناهمزمان (Async) به دیتابیس Turso و همگام‌سازی جداول
# ---------------------------------------------------------
def get_db():
    db_url = TURSO_DATABASE_URL.replace("libsql://", "https://")
    return libsql_client.create_client(
        url=db_url,
        auth_token=TURSO_AUTH_TOKEN,
    )

async def init_db():
    if not TURSO_DATABASE_URL:
        logger.error("TURSO_DATABASE_URL is missing!")
        return
    try:
        async with get_db() as client:
            await client.execute("""
                CREATE TABLE IF NOT EXISTS experiences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    therapist_name TEXT NOT NULL,
                    clinic_name TEXT,
                    clinic_address TEXT,
                    clinic_phone TEXT,
                    neighborhood TEXT,
                    therapy_domain TEXT,
                    approach TEXT,
                    experience_text TEXT,
                    voice_file_id TEXT,
                    status TEXT DEFAULT 'pending',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            for col in [
                "clinic_name",
                "clinic_address",
                "clinic_phone",
                "neighborhood",
                "therapy_domain",
                "approach",
                "voice_file_id",
                "status",
            ]:
                try:
                    await client.execute(f"ALTER TABLE experiences ADD COLUMN {col} TEXT")
                except Exception:
                    pass

            await client.execute("""
                CREATE TABLE IF NOT EXISTS therapists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    license_number TEXT,
                    clinic_name TEXT,
                    clinic_address TEXT,
                    clinic_phone TEXT,
                    neighborhood TEXT,
                    therapy_domain TEXT,
                    approach TEXT,
                    bio TEXT,
                    owner_user_id TEXT,
                    extra_locations TEXT,
                    status TEXT DEFAULT 'pending',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            for col in [
                "license_number",
                "clinic_name",
                "clinic_address",
                "clinic_phone",
                "neighborhood",
                "therapy_domain",
                "approach",
                "bio",
                "owner_user_id",
                "extra_locations",
                "status",
            ]:
                try:
                    await client.execute(f"ALTER TABLE therapists ADD COLUMN {col} TEXT")
                except Exception:
                    pass

            await client.execute("""
                CREATE TABLE IF NOT EXISTS clinics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    address TEXT,
                    phone TEXT,
                    status TEXT DEFAULT 'approved'
                )
            """)
            for col in ["address", "phone", "status"]:
                try:
                    await client.execute(f"ALTER TABLE clinics ADD COLUMN {col} TEXT")
                except Exception:
                    pass

            try:
                await client.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_clinics_name ON clinics(name)")
            except Exception:
                pass

            await client.execute("""
                CREATE TABLE IF NOT EXISTS approaches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL
                )
            """)
            for ap in [
                "انسان‌گرا",
                "وجودی",
                "شناختی-رفتاری (CBT)",
                "طرحواره‌درمانی",
                "متمرکز بر هیجان (EFT)",
                "روان‌پویشی کوتاه‌مدت",
                "پذیرش و تعهد (ACT)",
                "روانکاوی و تحلیلی",
            ]:
                try:
                    await client.execute("INSERT OR IGNORE INTO approaches (name) VALUES (?)", [ap])
                except Exception:
                    pass

            await client.execute("""
                CREATE TABLE IF NOT EXISTS user_journey (
                    user_id INTEGER PRIMARY KEY,
                    role TEXT,
                    last_step TEXT,
                    status TEXT DEFAULT 'in_progress',
                    updated_at INTEGER,
                    followup_sent INTEGER DEFAULT 0,
                    drop_reason TEXT
                )
            """)
            try:
                await client.execute("ALTER TABLE user_journey ADD COLUMN role TEXT")
            except Exception:
                pass

            mashhad_clinics = [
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
            for c_name, c_addr, c_phone in mashhad_clinics:
                try:
                    check_rs = await client.execute("SELECT id FROM clinics WHERE name = ?", [c_name])
                    if not check_rs.rows:
                        await client.execute(
                            "INSERT INTO clinics (name, address, phone, status) VALUES (?, ?, ?, 'approved')",
                            [c_name, c_addr, c_phone],
                        )
                except Exception:
                    pass
        logger.info("Database initialized successfully.")
    except Exception as e:
        logger.exception(f"Database init error (continuing startup): {e}")

async def get_all_approaches(include_unsure: bool = True) -> list[str]:
    defaults = [
        "انسان‌گرا",
        "وجودی",
        "شناختی-رفتاری (CBT)",
        "طرحواره‌درمانی",
        "متمرکز بر هیجان (EFT)",
        "روان‌پویشی کوتاه‌مدت",
        "پذیرش و تعهد (ACT)",
        "روانکاوی و تحلیلی",
    ]
    try:
        async with get_db() as client:
            rs = await client.execute("SELECT name FROM approaches ORDER BY id ASC")
            items = [row[0] for row in rs.rows] if rs.rows else defaults
    except Exception:
        items = defaults
    if include_unsure and "مطمئن نیستم / نمی‌دانم" not in items:
        items.append("مطمئن نیستم / نمی‌دانم")
    return items

async def add_new_approach_to_db(name: str):
    clean = name.strip()
    if not clean or len(clean) < 2:
        return
    try:
        async with get_db() as client:
            await client.execute("INSERT OR IGNORE INTO approaches (name) VALUES (?)", [clean])
    except Exception as e:
        logger.error(f"Error adding new approach: {e}")

async def track_step(user_id: int, step_name: str, role: str = "مراجع", status: str = "in_progress"):
    if not user_id or user_id == ADMIN_ID:
        return
    now_ts = int(datetime.now(timezone.utc).timestamp())
    try:
        async with get_db() as client:
            rs = await client.execute("SELECT user_id FROM user_journey WHERE user_id = ?", [user_id])
            if rs.rows:
                if status == "completed":
                    await client.execute(
                        "UPDATE user_journey SET role = ?, last_step = ?, status = 'completed', updated_at = ? WHERE user_id = ?",
                        [role, step_name, now_ts, user_id],
                    )
                else:
                    await client.execute(
                        "UPDATE user_journey SET role = ?, last_step = ?, status = 'in_progress', updated_at = ?, followup_sent = 0 WHERE user_id = ?",
                        [role, step_name, now_ts, user_id],
                    )
            else:
                await client.execute(
                    "INSERT INTO user_journey (user_id, role, last_step, status, updated_at, followup_sent) VALUES (?, ?, ?, ?, ?, 0)",
                    [user_id, role, step_name, status, now_ts],
                )
    except Exception as e:
        logger.error(f"Error tracking user step: {e}")

# ---------------------------------------------------------
# ۴. تعریف مراحل گفتگو، لیست‌های استاندارد و کیبوردها
# ---------------------------------------------------------
(
    EXP_THERAPIST_NAME,
    EXP_CLINIC_SELECT,
    EXP_NEW_CLINIC_NAME,
    EXP_NEW_CLINIC_ADDR,
    EXP_NEW_CLINIC_PHONE,
    EXP_CONFIRM_CLINIC,
    EXP_NEIGHBORHOOD,
    EXP_DOMAIN,
    EXP_APPROACH,
    EXP_NEW_APPROACH,
    EXP_CONTENT,
    SEARCH_TYPE,
    SEARCH_QUERY,
    TH_FULL_NAME,
    TH_LICENSE,
    TH_CLINIC_SELECT,
    TH_NEW_CLINIC_NAME,
    TH_NEW_CLINIC_ADDR,
    TH_NEW_CLINIC_PHONE,
    TH_CONFIRM_CLINIC,
    TH_NEIGHBORHOOD,
    TH_DOMAIN,
    TH_APPROACH,
    TH_NEW_APPROACH,
    TH_BIO,
    GUIDE_MENU,
) = range(26)

BACK_BTN = "🔙 بازگشت به منوی اصلی"
PREV_BTN = "⬅️ مرحله قبل"
CLIENT_ROLE_BTN = "👤 من مراجع هستم"
THERAPIST_ROLE_BTN = "🩺 من درمانگر هستم"
GUIDE_BTN = "🧭 راهنمای انتخاب آگاهانه درمانگر"
STATS_BTN = "📈 آمار ریزش و بازخوردها"
BACKUP_BTN = "📥 دریافت فایل پشتیبان (Backup)"
ADMIN_EDIT_TH_BTN = "✏️ ویرایش درمانگران"

ALLOWED_NEIGHBORHOODS = [
    "بلوار سجاد",
    "وکیل‌آباد",
    "احمدآباد",
    "فلسطین و ملک‌آباد",
    "هاشمیه",
    "کوهسنگی",
    "معلم و دانشجو",
    "قاسم‌آباد و الهیه",
    "سایر مناطق مشهد",
]

ALLOWED_DOMAINS = [
    "فردی بزرگسال",
    "زوج‌درمانی",
    "خانواده درمانی",
    "کودک و نوجوان",
    "گروه درمانی",
    "مشاوره پیش از ازدواج",
    "تحصیلی و شغلی",
    "سایر حوزه‌ها",
]

def build_multiselect_keyboard(
    items: list[str],
    selected_indices: set[int],
    prefix: str,
    allow_add_new: bool = False,
    include_prev: bool = True,
) -> InlineKeyboardMarkup:
    buttons = []
    row = []
    for idx, label in enumerate(items):
        mark = "✅" if idx in selected_indices else "⬜"
        row.append(InlineKeyboardButton(f"{mark} {label}", callback_data=f"{prefix}_tog_{idx}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    if allow_add_new:
        buttons.append([InlineKeyboardButton("➕ افزودن رویکرد جدید (دستی)", callback_data=f"{prefix}_add")])

    count = len(selected_indices)
    done_text = (
        f"✅ تایید و ادامه ({count} مورد انتخاب شده)"
        if count > 0
        else "✅ تایید و ادامه (حداقل یک مورد انتخاب کنید)"
    )
    buttons.append([InlineKeyboardButton(done_text, callback_data=f"{prefix}_done")])

    if include_prev:
        buttons.append([InlineKeyboardButton(PREV_BTN, callback_data=f"{prefix}_prev")])
    return InlineKeyboardMarkup(buttons)

START_ROLE_KEYBOARD = ReplyKeyboardMarkup(
    [
        [CLIENT_ROLE_BTN, THERAPIST_ROLE_BTN],
        [GUIDE_BTN],
    ],
    resize_keyboard=True,
)

ADMIN_START_KEYBOARD = ReplyKeyboardMarkup(
    [
        [CLIENT_ROLE_BTN, THERAPIST_ROLE_BTN],
        [GUIDE_BTN],
        ["📊 پنل مدیریت و تاییدها", ADMIN_EDIT_TH_BTN],
        [STATS_BTN, BACKUP_BTN],
    ],
    resize_keyboard=True,
)

CLIENT_MENU_KEYBOARD = ReplyKeyboardMarkup(
    [
        ["🔍 جستجوی درمانگر", "✍️ ثبت تجربه (متنی یا صوتی)"],
        [GUIDE_BTN],
        [BACK_BTN],
    ],
    resize_keyboard=True,
)

THERAPIST_MENU_KEYBOARD = ReplyKeyboardMarkup(
    [
        ["📝 ثبت اطلاعات و پروفایل درمانگر"],
        [GUIDE_BTN],
        [BACK_BTN],
    ],
    resize_keyboard=True,
)

GUIDE_KEYBOARD = ReplyKeyboardMarkup(
    [
        ["⚖️ اخلاق حرفه‌ای و خطوط قرمز درمانگر"],
        ["🎓 چک‌لیست انتخاب درمانگر حرفه‌ای"],
        ["🧠 رویکردهای درمانی به زبان ساده"],
        ["📖 نحوه کار با ربات"],
        [BACK_BTN],
    ],
    resize_keyboard=True,
)

NEIGHBORHOOD_KEYBOARD = ReplyKeyboardMarkup(
    [
        ["بلوار سجاد", "وکیل‌آباد", "احمدآباد"],
        ["فلسطین و ملک‌آباد", "هاشمیه", "کوهسنگی"],
        ["معلم و دانشجو", "قاسم‌آباد و الهیه"],
        ["سایر مناطق مشهد"],
        [PREV_BTN, BACK_BTN],
    ],
    resize_keyboard=True,
)

DOMAIN_KEYBOARD = ReplyKeyboardMarkup(
    [
        ["فردی بزرگسال", "زوج‌درمانی"],
        ["خانواده درمانی", "کودک و نوجوان"],
        ["گروه درمانی", "مشاوره پیش از ازدواج"],
        ["تحصیلی و شغلی", "سایر حوزه‌ها"],
        [BACK_BTN],
    ],
    resize_keyboard=True,
)

SEARCH_TYPE_KEYBOARD = ReplyKeyboardMarkup(
    [
        ["👤 جستجو با نام درمانگر", "🏥 جستجو با کلینیک"],
        ["🎯 جستجو با حوزه درمان", "🧠 جستجو با رویکرد"],
        ["📍 جستجو با محله", "📋 آخرین تجربه‌ها و درمانگران"],
        [BACK_BTN],
    ],
    resize_keyboard=True,
)

def get_start_keyboard(user_id: int):
    return ADMIN_START_KEYBOARD if user_id == ADMIN_ID else START_ROLE_KEYBOARD

async def get_approved_clinic_names() -> list[str]:
    try:
        async with get_db() as client:
            rs = await client.execute("SELECT name FROM clinics WHERE status = 'approved' ORDER BY id ASC")
            return [row[0] for row in rs.rows]
    except Exception as e:
        logger.error(f"Error loading clinics: {e}")
        return []

async def build_clinics_keyboard(include_add_new: bool = True, include_prev: bool = True) -> ReplyKeyboardMarkup:
    clinic_names = await get_approved_clinic_names()
    buttons = [clinic_names[i : i + 2] for i in range(0, len(clinic_names), 2)]
    if include_add_new:
        buttons.append(["➕ ثبت کلینیک جدید", "مطب شخصی / نامشخص"])
    if include_prev:
        buttons.append([PREV_BTN, BACK_BTN])
    else:
        buttons.append([BACK_BTN])
    return ReplyKeyboardMarkup(buttons, resize_keyboard=True)

async def build_search_approach_keyboard() -> ReplyKeyboardMarkup:
    items = await get_all_approaches(include_unsure=True)
    buttons = [items[i : i + 2] for i in range(0, len(items), 2)]
    buttons.append([BACK_BTN])
    return ReplyKeyboardMarkup(buttons, resize_keyboard=True)

# ---------------------------------------------------------
# ۵. شروع گفتگو، تفکیک نقش مراجع / درمانگر و راهنمای آموزشی
# ---------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    user = update.effective_user
    welcome_text = f"""سلام! به «سروش» خوش آمدید 🌱✨

«سروش» پلتفرم جامع و امن معرفی درمانگران و اشتراک تجربه‌های واقعی مراجعان در <b>مشهد</b> است.
• <b>مراجعان</b> می‌توانند به صورت کاملاً ناشناس تجربه خود را (متنی یا صوتی) ثبت کنند و درمانگر مناسب را جستجو نمایند.
• <b>درمانگران</b> دارای پروانه اشتغال در مشهد نیز می‌توانند اطلاعات حرفه‌ای و کلینیک خود را ثبت کنند تا مراجعان راحت‌تر آن‌ها را بیابند.

💬 پشتیبانی و راهنمایی: {SUPPORT_ID}

👇 برای شروع، نقش خود را انتخاب کنید:"""
    await update.message.reply_text(
        welcome_text,
        parse_mode=ParseMode.HTML,
        reply_markup=get_start_keyboard(user.id),
    )
    return ConversationHandler.END

async def enter_client_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    msg = (
        "👤 <b>بخش مراجعان</b>\n\n"
        "• از گزینه <b>«🔍 جستجوی درمانگر»</b> برای دیدن تجربه‌های واقعی و پروفایل درمانگران مشهد استفاده کنید.\n"
        "• از گزینه <b>«✍️ ثبت تجربه (متنی یا صوتی)»</b> تجربه سازنده خود را به صورت کاملاً ناشناس با دیگران به اشتراک بگذارید:"
        f"\n\n💬 راهنمایی و پشتیبانی: {SUPPORT_ID}"
    )
    await update.message.reply_text(
        msg,
        parse_mode=ParseMode.HTML,
        reply_markup=CLIENT_MENU_KEYBOARD,
    )
    return ConversationHandler.END

async def enter_therapist_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = str(update.effective_user.id)
    existing = None
    try:
        async with get_db() as client:
            rs = await client.execute(
                "SELECT id, full_name, clinic_name, status FROM therapists WHERE owner_user_id = ? ORDER BY id DESC LIMIT 1",
                [user_id],
            )
            if rs.rows:
                existing = rs.rows[0]
    except Exception as e:
        logger.error(f"Error checking existing therapist: {e}")

    if existing:
        th_id, th_name, c_name, status = existing
        st_label = "تایید و منتشر شده ✅" if status == "approved" else "در انتظار تایید ⏳"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✏️ ویرایش نام / سوابق / آدرس / تلفن / رویکرد", callback_data=f"editth_menu_{th_id}")],
            [InlineKeyboardButton("➕ افزودن کلینیک / مطب دوم به همین پروفایل", callback_data=f"editth_addloc_{th_id}")],
        ])
        await update.message.reply_text(
            f"🩺 <b>پروفایل شما در سیستم ثبت است:</b>\n\n"
            f"👤 <b>نام:</b> {esc(th_name)}\n"
            f"🏥 <b>محل اصلی:</b> {esc(c_name)}\n"
            f"📌 <b>وضعیت:</b> {st_label}\n\n"
            "برای جلوگیری از نمایش تکراری برای مراجعان، لطفاً به جای ثبت‌نام مجدد از دکمه‌های زیر استفاده کنید:",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )
        return ConversationHandler.END

    msg = (
        "🩺 <b>بخش همکاران و درمانگران مشهد</b>\n\n"
        "همکار گرامی، خوش آمدید.\n"
        "با ثبت مشخصات حرفه‌ای، شماره نظام روانشناسی، رویکردها و حوزه‌های تخصصی خود، به مراجعان کمک می‌کنید انتخاب آگاهانه‌تری داشته باشند.\n\n"
        f"💬 پشتیبانی همکاران: {SUPPORT_ID}\n\n"
        "👇 برای ثبت اطلاعات روی دکمه زیر بزنید:"
    )
    await update.message.reply_text(
        msg,
        parse_mode=ParseMode.HTML,
        reply_markup=THERAPIST_MENU_KEYBOARD,
    )
    return ConversationHandler.END

async def open_guide_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    guide_intro = """🧭 <b>راهنمای انتخاب آگاهانه درمانگر</b>

انتخاب یک درمانگر خوب، مهم‌ترین قدم در مسیر رشد و حال خوب است.
برای اینکه با آگاهی کامل تصمیم بگیرید، یکی از موضوعات زیر را انتخاب کنید 👇"""
    await update.message.reply_text(
        guide_intro,
        parse_mode=ParseMode.HTML,
        reply_markup=GUIDE_KEYBOARD,
    )
    return GUIDE_MENU

async def handle_guide_topic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    choice = update.message.text.strip()
    if "بازگشت به منوی اصلی" in choice:
        return await start(update, context)

    if "اخلاق" in choice:
        text = """⚖️ <b>اخلاق حرفه‌ای و خطوط قرمز در اتاق درمان</b>

🔒 <b>رازدارای مطلق:</b>
تمام صحبت‌های شما در اتاق درمان کاملاً محرمانه است و بدون رضایت کتبی شما (مگر در موارد خطر جانی فوری) در اختیار هیچ‌کس حتی خانواده قرار نمی‌گیرد.

🚧 <b>مرزبندی شفاف حرفه‌ای:</b>
درمانگر متعهد، هیچ‌گونه رابطه دوستی، عاطفی، مالی یا خانوادگی خارج از چارچوب جلسات با مراجع برقرار نمی‌کند.

🤝 <b>احترام و عدم قضاوت:</b>
اتاق درمان جای سرزنش یا تحمیل عقاید شخصی درمانگر نیست؛ درمانگر به ارزش‌ها و استقلال شما در تصمیم‌گیری احترام می‌گذارد.

📋 <b>شفافیت در روند و هزینه:</b>
مدت جلسه، هزینه و قواعد کنسلی باید از همان جلسه اول به صورت روشن به شما اعلام شود."""
    elif "چک‌لیست" in choice:
        text = """🎓 <b>چک‌لیست انتخاب یک درمانگر حرفه‌ای</b>

🪪 <b>۱. پروانه اشتغال تخصصی:</b>
مطمئن شوید درمانگر دارای مدرک تحصیلی مرتبط، شماره نظام روانشناسی و پروانه کار معتبر از سازمان نظام روانشناسی است.

🎯 <b>۲. تناسب تخصص با مسئله شما:</b>
هر درمانگری در حوزه‌های خاصی (فردی، زوج، کودک، خانواده و...) آموزش تخصصی دیده است؛ درمانگری را انتخاب کنید که متناسب با دغدغه فعلی شما باشد.

💚 <b>۳. احساس امنیت و درک شدن (اتحاد درمانی):</b>
پژوهش‌ها نشان می‌دهند مهم‌ترین عامل موفقیت درمان، احساس امنیت و همدلی در ۲ تا ۳ جلسه اول است. اگر احساس راحتی ندارید، تغییر درمانگر حق طبیعی شماست.

⏳ <b>۴. پرهیز از وعده‌های معجزه‌آسا:</b>
تغییر روانی یک فرآیند تدریجی و مشترک است؛ از افرادی که وعده درمان قطعی در یک جلسه را می‌دهند فاصله بگیرید."""
    elif "رویکرد" in choice:
        text = """🧠 <b>آشنایی خیلی خلاصه با رویکردهای درمانی</b>

🌱 <b>انسان‌گرا و وجودی:</b>
تمرکز بر رشد فردی، شناخت خود واقعی، یافتن معنا، مسئولیت‌پذیری و تجربه «اینجا و اکنون» در فضایی صمیمی و بدون قضاوت.

🧩 <b>شناختی-رفتاری (CBT):</b>
شناسایی و اصلاح خطاهای فکری و رفتارهایی که باعث اضطراب، وسواس یا افسردگی می‌شوند (ساختارمند و تمرین‌محور).

🪤 <b>طرحواره‌درمانی:</b>
ریشه‌یابی «تله‌های زندگی» و الگوهای تکراری که از دوران کودکی شکل گرفته‌اند و در روابط و انتخاب‌های امروز تکرار می‌شوند.

❤️ <b>متمرکز بر هیجان (EFT):</b>
کمک به شناخت، تجربه و تنظیم هیجان‌های عمیق و ترمیم دلبستگی (بسیار موثر در زوج‌درمانی و روابط عاطفی).

🌊 <b>روان‌پویشی کوتاه‌مدت و تحلیلی:</b>
کاوش در تعارض‌های ناخودآگاه، دفاع‌های روانی و ریشه‌های عمیق هیجانی برای رسیدن به تغییرات پایدار.

🧭 <b>پذیرش و تعهد (ACT):</b>
آموزش پذیرش افکار و هیجان‌های دشوار به جای جنگیدن با آن‌ها و حرکت به سمت ارزش‌های مهم زندگی."""
    elif "نحوه کار" in choice:
        text = f"""📖 <b>سروش چطور به شما کمک می‌کند؟</b>

✍️ <b>ثبت تجربه ناشناس (متنی یا صوتی):</b>
اگر تجربه مثبت و سازنده‌ای از جلسات درمان در مشهد داشته‌اید، بدون ثبت نام و هویت خودتان آن را ثبت کنید تا چراغ راه دیگران باشد.

🩺 <b>معرفی درمانگران دارای مجوز:</b>
درمانگران مشهد با شماره نظام روانشناسی و اطلاعات کلینیک در سامانه ثبت می‌شوند تا اطلاعات تماس و آدرس دقیق در دسترس شما باشد.

🔍 <b>جستجوی خلوت و هوشمند:</b>
در نتایج جستجو ابتدا خلاصه تجربه نمایش داده می‌شود و با زدن دکمه جزئیات می‌توانید آدرس، تلفن، رویکردها و حوزه‌های درمان را ببینید.

📞 <b>ارتباط مستقیم با پشتیبانی:</b> {SUPPORT_ID}"""
    else:
        text = "👇 لطفاً یکی از موضوعات زیر را انتخاب کنید:"

    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=GUIDE_KEYBOARD,
    )
    return GUIDE_MENU

# ---------------------------------------------------------
# ۶. فرآیند ثبت تجربه توسط مراجع (با «مرحله قبل» و «افزودن رویکرد جدید»)
# ---------------------------------------------------------
async def start_exp_submit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await track_step(update.effective_user.id, "مراجع: ۱. وارد کردن نام درمانگر", role="مراجع")
    await update.message.reply_text(
        "📍 <b>گام ۱ از ۷ — نام درمانگر</b>\n\n"
        "👤 نام و نام خانوادگی درمانگر را بنویسید (بدون پیشوند دکتر):\n"
        "✍️ مثال: علی رضایی"
        f"{SUPPORT_HINT}",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardMarkup([[BACK_BTN]], resize_keyboard=True),
    )
    return EXP_THERAPIST_NAME

async def exp_get_therapist(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if len(text) < 3:
        await update.message.reply_text(
            f"⚠️ لطفاً نام و نام خانوادگی درمانگر را کامل‌تر وارد کنید:{SUPPORT_HINT}",
            parse_mode=ParseMode.HTML,
        )
        return EXP_THERAPIST_NAME

    context.user_data["therapist_name"] = text
    await track_step(update.effective_user.id, "مراجع: ۲. انتخاب کلینیک", role="مراجع")
    kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
    await update.message.reply_text(
        "📍 <b>گام ۲ از ۷ — محل برگزاری جلسات</b>\n\n"
        "🏥 کلینیک را از لیست زیر انتخاب کنید (اگر در لیست نیست، گزینه «➕ ثبت کلینیک جدید» را بزنید):",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )
    return EXP_CLINIC_SELECT

async def exp_select_clinic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        return await start_exp_submit(update, context)

    if text == "➕ ثبت کلینیک جدید":
        context.user_data["is_new_clinic"] = True
        await track_step(update.effective_user.id, "مراجع: ۲-الف. نوشتن نام کلینیک جدید", role="مراجع")
        await update.message.reply_text(
            "🏥 نام کلینیک یا مرکز مشاوره جدید را بنویسید:",
            reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return EXP_NEW_CLINIC_NAME

    if text == "مطب شخصی / نامشخص":
        context.user_data["clinic_name"] = "مطب شخصی / نامشخص"
        context.user_data["is_new_clinic"] = False
        await track_step(update.effective_user.id, "مراجع: ۲-ب. نوشتن آدرس مطب شخصی", role="مراجع")
        await update.message.reply_text(
            "🗺 آدرس یا محدوده مطب شخصی را بنویسید (مثال: خیابان فلسطین، فلسطین ۶) یا دکمه رد کردن را بزنید:",
            reply_markup=ReplyKeyboardMarkup([["⏭ رد کردن آدرس"], [PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return EXP_NEW_CLINIC_ADDR

    approved_clinics = await get_approved_clinic_names()
    if text not in approved_clinics:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text(
            "⚠️ لطفاً نام کلینیک را از دکمه‌های زیر انتخاب کنید یا گزینه «➕ ثبت کلینیک جدید» را بزنید:"
            f"{SUPPORT_HINT}",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )
        return EXP_CLINIC_SELECT

    context.user_data["clinic_name"] = text
    existing_addr, existing_phone = None, None
    try:
        async with get_db() as client:
            rs = await client.execute("SELECT address, phone FROM clinics WHERE name = ?", [text])
            if rs.rows:
                existing_addr, existing_phone = rs.rows[0][0], rs.rows[0][1]
    except Exception as e:
        logger.error(f"Error fetching clinic info: {e}")

    has_addr = existing_addr and existing_addr != "ثبت نشده"
    has_phone = existing_phone and existing_phone != "ثبت نشده"

    if has_addr or has_phone:
        context.user_data["clinic_address"] = existing_addr or "ثبت نشده"
        context.user_data["clinic_phone"] = existing_phone or "ثبت نشده"
        await track_step(update.effective_user.id, "مراجع: ۲-ج. تایید اطلاعات کلینیک", role="مراجع")
        await update.message.reply_text(
            f"🏥 اطلاعات ثبت‌شده برای <b>{esc(text)}</b>:\n"
            f"🗺 <b>آدرس:</b> {esc(existing_addr or 'ثبت نشده')}\n"
            f"☎️ <b>شماره تماس:</b> {esc(existing_phone or 'ثبت نشده')}\n\n"
            "آیا این اطلاعات را تایید می‌کنید؟",
            parse_mode=ParseMode.HTML,
            reply_markup=ReplyKeyboardMarkup(
                [["✅ بله، تایید اطلاعات"], ["✏️ اصلاح آدرس و تلفن"], [PREV_BTN, BACK_BTN]],
                resize_keyboard=True,
            ),
        )
        return EXP_CONFIRM_CLINIC
    else:
        context.user_data["is_new_clinic"] = True
        await track_step(update.effective_user.id, "مراجع: ۲-د. نوشتن آدرس کلینیک", role="مراجع")
        await update.message.reply_text(
            f"🗺 آدرس دقیق <b>{esc(text)}</b> را بنویسید (یا رد کردن را بزنید):",
            parse_mode=ParseMode.HTML,
            reply_markup=ReplyKeyboardMarkup([["⏭ رد کردن آدرس"], [PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return EXP_NEW_CLINIC_ADDR

async def exp_new_clinic_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=kb)
        return EXP_CLINIC_SELECT
    context.user_data["clinic_name"] = text
    await track_step(update.effective_user.id, "مراجع: ۲-د. نوشتن آدرس کلینیک", role="مراجع")
    await update.message.reply_text(
        f"🗺 آدرس کلینیک <b>{esc(text)}</b> را بنویسید:",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardMarkup([["⏭ رد کردن آدرس"], [PREV_BTN, BACK_BTN]], resize_keyboard=True),
    )
    return EXP_NEW_CLINIC_ADDR

async def exp_new_clinic_addr(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=kb)
        return EXP_CLINIC_SELECT
    context.user_data["clinic_address"] = "ثبت نشده" if text == "⏭ رد کردن آدرس" else text
    await track_step(update.effective_user.id, "مراجع: ۲-ه. نوشتن تلفن کلینیک", role="مراجع")
    await update.message.reply_text(
        "☎️ شماره تلفن پذیرش یا نوبت‌دهی را بنویسید (یا دکمه رد کردن را بزنید):",
        reply_markup=ReplyKeyboardMarkup([["⏭ رد کردن شماره تلفن"], [PREV_BTN, BACK_BTN]], resize_keyboard=True),
    )
    return EXP_NEW_CLINIC_PHONE

async def exp_new_clinic_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        await update.message.reply_text(
            "🗺 آدرس کلینیک/مطب را بنویسید:",
            reply_markup=ReplyKeyboardMarkup([["⏭ رد کردن آدرس"], [PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return EXP_NEW_CLINIC_ADDR
    context.user_data["clinic_phone"] = "ثبت نشده" if text == "⏭ رد کردن شماره تلفن" else text
    await track_step(update.effective_user.id, "مراجع: ۳. انتخاب محله", role="مراجع")
    await update.message.reply_text(
        "📍 <b>گام ۳ از ۷ — محدوده جغرافیایی</b>\n\n"
        "محله کلینیک یا مطب در مشهد را از دکمه‌های زیر انتخاب کنید:",
        parse_mode=ParseMode.HTML,
        reply_markup=NEIGHBORHOOD_KEYBOARD,
    )
    return EXP_NEIGHBORHOOD

async def exp_confirm_clinic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=kb)
        return EXP_CLINIC_SELECT
    if text == "✏️ اصلاح آدرس و تلفن":
        context.user_data["is_new_clinic"] = True
        await update.message.reply_text(
            "🗺 آدرس جدید کلینیک را بنویسید:",
            reply_markup=ReplyKeyboardMarkup([["⏭ رد کردن آدرس"], [PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return EXP_NEW_CLINIC_ADDR
    await track_step(update.effective_user.id, "مراجع: ۳. انتخاب محله", role="مراجع")
    await update.message.reply_text(
        "📍 <b>گام ۳ از ۷ — محدوده جغرافیایی</b>\n\n"
        "محله کلینیک در مشهد را از دکمه‌های زیر انتخاب کنید:",
        parse_mode=ParseMode.HTML,
        reply_markup=NEIGHBORHOOD_KEYBOARD,
    )
    return EXP_NEIGHBORHOOD

async def exp_get_neighborhood(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=kb)
        return EXP_CLINIC_SELECT
    if text not in ALLOWED_NEIGHBORHOODS:
        await update.message.reply_text(
            f"⚠️ لطفاً محله را فقط از دکمه‌های زیر انتخاب کنید:{SUPPORT_HINT}",
            parse_mode=ParseMode.HTML,
            reply_markup=NEIGHBORHOOD_KEYBOARD,
        )
        return EXP_NEIGHBORHOOD

    context.user_data["neighborhood"] = text
    context.user_data["exp_domains_sel"] = set()
    await track_step(update.effective_user.id, "مراجع: ۴. انتخاب حوزه درمان", role="مراجع")

    await update.message.reply_text(
        "📍 <b>گام ۴ از ۷ — حوزه جلسات (امکان انتخاب چند گزینه)</b>\n\n"
        "🎯 جلسات شما در چه حوزه‌هایی بوده است؟ می‌توانید <b>یک یا چند گزینه</b> را تیک بزنید و سپس دکمه «✅ تایید و ادامه» را بزنید:\n"
        "<i>(توجه: تشخیص دقیق مسئله نیازمند ارزیابی تخصصی در اتاق درمان است؛ اینجا فقط موضوع کلی جلسات را انتخاب کنید)</i>",
        parse_mode=ParseMode.HTML,
        reply_markup=build_multiselect_keyboard(ALLOWED_DOMAINS, set(), "expdom", include_prev=True),
    )
    return EXP_DOMAIN

async def exp_domain_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    sel: set = context.user_data.setdefault("exp_domains_sel", set())

    if query.data == "expdom_prev":
        await query.answer()
        await query.message.reply_text(
            "📍 <b>گام ۳ از ۷ — محدوده جغرافیایی</b>\n\nمحله را مجدداً انتخاب کنید:",
            parse_mode=ParseMode.HTML,
            reply_markup=NEIGHBORHOOD_KEYBOARD,
        )
        return EXP_NEIGHBORHOOD

    if query.data.startswith("expdom_tog_"):
        idx = int(query.data.split("_")[2])
        sel.remove(idx) if idx in sel else sel.add(idx)
        await query.answer()
        await query.edit_message_reply_markup(
            reply_markup=build_multiselect_keyboard(ALLOWED_DOMAINS, sel, "expdom", include_prev=True)
        )
        return EXP_DOMAIN

    if not sel:
        await query.answer("⚠️ لطفاً حداقل یک حوزه را انتخاب کنید.", show_alert=True)
        return EXP_DOMAIN

    await query.answer()
    chosen_domains = "، ".join(ALLOWED_DOMAINS[i] for i in sorted(sel))
    context.user_data["therapy_domain"] = chosen_domains
    approaches_list = await get_all_approaches(include_unsure=True)
    context.user_data["exp_approaches_list"] = approaches_list
    context.user_data["exp_approaches_sel"] = set()
    await track_step(update.effective_user.id, "مراجع: ۵. انتخاب رویکرد", role="مراجع")

    await query.edit_message_text(
        f"✅ <b>حوزه‌های انتخاب‌شده:</b> {esc(chosen_domains)}",
        parse_mode=ParseMode.HTML,
    )
    await query.message.reply_text(
        "📍 <b>گام ۵ از ۷ — رویکرد درمانی (امکان انتخاب چند گزینه)</b>\n\n"
        "🧠 رویکرد یا رویکردهای درمانگر را تیک بزنید (اگر رویکرد مورد نظرتان در لیست نیست، دکمه <b>«➕ افزودن رویکرد جدید»</b> را بزنید):",
        parse_mode=ParseMode.HTML,
        reply_markup=build_multiselect_keyboard(approaches_list, set(), "expapp", allow_add_new=True, include_prev=True),
    )
    return EXP_APPROACH

async def exp_approach_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    sel: set = context.user_data.setdefault("exp_approaches_sel", set())
    approaches_list = context.user_data.get("exp_approaches_list") or await get_all_approaches(include_unsure=True)

    if query.data == "expapp_prev":
        await query.answer()
        dom_sel = context.user_data.get("exp_domains_sel", set())
        await query.message.reply_text(
            "📍 <b>گام ۴ از ۷ — حوزه جلسات</b>\n\nحوزه‌ها را اصلاح و تایید کنید:",
            parse_mode=ParseMode.HTML,
            reply_markup=build_multiselect_keyboard(ALLOWED_DOMAINS, dom_sel, "expdom", include_prev=True),
        )
        return EXP_DOMAIN

    if query.data == "expapp_add":
        await query.answer()
        await query.message.reply_text(
            "✍️ نام رویکرد درمانی مورد نظر خود را بنویسید (به لیست گزینه‌ها هم اضافه می‌شود):",
            reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return EXP_NEW_APPROACH

    if query.data.startswith("expapp_tog_"):
        idx = int(query.data.split("_")[2])
        sel.remove(idx) if idx in sel else sel.add(idx)
        await query.answer()
        await query.edit_message_reply_markup(
            reply_markup=build_multiselect_keyboard(approaches_list, sel, "expapp", allow_add_new=True, include_prev=True)
        )
        return EXP_APPROACH

    if not sel:
        await query.answer("⚠️ لطفاً حداقل یک گزینه را انتخاب کنید.", show_alert=True)
        return EXP_APPROACH

    await query.answer()
    chosen_approaches = "، ".join(approaches_list[i] for i in sorted(sel) if i < len(approaches_list))
    context.user_data["approach"] = chosen_approaches
    await track_step(update.effective_user.id, "مراجع: ۶. ارسال متن یا ویس تجربه", role="مراجع")

    await query.edit_message_text(
        f"✅ <b>رویکردهای انتخاب‌شده:</b> {esc(chosen_approaches)}",
        parse_mode=ParseMode.HTML,
    )
    await query.message.reply_text(
        "📍 <b>گام ۶ از ۷ — شرح تجربه شما (متنی یا صوتی)</b>\n\n"
        "📝 تجربه مثبت و سازنده خود را از جلسات بنویسید <b>یا یک پیام صوتی (Voice) ضبط و ارسال کنید</b>.\n"
        "🔒 هویت و آیدی شما کاملاً ناشناس می‌ماند:"
        f"{SUPPORT_HINT}",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
    )
    return EXP_CONTENT

async def exp_add_new_approach_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)

    approaches_list = context.user_data.get("exp_approaches_list") or await get_all_approaches(include_unsure=True)
    sel: set = context.user_data.setdefault("exp_approaches_sel", set())

    if text != PREV_BTN and len(text) >= 2:
        await add_new_approach_to_db(text)
        approaches_list = await get_all_approaches(include_unsure=True)
        context.user_data["exp_approaches_list"] = approaches_list
        if text in approaches_list:
            sel.add(approaches_list.index(text))

    await update.message.reply_text(
        "🧠 لیست رویکردها به‌روز شد! موارد دلخواه را تیک بزنید و سپس «✅ تایید و ادامه» را بزنید:",
        reply_markup=build_multiselect_keyboard(approaches_list, sel, "expapp", allow_add_new=True, include_prev=True),
    )
    return EXP_APPROACH

async def exp_save_content(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    voice_id = None
    exp_text = ""

    if update.message.voice:
        voice_id = update.message.voice.file_id
        exp_text = (update.message.caption or "🎤 [تجربه صوتی ضبط‌شده توسط مراجع]").strip()
    elif update.message.text:
        exp_text = update.message.text.strip()
        if "بازگشت به منوی اصلی" in exp_text:
            return await start(update, context)
        if exp_text == PREV_BTN:
            approaches_list = context.user_data.get("exp_approaches_list") or await get_all_approaches(include_unsure=True)
            sel = context.user_data.get("exp_approaches_sel", set())
            await update.message.reply_text(
                "📍 <b>گام ۵ از ۷ — رویکرد درمانی</b>\n\nرویکردها را اصلاح و تایید کنید:",
                parse_mode=ParseMode.HTML,
                reply_markup=build_multiselect_keyboard(approaches_list, sel, "expapp", allow_add_new=True, include_prev=True),
            )
            return EXP_APPROACH
    else:
        await update.message.reply_text(
            f"⚠️ لطفاً تجربه خود را به صورت متن بنویسید یا یک پیام صوتی (Voice) ارسال کنید:{SUPPORT_HINT}",
            parse_mode=ParseMode.HTML,
        )
        return EXP_CONTENT

    data = context.user_data
    clinic_name = data.get("clinic_name", "نامشخص")
    clinic_address = data.get("clinic_address", "ثبت نشده")
    clinic_phone = data.get("clinic_phone", "ثبت نشده")
    is_new_clinic = data.get("is_new_clinic", False)

    try:
        async with get_db() as client:
            if is_new_clinic and clinic_name not in ["مطب شخصی / نامشخص", "نامشخص"]:
                check_rs = await client.execute(
                    "SELECT id, address, phone FROM clinics WHERE name = ?", [clinic_name]
                )
                if check_rs.rows:
                    c_id, old_addr, old_phone = check_rs.rows[0]
                    final_addr = clinic_address if clinic_address != "ثبت نشده" else (old_addr or "ثبت نشده")
                    final_phone = clinic_phone if clinic_phone != "ثبت نشده" else (old_phone or "ثبت نشده")
                    await client.execute(
                        "UPDATE clinics SET address = ?, phone = ?, status = 'pending' WHERE id = ?",
                        [final_addr, final_phone, c_id],
                    )
                else:
                    await client.execute(
                        "INSERT INTO clinics (name, address, phone, status) VALUES (?, ?, ?, 'pending')",
                        [clinic_name, clinic_address, clinic_phone],
                    )

            result = await client.execute(
                """
                INSERT INTO experiences (
                    therapist_name, clinic_name, clinic_address, clinic_phone,
                    neighborhood, therapy_domain, approach, experience_text, voice_file_id, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                [
                    data.get("therapist_name", "نامشخص"),
                    clinic_name,
                    clinic_address,
                    clinic_phone,
                    data.get("neighborhood", "نامشخص"),
                    data.get("therapy_domain", "نامشخص"),
                    data.get("approach", "نامشخص"),
                    exp_text,
                    voice_id,
                ],
            )
            exp_id = result.last_insert_rowid or 1

        await track_step(update.effective_user.id, "تکمیل‌شده", role="مراجع", status="completed")

        await update.message.reply_text(
            "✅ <b>گام ۷ از ۷ — ثبت موفق!</b>\n\n"
            "سپاس از همراهی شما 🌱 تجربه ارزشمندتان به صورت کاملاً ناشناس ثبت شد و پس از تایید، در سامانه نمایش داده خواهد شد.",
            parse_mode=ParseMode.HTML,
            reply_markup=get_start_keyboard(update.effective_user.id),
        )

        if ADMIN_ID:
            new_clinic_tag = "🆕 (کلینیک/اطلاعات جدید)" if is_new_clinic else ""
            admin_msg = f"""🆕 <b>تجربه جدید مراجع (کد #{exp_id})</b>

👤 <b>درمانگر:</b> {esc(data.get('therapist_name'))}
🏥 <b>کلینیک:</b> {esc(clinic_name)} {new_clinic_tag}
🗺 <b>آدرس:</b> {esc(clinic_address)} | ☎️ <b>تلفن:</b> {esc(clinic_phone)}
📍 <b>محله:</b> {esc(data.get('neighborhood'))}
🎯 <b>حوزه‌ها:</b> {esc(data.get('therapy_domain'))}
🧠 <b>رویکردها:</b> {esc(data.get('approach'))}
📝 <b>شرح تجربه:</b>
{esc(exp_text)}"""
            kb = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✅ تایید و انتشار", callback_data=f"exp_approve_{exp_id}"),
                    InlineKeyboardButton("❌ رد کردن", callback_data=f"exp_reject_{exp_id}"),
                ]
            ])
            try:
                if voice_id:
                    await context.bot.send_voice(
                        chat_id=ADMIN_ID,
                        voice=voice_id,
                        caption=admin_msg[:1024],
                        parse_mode=ParseMode.HTML,
                        reply_markup=kb,
                    )
                else:
                    await context.bot.send_message(
                        chat_id=ADMIN_ID,
                        text=admin_msg,
                        parse_mode=ParseMode.HTML,
                        reply_markup=kb,
                    )
            except Exception as e:
                logger.error(f"Error notifying admin of exp: {e}")

    except Exception as e:
        logger.error(f"Database error in exp_save_content: {e}")
        await update.message.reply_text(
            f"⚠️ خطایی در ذخیره‌سازی رخ داد. لطفاً دوباره /start را بزنید یا به {SUPPORT_ID} پیام دهید.",
            reply_markup=get_start_keyboard(update.effective_user.id),
        )

    context.user_data.clear()
    return ConversationHandler.END

# ---------------------------------------------------------
# ۷. فرآیند ثبت‌نام درمانگران مشهد (ذخیره owner_user_id + یکپارچه‌سازی)
# ---------------------------------------------------------
async def start_therapist_reg(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await track_step(update.effective_user.id, "درمانگر: ۱. نام و نام خانوادگی", role="درمانگر")
    await update.message.reply_text(
        "🩺 <b>ثبت‌نام درمانگر — گام ۱ از ۸</b>\n\n"
        "👤 نام و نام خانوادگی خود را وارد کنید (مثال: دکتر رضا سعادت‌پور یا رضا سعادت‌پور):"
        f"{SUPPORT_HINT}",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardMarkup([[BACK_BTN]], resize_keyboard=True),
    )
    return TH_FULL_NAME

async def th_get_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if len(text) < 3:
        await update.message.reply_text(
            f"⚠️ لطفاً نام و نام خانوادگی را کامل وارد کنید:{SUPPORT_HINT}",
            parse_mode=ParseMode.HTML,
        )
        return TH_FULL_NAME

    context.user_data["th_name"] = text
    await track_step(update.effective_user.id, "درمانگر: ۲. شماره نظام روانشناسی", role="درمانگر")
    await update.message.reply_text(
        "🩺 <b>گام ۲ از ۸ — شماره نظام روانشناسی</b>\n\n"
        "🪪 لطفاً کد عضویت و پروانه اشتغال خود در سازمان نظام روانشناسی را وارد کنید (مثال: 61126):"
        f"{SUPPORT_HINT}",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
    )
    return TH_LICENSE

async def th_get_license(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        return await start_therapist_reg(update, context)
    context.user_data["th_license"] = text
    await track_step(update.effective_user.id, "درمانگر: ۳. انتخاب کلینیک", role="درمانگر")
    kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
    await update.message.reply_text(
        "🩺 <b>گام ۳ از ۸ — کلینیک یا مرکز مشاوره</b>\n\n"
        "🏥 کلینیک محل فعالیت خود در مشهد را انتخاب کنید (یا «➕ ثبت کلینیک جدید» را بزنید):",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )
    return TH_CLINIC_SELECT

async def th_select_clinic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        await update.message.reply_text(
            "🪪 کد نظام روانشناسی خود را مجدداً وارد کنید:",
            reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return TH_LICENSE

    if text == "➕ ثبت کلینیک جدید":
        context.user_data["is_new_clinic"] = True
        await track_step(update.effective_user.id, "درمانگر: ۳-الف. نام کلینیک جدید", role="درمانگر")
        await update.message.reply_text(
            "🏥 نام کلینیک یا مرکز مشاوره جدید را بنویسید:",
            reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return TH_NEW_CLINIC_NAME

    if text == "مطب شخصی / نامشخص":
        context.user_data["clinic_name"] = "مطب شخصی"
        context.user_data["is_new_clinic"] = False
        await track_step(update.effective_user.id, "درمانگر: ۳-ب. آدرس مطب شخصی", role="درمانگر")
        await update.message.reply_text(
            "🗺 آدرس دقیق مطب شخصی خود در مشهد را بنویسید:",
            reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return TH_NEW_CLINIC_ADDR

    approved_clinics = await get_approved_clinic_names()
    if text not in approved_clinics:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text(
            f"⚠️ لطفاً کلینیک را از دکمه‌های زیر انتخاب کنید:{SUPPORT_HINT}",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )
        return TH_CLINIC_SELECT

    context.user_data["clinic_name"] = text
    existing_addr, existing_phone = None, None
    try:
        async with get_db() as client:
            rs = await client.execute("SELECT address, phone FROM clinics WHERE name = ?", [text])
            if rs.rows:
                existing_addr, existing_phone = rs.rows[0][0], rs.rows[0][1]
    except Exception:
        pass

    if existing_addr or existing_phone:
        context.user_data["clinic_address"] = existing_addr or "ثبت نشده"
        context.user_data["clinic_phone"] = existing_phone or "ثبت نشده"
        await update.message.reply_text(
            f"🏥 اطلاعات ثبت‌شده برای <b>{esc(text)}</b>:\n"
            f"🗺 <b>آدرس:</b> {esc(existing_addr or 'ثبت نشده')}\n"
            f"☎️ <b>تلفن نوبت‌دهی:</b> {esc(existing_phone or 'ثبت نشده')}\n\n"
            "آیا این اطلاعات صحیح است؟",
            parse_mode=ParseMode.HTML,
            reply_markup=ReplyKeyboardMarkup(
                [["✅ بله، تایید اطلاعات"], ["✏️ اصلاح آدرس و تلفن"], [PREV_BTN, BACK_BTN]],
                resize_keyboard=True,
            ),
        )
        return TH_CONFIRM_CLINIC
    else:
        context.user_data["is_new_clinic"] = True
        await update.message.reply_text(
            f"🗺 آدرس دقیق <b>{esc(text)}</b> را وارد کنید:",
            parse_mode=ParseMode.HTML,
            reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return TH_NEW_CLINIC_ADDR

async def th_new_clinic_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=kb)
        return TH_CLINIC_SELECT
    context.user_data["clinic_name"] = text
    await update.message.reply_text(
        f"🗺 آدرس دقیق <b>{esc(text)}</b> در مشهد را بنویسید:",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
    )
    return TH_NEW_CLINIC_ADDR

async def th_new_clinic_addr(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=kb)
        return TH_CLINIC_SELECT
    context.user_data["clinic_address"] = text
    await update.message.reply_text(
        "☎️ شماره تلفن پذیرش یا نوبت‌دهی کلینیک/مطب را وارد کنید:",
        reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
    )
    return TH_NEW_CLINIC_PHONE

async def th_new_clinic_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        await update.message.reply_text(
            "🗺 آدرس دقیق کلینیک/مطب را بنویسید:",
            reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return TH_NEW_CLINIC_ADDR
    context.user_data["clinic_phone"] = text
    await track_step(update.effective_user.id, "درمانگر: ۴. انتخاب محله", role="درمانگر")
    await update.message.reply_text(
        "🩺 <b>گام ۴ از ۸ — محدوده جغرافیایی</b>\n\n"
        "📍 محله کلینیک در مشهد را انتخاب کنید:",
        parse_mode=ParseMode.HTML,
        reply_markup=NEIGHBORHOOD_KEYBOARD,
    )
    return TH_NEIGHBORHOOD

async def th_confirm_clinic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=kb)
        return TH_CLINIC_SELECT
    if text == "✏️ اصلاح آدرس و تلفن":
        context.user_data["is_new_clinic"] = True
        await update.message.reply_text(
            "🗺 آدرس دقیق کلینیک را بنویسید:",
            reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return TH_NEW_CLINIC_ADDR
    await track_step(update.effective_user.id, "درمانگر: ۴. انتخاب محله", role="درمانگر")
    await update.message.reply_text(
        "🩺 <b>گام ۴ از ۸ — محدوده جغرافیایی</b>\n\n"
        "📍 محله کلینیک در مشهد را انتخاب کنید:",
        parse_mode=ParseMode.HTML,
        reply_markup=NEIGHBORHOOD_KEYBOARD,
    )
    return TH_NEIGHBORHOOD

async def th_get_neighborhood(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        kb = await build_clinics_keyboard(include_add_new=True, include_prev=True)
        await update.message.reply_text("🏥 کلینیک را انتخاب کنید:", reply_markup=kb)
        return TH_CLINIC_SELECT
    if text not in ALLOWED_NEIGHBORHOODS:
        await update.message.reply_text(
            f"⚠️ لطفاً محله را از دکمه‌های زیر انتخاب کنید:{SUPPORT_HINT}",
            parse_mode=ParseMode.HTML,
            reply_markup=NEIGHBORHOOD_KEYBOARD,
        )
        return TH_NEIGHBORHOOD

    context.user_data["neighborhood"] = text
    context.user_data["th_domains_sel"] = set()
    await track_step(update.effective_user.id, "درمانگر: ۵. حوزه تخصصی", role="درمانگر")

    await update.message.reply_text(
        "🩺 <b>گام ۵ از ۸ — حوزه‌های تخصصی (امکان انتخاب چند گزینه)</b>\n\n"
        "🎯 حوزه‌های تخصصی فعالیت درمانی خود را انتخاب کنید (می‌توانید چند گزینه را تیک بزنید و سپس دکمه «✅ تایید و ادامه» را بزنید):",
        parse_mode=ParseMode.HTML,
        reply_markup=build_multiselect_keyboard(ALLOWED_DOMAINS, set(), "thdom", include_prev=True),
    )
    return TH_DOMAIN

async def th_domain_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    sel: set = context.user_data.setdefault("th_domains_sel", set())

    if query.data == "thdom_prev":
        await query.answer()
        await query.message.reply_text(
            "🩺 <b>گام ۴ از ۸ — محدوده جغرافیایی</b>\n\nمحله را مجدداً انتخاب کنید:",
            parse_mode=ParseMode.HTML,
            reply_markup=NEIGHBORHOOD_KEYBOARD,
        )
        return TH_NEIGHBORHOOD

    if query.data.startswith("thdom_tog_"):
        idx = int(query.data.split("_")[2])
        sel.remove(idx) if idx in sel else sel.add(idx)
        await query.answer()
        await query.edit_message_reply_markup(
            reply_markup=build_multiselect_keyboard(ALLOWED_DOMAINS, sel, "thdom", include_prev=True)
        )
        return TH_DOMAIN

    if not sel:
        await query.answer("⚠️ لطفاً حداقل یک حوزه تخصصی را انتخاب کنید.", show_alert=True)
        return TH_DOMAIN

    await query.answer()
    chosen_domains = "، ".join(ALLOWED_DOMAINS[i] for i in sorted(sel))
    context.user_data["therapy_domain"] = chosen_domains
    approaches_list = await get_all_approaches(include_unsure=False)
    context.user_data["th_approaches_list"] = approaches_list
    context.user_data["th_approaches_sel"] = set()
    await track_step(update.effective_user.id, "درمانگر: ۶. رویکرد درمانی", role="درمانگر")

    await query.edit_message_text(
        f"✅ <b>حوزه‌های تخصصی انتخاب‌شده:</b> {esc(chosen_domains)}",
        parse_mode=ParseMode.HTML,
    )
    await query.message.reply_text(
        "🩺 <b>گام ۶ از ۸ — رویکردهای درمانی (امکان انتخاب چند گزینه)</b>\n\n"
        "🧠 رویکردهای درمانی خود را تیک بزنید (اگر رویکرد شما در لیست نیست، دکمه <b>«➕ افزودن رویکرد جدید»</b> را بزنید):",
        parse_mode=ParseMode.HTML,
        reply_markup=build_multiselect_keyboard(approaches_list, set(), "thapp", allow_add_new=True, include_prev=True),
    )
    return TH_APPROACH

async def th_approach_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    sel: set = context.user_data.setdefault("th_approaches_sel", set())
    approaches_list = context.user_data.get("th_approaches_list") or await get_all_approaches(include_unsure=False)

    if query.data == "thapp_prev":
        await query.answer()
        dom_sel = context.user_data.get("th_domains_sel", set())
        await query.message.reply_text(
            "🩺 <b>گام ۵ از ۸ — حوزه‌های تخصصی</b>\n\nحوزه‌ها را اصلاح و تایید کنید:",
            parse_mode=ParseMode.HTML,
            reply_markup=build_multiselect_keyboard(ALLOWED_DOMAINS, dom_sel, "thdom", include_prev=True),
        )
        return TH_DOMAIN

    if query.data == "thapp_add":
        await query.answer()
        await query.message.reply_text(
            "✍️ نام رویکرد درمانی خود را بنویسید (به لیست گزینه‌ها هم اضافه می‌شود):",
            reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
        )
        return TH_NEW_APPROACH

    if query.data.startswith("thapp_tog_"):
        idx = int(query.data.split("_")[2])
        sel.remove(idx) if idx in sel else sel.add(idx)
        await query.answer()
        await query.edit_message_reply_markup(
            reply_markup=build_multiselect_keyboard(approaches_list, sel, "thapp", allow_add_new=True, include_prev=True)
        )
        return TH_APPROACH

    if not sel:
        await query.answer("⚠️ لطفاً حداقل یک رویکرد درمانی را انتخاب کنید.", show_alert=True)
        return TH_APPROACH

    await query.answer()
    chosen_approaches = "، ".join(approaches_list[i] for i in sorted(sel) if i < len(approaches_list))
    context.user_data["approach"] = chosen_approaches
    await track_step(update.effective_user.id, "درمانگر: ۷. معرفی کوتاه و سوابق", role="درمانگر")

    await query.edit_message_text(
        f"✅ <b>رویکردهای انتخاب‌شده:</b> {esc(chosen_approaches)}",
        parse_mode=ParseMode.HTML,
    )
    await query.message.reply_text(
        "🩺 <b>گام ۷ از ۸ — معرفی کوتاه و سوابق حرفه‌ای</b>\n\n"
        "📝 لطفاً در چند خط کوتاه، تحصیلات، دوره‌های تخصصی و محورهای کاری خود را برای نمایش به مراجعان بنویسید:"
        f"{SUPPORT_HINT}",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardMarkup([[PREV_BTN, BACK_BTN]], resize_keyboard=True),
    )
    return TH_BIO

async def th_add_new_approach_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)

    approaches_list = context.user_data.get("th_approaches_list") or await get_all_approaches(include_unsure=False)
    sel: set = context.user_data.setdefault("th_approaches_sel", set())

    if text != PREV_BTN and len(text) >= 2:
        await add_new_approach_to_db(text)
        approaches_list = await get_all_approaches(include_unsure=False)
        context.user_data["th_approaches_list"] = approaches_list
        if text in approaches_list:
            sel.add(approaches_list.index(text))

    await update.message.reply_text(
        "🧠 لیست رویکردها به‌روز شد! موارد دلخواه را تیک بزنید و سپس «✅ تایید و ادامه» را بزنید:",
        reply_markup=build_multiselect_keyboard(approaches_list, sel, "thapp", allow_add_new=True, include_prev=True),
    )
    return TH_APPROACH

async def th_save_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    bio_text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in bio_text:
        return await start(update, context)
    if bio_text == PREV_BTN:
        approaches_list = context.user_data.get("th_approaches_list") or await get_all_approaches(include_unsure=False)
        sel = context.user_data.get("th_approaches_sel", set())
        await update.message.reply_text(
            "🩺 <b>گام ۶ از ۸ — رویکردهای درمانی</b>\n\nرویکردها را اصلاح و تایید کنید:",
            parse_mode=ParseMode.HTML,
            reply_markup=build_multiselect_keyboard(approaches_list, sel, "thapp", allow_add_new=True, include_prev=True),
        )
        return TH_APPROACH

    data = context.user_data
    owner_uid = str(update.effective_user.id)
    clinic_name = data.get("clinic_name", "نامشخص")
    clinic_address = data.get("clinic_address", "ثبت نشده")
    clinic_phone = data.get("clinic_phone", "ثبت نشده")
    is_new_clinic = data.get("is_new_clinic", False)

    try:
        async with get_db() as client:
            if is_new_clinic and clinic_name not in ["مطب شخصی", "نامشخص"]:
                check_rs = await client.execute("SELECT id FROM clinics WHERE name = ?", [clinic_name])
                if check_rs.rows:
                    await client.execute(
                        "UPDATE clinics SET address = ?, phone = ?, status = 'pending' WHERE id = ?",
                        [clinic_address, clinic_phone, check_rs.rows[0][0]],
                    )
                else:
                    await client.execute(
                        "INSERT INTO clinics (name, address, phone, status) VALUES (?, ?, ?, 'pending')",
                        [clinic_name, clinic_address, clinic_phone],
                    )

            res = await client.execute(
                """
                INSERT INTO therapists (
                    full_name, license_number, clinic_name, clinic_address, clinic_phone,
                    neighborhood, therapy_domain, approach, bio, owner_user_id, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                [
                    data.get("th_name", "نامشخص"),
                    data.get("th_license", "نامشخص"),
                    clinic_name,
                    clinic_address,
                    clinic_phone,
                    data.get("neighborhood", "نامشخص"),
                    data.get("therapy_domain", "نامشخص"),
                    data.get("approach", "نامشخص"),
                    bio_text,
                    owner_uid,
                ],
            )
            th_id = res.last_insert_rowid or 1

        await track_step(update.effective_user.id, "تکمیل‌شده", role="درمانگر", status="completed")

        await update.message.reply_text(
            "✅ <b>گام ۸ از ۸ — ثبت موفق!</b>\n\n"
            "همکار گرامی، اطلاعات حرفه‌ای شما ثبت شد و پس از بررسی شماره نظام روانشناسی، پروفایل شما در سامانه منتشر خواهد شد 🌱\n"
            "از این پس با زدن «🩺 من درمانگر هستم» می‌توانید همین پروفایل را ویرایش کنید یا کلینیک دوم خود را به آن بیفزایید.",
            parse_mode=ParseMode.HTML,
            reply_markup=get_start_keyboard(update.effective_user.id),
        )

        if ADMIN_ID:
            admin_msg = f"""🩺 <b>درخواست ثبت‌نام درمانگر جدید (کد #{th_id})</b>

👤 <b>نام درمانگر:</b> {esc(data.get('th_name'))}
🪪 <b>کد نظام روانشناسی:</b> <code>{esc(data.get('th_license'))}</code>
🏥 <b>کلینیک:</b> {esc(clinic_name)}
🗺 <b>آدرس:</b> {esc(clinic_address)} | ☎️ <b>تلفن:</b> {esc(clinic_phone)}
📍 <b>محله:</b> {esc(data.get('neighborhood'))}
🎯 <b>حوزه‌ها:</b> {esc(data.get('therapy_domain'))}
🧠 <b>رویکردها:</b> {esc(data.get('approach'))}
📋 <b>معرفی و سوابق:</b>
{esc(bio_text)}"""
            kb = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✅ تایید پروفایل درمانگر", callback_data=f"th_approve_{th_id}"),
                    InlineKeyboardButton("❌ رد کردن", callback_data=f"th_reject_{th_id}"),
                ]
            ])
            try:
                await context.bot.send_message(
                    chat_id=ADMIN_ID,
                    text=admin_msg,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
            except Exception as e:
                logger.error(f"Error notifying admin of therapist: {e}")

    except Exception as e:
        logger.error(f"Database error in th_save_profile: {e}")
        await update.message.reply_text(
            f"⚠️ خطایی در ذخیره‌سازی رخ داد. لطفاً دوباره /start را بزنید یا به {SUPPORT_ID} پیام دهید.",
            reply_markup=get_start_keyboard(update.effective_user.id),
        )

    context.user_data.clear()
    return ConversationHandler.END

# ---------------------------------------------------------
# ۸. بخش ویرایش و حذف یکپارچه پروفایل درمانگر (خودِ درمانگر + ادمین)
# ---------------------------------------------------------
async def admin_list_therapists_for_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != ADMIN_ID:
        return
    try:
        async with get_db() as client:
            rs = await client.execute(
                "SELECT id, full_name, license_number FROM therapists ORDER BY id DESC LIMIT 30"
            )
            rows = rs.rows
    except Exception as e:
        logger.error(f"Error listing therapists: {e}")
        await update.message.reply_text("⚠️ خطا در دریافت لیست درمانگران.")
        return

    if not rows:
        await update.message.reply_text("هنوز درمانگری ثبت نشده است.")
        return

    buttons = [
        [InlineKeyboardButton(f"✏️ {r[1]} (نظام: {r[2]})", callback_data=f"editth_menu_{r[0]}")]
        for r in rows
    ]
    await update.message.reply_text(
        "✏️ <b>کدام درمانگر را می‌خواهید ویرایش یا حذف کنید؟</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(buttons),
    )

async def handle_edit_therapist_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    parts = query.data.split("_")
    action = parts[1]
    th_id = parts[-1]
    user_id = str(update.effective_user.id)

    # تایید و حذف نهایی پروفایل تکراری (فقط ادمین)
    if action == "delconfirm":
        if update.effective_user.id != ADMIN_ID:
            await query.message.reply_text("⛔ فقط مدیر ربات اجازه حذف پروفایل را دارد.")
            return
        try:
            async with get_db() as client:
                await client.execute("DELETE FROM therapists WHERE id = ?", [th_id])
            await query.edit_message_text(
                f"🗑 <b>پروفایل (کد #{th_id}) با موفقیت از سیستم حذف شد.</b>",
                parse_mode=ParseMode.HTML,
            )
        except Exception as e:
            logger.error(f"Error deleting therapist {th_id}: {e}")
            await query.message.reply_text("⚠️ خطایی در حذف پروفایل رخ داد.")
        return

    async with get_db() as client:
        rs = await client.execute(
            "SELECT full_name, license_number, clinic_name, clinic_address, clinic_phone, "
            "neighborhood, therapy_domain, approach, bio, extra_locations, owner_user_id "
            "FROM therapists WHERE id = ?",
            [th_id],
        )
        if not rs.rows:
            await query.message.reply_text("⚠️ پروفایل یافت نشد.")
            return
        row = rs.rows[0]
        owner_id = str(row[10] or "")
        if update.effective_user.id != ADMIN_ID and user_id != owner_id:
            await query.message.reply_text("⛔ شما اجازه ویرایش این پروفایل را ندارید.")
            return

    if action == "menu":
        extra = f"\n➕ <b>مکان‌های دیگر:</b>\n{esc(row[9])}" if row[9] else ""
        text = (
            f"✏️ <b>ویرایش پروفایل:</b> {esc(row[0])}\n"
            f"🪪 <b>کد نظام:</b> <code>{esc(row[1])}</code>\n"
            f"🏥 <b>کلینیک اصلی:</b> {esc(row[2])} ({esc(row[5])})\n"
            f"🗺 <b>آدرس:</b> {esc(row[3])} | ☎️ <code>{esc(row[4])}</code>{extra}\n"
            f"🎯 <b>حوزه‌ها:</b> {esc(row[6])}\n"
            f"🧠 <b>رویکردها:</b> {esc(row[7])}\n"
            f"📋 <b>معرفی:</b> {esc(row[8])}\n\n"
            "کدام بخش را می‌خواهید اصلاح کنید؟"
        )
        buttons = [
            [
                InlineKeyboardButton("👤 اصلاح نام", callback_data=f"editth_field_full_name_{th_id}"),
                InlineKeyboardButton("🪪 کد نظام", callback_data=f"editth_field_license_number_{th_id}"),
            ],
            [
                InlineKeyboardButton("🏥 آدرس کلینیک اصلی", callback_data=f"editth_field_clinic_address_{th_id}"),
                InlineKeyboardButton("☎️ تلفن اصلی", callback_data=f"editth_field_clinic_phone_{th_id}"),
            ],
            [
                InlineKeyboardButton("➕ افزودن کلینیک/مطب دوم", callback_data=f"editth_addloc_{th_id}"),
            ],
            [
                InlineKeyboardButton("🎯 اصلاح حوزه‌ها", callback_data=f"editth_field_therapy_domain_{th_id}"),
                InlineKeyboardButton("🧠 اصلاح رویکردها", callback_data=f"editth_field_approach_{th_id}"),
            ],
            [InlineKeyboardButton("📋 اصلاح متن معرفی و سوابق", callback_data=f"editth_field_bio_{th_id}")],
        ]
        if update.effective_user.id == ADMIN_ID:
            buttons.append([InlineKeyboardButton("🗑 حذف این پروفایل (تکراری)", callback_data=f"editth_delask_{th_id}")])

        await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons))

    elif action == "delask":
        if update.effective_user.id != ADMIN_ID:
            return
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ بله، حذف شود", callback_data=f"editth_delconfirm_{th_id}"),
                InlineKeyboardButton("❌ انصراف", callback_data=f"editth_menu_{th_id}"),
            ]
        ])
        await query.edit_message_text(
            f"⚠️ آیا مطمئن هستید که می‌خواهید پروفایل <b>{esc(row[0])}</b> (کد #{th_id}) را به طور کامل حذف کنید؟\n"
            "<i>این عمل قابل بازگشت نیست.</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )

    elif action == "addloc":
        context.user_data["editing_th_id"] = th_id
        context.user_data["editing_th_field"] = "extra_locations"
        await query.message.reply_text(
            "➕ لطفاً اطلاعات <b>کلینیک یا مطب دوم</b> را در یک پیام بنویسید\n"
            "✍️ مثال: <i>کلینیک آذر - بلوار ملک‌آباد، فرهاد - 05137615544</i>",
            parse_mode=ParseMode.HTML,
        )

    elif action == "field":
        col_name = "_".join(parts[2:-1])
        context.user_data["editing_th_id"] = th_id
        context.user_data["editing_th_field"] = col_name
        labels = {
            "full_name": "نام و نام خانوادگی جدید (برای رفع غلط املایی)",
            "license_number": "شماره نظام روانشناسی جدید",
            "clinic_address": "آدرس جدید کلینیک اصلی",
            "clinic_phone": "شماره تماس جدید کلینیک اصلی",
            "therapy_domain": "حوزه‌های تخصصی جدید (با ویرگول جدا کنید، مثلاً: فردی بزرگسال، زوج‌درمانی)",
            "approach": "رویکردهای درمانی جدید (با ویرگول جدا کنید، مثلاً: انسان‌گرا، وجودی)",
            "bio": "متن جدید معرفی و سوابق",
        }
        await query.message.reply_text(
            f"✍️ لطفاً <b>{labels.get(col_name, col_name)}</b> را ارسال کنید:",
            parse_mode=ParseMode.HTML,
        )

async def save_edited_therapist_field(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    th_id = context.user_data.get("editing_th_id")
    field = context.user_data.get("editing_th_field")
    if not th_id or not field:
        return

    new_val = (update.message.text or "").strip()
    if not new_val or new_val in (BACK_BTN, PREV_BTN):
        context.user_data.pop("editing_th_id", None)
        context.user_data.pop("editing_th_field", None)
        return

    try:
        async with get_db() as client:
            if field == "extra_locations":
                rs = await client.execute("SELECT extra_locations FROM therapists WHERE id = ?", [th_id])
                old_extra = rs.rows[0][0] if (rs.rows and rs.rows[0][0]) else ""
                combined = f"{old_extra}\n• {new_val}".strip() if old_extra else f"• {new_val}"
                await client.execute("UPDATE therapists SET extra_locations = ? WHERE id = ?", [combined, th_id])
            else:
                await client.execute(f"UPDATE therapists SET {field} = ? WHERE id = ?", [new_val, th_id])

        await update.message.reply_text(
            "✅ تغییرات با موفقیت روی پروفایل ذخیره شد و بلافاصله در جستجوهای مراجعان به‌روزرسانی می‌شود.",
            reply_markup=get_start_keyboard(update.effective_user.id),
        )
    except Exception as e:
        logger.error(f"Error saving edited therapist field: {e}")
        await update.message.reply_text("⚠️ خطایی در ذخیره‌سازی تغییرات رخ داد.")

    context.user_data.pop("editing_th_id", None)
    context.user_data.pop("editing_th_field", None)

# ---------------------------------------------------------
# ۹. فرآیند جستجوی خلوت (جلوگیری از تکرار درمانگر + نمایش مکان‌های دوم)
# ---------------------------------------------------------
async def start_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "🔍 روش جستجوی خود را انتخاب کنید:",
        reply_markup=SEARCH_TYPE_KEYBOARD,
    )
    return SEARCH_TYPE

async def select_search_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    choice = update.message.text.strip()
    if "بازگشت به منوی اصلی" in choice:
        return await start(update, context)

    if choice == "📋 آخرین تجربه‌ها و درمانگران":
        return await show_search_results(update, context, column=None, query_str=None)

    context.user_data["search_mode"] = choice

    if choice == "👤 جستجو با نام درمانگر":
        await update.message.reply_text(
            "👤 نام یا نام خانوادگی درمانگر مورد نظر را بنویسید:",
            reply_markup=ReplyKeyboardMarkup([[BACK_BTN]], resize_keyboard=True),
        )
    elif choice == "🏥 جستجو با کلینیک":
        kb = await build_clinics_keyboard(include_add_new=False, include_prev=False)
        await update.message.reply_text("🏥 کلینیک مورد نظر را انتخاب کنید:", reply_markup=kb)
    elif choice == "🎯 جستجو با حوزه درمان":
        await update.message.reply_text("🎯 حوزه درمان مورد نظر را انتخاب کنید:", reply_markup=DOMAIN_KEYBOARD)
    elif choice == "🧠 جستجو با رویکرد":
        kb = await build_search_approach_keyboard()
        await update.message.reply_text("🧠 رویکرد درمانی مورد نظر را انتخاب کنید:", reply_markup=kb)
    elif choice == "📍 جستجو با محله":
        await update.message.reply_text("📍 محله مورد نظر را انتخاب کنید:", reply_markup=NEIGHBORHOOD_KEYBOARD)
    else:
        return await show_search_results(update, context, column="all", query_str=choice)

    return SEARCH_QUERY

async def perform_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    if "بازگشت به منوی اصلی" in text:
        return await start(update, context)
    if text == PREV_BTN:
        return await start_search(update, context)

    mode = context.user_data.get("search_mode", "")
    col_map = {
        "👤 جستجو با نام درمانگر": "therapist_name",
        "🏥 جستجو با کلینیک": "clinic_name",
        "🎯 جستجو با حوزه درمان": "therapy_domain",
        "🧠 جستجو با رویکرد": "approach",
        "📍 جستجو با محله": "neighborhood",
    }
    column = col_map.get(mode, "all")
    return await show_search_results(update, context, column=column, query_str=text)

async def show_search_results(
    update: Update, context: ContextTypes.DEFAULT_TYPE, column: str | None, query_str: str | None
) -> int:
    try:
        async with get_db() as client:
            if not query_str:
                exp_rs = await client.execute(
                    "SELECT id, therapist_name, experience_text, voice_file_id FROM experiences WHERE status = 'approved' ORDER BY id DESC LIMIT 5"
                )
                th_rs = await client.execute(
                    "SELECT id, full_name, bio, license_number FROM therapists WHERE status = 'approved' ORDER BY id DESC LIMIT 10"
                )
            elif column and column != "all":
                q = f"%{query_str}%"
                th_col = "full_name" if column == "therapist_name" else column
                exp_rs = await client.execute(
                    f"SELECT id, therapist_name, experience_text, voice_file_id FROM experiences WHERE status = 'approved' AND {column} LIKE ? ORDER BY id DESC LIMIT 5",
                    [q],
                )
                if th_col == "clinic_name":
                    th_rs = await client.execute(
                        "SELECT id, full_name, bio, license_number FROM therapists WHERE status = 'approved' AND (clinic_name LIKE ? OR extra_locations LIKE ?) ORDER BY id DESC LIMIT 10",
                        [q, q],
                    )
                else:
                    th_rs = await client.execute(
                        f"SELECT id, full_name, bio, license_number FROM therapists WHERE status = 'approved' AND {th_col} LIKE ? ORDER BY id DESC LIMIT 10",
                        [q],
                    )
            else:
                q = f"%{query_str}%"
                exp_rs = await client.execute(
                    """SELECT id, therapist_name, experience_text, voice_file_id FROM experiences
                       WHERE status = 'approved' AND (therapist_name LIKE ? OR clinic_name LIKE ? OR neighborhood LIKE ? OR therapy_domain LIKE ? OR approach LIKE ?)
                       ORDER BY id DESC LIMIT 5""",
                    [q, q, q, q, q],
                )
                th_rs = await client.execute(
                    """SELECT id, full_name, bio, license_number FROM therapists
                       WHERE status = 'approved' AND (full_name LIKE ? OR clinic_name LIKE ? OR extra_locations LIKE ? OR neighborhood LIKE ? OR therapy_domain LIKE ? OR approach LIKE ?)
                       ORDER BY id DESC LIMIT 10""",
                    [q, q, q, q, q, q],
                )

            exp_rows = exp_rs.rows
            # حذف نمایش تکراری بر اساس نام یا کد نظام
            seen_keys = set()
            th_rows = []
            for r in th_rs.rows:
                key = (r[3] or "").strip() or (r[1] or "").strip()
                if key not in seen_keys:
                    seen_keys.add(key)
                    th_rows.append(r)

        if not exp_rows and not th_rows:
            await update.message.reply_text(
                "😔 هنوز موردی مطابق با جستجوی شما ثبت نشده است.\n"
                f"می‌توانید گزینه دیگری را امتحان کنید یا برای راهنمایی مستقیم به {SUPPORT_ID} پیام دهید.",
                reply_markup=CLIENT_MENU_KEYBOARD,
            )
            return ConversationHandler.END

        await update.message.reply_text(
            "🔎 <b>نتایج یافت‌شده</b> (برای دیدن کلینیک، آدرس، تلفن و رویکرد هر مورد، روی دکمه زیر آن بزنید):",
            parse_mode=ParseMode.HTML,
            reply_markup=CLIENT_MENU_KEYBOARD,
        )

        for th_id, th_name, th_bio, _ in th_rows:
            card_text = (
                f"🩺 <b>درمانگر:</b> {esc(th_name)} <i>(پروفایل تاییدشده)</i>\n"
                f"📋 <b>معرفی:</b> {esc(th_bio)}"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 مشاهده جزئیات کامل (کلینیک‌ها، آدرس، تلفن، رویکرد)", callback_data=f"detail_th_{th_id}")]
            ])
            await update.message.reply_text(card_text, parse_mode=ParseMode.HTML, reply_markup=kb)

        for exp_id, t_name, exp_text, voice_id in exp_rows:
            card_text = (
                f"👤 <b>درمانگر:</b> {esc(t_name)}\n"
                f"💬 <b>تجربه مراجع:</b> {esc(exp_text)}"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 مشاهده جزئیات کامل (کلینیک، آدرس، تلفن، رویکرد)", callback_data=f"detail_exp_{exp_id}")]
            ])
            if voice_id:
                await update.message.reply_voice(
                    voice=voice_id,
                    caption=card_text[:1024],
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
            else:
                await update.message.reply_text(card_text, parse_mode=ParseMode.HTML, reply_markup=kb)

    except Exception as e:
        logger.error(f"Search error: {e}")
        await update.message.reply_text(
            f"⚠️ خطایی در جستجو رخ داد. لطفاً دوباره تلاش کنید یا به {SUPPORT_ID} پیام دهید.",
            reply_markup=CLIENT_MENU_KEYBOARD,
        )

    return ConversationHandler.END

async def handle_detail_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    parts = query.data.split("_")
    item_type = parts[1]
    item_id = parts[2]

    try:
        async with get_db() as client:
            if item_type == "exp":
                rs = await client.execute(
                    """
                    SELECT e.therapist_name, e.clinic_name,
                           COALESCE(NULLIF(e.clinic_address, 'ثبت نشده'), c.address, 'ثبت نشده'),
                           COALESCE(NULLIF(e.clinic_phone, 'ثبت نشده'), c.phone, 'ثبت نشده'),
                           e.neighborhood, e.therapy_domain, e.approach, e.experience_text
                    FROM experiences e
                    LEFT JOIN clinics c ON e.clinic_name = c.name
                    WHERE e.id = ?
                    """,
                    [item_id],
                )
                if not rs.rows:
                    return
                r = rs.rows[0]
                full_text = (
                    f"👤 <b>درمانگر:</b> {esc(r[0])}\n"
                    f"🏥 <b>کلینیک:</b> {esc(r[1])} (📍 {esc(r[4])})\n"
                    f"🗺 <b>آدرس:</b> {esc(r[2])}\n"
                    f"☎️ <b>شماره تماس:</b> <code>{esc(r[3])}</code>\n"
                    f"🎯 <b>حوزه‌ها:</b> {esc(r[5])}\n"
                    f"🧠 <b>رویکردها:</b> {esc(r[6])}\n"
                    f"💬 <b>تجربه مراجع:</b> {esc(r[7])}"
                )
            else:
                rs = await client.execute(
                    """
                    SELECT t.full_name, t.license_number, t.clinic_name,
                           COALESCE(NULLIF(t.clinic_address, 'ثبت نشده'), c.address, 'ثبت نشده'),
                           COALESCE(NULLIF(t.clinic_phone, 'ثبت نشده'), c.phone, 'ثبت نشده'),
                           t.neighborhood, t.therapy_domain, t.approach, t.bio, t.extra_locations
                    FROM therapists t
                    LEFT JOIN clinics c ON t.clinic_name = c.name
                    WHERE t.id = ?
                    """,
                    [item_id],
                )
                if not rs.rows:
                    return
                r = rs.rows[0]
                extra_block = f"\n➕ <b>سایر محل‌های فعالیت:</b>\n{esc(r[9])}" if r[9] else ""
                full_text = (
                    f"🩺 <b>درمانگر:</b> {esc(r[0])} (کد نظام: <code>{esc(r[1])}</code>)\n"
                    f"🏥 <b>کلینیک اصلی:</b> {esc(r[2])} (📍 {esc(r[5])})\n"
                    f"🗺 <b>آدرس:</b> {esc(r[3])}\n"
                    f"☎️ <b>شماره تماس:</b> <code>{esc(r[4])}</code>{extra_block}\n"
                    f"🎯 <b>حوزه‌های تخصصی:</b> {esc(r[6])}\n"
                    f"🧠 <b>رویکردها:</b> {esc(r[7])}\n"
                    f"📋 <b>معرفی و سوابق:</b> {esc(r[8])}"
                )

        if query.message.voice:
            await query.edit_message_caption(caption=full_text[:1024], parse_mode=ParseMode.HTML)
        else:
            await query.edit_message_text(text=full_text, parse_mode=ParseMode.HTML)
    except Exception as e:
        logger.error(f"Error expanding details: {e}")

# ---------------------------------------------------------
# ۱۰. پیگیری خودکار ناشناس توسط ربات + گزارش آمار ریزش برای مدیر
# ---------------------------------------------------------
async def auto_followup_worker(bot):
    await asyncio.sleep(30)
    while True:
        try:
            now_ts = int(datetime.now(timezone.utc).timestamp())
            one_hour_ago = now_ts - 3600
            async with get_db() as client:
                rs = await client.execute(
                    """
                    SELECT user_id, role, last_step FROM user_journey
                    WHERE status = 'in_progress' AND followup_sent = 0 AND updated_at <= ?
                    """,
                    [one_hour_ago],
                )
                stale_users = rs.rows

            for u_id, role, last_step in stale_users:
                followup_text = f"""سلام 🌱
دیدیم فرآیند ثبت اطلاعات شما در سروش در مرحله «{last_step}» نیمه‌کاره ماند.

اگر در این مرحله گیر کردید یا سؤالی داشتید، می‌توانید مستقیم به آیدی {SUPPORT_ID} پیام دهید تا مشکل شما حل شود، یا علتش را از دکمه‌های زیر انتخاب کنید (کاملاً ناشناس) 💚:"""
                kb = InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton("📍 اطلاعات کلینیک/تلفن را نداشتم", callback_data="drop_no_clinic_info")],
                        [InlineKeyboardButton("⏳ مراحل کمی طولانی بود", callback_data="drop_too_long")],
                        [InlineKeyboardButton("👀 فقط در حال تست ربات بودم", callback_data="drop_just_testing")],
                        [InlineKeyboardButton("⚠️ مشکل فنی پیش آمد", callback_data="drop_tech_issue")],
                    ]
                )
                try:
                    await bot.send_message(chat_id=u_id, text=followup_text, reply_markup=kb)
                except Exception as send_err:
                    logger.info(f"Could not send followup to user: {send_err}")

                async with get_db() as client:
                    await client.execute(
                        "UPDATE user_journey SET followup_sent = 1 WHERE user_id = ?",
                        [u_id],
                    )
        except Exception as e:
            logger.error(f"Auto followup worker error: {e}")

        await asyncio.sleep(900)

async def handle_drop_feedback_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer("سپاس از بازخورد شما 🌱")

    reason_map = {
        "drop_no_clinic_info": "اطلاعات کلینیک/تلفن را نداشتم",
        "drop_too_long": "مراحل کمی طولانی بود",
        "drop_just_testing": "فقط در حال تست ربات بودم",
        "drop_tech_issue": "مشکل فنی پیش آمد",
    }
    reason_text = reason_map.get(query.data, "نامشخص")
    user_id = query.from_user.id

    try:
        async with get_db() as client:
            await client.execute(
                "UPDATE user_journey SET drop_reason = ? WHERE user_id = ?",
                [reason_text, user_id],
            )
    except Exception as e:
        logger.error(f"Error saving drop feedback: {e}")

    await query.edit_message_text(
        f"✅ بازخورد شما («{reason_text}») به صورت ناشناس ثبت شد.\n"
        f"اگر می‌خواهید همین الان مشکل شما برطرف شود، مستقیماً به {SUPPORT_ID} پیام دهید یا با زدن /start دوباره ادامه دهید 💚"
    )

async def show_funnel_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != ADMIN_ID:
        return

    try:
        async with get_db() as client:
            total_rs = await client.execute("SELECT COUNT(*) FROM user_journey")
            total_started = total_rs.rows[0][0] if total_rs.rows else 0

            comp_rs = await client.execute("SELECT COUNT(*) FROM user_journey WHERE status = 'completed'")
            total_completed = comp_rs.rows[0][0] if comp_rs.rows else 0

            steps_rs = await client.execute(
                """
                SELECT last_step, COUNT(*) FROM user_journey
                WHERE status = 'in_progress'
                GROUP BY last_step ORDER BY COUNT(*) DESC
                """
            )
            reasons_rs = await client.execute(
                """
                SELECT drop_reason, COUNT(*) FROM user_journey
                WHERE drop_reason IS NOT NULL
                GROUP BY drop_reason ORDER BY COUNT(*) DESC
                """
            )

        incomplete = total_started - total_completed
        lines = [
            "📈 <b>آمار مسیر کاربران و ریزش مراحل (ناشناس)</b>\n",
            f"👥 <b>کل شروع‌کنندگان فرآیند ثبت:</b> {total_started} نفر",
            f"✅ <b>تکمیل‌شده تا انتها:</b> {total_completed} نفر",
            f"⏸ <b>نیمه‌کاره رهاشده:</b> {incomplete} نفر\n",
            "📍 <b>توقف کاربران بر اساس مرحله:</b>",
        ]
        if steps_rs.rows:
            for step_name, cnt in steps_rs.rows:
                lines.append(f"• {esc(step_name)}: <b>{cnt} نفر</b>")
        else:
            lines.append("• موردی ثبت نشده است.")

        lines.append("\n💬 <b>علت‌های اعلام‌شده توسط کاربران:</b>")
        if reasons_rs.rows:
            for r_name, cnt in reasons_rs.rows:
                lines.append(f"• {esc(r_name)}: <b>{cnt} نفر</b>")
        else:
            lines.append("• هنوز بازخوردی ثبت نشده است.")

        await update.message.reply_text(
            "\n".join(lines),
            parse_mode=ParseMode.HTML,
            reply_markup=ADMIN_START_KEYBOARD,
        )
    except Exception as e:
        logger.error(f"Error fetching funnel stats: {e}")
        await update.message.reply_text("⚠️ خطا در دریافت آمار ریزش.")

# ---------------------------------------------------------
# ۱۱. پنل مدیریت، تایید تجربه‌ها و درمانگران + فایل پشتیبان (Backup)
# ---------------------------------------------------------
async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != ADMIN_ID:
        return

    async with get_db() as client:
        exp_rs = await client.execute(
            """
            SELECT id, therapist_name, clinic_name, clinic_address, clinic_phone,
                   neighborhood, therapy_domain, approach, experience_text, voice_file_id
            FROM experiences WHERE status = 'pending'
            """
        )
        pending_exps = exp_rs.rows

        th_rs = await client.execute(
            """
            SELECT id, full_name, license_number, clinic_name, clinic_address, clinic_phone,
                   neighborhood, therapy_domain, approach, bio
            FROM therapists WHERE status = 'pending'
            """
        )
        pending_ths = th_rs.rows

    if not pending_exps and not pending_ths:
        await update.message.reply_text(
            "🎉 هیچ تجربه یا پروفایل درمانگری در صف انتظار نیست!",
            reply_markup=ADMIN_START_KEYBOARD,
        )
        return

    for item in pending_exps:
        msg = f"""⏳ <b>تجربه مراجع در انتظار تایید (کد #{item[0]})</b>

👤 درمانگر: {esc(item[1])}
🏥 کلینیک: {esc(item[2])}
🗺 آدرس: {esc(item[3])} | ☎️ تلفن: {esc(item[4])}
📍 محله: {esc(item[5])}
🎯 حوزه‌ها: {esc(item[6])}
🧠 رویکردها: {esc(item[7])}
📝 متن: {esc(item[8])}"""
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ تایید و انتشار", callback_data=f"exp_approve_{item[0]}"),
                InlineKeyboardButton("❌ رد کردن", callback_data=f"exp_reject_{item[0]}"),
            ]
        ])
        if item[9]:
            await update.message.reply_voice(voice=item[9], caption=msg[:1024], parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await update.message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=kb)

    for th in pending_ths:
        msg = f"""⏳ <b>پروفایل درمانگر در انتظار تایید (کد #{th[0]})</b>

🩺 درمانگر: {esc(th[1])} (کد نظام: <code>{esc(th[2])}</code>)
🏥 کلینیک: {esc(th[3])}
🗺 آدرس: {esc(th[4])} | ☎️ تلفن: {esc(th[5])}
📍 محله: {esc(th[6])}
🎯 حوزه‌ها: {esc(th[7])}
🧠 رویکردها: {esc(th[8])}
📋 سوابق: {esc(th[9])}"""
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ تایید پروفایل درمانگر", callback_data=f"th_approve_{th[0]}"),
                InlineKeyboardButton("❌ رد کردن", callback_data=f"th_reject_{th[0]}"),
            ]
        ])
        await update.message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=kb)

async def handle_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    if update.effective_user.id != ADMIN_ID:
        return

    kind, action, item_id = query.data.split("_")
    current_html = query.message.caption_html or query.message.text_html or esc(query.message.caption or query.message.text or "")

    async with get_db() as client:
        if kind == "exp":
            if action == "approve":
                rs = await client.execute("SELECT clinic_name FROM experiences WHERE id = ?", [item_id])
                if rs.rows and rs.rows[0][0]:
                    await client.execute("UPDATE clinics SET status = 'approved' WHERE name = ?", [rs.rows[0][0]])
                await client.execute("UPDATE experiences SET status = 'approved' WHERE id = ?", [item_id])
                out = f"{current_html}\n\n✅ <b>تجربه تایید و منتشر شد.</b>"
            else:
                await client.execute("UPDATE experiences SET status = 'rejected' WHERE id = ?", [item_id])
                out = f"{current_html}\n\n❌ <b>تجربه رد شد.</b>"
        else:
            if action == "approve":
                rs = await client.execute("SELECT clinic_name FROM therapists WHERE id = ?", [item_id])
                if rs.rows and rs.rows[0][0]:
                    await client.execute("UPDATE clinics SET status = 'approved' WHERE name = ?", [rs.rows[0][0]])
                await client.execute("UPDATE therapists SET status = 'approved' WHERE id = ?", [item_id])
                out = f"{current_html}\n\n✅ <b>پروفایل درمانگر تایید و منتشر شد.</b>"
            else:
                await client.execute("UPDATE therapists SET status = 'rejected' WHERE id = ?", [item_id])
                out = f"{current_html}\n\n❌ <b>پروفایل درمانگر رد شد.</b>"

    if query.message.voice:
        await query.edit_message_caption(caption=out[:1024], parse_mode=ParseMode.HTML)
    else:
        await query.edit_message_text(text=out, parse_mode=ParseMode.HTML)

async def export_backup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != ADMIN_ID:
        return

    try:
        async with get_db() as client:
            exp_rs = await client.execute("SELECT * FROM experiences ORDER BY id ASC")
            th_rs = await client.execute("SELECT * FROM therapists ORDER BY id ASC")
            clinics_rs = await client.execute("SELECT * FROM clinics ORDER BY id ASC")
            app_rs = await client.execute("SELECT * FROM approaches ORDER BY id ASC")

        backup_data = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "experiences": [list(r) for r in exp_rs.rows],
            "therapists": [list(r) for r in th_rs.rows],
            "clinics": [list(r) for r in clinics_rs.rows],
            "approaches": [list(r) for r in app_rs.rows],
        }

        json_bytes = json.dumps(backup_data, ensure_ascii=False, indent=2).encode("utf-8")
        bio = io.BytesIO(json_bytes)
        bio.name = f"soroush_full_backup_{datetime.now().strftime('%Y%m%d_%H%M')}.json"

        await update.message.reply_document(
            document=bio,
            caption=f"📦 فایل پشتیبان کامل سروش\n✅ تجربه‌ها: {len(exp_rs.rows)} | درمانگران: {len(th_rs.rows)} | کلینیک‌ها: {len(clinics_rs.rows)}",
            reply_markup=ADMIN_START_KEYBOARD,
        )
    except Exception as e:
        logger.error(f"Backup export error: {e}")
        await update.message.reply_text("⚠️ خطا در تهیه فایل پشتیبان.")

# ---------------------------------------------------------
# ۱۲. اجرای هم‌زمان وب‌سرور، Webhook تلگرام و تسک پیگیری خودکار
# ---------------------------------------------------------
async def health_check(request):
    return web.Response(text="Soroush Bot is running!", status=200)

async def run_bot_and_server() -> None:
    logger.info("Starting Soroush Bot initialization...")
    await init_db()

    if not BOT_TOKEN:
        logger.error("BOT_TOKEN environment variable is missing!")
        return

    application = Application.builder().token(BOT_TOKEN).build()

    conv_handler = ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("ثبت تجربه"), start_exp_submit),
            MessageHandler(filters.Regex("ثبت اطلاعات و پروفایل درمانگر"), start_therapist_reg),
            MessageHandler(filters.Regex("جستجوی درمانگر"), start_search),
            MessageHandler(filters.Regex("راهنمای انتخاب آگاهانه درمانگر|راهنمای سروش"), open_guide_menu),
        ],
        states={
            EXP_THERAPIST_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, exp_get_therapist)],
            EXP_CLINIC_SELECT: [MessageHandler(filters.TEXT & ~filters.COMMAND, exp_select_clinic)],
            EXP_NEW_CLINIC_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, exp_new_clinic_name)],
            EXP_NEW_CLINIC_ADDR: [MessageHandler(filters.TEXT & ~filters.COMMAND, exp_new_clinic_addr)],
            EXP_NEW_CLINIC_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, exp_new_clinic_phone)],
            EXP_CONFIRM_CLINIC: [MessageHandler(filters.TEXT & ~filters.COMMAND, exp_confirm_clinic)],
            EXP_NEIGHBORHOOD: [MessageHandler(filters.TEXT & ~filters.COMMAND, exp_get_neighborhood)],
            EXP_DOMAIN: [CallbackQueryHandler(exp_domain_callback, pattern="^expdom_")],
            EXP_APPROACH: [CallbackQueryHandler(exp_approach_callback, pattern="^expapp_")],
            EXP_NEW_APPROACH: [MessageHandler(filters.TEXT & ~filters.COMMAND, exp_add_new_approach_text)],
            EXP_CONTENT: [MessageHandler((filters.TEXT | filters.VOICE) & ~filters.COMMAND, exp_save_content)],
            SEARCH_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_search_type)],
            SEARCH_QUERY: [MessageHandler(filters.TEXT & ~filters.COMMAND, perform_search)],
            TH_FULL_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_get_name)],
            TH_LICENSE: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_get_license)],
            TH_CLINIC_SELECT: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_select_clinic)],
            TH_NEW_CLINIC_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_new_clinic_name)],
            TH_NEW_CLINIC_ADDR: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_new_clinic_addr)],
            TH_NEW_CLINIC_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_new_clinic_phone)],
            TH_CONFIRM_CLINIC: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_confirm_clinic)],
            TH_NEIGHBORHOOD: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_get_neighborhood)],
            TH_DOMAIN: [CallbackQueryHandler(th_domain_callback, pattern="^thdom_")],
            TH_APPROACH: [CallbackQueryHandler(th_approach_callback, pattern="^thapp_")],
            TH_NEW_APPROACH: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_add_new_approach_text)],
            TH_BIO: [MessageHandler(filters.TEXT & ~filters.COMMAND, th_save_profile)],
            GUIDE_MENU: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_guide_topic)],
        },
        fallbacks=[
            CommandHandler("start", start),
            MessageHandler(filters.Regex("بازگشت به منوی اصلی"), start),
        ],
        allow_reentry=True,
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", open_guide_menu))
    application.add_handler(MessageHandler(filters.Regex("من مراجع هستم"), enter_client_mode))
    application.add_handler(MessageHandler(filters.Regex("من درمانگر هستم"), enter_therapist_mode))
    application.add_handler(MessageHandler(filters.Regex("بازگشت به منوی اصلی"), start))
    application.add_handler(MessageHandler(filters.Regex("پنل مدیریت و تاییدها"), admin_panel))
    application.add_handler(MessageHandler(filters.Regex("ویرایش درمانگران"), admin_list_therapists_for_edit))
    application.add_handler(MessageHandler(filters.Regex("آمار ریزش و بازخوردها"), show_funnel_stats))
    application.add_handler(MessageHandler(filters.Regex("دریافت فایل پشتیبان"), export_backup))
    application.add_handler(CallbackQueryHandler(handle_detail_callback, pattern="^detail_"))
    application.add_handler(CallbackQueryHandler(handle_drop_feedback_callback, pattern="^drop_"))
    application.add_handler(CallbackQueryHandler(handle_edit_therapist_callback, pattern="^editth_"))
    application.add_handler(CallbackQueryHandler(handle_admin_callback, pattern="^(exp|th)_(approve|reject)_"))
    application.add_handler(conv_handler)
    application.add_handler(
        MessageHandler(
            filters.Regex("اخلاق حرفه‌ای|چک‌لیست انتخاب|رویکردهای درمانی|نحوه کار با ربات"),
            handle_guide_topic,
        )
    )
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, save_edited_therapist_field), group=1)

    webhook_path = f"/{BOT_TOKEN}"
    webhook_url = f"{RENDER_EXTERNAL_URL.rstrip('/')}{webhook_path}"

    async def telegram_webhook(request):
        try:
            data = await request.json()
            update = Update.de_json(data, application.bot)
            await application.process_update(update)
        except Exception as e:
            logger.error(f"Webhook update error: {e}")
        return web.Response(text="OK", status=200)

    app = web.Application()
    app.router.add_get("/", health_check)
    app.router.add_post(webhook_path, telegram_webhook)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info(f"Web server started on port {PORT}.")

    try:
        await application.initialize()
        await application.start()
        await application.bot.set_webhook(url=webhook_url)
        asyncio.create_task(auto_followup_worker(application.bot))
        logger.info("Telegram Webhook set and auto-followup worker started successfully!")
    except Exception as e:
        logger.exception(f"Telegram startup warning: {e}")

    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(run_bot_and_server())
