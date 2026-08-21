# -*- coding: utf-8 -*-
"""
Menu Builder Pro — Do'kon, Referal, Promokod va Admin Panelli Telegram Bot
Kutubxona: aiogram 3.x
Baza: SQLite (data.db)

O'rnatish:
    pip install aiogram==3.13.1

Ishga tushirish:
    1. Pastdagi BOT_TOKEN o'zgaruvchisiga @BotFather'dan olingan tokenni qo'ying
    2. ADMIN_IDS ro'yxatiga o'z Telegram ID'ingizni tekshirib qo'ying (6986382204 allaqachon qo'shilgan)
    3. python bot.py
"""

import asyncio
import logging
import sqlite3
from contextlib import closing

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Message, TelegramObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

# ============================================================
#                       SOZLAMALAR
# ============================================================

BOT_TOKEN = "8999495279:AAHT5tmXrOPKlEYGHinRzjhDRere1ltj7zc"  # <-- @BotFather tokeningiz

ADMIN_IDS = {6986382204}  # <-- Admin(lar) Telegram ID raqami(lari)

REFERRAL_BONUS = 1000  # Har bir taklif qilingan do'st uchun beriladigan bonus (so'm)
DB_PATH = "data.db"

# Majburiy obuna kanali — ushbu qiymat faqat BOTNI BIRINCHI MARTA ishga tushirganda
# bazaga "boshlang'ich qiymat" sifatida yoziladi. Keyinchalik uni kod orqali emas,
# botning "👑 Admin panel -> 📢 Majburiy obuna" bo'limidan o'zgartirish tavsiya etiladi.
DEFAULT_CHANNEL_USERNAME = "@slaryyy_pm"
DEFAULT_CHANNEL_TITLE = "📢 Kanalimiz"

CATEGORIES = {
    "account": "🎮 PUBG Akkauntlar",
    "chest": "🎁 PUBG Sandiq / Chust",
    "other": "🛍 Boshqa mahsulotlar",
}

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

router = Router()

# ============================================================
#                       BAZA (SQLite)
# ============================================================


def db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with closing(db_connect()) as conn, conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                balance INTEGER NOT NULL DEFAULT 0,
                referrer_id INTEGER,
                referral_count INTEGER NOT NULL DEFAULT 0,
                joined_at TEXT DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                price INTEGER NOT NULL,
                delivery_content TEXT NOT NULL,
                is_sold INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS purchases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                product_name TEXT NOT NULL,
                price INTEGER NOT NULL,
                purchased_at TEXT DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS promo_codes (
                code TEXT PRIMARY KEY,
                amount INTEGER NOT NULL,
                max_uses INTEGER NOT NULL,
                used_count INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS promo_redemptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                redeemed_at TEXT DEFAULT (datetime('now')),
                UNIQUE(code, user_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )

    # Boshlang'ich majburiy obuna kanalini faqat birinchi marta (agar hali sozlanmagan bo'lsa) yozamiz
    if get_setting("required_channel_username") is None and DEFAULT_CHANNEL_USERNAME:
        set_setting("required_channel_username", DEFAULT_CHANNEL_USERNAME)
        set_setting("required_channel_title", DEFAULT_CHANNEL_TITLE)


# ---------- Settings (majburiy obuna va h.k.) ----------


def get_setting(key: str) -> str | None:
    with closing(db_connect()) as conn:
        cur = conn.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cur.fetchone()
        return row["value"] if row else None


def set_setting(key: str, value: str):
    with closing(db_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def delete_setting(key: str):
    with closing(db_connect()) as conn, conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))


def get_required_channel():
    """Joriy majburiy obuna kanalini qaytaradi: {'username': '@x', 'title': '...'} yoki None."""
    username = get_setting("required_channel_username")
    if not username:
        return None
    title = get_setting("required_channel_title") or "📢 Kanalimiz"
    return {"username": username, "title": title}


# ---------- Users ----------


def get_user(user_id: int):
    with closing(db_connect()) as conn:
        cur = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        return cur.fetchone()


def create_user_if_missing(user_id: int, username: str, full_name: str, referrer_id: int | None):
    existing = get_user(user_id)
    if existing:
        return existing, False

    with closing(db_connect()) as conn, conn:
        valid_referrer = None
        if referrer_id and referrer_id != user_id and get_user(referrer_id):
            valid_referrer = referrer_id

        conn.execute(
            "INSERT INTO users (user_id, username, full_name, balance, referrer_id) VALUES (?, ?, ?, 0, ?)",
            (user_id, username, full_name, valid_referrer),
        )

        if valid_referrer:
            conn.execute(
                "UPDATE users SET balance = balance + ?, referral_count = referral_count + 1 WHERE user_id = ?",
                (REFERRAL_BONUS, valid_referrer),
            )

    return get_user(user_id), True


def update_balance(user_id: int, delta: int):
    with closing(db_connect()) as conn, conn:
        conn.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (delta, user_id))
    return get_user(user_id)


def set_balance(user_id: int, amount: int):
    with closing(db_connect()) as conn, conn:
        conn.execute("UPDATE users SET balance = ? WHERE user_id = ?", (amount, user_id))
    return get_user(user_id)


def delete_user(user_id: int) -> bool:
    with closing(db_connect()) as conn, conn:
        cur = conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        return cur.rowcount > 0


def all_user_ids() -> list[int]:
    with closing(db_connect()) as conn:
        cur = conn.execute("SELECT user_id FROM users")
        return [row["user_id"] for row in cur.fetchall()]


def stats():
    with closing(db_connect()) as conn:
        total_users = conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
        total_balance = conn.execute("SELECT COALESCE(SUM(balance),0) s FROM users").fetchone()["s"]
        total_referrals = conn.execute("SELECT COALESCE(SUM(referral_count),0) s FROM users").fetchone()["s"]
        total_sales = conn.execute("SELECT COUNT(*) c FROM purchases").fetchone()["c"]
        total_revenue = conn.execute("SELECT COALESCE(SUM(price),0) s FROM purchases").fetchone()["s"]
        return total_users, total_balance, total_referrals, total_sales, total_revenue


