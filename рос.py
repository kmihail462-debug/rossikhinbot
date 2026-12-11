import asyncio
import logging
import sqlite3
from datetime import datetime

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

# ================= НАСТРОЙКИ =================
BOT_TOKEN = "9153578097:AAHjXZFXMNEr1OllRApH8oiXg4qOXKflwEk"
ADMIN_USERNAMES = ["kukartseva_aa", "kubanec_kub1"]  # строго в нижнем регистре без @
DB_NAME = "appeals.db"

CATEGORIES = [
    "Обращение",
    "Вопрос",
    "Предложение",
]

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
router = Router()
dp.include_router(router)


# ================= БАЗА ДАННЫХ =================
def init_db():
    with sqlite3.connect(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS appeals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                username TEXT,
                full_name TEXT,
                category TEXT,
                description TEXT,
                photo_id TEXT,
                media_type TEXT,
                status TEXT DEFAULT 'Новое',
                created_at TEXT
            )
        """)
        cur.execute("PRAGMA table_info(appeals)")
        columns = [row[1] for row in cur.fetchall()]
        if "media_type" not in columns:
            cur.execute("ALTER TABLE appeals ADD COLUMN media_type TEXT")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS admin_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                appeal_id INTEGER,
                admin_id INTEGER,
                message_id INTEGER,
                has_photo INTEGER
            )
        """)
        conn.commit()


def save_user(user_id: int, username: str | None, full_name: str):
    uname = username.lower() if username else ""
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO users (user_id, username, full_name) VALUES (?, ?, ?)",
            (user_id, uname, full_name),
        )
        conn.commit()


def get_admin_ids() -> list[int]:
    placeholders = ",".join("?" for _ in ADMIN_USERNAMES)
    with sqlite3.connect(DB_NAME) as conn:
        cur = conn.execute(
            f"SELECT user_id FROM users WHERE username IN ({placeholders})",
            ADMIN_USERNAMES,
        )
        return [row[0] for row in cur.fetchall()]