# ---------- Products ----------


def add_product(category: str, name: str, description: str, price: int, delivery_content: str) -> int:
    with closing(db_connect()) as conn, conn:
        cur = conn.execute(
            "INSERT INTO products (category, name, description, price, delivery_content) VALUES (?, ?, ?, ?, ?)",
            (category, name, description, price, delivery_content),
        )
        return cur.lastrowid


def get_product(product_id: int):
    with closing(db_connect()) as conn:
        cur = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,))
        return cur.fetchone()


def list_available_products(category: str | None = None):
    with closing(db_connect()) as conn:
        if category:
            cur = conn.execute(
                "SELECT * FROM products WHERE is_sold = 0 AND category = ? ORDER BY id DESC", (category,)
            )
        else:
            cur = conn.execute("SELECT * FROM products WHERE is_sold = 0 ORDER BY id DESC")
        return cur.fetchall()


def mark_product_sold(product_id: int):
    with closing(db_connect()) as conn, conn:
        conn.execute("UPDATE products SET is_sold = 1 WHERE id = ?", (product_id,))


def delete_product(product_id: int) -> bool:
    with closing(db_connect()) as conn, conn:
        cur = conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
        return cur.rowcount > 0


def record_purchase(user_id: int, product: sqlite3.Row):
    with closing(db_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO purchases (user_id, product_id, product_name, price) VALUES (?, ?, ?, ?)",
            (user_id, product["id"], product["name"], product["price"]),
        )


# ---------- Promo codes ----------


def create_promo(code: str, amount: int, max_uses: int) -> bool:
    with closing(db_connect()) as conn, conn:
        try:
            conn.execute(
                "INSERT INTO promo_codes (code, amount, max_uses) VALUES (?, ?, ?)",
                (code.upper(), amount, max_uses),
            )
            return True
        except sqlite3.IntegrityError:
            return False


def get_promo(code: str):
    with closing(db_connect()) as conn:
        cur = conn.execute("SELECT * FROM promo_codes WHERE code = ?", (code.upper(),))
        return cur.fetchone()


def delete_promo(code: str) -> bool:
    with closing(db_connect()) as conn, conn:
        cur = conn.execute("DELETE FROM promo_codes WHERE code = ?", (code.upper(),))
        return cur.rowcount > 0


def redeem_promo(code: str, user_id: int) -> tuple[bool, str]:
    promo = get_promo(code)
    if not promo or not promo["is_active"]:
        return False, "❗️ Bunday promokod topilmadi."
    if promo["used_count"] >= promo["max_uses"]:
        return False, "❗️ Bu promokodning limiti tugagan."

    with closing(db_connect()) as conn, conn:
        try:
            conn.execute(
                "INSERT INTO promo_redemptions (code, user_id) VALUES (?, ?)",
                (code.upper(), user_id),
            )
        except sqlite3.IntegrityError:
            return False, "❗️ Siz bu promokoddan allaqachon foydalangansiz."

        conn.execute(
            "UPDATE promo_codes SET used_count = used_count + 1 WHERE code = ?", (code.upper(),)
        )
        conn.execute(
            "UPDATE users SET balance = balance + ? WHERE user_id = ?", (promo["amount"], user_id)
        )

    return True, f"✅ Promokod muvaffaqiyatli qo'llandi! +{promo['amount']:,} so'm balansingizga qo'shildi."


init_db()

# ============================================================
#                    FSM HOLATLARI (STATES)
# ============================================================


class AdminStates(StatesGroup):
    waiting_add_amount_id = State()
    waiting_add_amount_value = State()
    waiting_sub_amount_id = State()
    waiting_sub_amount_value = State()
    waiting_delete_user_id = State()
    waiting_broadcast_text = State()

    waiting_product_name = State()
    waiting_product_price = State()
    waiting_product_description = State()
    waiting_product_delivery = State()
    waiting_delete_product_id = State()

    waiting_promo_code = State()
    waiting_promo_amount = State()
    waiting_promo_limit = State()
    waiting_delete_promo_code = State()

    waiting_channel_username = State()


class UserStates(StatesGroup):
    waiting_withdraw_amount = State()
    waiting_promo_redeem = State()


# ============================================================
#                    KLAVIATURALAR
# ============================================================


def main_menu_kb(user_id: int):
    b = InlineKeyboardBuilder()
    b.button(text="🛒 Do'kon", callback_data="shop_open")
    b.button(text="💰 Balansim", callback_data="my_balance")
    b.button(text="🆔 Mening ID'm", callback_data="my_id")
    b.button(text="👥 Referal tugma", callback_data="referral")
    b.button(text="💸 Pul yechish", callback_data="withdraw_start")
    b.button(text="🎟 Promokod", callback_data="promo_start")
    if user_id in ADMIN_IDS:
        b.button(text="👑 Admin panel", callback_data="admin_panel")
    b.adjust(1, 2, 2, 1, 1)
    return b.as_markup()


def admin_menu_kb():
    b = InlineKeyboardBuilder()
    b.button(text="📊 Statistika", callback_data="adm_stats")
    b.button(text="👤 Foydalanuvchini boshqarish", callback_data="adm_manage_user")
    b.button(text="➕ Pul qo'shish", callback_data="adm_add_money")
    b.button(text="➖ Pul ayirish", callback_data="adm_sub_money")
    b.button(text="🗑 Akkaunt o'chirish", callback_data="adm_delete_user")
    b.button(text="➕ Mahsulot qo'shish", callback_data="adm_add_product")
    b.button(text="🗑 Mahsulot o'chirish", callback_data="adm_delete_product")
    b.button(text="🎟 Promokod yaratish", callback_data="adm_add_promo")
    b.button(text="🗑 Promokod o'chirish", callback_data="adm_delete_promo")
    b.button(text="📢 Majburiy obuna", callback_data="adm_subscription")
    b.button(text="📢 Xabar tarqatish", callback_data="adm_broadcast")
    b.button(text="⬅️ Orqaga", callback_data="back_main")
    b.adjust(2, 2, 1, 2, 2, 1, 1, 1)
    return b.as_markup()