def create_appeal(
    user_id,
    username,
    full_name,
    category,
    description,
    photo_id,
    media_type=None,
) -> int:
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    with sqlite3.connect(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO appeals (
                user_id, username, full_name, category, description, photo_id, media_type, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, '🆕 Новое', ?)
            """,
            (user_id, username, full_name, category, description, photo_id, media_type, now),
        )
        conn.commit()
        return cur.lastrowid


def get_appeal(appeal_id: int):
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute("SELECT * FROM appeals WHERE id = ?", (appeal_id,))
        return cur.fetchone()


def get_user_appeals(user_id: int):
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute(
            "SELECT * FROM appeals WHERE user_id = ? ORDER BY id DESC LIMIT 10",
            (user_id,),
        )
        return cur.fetchall()


def update_appeal_status(appeal_id: int, status: str):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("UPDATE appeals SET status = ? WHERE id = ?", (status, appeal_id))
        conn.commit()


def delete_appeal_db(appeal_id: int):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("DELETE FROM appeals WHERE id = ?", (appeal_id,))
        conn.commit()


def save_admin_msg(appeal_id: int, admin_id: int, message_id: int, has_photo: bool):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO admin_messages (appeal_id, admin_id, message_id, has_photo) VALUES (?, ?, ?, ?)",
            (appeal_id, admin_id, message_id, 1 if has_photo else 0),
        )
        conn.commit()


def get_admin_msgs(appeal_id: int):
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute("SELECT * FROM admin_messages WHERE appeal_id = ?", (appeal_id,))
        return cur.fetchall()


# ================= СОСТОЯНИЯ (FSM) =================
class AppealForm(StatesGroup):
    category = State()
    description = State()
    photo = State()
    confirm = State()


class AdminReply(StatesGroup):
    waiting_text = State()


# ================= КЛАВИАТУРЫ =================
def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📩 Оставить обращение")],
            [KeyboardButton(text="📋 Мои обращения"), KeyboardButton(text="ℹ️ Помощь")],
        ],
        resize_keyboard=True,
    )


def categories_kb() -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text=cat, callback_data=f"cat:{i}")]
        for i, cat in enumerate(CATEGORIES)
    ]
    buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_appeal")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def photo_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➡️ Пропустить фото/файлы", callback_data="skip_photo")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_appeal")],
        ]
    )


def confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Подтвердить и отправить", callback_data="confirm_send")],
            [InlineKeyboardButton(text="❌ Отменить", callback_data="cancel_appeal")],
        ]
    )


def admin_appeal_kb(appeal_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔵 В работу", callback_data=f"st:work:{appeal_id}"),
                InlineKeyboardButton(text="🟢 Решено", callback_data=f"st:done:{appeal_id}"),
            ],
            [
                InlineKeyboardButton(text="🔴 Отклонить", callback_data=f"st:rej:{appeal_id}"),
                InlineKeyboardButton(text="💬 Ответить жителю", callback_data=f"reply:{appeal_id}"),
            ],
            [
                InlineKeyboardButton(text="🗑 Удалить обращение", callback_data=f"del:{appeal_id}"),
            ],
        ]
    )


def format_admin_text(appeal) -> str:
    uname_part = f" (@{appeal['username']})" if appeal["username"] else ""
    return (
        f"⚡️ <b>НОВОЕ ОБРАЩЕНИЕ #{appeal['id']}</b>\n\n"
        f"👤 <b>Заявитель:</b> {appeal['full_name']}{uname_part}\n"
        f"🆔 <b>User ID:</b> <code>{appeal['user_id']}</code>\n"
        f"🏷 <b>Тип / категория:</b> {appeal['category']}\n"
        f"🕒 <b>Дата:</b> {appeal['created_at']}\n"
        f"📊 <b>Статус:</b> {appeal['status']}\n\n"
        f"📝 <b>Суть:</b>\n{appeal['description']}"
    )


# ================= ОСНОВНЫЕ ХЭНДЛЕРЫ =================
@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    save_user(message.from_user.id, message.from_user.username, message.from_user.full_name)

    is_admin = (message.from_user.username or "").lower() in ADMIN_USERNAMES
    admin_note = "\n\n🔑 <i>Вы авторизованы как администратор и будете получать новые обращения.</i>" if is_admin else ""

    await message.answer(
        "Это официальный чат-бот федерального руководителя движения «Новые» Евгения Россихина.\n\n"
        "Вы можете сообщить о проблеме, задать вопрос или преложить свою идею.\n\n"
        "📩 <b>Оставить обращение</b> — расскажите, с чем вы к нам обращаетесь.\n"
        "📋 <b>Мои обращения</b> — проверьте статус отправленных обращений.\n"
        "ℹ️ <b>Помощь</b> — узнайте, как пользоваться ботом.\n\n"
        f"Выберите нужную кнопку ниже 👇{admin_note}",
        reply_markup=main_menu_kb(),
        parse_mode=ParseMode.HTML,
    )


@router.message(F.text == "ℹ️ Помощь")
async def cmd_help(message: Message):
    save_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
    text = (
        "<b>Как подать обращение?</b>\n\n"
        "1. Нажмите «📩 Оставить обращение».\n"
        "2. Выберите категорию обращения.\n"
        "3. Опишите ситуацию подробнее.\n"
        "5. Прикрепите фото/файлы (по желанию).\n"
        "6. Проверьте данные и подтвердите отправку.\n\n"
        "Каждому обращению присваивается уникальный номер, а о статусе рассмотрения вам придет уведомление в этот чат."
    )
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=main_menu_kb())


@router.message(F.text == "📋 Мои обращения")
async def my_appeals(message: Message):
    save_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
    rows = get_user_appeals(message.from_user.id)
    if not rows:
        await message.answer("У вас пока нет отправленных обращений.", reply_markup=main_menu_kb())
        return

    lines = ["<b>📋 Ваши последние обращения:</b>\n"]
    for r in rows:
        lines.append(
            f"🔹 <b>Обращение #{r['id']}</b> от {r['created_at']}\n"
            f"   Категория: {r['category']}\n"
            f"   Статус: <b>{r['status']}</b>\n"
        )
    await message.answer("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=main_menu_kb())


# ================= ПОДАЧА ОБРАЩЕНИЯ =================
@router.message(F.text == "📩 Оставить обращение")
async def start_appeal(message: Message, state: FSMContext):
    save_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
    await state.clear()
    await state.set_state(AppealForm.category)
    await message.answer("Выберите категорию обращения из списка:", reply_markup=categories_kb())


@router.callback_query(F.data == "cancel_appeal")
async def cancel_appeal(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("❌ Создание обращения отменено.")
    await callback.answer()


@router.callback_query(AppealForm.category, F.data.startswith("cat:"))
async def process_category(callback: CallbackQuery, state: FSMContext):
    idx = int(callback.data.split(":")[1])
    category = CATEGORIES[idx]
    await state.update_data(category=category)
    await state.set_state(AppealForm.description)

    await callback.message.edit_text(
        f"Выбрано: <b>{category}</b>\n\n"
        "✍️ <b>Опишите ситуацию подробнее:</b>\n"
        "Укажите детали вашего обращения, вопроса или предложения.",
        parse_mode=ParseMode.HTML,
    )
    await callback.answer()


@router.message(AppealForm.description)
async def process_description(message: Message, state: FSMContext):
    if not message.text or len(message.text.strip()) < 5:
        await message.answer("Пожалуйста, опишите ситуацию чуть подробнее (минимум 5 символов).")
        return

    await state.update_data(description=message.text.strip())
    await state.set_state(AppealForm.photo)
    await message.answer(
        "📸 <b>Прикрепите фото/файлы (по желанию):</b>\n\n"
        "Если фото или файлов нет, нажмите кнопку «Пропустить фото/файлы».",
        parse_mode=ParseMode.HTML,
        reply_markup=photo_kb(),
    )


async def show_preview(target_msg: Message, state: FSMContext, edit: bool = False):
    data = await state.get_data()
    media_type = data.get("media_type")
    if media_type == "photo":
        media_status = "Фото прикреплено ✅"
    elif media_type == "document":
        media_status = "Файл прикреплён ✅"
    else:
        media_status = "Нет ❌"

    text = (
        "📋 <b>Проверьте данные вашего обращения:</b>\n\n"
        f"🏷 <b>Категория:</b> {data['category']}\n"
        f"📎 <b>Фото/файлы:</b> {media_status}\n"
        f"📝 <b>Описание:</b>\n{data['description']}\n\n"
        "Отправить в работу?"
    )
    await state.set_state(AppealForm.confirm)
    if edit:
        await target_msg.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=confirm_kb())
    else:
        await target_msg.answer(text, parse_mode=ParseMode.HTML, reply_markup=confirm_kb())


@router.message(AppealForm.photo, F.photo)
async def process_photo(message: Message, state: FSMContext):
    photo_id = message.photo[-1].file_id
    await state.update_data(photo_id=photo_id, media_type="photo")
    await show_preview(message, state, edit=False)


@router.message(AppealForm.photo, F.document)
async def process_document(message: Message, state: FSMContext):
    doc_id = message.document.file_id
    await state.update_data(photo_id=doc_id, media_type="document")
    await show_preview(message, state, edit=False)


@router.callback_query(AppealForm.photo, F.data == "skip_photo")
async def skip_photo(callback: CallbackQuery, state: FSMContext):
    await state.update_data(photo_id=None, media_type=None)
    await show_preview(callback.message, state, edit=True)
    await callback.answer()


@router.message(AppealForm.photo)
async def wrong_photo_input(message: Message):
    await message.answer(
        "Отправьте фотографию или файл либо нажмите кнопку «Пропустить фото/файлы».",
        reply_markup=photo_kb(),
    )


@router.callback_query(AppealForm.confirm, F.data == "confirm_send")
async def confirm_send(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    user = callback.from_user

    appeal_id = create_appeal(
        user_id=user.id,
        username=user.username or "",
        full_name=user.full_name,
        category=data["category"],
        description=data["description"],
        photo_id=data.get("photo_id"),
        media_type=data.get("media_type"),
    )
    await state.clear()

    await callback.message.edit_text(
        f"✅ <b>Ваше обращение #{appeal_id} успешно отправлено!</b>\n"
        "Мы уведомим вас, как только изменится статус его рассмотрения.",
        parse_mode=ParseMode.HTML,
    )
    await callback.answer("Отправлено!")

    # Рассылка админам
    appeal = get_appeal(appeal_id)
    admin_text = format_admin_text(appeal)
    admin_ids = get_admin_ids()

    for adm_id in admin_ids:
        try:
            if appeal["photo_id"] and appeal["media_type"] == "photo":
                sent = await bot.send_photo(
                    chat_id=adm_id,
                    photo=appeal["photo_id"],
                    caption=admin_text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=admin_appeal_kb(appeal_id),
                )
                save_admin_msg(appeal_id, adm_id, sent.message_id, has_photo=True)
            elif appeal["photo_id"] and appeal["media_type"] == "document":
                sent = await bot.send_document(
                    chat_id=adm_id,
                    document=appeal["photo_id"],
                    caption=admin_text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=admin_appeal_kb(appeal_id),
                )
                save_admin_msg(appeal_id, adm_id, sent.message_id, has_photo=True)
            else:
                sent = await bot.send_message(
                    chat_id=adm_id,
                    text=admin_text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=admin_appeal_kb(appeal_id),
                )
                save_admin_msg(appeal_id, adm_id, sent.message_id, has_photo=False)
        except Exception as e:
            logging.error(f"Не удалось отправить админу {adm_id}: {e}")


# ================= ДЕЙСТВИЯ АДМИНИСТРАТОРОВ =================
async def refresh_admin_cards(appeal_id: int):
    appeal = get_appeal(appeal_id)
    if not appeal:
        return
    new_text = format_admin_text(appeal)
    msgs = get_admin_msgs(appeal_id)
    for m in msgs:
        try:
            if m["has_photo"]:
                await bot.edit_message_caption(
                    chat_id=m["admin_id"],
                    message_id=m["message_id"],
                    caption=new_text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=admin_appeal_kb(appeal_id),
                )
            else:
                await bot.edit_message_text(
                    chat_id=m["admin_id"],
                    message_id=m["message_id"],
                    text=new_text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=admin_appeal_kb(appeal_id),
                )
        except Exception:
            pass


@router.callback_query(F.data.startswith("st:"))
async def change_status(callback: CallbackQuery):
    _, code, raw_id = callback.data.split(":")
    appeal_id = int(raw_id)
    appeal = get_appeal(appeal_id)

    if not appeal:
        await callback.answer("Обращение не найдено или уже удалено.", show_alert=True)
        return

    status_map = {
        "work": "🔵 В работе",
        "done": "🟢 Решено",
        "rej": "🔴 Отклонено",
    }
    new_status = status_map[code]
    update_appeal_status(appeal_id, new_status)
    await refresh_admin_cards(appeal_id)

    try:
        await bot.send_message(
            chat_id=appeal["user_id"],
            text=f"🔔 <b>Статус вашего обращения #{appeal_id} изменён:</b> {new_status}",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass

    await callback.answer(f"Статус изменён на: {new_status}")


@router.callback_query(F.data.startswith("del:"))
async def delete_appeal(callback: CallbackQuery):
    appeal_id = int(callback.data.split(":")[1])
    msgs = get_admin_msgs(appeal_id)
    delete_appeal_db(appeal_id)

    for m in msgs:
        try:
            await bot.delete_message(chat_id=m["admin_id"], message_id=m["message_id"])
        except Exception:
            pass

    await callback.answer("Обращение удалено.")


@router.callback_query(F.data.startswith("reply:"))
async def start_reply_to_user(callback: CallbackQuery, state: FSMContext):
    appeal_id = int(callback.data.split(":")[1])
    appeal = get_appeal(appeal_id)
    if not appeal:
        await callback.answer("Обращение не найдено.", show_alert=True)
        return

    await state.set_state(AdminReply.waiting_text)
    await state.update_data(reply_appeal_id=appeal_id, target_user_id=appeal["user_id"])
    await callback.message.answer(
        f"✍️ Введите текст ответа жителю по обращению <b>#{appeal_id}</b>\n"
        "(или отправьте /cancel для отмены):",
        parse_mode=ParseMode.HTML,
    )
    await callback.answer()


@router.message(AdminReply.waiting_text)
async def send_reply_to_user(message: Message, state: FSMContext):
    if message.text == "/cancel":
        await state.clear()
        await message.answer("Отправка ответа отменена.")
        return

    data = await state.get_data()
    appeal_id = data["reply_appeal_id"]
    target_user_id = data["target_user_id"]

    try:
        await bot.send_message(
            chat_id=target_user_id,
            text=(
                f"💬 <b>Ответ по вашему обращению #{appeal_id}:</b>\n\n"
                f"{message.text}"
            ),
            parse_mode=ParseMode.HTML,
        )
        await message.answer(f"✅ Ответ по обращению #{appeal_id} отправлен жителю!")
    except Exception as e:
        await message.answer(f"❌ Не удалось отправить сообщение пользователю: {e}")

    await state.clear()


# ================= ЗАПУСК =================
async def main():
    init_db()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())