def back_kb(callback_data: str = "back_main"):
    b = InlineKeyboardBuilder()
    b.button(text="⬅️ Orqaga", callback_data=callback_data)
    return b.as_markup()


def cancel_kb():
    b = InlineKeyboardBuilder()
    b.button(text="❌ Bekor qilish", callback_data="cancel_fsm")
    return b.as_markup()


def category_kb(prefix: str):
    b = InlineKeyboardBuilder()
    for key, label in CATEGORIES.items():
        b.button(text=label, callback_data=f"{prefix}:{key}")
    b.button(text="⬅️ Orqaga", callback_data="back_main" if prefix == "shop_cat" else "admin_panel")
    b.adjust(1)
    return b.as_markup()


def products_list_kb(products, prefix: str, back_cb: str):
    b = InlineKeyboardBuilder()
    for p in products:
        b.button(text=f"{p['name']} — {p['price']:,} so'm", callback_data=f"{prefix}:{p['id']}")
    b.button(text="⬅️ Orqaga", callback_data=back_cb)
    b.adjust(1)
    return b.as_markup()


def product_view_kb(product_id: int, category: str):
    b = InlineKeyboardBuilder()
    b.button(text="✅ Sotib olish", callback_data=f"shop_buy:{product_id}")
    b.button(text="⬅️ Orqaga", callback_data=f"shop_cat:{category}")
    b.adjust(1)
    return b.as_markup()


def confirm_buy_kb(product_id: int):
    b = InlineKeyboardBuilder()
    b.button(text="✅ Ha, sotib olaman", callback_data=f"shop_confirm:{product_id}")
    b.button(text="❌ Bekor qilish", callback_data=f"shop_view:{product_id}")
    b.adjust(1)
    return b.as_markup()


# ============================================================
#                    YORDAMCHI FUNKSIYALAR
# ============================================================


async def get_bot_username(bot: Bot) -> str:
    me = await bot.get_me()
    return me.username


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


async def check_subscription(bot: Bot, user_id: int) -> bool:
    """Foydalanuvchi majburiy kanalga obuna bo'lganmi, shuni tekshiradi."""
    channel = get_required_channel()
    if not channel:
        return True
    try:
        member = await bot.get_chat_member(chat_id=channel["username"], user_id=user_id)
        if member.status in ("left", "kicked"):
            return False
    except Exception as e:
        logger.warning(f"Obuna tekshiruvida xatolik ({channel['username']}): {e}")
        return False
    return True


def channel_link_buttons(builder: InlineKeyboardBuilder):
    channel = get_required_channel()
    if channel:
        url = f"https://t.me/{channel['username'].lstrip('@')}"
        builder.button(text=channel["title"], url=url)


def subscribe_gate_kb():
    b = InlineKeyboardBuilder()
    channel_link_buttons(b)
    b.button(text="✅ Obunani tekshirish", callback_data="check_sub")
    b.adjust(1)
    return b.as_markup()


def promo_kb():
    b = InlineKeyboardBuilder()
    channel_link_buttons(b)
    b.button(text="❌ Bekor qilish", callback_data="cancel_fsm")
    b.adjust(1)
    return b.as_markup()


# ============================================================
#              MAJBURIY OBUNA — MIDDLEWARE
# ============================================================


class SubscriptionMiddleware(BaseMiddleware):
    """Menyu tugmalarini bosishdan oldin majburiy obunani tekshiradi.
    Adminlar va 'check_sub' tugmasi bu tekshiruvdan chetlab o'tadi."""

    async def __call__(self, handler, event: TelegramObject, data: dict):
        user = data.get("event_from_user")
        bot: Bot = data.get("bot")

        if user and not is_admin(user.id):
            if isinstance(event, CallbackQuery) and event.data == "check_sub":
                return await handler(event, data)

            if not await check_subscription(bot, user.id):
                text = (
                    "📢 <b>Majburiy obuna</b>\n\n"
                    "Botdan foydalanish uchun quyidagi kanal(lar)ga obuna bo'ling, "
                    "so'ng \"✅ Obunani tekshirish\" tugmasini bosing:"
                )
                if isinstance(event, CallbackQuery):
                    try:
                        await event.message.edit_text(text, reply_markup=subscribe_gate_kb())
                    except Exception:
                        await event.message.answer(text, reply_markup=subscribe_gate_kb())
                    await event.answer()
                return

        return await handler(event, data)


# ============================================================
#                    /start VA ASOSIY MENYU
# ============================================================


@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot):
    args = message.text.split(maxsplit=1)
    referrer_id = None
    if len(args) > 1 and args[1].startswith("ref"):
        try:
            referrer_id = int(args[1].replace("ref", ""))
        except ValueError:
            referrer_id = None

    user, is_new = create_user_if_missing(
        user_id=message.from_user.id,
        username=message.from_user.username or "",
        full_name=message.from_user.full_name or "",
        referrer_id=referrer_id,
    )

    if not is_admin(message.from_user.id) and not await check_subscription(bot, message.from_user.id):
        await message.answer(
            "📢 <b>Majburiy obuna</b>\n\n"
            "Botdan foydalanish uchun quyidagi kanal(lar)ga obuna bo'ling, "
            "so'ng \"✅ Obunani tekshirish\" tugmasini bosing:",
            reply_markup=subscribe_gate_kb(),
        )
        return

    welcome = (
        f"👋 Assalomu alaykum, <b>{message.from_user.full_name}</b>!\n\n"
        f"🤖 Botimizga xush kelibsiz.\n"
        f"💰 Balansingiz: <b>{user['balance']:,} so'm</b>\n\n"
        f"Quyidagi menyudan foydalaning:"
    )
    if is_new and referrer_id and referrer_id != message.from_user.id:
        welcome += "\n\n🎉 Siz do'stingiz taklifi orqali qo'shildingiz!"

    await message.answer(welcome, reply_markup=main_menu_kb(message.from_user.id))


@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔️ Sizda admin huquqi yo'q.")
        return
    await message.answer("👑 <b>Menu Builder Pro — Admin Boshqaruvi</b>", reply_markup=admin_menu_kb())


@router.callback_query(F.data == "check_sub")
async def cb_check_sub(call: CallbackQuery, bot: Bot):
    if is_admin(call.from_user.id) or await check_subscription(bot, call.from_user.id):
        user = get_user(call.from_user.id)
        if not user:
            user, _ = create_user_if_missing(
                call.from_user.id, call.from_user.username or "", call.from_user.full_name or "", None
            )
        await call.message.edit_text(
            f"✅ Obuna tasdiqlandi!\n💰 Balansingiz: <b>{user['balance']:,} so'm</b>\n\nQuyidagi menyudan foydalaning:",
            reply_markup=main_menu_kb(call.from_user.id),
        )
        await call.answer("✅ Obuna tasdiqlandi!")
    else:
        await call.answer("❗️ Siz hali barcha kanallarga obuna bo'lmagansiz.", show_alert=True)


@router.callback_query(F.data == "back_main")
async def cb_back_main(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text("🏠 Asosiy menyu:", reply_markup=main_menu_kb(call.from_user.id))
    await call.answer()


@router.callback_query(F.data == "cancel_fsm")
async def cb_cancel(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text("❌ Bekor qilindi.", reply_markup=main_menu_kb(call.from_user.id))
    await call.answer()


# ============================================================
#                    FOYDALANUVCHI: BALANS
# ============================================================


@router.callback_query(F.data == "my_balance")
async def cb_my_balance(call: CallbackQuery):
    user = get_user(call.from_user.id)
    await call.message.edit_text(
        f"💰 Sizning balansingiz: <b>{user['balance']:,} so'm</b>\n"
        f"👥 Taklif qilgan do'stlaringiz: <b>{user['referral_count']}</b> ta",
        reply_markup=back_kb(),
    )
    await call.answer()


@router.callback_query(F.data == "my_id")
async def cb_my_id(call: CallbackQuery):
    await call.message.edit_text(
        f"🆔 Sizning Telegram ID raqamingiz:\n<code>{call.from_user.id}</code>\n\n"
        f"(ID raqamiga bosib, nusxalab olishingiz mumkin)",
        reply_markup=back_kb(),
    )
    await call.answer()


# ============================================================
#                    FOYDALANUVCHI: REFERAL
# ============================================================


@router.callback_query(F.data == "referral")
async def cb_referral(call: CallbackQuery, bot: Bot):
    username = await get_bot_username(bot)
    link = f"https://t.me/{username}?start=ref{call.from_user.id}"
    user = get_user(call.from_user.id)
    await call.message.edit_text(
        "👥 <b>Referal tizimi</b>\n\n"
        f"Har bir taklif qilingan do'stingiz uchun sizga <b>{REFERRAL_BONUS:,} so'm</b> bonus beriladi.\n\n"
        f"🔗 Sizning shaxsiy havolangiz:\n<code>{link}</code>\n\n"
        f"👥 Hozircha taklif qilinganlar: <b>{user['referral_count']}</b> ta",
        reply_markup=back_kb(),
    )
    await call.answer()


# ============================================================
#                    FOYDALANUVCHI: PUL YECHISH
# ============================================================


@router.callback_query(F.data == "withdraw_start")
async def cb_withdraw_start(call: CallbackQuery, state: FSMContext):
    user = get_user(call.from_user.id)
    if user["balance"] <= 0:
        await call.answer("Balansingizda mablag' yo'q.", show_alert=True)
        return
    await state.set_state(UserStates.waiting_withdraw_amount)
    await call.message.edit_text(
        f"💸 Yechib olmoqchi bo'lgan summani kiriting.\nBalansingiz: <b>{user['balance']:,} so'm</b>",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(UserStates.waiting_withdraw_amount)
async def process_withdraw_amount(message: Message, state: FSMContext, bot: Bot):
    text = message.text.strip().replace(" ", "").replace(",", "")
    if not text.isdigit():
        await message.answer("❗️ Faqat raqam kiriting. Masalan: 50000", reply_markup=cancel_kb())
        return

    amount = int(text)
    user = get_user(message.from_user.id)

    if amount <= 0:
        await message.answer("❗️ Summa 0 dan katta bo'lishi kerak.", reply_markup=cancel_kb())
        return

    if amount > user["balance"]:
        await message.answer(
            f"❗️ Balansingizda yetarli mablag' yo'q.\nBalansingiz: {user['balance']:,} so'm",
            reply_markup=cancel_kb(),
        )
        return

    update_balance(message.from_user.id, -amount)
    with closing(db_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO withdrawals (user_id, amount, status) VALUES (?, ?, 'pending')",
            (message.from_user.id, amount),
        )

    await state.clear()
    await message.answer(
        f"✅ So'rovingiz qabul qilindi!\n💸 Summasi: {amount:,} so'm\nAdmin tez orada ko'rib chiqadi.",
        reply_markup=main_menu_kb(message.from_user.id),
    )

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                f"💸 <b>Yangi pul yechish so'rovi</b>\n"
                f"👤 Foydalanuvchi: <code>{message.from_user.id}</code> (@{message.from_user.username or '—'})\n"
                f"💰 Summa: {amount:,} so'm",
            )
        except Exception as e:
            logger.warning(f"Adminga xabar yuborilmadi ({admin_id}): {e}")


# ============================================================
#                    FOYDALANUVCHI: PROMOKOD
# ============================================================


@router.callback_query(F.data == "promo_start")
async def cb_promo_start(call: CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.waiting_promo_redeem)
    text = "🎟 Promokodni kiriting:"
    if get_required_channel():
        text += "\n\n📢 Promokodlarni quyidagi kanalimizdan olishingiz mumkin:"
    await call.message.edit_text(text, reply_markup=promo_kb())
    await call.answer()


@router.message(UserStates.waiting_promo_redeem)
async def process_promo_redeem(message: Message, state: FSMContext):
    code = message.text.strip()
    ok, text = redeem_promo(code, message.from_user.id)
    await state.clear()
    await message.answer(text, reply_markup=main_menu_kb(message.from_user.id))


# ============================================================
#                    FOYDALANUVCHI: DO'KON
# ============================================================


@router.callback_query(F.data == "shop_open")
async def cb_shop_open(call: CallbackQuery):
    await call.message.edit_text(
        "🛒 <b>Do'kon</b>\n\nKategoriyani tanlang:", reply_markup=category_kb("shop_cat")
    )
    await call.answer()


@router.callback_query(F.data.startswith("shop_cat:"))
async def cb_shop_category(call: CallbackQuery):
    category = call.data.split(":", 1)[1]
    products = list_available_products(category)
    if not products:
        await call.message.edit_text(
            f"{CATEGORIES.get(category, category)}\n\n❗️ Hozircha bu bo'limda mahsulot yo'q.",
            reply_markup=back_kb("shop_open"),
        )
        await call.answer()
        return
    await call.message.edit_text(
        f"{CATEGORIES.get(category, category)}\n\nMahsulotni tanlang:",
        reply_markup=products_list_kb(products, "shop_view", "shop_open"),
    )
    await call.answer()


@router.callback_query(F.data.startswith("shop_view:"))
async def cb_shop_view(call: CallbackQuery):
    product_id = int(call.data.split(":", 1)[1])
    product = get_product(product_id)
    if not product or product["is_sold"]:
        await call.answer("❗️ Bu mahsulot allaqachon sotilgan.", show_alert=True)
        return
    await call.message.edit_text(
        f"<b>{product['name']}</b>\n\n"
        f"{product['description']}\n\n"
        f"💰 Narxi: <b>{product['price']:,} so'm</b>",
        reply_markup=product_view_kb(product_id, product["category"]),
    )
    await call.answer()


@router.callback_query(F.data.startswith("shop_buy:"))
async def cb_shop_buy(call: CallbackQuery):
    product_id = int(call.data.split(":", 1)[1])
    product = get_product(product_id)
    if not product or product["is_sold"]:
        await call.answer("❗️ Bu mahsulot allaqachon sotilgan.", show_alert=True)
        return
    user = get_user(call.from_user.id)
    if user["balance"] < product["price"]:
        await call.answer(
            f"❗️ Balansingiz yetarli emas. Kerak: {product['price']:,} so'm, sizda: {user['balance']:,} so'm",
            show_alert=True,
        )
        return
    await call.message.edit_text(
        f"<b>{product['name']}</b> — {product['price']:,} so'm\n\n"
        f"Sotib olishni tasdiqlaysizmi? Summasi balansingizdan yechiladi.",
        reply_markup=confirm_buy_kb(product_id),
    )
    await call.answer()


@router.callback_query(F.data.startswith("shop_confirm:"))
async def cb_shop_confirm(call: CallbackQuery, bot: Bot):
    product_id = int(call.data.split(":", 1)[1])
    product = get_product(product_id)

    if not product or product["is_sold"]:
        await call.answer("❗️ Bu mahsulot allaqachon sotilgan.", show_alert=True)
        return

    user = get_user(call.from_user.id)
    if user["balance"] < product["price"]:
        await call.answer("❗️ Balansingiz yetarli emas.", show_alert=True)
        return

    # Balansdan yechish va mahsulotni "sotilgan" deb belgilash
    update_balance(call.from_user.id, -product["price"])
    mark_product_sold(product_id)
    record_purchase(call.from_user.id, product)

    await call.message.edit_text(
        f"✅ <b>Xarid muvaffaqiyatli yakunlandi!</b>\n\n"
        f"📦 Mahsulot: {product['name']}\n"
        f"💰 Narxi: {product['price']:,} so'm\n\n"
        f"🔑 <b>Ma'lumotlar:</b>\n<code>{product['delivery_content']}</code>",
        reply_markup=main_menu_kb(call.from_user.id),
    )
    await call.answer("✅ Xarid amalga oshirildi!")

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                f"🛒 <b>Yangi xarid</b>\n"
                f"👤 Xaridor: <code>{call.from_user.id}</code> (@{call.from_user.username or '—'})\n"
                f"📦 Mahsulot: {product['name']}\n"
                f"💰 Narxi: {product['price']:,} so'm",
            )
        except Exception as e:
            logger.warning(f"Adminga xabar yuborilmadi ({admin_id}): {e}")


# ============================================================
#                    ADMIN PANEL
# ============================================================


@router.callback_query(F.data == "admin_panel")
async def cb_admin_panel(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await call.message.edit_text("👑 <b>Menu Builder Pro — Admin Boshqaruvi</b>", reply_markup=admin_menu_kb())
    await call.answer()


@router.callback_query(F.data == "adm_stats")
async def cb_adm_stats(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    total_users, total_balance, total_referrals, total_sales, total_revenue = stats()
    await call.message.edit_text(
        "📊 <b>Statistika</b>\n\n"
        f"👥 Jami foydalanuvchilar: <b>{total_users}</b>\n"
        f"💰 Umumiy balans: <b>{total_balance:,} so'm</b>\n"
        f"🔗 Jami referallar: <b>{total_referrals}</b>\n"
        f"🛒 Jami sotuvlar: <b>{total_sales}</b> ta\n"
        f"💵 Sotuvdan tushum: <b>{total_revenue:,} so'm</b>",
        reply_markup=back_kb("admin_panel"),
    )
    await call.answer()


@router.callback_query(F.data == "adm_manage_user")
async def cb_adm_manage_user(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await state.set_state(AdminStates.waiting_delete_user_id)
    await state.update_data(action="lookup")
    await call.message.edit_text(
        "👤 Ma'lumotini ko'rmoqchi bo'lgan foydalanuvchi ID raqamini kiriting:", reply_markup=cancel_kb()
    )
    await call.answer()


# ---------- Pul qo'shish ----------


@router.callback_query(F.data == "adm_add_money")
async def cb_adm_add_money(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await state.set_state(AdminStates.waiting_add_amount_id)
    await call.message.edit_text("➕ Pul qo'shiladigan foydalanuvchi ID raqamini kiriting:", reply_markup=cancel_kb())
    await call.answer()


@router.message(AdminStates.waiting_add_amount_id)
async def adm_add_money_get_id(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("❗️ Faqat raqam kiriting.", reply_markup=cancel_kb())
        return
    target_id = int(message.text.strip())
    if not get_user(target_id):
        await message.answer("❗️ Bunday foydalanuvchi topilmadi.", reply_markup=cancel_kb())
        return
    await state.update_data(target_id=target_id)
    await state.set_state(AdminStates.waiting_add_amount_value)
    await message.answer("💰 Qo'shiladigan summani kiriting:", reply_markup=cancel_kb())


@router.message(AdminStates.waiting_add_amount_value)
async def adm_add_money_get_value(message: Message, state: FSMContext, bot: Bot):
    if not message.text.strip().isdigit():
        await message.answer("❗️ Faqat raqam kiriting.", reply_markup=cancel_kb())
        return
    amount = int(message.text.strip())
    data = await state.get_data()
    target_id = data["target_id"]
    user = update_balance(target_id, amount)
    await state.clear()
    await message.answer(
        f"✅ {target_id} ID'li foydalanuvchiga {amount:,} so'm qo'shildi.\nYangi balans: {user['balance']:,} so'm",
        reply_markup=admin_menu_kb(),
    )
    try:
        await bot.send_message(target_id, f"💰 Balansingizga {amount:,} so'm qo'shildi!")
    except Exception:
        pass


# ---------- Pul ayirish ----------


@router.callback_query(F.data == "adm_sub_money")
async def cb_adm_sub_money(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await state.set_state(AdminStates.waiting_sub_amount_id)
    await call.message.edit_text("➖ Pul ayiriladigan foydalanuvchi ID raqamini kiriting:", reply_markup=cancel_kb())
    await call.answer()


@router.message(AdminStates.waiting_sub_amount_id)
async def adm_sub_money_get_id(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("❗️ Faqat raqam kiriting.", reply_markup=cancel_kb())
        return
    target_id = int(message.text.strip())
    user = get_user(target_id)
    if not user:
        await message.answer("❗️ Bunday foydalanuvchi topilmadi.", reply_markup=cancel_kb())
        return
    await state.update_data(target_id=target_id)
    await state.set_state(AdminStates.waiting_sub_amount_value)
    await message.answer(f"💰 Ayiriladigan summani kiriting.\nJoriy balans: {user['balance']:,} so'm", reply_markup=cancel_kb())


@router.message(AdminStates.waiting_sub_amount_value)
async def adm_sub_money_get_value(message: Message, state: FSMContext, bot: Bot):
    if not message.text.strip().isdigit():
        await message.answer("❗️ Faqat raqam kiriting.", reply_markup=cancel_kb())
        return
    amount = int(message.text.strip())
    data = await state.get_data()
    target_id = data["target_id"]
    user = update_balance(target_id, -amount)
    if user["balance"] < 0:
        set_balance(target_id, 0)
        user = get_user(target_id)
    await state.clear()
    await message.answer(
        f"✅ {target_id} ID'li foydalanuvchidan {amount:,} so'm ayirildi.\nYangi balans: {user['balance']:,} so'm",
        reply_markup=admin_menu_kb(),
    )
    try:
        await bot.send_message(target_id, f"⚠️ Balansingizdan {amount:,} so'm ayirildi.")
    except Exception:
        pass


# ---------- Akkaunt o'chirish ----------


@router.callback_query(F.data == "adm_delete_user")
async def cb_adm_delete_user(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await state.set_state(AdminStates.waiting_delete_user_id)
    await state.update_data(action="delete")
    await call.message.edit_text("🗑 O'chiriladigan foydalanuvchi ID raqamini kiriting:", reply_markup=cancel_kb())
    await call.answer()


@router.message(AdminStates.waiting_delete_user_id)
async def adm_delete_user_get_id(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("❗️ Faqat raqam kiriting.", reply_markup=cancel_kb())
        return
    target_id = int(message.text.strip())
    data = await state.get_data()
    action = data.get("action", "delete")
    user = get_user(target_id)

    if not user:
        await message.answer("❗️ Bunday foydalanuvchi topilmadi.", reply_markup=cancel_kb())
        await state.clear()
        return

    if action == "lookup":
        await state.clear()
        await message.answer(
            f"👤 <b>Foydalanuvchi ma'lumoti</b>\n\n"
            f"ID: <code>{user['user_id']}</code>\n"
            f"Ism: {user['full_name']}\n"
            f"Username: @{user['username'] or '—'}\n"
            f"Balans: {user['balance']:,} so'm\n"
            f"Referallar soni: {user['referral_count']}",
            reply_markup=admin_menu_kb(),
        )
        return

    delete_user(target_id)
    await state.clear()
    await message.answer(f"✅ {target_id} ID'li foydalanuvchi akkaunti o'chirildi.", reply_markup=admin_menu_kb())


# ---------- Mahsulot qo'shish ----------


@router.callback_query(F.data == "adm_add_product")
async def cb_adm_add_product(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await call.message.edit_text(
        "➕ <b>Mahsulot qo'shish</b>\n\nKategoriyani tanlang:", reply_markup=category_kb("adm_newprod_cat")
    )
    await call.answer()


@router.callback_query(F.data.startswith("adm_newprod_cat:"))
async def cb_adm_newprod_cat(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    category = call.data.split(":", 1)[1]
    await state.update_data(new_product_category=category)
    await state.set_state(AdminStates.waiting_product_name)
    await call.message.edit_text(
        f"{CATEGORIES.get(category)}\n\n📝 Mahsulot nomini kiriting (masalan: \"Conqueror akkaunt #12\"):",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(AdminStates.waiting_product_name)
async def adm_newprod_name(message: Message, state: FSMContext):
    await state.update_data(new_product_name=message.text.strip())
    await state.set_state(AdminStates.waiting_product_price)
    await message.answer("💰 Narxini kiriting (so'mda, faqat raqam):", reply_markup=cancel_kb())


@router.message(AdminStates.waiting_product_price)
async def adm_newprod_price(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("❗️ Faqat raqam kiriting.", reply_markup=cancel_kb())
        return
    await state.update_data(new_product_price=int(message.text.strip()))
    await state.set_state(AdminStates.waiting_product_description)
    await message.answer(
        "📄 Mahsulot tavsifini kiriting (masalan: daraja, skinlar, UC miqdori va h.k.):",
        reply_markup=cancel_kb(),
    )


@router.message(AdminStates.waiting_product_description)
async def adm_newprod_description(message: Message, state: FSMContext):
    await state.update_data(new_product_description=message.text.strip())
    await state.set_state(AdminStates.waiting_product_delivery)
    await message.answer(
        "🔑 Xaridordan keyin yuboriladigan ma'lumotni kiriting\n"
        "(masalan: <code>Email: xxx@gmail.com | Parol: xxxxx</code> yoki promo-kod matni):",
        reply_markup=cancel_kb(),
    )


@router.message(AdminStates.waiting_product_delivery)
async def adm_newprod_delivery(message: Message, state: FSMContext):
    data = await state.get_data()
    product_id = add_product(
        category=data["new_product_category"],
        name=data["new_product_name"],
        description=data["new_product_description"],
        price=data["new_product_price"],
        delivery_content=message.text.strip(),
    )
    await state.clear()
    await message.answer(
        f"✅ Mahsulot qo'shildi!\n\n"
        f"🆔 ID: {product_id}\n"
        f"📦 {data['new_product_name']}\n"
        f"💰 {data['new_product_price']:,} so'm\n"
        f"{CATEGORIES.get(data['new_product_category'])}",
        reply_markup=admin_menu_kb(),
    )


# ---------- Mahsulot o'chirish ----------


@router.callback_query(F.data == "adm_delete_product")
async def cb_adm_delete_product(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    products = list_available_products()
    if not products:
        await call.answer("Hozircha mahsulot yo'q.", show_alert=True)
        return
    lines = "\n".join(f"🆔 {p['id']} — {p['name']} ({p['price']:,} so'm)" for p in products)
    await state.set_state(AdminStates.waiting_delete_product_id)
    await call.message.edit_text(
        f"🗑 <b>Mahsulot o'chirish</b>\n\n{lines}\n\nO'chirmoqchi bo'lgan mahsulot ID raqamini kiriting:",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(AdminStates.waiting_delete_product_id)
async def adm_delete_product_id(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("❗️ Faqat raqam kiriting.", reply_markup=cancel_kb())
        return
    product_id = int(message.text.strip())
    await state.clear()
    if delete_product(product_id):
        await message.answer(f"✅ {product_id} ID'li mahsulot o'chirildi.", reply_markup=admin_menu_kb())
    else:
        await message.answer("❗️ Bunday mahsulot topilmadi.", reply_markup=admin_menu_kb())


# ---------- Promokod yaratish ----------


@router.callback_query(F.data == "adm_add_promo")
async def cb_adm_add_promo(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await state.set_state(AdminStates.waiting_promo_code)
    await call.message.edit_text(
        "🎟 <b>Promokod yaratish</b>\n\nKod matnini kiriting (masalan: WITE2026):", reply_markup=cancel_kb()
    )
    await call.answer()


@router.message(AdminStates.waiting_promo_code)
async def adm_newpromo_code(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    if get_promo(code):
        await message.answer("❗️ Bunday promokod allaqachon mavjud. Boshqa nom kiriting:", reply_markup=cancel_kb())
        return
    await state.update_data(new_promo_code=code)
    await state.set_state(AdminStates.waiting_promo_amount)
    await message.answer("💰 Ushbu promokod qancha bonus berishini kiriting (so'mda):", reply_markup=cancel_kb())


@router.message(AdminStates.waiting_promo_amount)
async def adm_newpromo_amount(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("❗️ Faqat raqam kiriting.", reply_markup=cancel_kb())
        return
    await state.update_data(new_promo_amount=int(message.text.strip()))
    await state.set_state(AdminStates.waiting_promo_limit)
    await message.answer("👥 Nechta foydalanuvchi ishlata olishini kiriting (masalan: 100):", reply_markup=cancel_kb())


@router.message(AdminStates.waiting_promo_limit)
async def adm_newpromo_limit(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("❗️ Faqat raqam kiriting.", reply_markup=cancel_kb())
        return
    data = await state.get_data()
    max_uses = int(message.text.strip())
    create_promo(data["new_promo_code"], data["new_promo_amount"], max_uses)
    await state.clear()
    await message.answer(
        f"✅ Promokod yaratildi!\n\n"
        f"🎟 Kod: <code>{data['new_promo_code']}</code>\n"
        f"💰 Bonus: {data['new_promo_amount']:,} so'm\n"
        f"👥 Limit: {max_uses} ta foydalanuvchi",
        reply_markup=admin_menu_kb(),
    )


# ---------- Promokod o'chirish ----------


@router.callback_query(F.data == "adm_delete_promo")
async def cb_adm_delete_promo(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await state.set_state(AdminStates.waiting_delete_promo_code)
    await call.message.edit_text("🗑 O'chiriladigan promokodni kiriting:", reply_markup=cancel_kb())
    await call.answer()


@router.message(AdminStates.waiting_delete_promo_code)
async def adm_delete_promo_code(message: Message, state: FSMContext):
    code = message.text.strip()
    await state.clear()
    if delete_promo(code):
        await message.answer(f"✅ \"{code.upper()}\" promokodi o'chirildi.", reply_markup=admin_menu_kb())
    else:
        await message.answer("❗️ Bunday promokod topilmadi.", reply_markup=admin_menu_kb())


# ---------- Majburiy obuna sozlamalari ----------


def subscription_settings_kb():
    b = InlineKeyboardBuilder()
    b.button(text="✏️ Kanalni o'rnatish / o'zgartirish", callback_data="adm_set_channel")
    channel = get_required_channel()
    if channel:
        b.button(text="🚫 Majburiy obunani o'chirish", callback_data="adm_remove_channel")
    b.button(text="⬅️ Orqaga", callback_data="admin_panel")
    b.adjust(1)
    return b.as_markup()


@router.callback_query(F.data == "adm_subscription")
async def cb_adm_subscription(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    channel = get_required_channel()
    status = f"✅ Joriy kanal: <code>{channel['username']}</code>" if channel else "❌ Hozircha kanal o'rnatilmagan."
    await call.message.edit_text(
        f"📢 <b>Majburiy obuna sozlamalari</b>\n\n{status}\n\n"
        f"⚠️ Eslatma: kanalni o'rnatgandan so'ng, botni o'sha kanalga <b>admin</b> qilib qo'yishingiz shart, "
        f"aks holda bot obunani tekshira olmaydi va HAMMA foydalanuvchi bloklanib qoladi.",
        reply_markup=subscription_settings_kb(),
    )
    await call.answer()


@router.callback_query(F.data == "adm_set_channel")
async def cb_adm_set_channel(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await state.set_state(AdminStates.waiting_channel_username)
    await call.message.edit_text(
        "📢 Kanal username'ini kiriting (masalan: <code>@slaryyy_pm</code>):", reply_markup=cancel_kb()
    )
    await call.answer()


@router.message(AdminStates.waiting_channel_username)
async def adm_set_channel_value(message: Message, state: FSMContext, bot: Bot):
    username = message.text.strip()
    if not username.startswith("@"):
        username = "@" + username

    # Bot shu kanalda admin ekanligini tekshirib ko'ramiz
    try:
        me = await bot.get_me()
        member = await bot.get_chat_member(chat_id=username, user_id=me.id)
        bot_is_admin = member.status in ("administrator", "creator")
    except Exception:
        bot_is_admin = None  # kanal topilmadi yoki bot unda umuman a'zo emas

    set_setting("required_channel_username", username)
    set_setting("required_channel_title", "📢 Kanalimiz")
    await state.clear()

    if bot_is_admin is False:
        warn = (
            f"⚠️ Kanal <code>{username}</code> saqlandi, lekin bot bu kanalda ADMIN emas! "
            f"Kanalga o'ting → Administrators → botni admin qiling, aks holda obuna tekshirilmaydi."
        )
    elif bot_is_admin is None:
        warn = (
            f"⚠️ Kanal <code>{username}</code> saqlandi, lekin bot uni topa olmadi (bot kanalga umuman "
            f"a'zo emas bo'lishi mumkin). Botni kanalga ADMIN qilib qo'shing."
        )
    else:
        warn = f"✅ Kanal <code>{username}</code> saqlandi va bot unda admin ekanligi tasdiqlandi."

    await message.answer(warn, reply_markup=admin_menu_kb())


@router.callback_query(F.data == "adm_remove_channel")
async def cb_adm_remove_channel(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    delete_setting("required_channel_username")
    delete_setting("required_channel_title")
    await call.message.edit_text("✅ Majburiy obuna talabi o'chirildi.", reply_markup=admin_menu_kb())
    await call.answer()


# ---------- Xabar tarqatish (Broadcast) ----------


@router.callback_query(F.data == "adm_broadcast")
async def cb_adm_broadcast(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("⛔️ Ruxsat yo'q", show_alert=True)
    await state.set_state(AdminStates.waiting_broadcast_text)
    await call.message.edit_text("📢 Barcha foydalanuvchilarga yuboriladigan xabar matnini kiriting:", reply_markup=cancel_kb())
    await call.answer()


@router.message(AdminStates.waiting_broadcast_text)
async def adm_broadcast_send(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    ids = all_user_ids()
    sent, failed = 0, 0
    status_msg = await message.answer(f"⏳ Yuborilmoqda... (0/{len(ids)})")

    for i, uid in enumerate(ids, start=1):
        try:
            await bot.send_message(uid, message.text)
            sent += 1
        except Exception:
            failed += 1
        if i % 25 == 0:
            try:
                await status_msg.edit_text(f"⏳ Yuborilmoqda... ({i}/{len(ids)})")
            except Exception:
                pass
        await asyncio.sleep(0.05)

    await status_msg.edit_text(f"✅ Xabar tarqatish yakunlandi.\n📨 Yuborildi: {sent}\n❌ Xatolik: {failed}")
    await message.answer("👑 Admin panel:", reply_markup=admin_menu_kb())


# ============================================================
#                       ISHGA TUSHIRISH
# ============================================================


async def main():
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.callback_query.middleware(SubscriptionMiddleware())
    dp.include_router(router)

    logger.info("Bot ishga tushdi...")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
