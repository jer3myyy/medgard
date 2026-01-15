import os
import logging
import sqlite3
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

# ---------- CONFIG ----------
load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
DB_PATH = os.getenv("DB_PATH", "doctors.db")
if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в .env/переменных окружения")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

CLINIC_NAME = "Клиника «Медгард»"
SITE_URL = "https://samara.medguard.ru/"
BOOKING_SECTION_URL = "https://samara.medguard.ru/record/"  # общий раздел записи
ABOUT_URL = "https://samara.medguard.ru/about/"             # можно заменить на нужный раздел

ADDRESS_TEXT = "г. Самара, ул. Гагарина, 20Б"
WORKING_HOURS_TEXT = (
    "пн.-пт. с 8:00 до 20:00\n"
    "сб.-вс. с 8:00 до 15:00"
)
PHONE_TEXT = "8 (846) 260-76-76"
EMAIL_TEXT = "office@medguard.ru"

LOGO_URL = "https://ul.medguard.ru/upload/medguard.jpg"

LAT = 53.206150   # координаты можно уточнить
LON = 50.177000
TZ = ZoneInfo("Europe/Samara")

LAST_LOCATION_MESSAGE_ID_KEY = "last_location_message_id"
LAST_DOCTORS_LIST_KEY = "last_doctors_list"  # для возврата к списку

# ---------- UI HELPERS ----------
def hr() -> str:
    return "━━━━━━━━━━━━━━━━━━"


def safe_html(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main_menu_text() -> str:
    now = datetime.now(TZ)
    return (
        f"🏥 <b>{CLINIC_NAME}</b>\n"
        f"{hr()}\n"
        f"📍 <b>Адрес</b>: {safe_html(ADDRESS_TEXT)}\n"
        f"🕒 <b>Сейчас</b>: {now:%d.%m.%Y %H:%M}\n"
        f"{hr()}\n"
        f"Выберите действие:"
    )


def full_name(row) -> str:
    # row: (id, first_name, last_name, patronymic, ...)
    _id, first_name, last_name, patronymic, *_ = row
    parts = [p for p in [last_name, first_name, patronymic] if p]
    return " ".join(parts)


# ---------- DATABASE ----------
def get_specializations():
    """Список уникальных специализаций врачей."""
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.cursor()
        cur.execute("SELECT DISTINCT specialization FROM doctors ORDER BY specialization;")
        return [row[0] for row in cur.fetchall()]


def get_doctors_by_specialization(spec: str):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, first_name, last_name, patronymic,
                   specialization, short_description, experience,
                   education, schedule, booking_url, photo_url
            FROM doctors
            WHERE specialization = ?
            ORDER BY last_name, first_name
            """,
            (spec,),
        )
        return cur.fetchall()


def get_doctor_by_id(doctor_id: int):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, first_name, last_name, patronymic,
                   specialization, short_description, experience,
                   education, schedule, booking_url, photo_url
            FROM doctors
            WHERE id = ?
            """,
            (doctor_id,),
        )
        return cur.fetchone()


# ---------- MARKUPS ----------
def start_markup():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("✅ Открыть меню", callback_data="go")]]
    )


def main_menu_markup():
    keyboard = [
        [InlineKeyboardButton("👨‍⚕️ Врачи по специализации", callback_data="specs")],
        [
            InlineKeyboardButton("🛎 Запись на приём (сайт)", url=BOOKING_SECTION_URL),
            InlineKeyboardButton("🌐 Сайт клиники", url=SITE_URL),
        ],
        [
            InlineKeyboardButton("🏥 О клинике", callback_data="about"),
            InlineKeyboardButton("📞 Контакты", callback_data="contacts"),
        ],
        [
            InlineKeyboardButton("🕒 Время работы", callback_data="time"),
            InlineKeyboardButton("📍 Как добраться", callback_data="location"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def back_to_menu_markup():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("⬅ В меню", callback_data="back")]]
    )


# ---------- SAFE EDIT HELPERS ----------
async def edit_to_text(query, context, text: str, reply_markup=None, parse_mode="HTML"):
    try:
        await query.message.edit_text(
            text=text,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except BadRequest:
        try:
            await query.message.delete()
        except Exception:
            pass
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=text,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )


async def edit_to_photo(
    query, context, photo: str, caption: str, reply_markup=None, parse_mode="HTML"
):
    try:
        await query.message.edit_media(
            media=InputMediaPhoto(media=photo, caption=caption, parse_mode=parse_mode),
            reply_markup=reply_markup,
        )
    except BadRequest:
        try:
            await query.message.delete()
        except Exception:
            pass
        await context.bot.send_photo(
            chat_id=query.message.chat_id,
            photo=photo,
            caption=caption,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
        )


# ---------- LOCATION CLEANUP ----------
async def delete_last_location_if_any(query, context):
    mid = context.chat_data.pop(LAST_LOCATION_MESSAGE_ID_KEY, None)
    if not mid:
        return
    try:
        await context.bot.delete_message(chat_id=query.message.chat_id, message_id=mid)
    except BadRequest:
        pass


# ---------- SCREENS ----------
async def show_main_menu(query, context):
    # главное меню: логотип + текст
    caption = main_menu_text()
    await edit_to_photo(
        query,
        context,
        photo=LOGO_URL,
        caption=caption,
        reply_markup=main_menu_markup(),
        parse_mode="HTML",
    )


async def show_specializations(query, context):
    specs = get_specializations()
    if not specs:
        await edit_to_text(
            query,
            context,
            text=f"❌ Специализации не найдены.\n{hr()}",
            reply_markup=back_to_menu_markup(),
            parse_mode="HTML",
        )
        return

    keyboard = []
    for spec in specs:
        keyboard.append(
            [InlineKeyboardButton(spec, callback_data=f"spec:{spec}")]
        )
    keyboard.append([InlineKeyboardButton("⬅ В меню", callback_data="back")])

    text = (
        f"👨‍⚕️ <b>Выбор специализации</b>\n"
        f"{hr()}\n"
        f"Выберите нужную специализацию врача."
    )
    await edit_to_text(
        query,
        context,
        text=text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="HTML",
    )


async def show_doctors_list(query, context, specialization: str):
    context.chat_data[LAST_DOCTORS_LIST_KEY] = f"spec:{specialization}"

    doctors = get_doctors_by_specialization(specialization)
    title = f"👨‍⚕️ <b>{safe_html(specialization)}</b>"

    if not doctors:
        await edit_to_text(
            query,
            context,
            text=f"{title}\n{hr()}\n❌ Врачи этой специализации не найдены.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🛎 Записаться на приём (сайт)", url=BOOKING_SECTION_URL)],
                    [InlineKeyboardButton("⬅ Назад к списку спец.", callback_data="specs")],
                    [InlineKeyboardButton("🏠 В меню", callback_data="back")],
                ]
            ),
            parse_mode="HTML",
        )
        return

    keyboard = []
    for row in doctors:
        doc_id = row[0]
        name_text = full_name(row)
        keyboard.append(
            [InlineKeyboardButton(name_text, callback_data=f"doctor:{doc_id}")]
        )

    keyboard.append(
        [
            InlineKeyboardButton("⬅ К специализациям", callback_data="specs"),
            InlineKeyboardButton("🏠 В меню", callback_data="back"),
        ]
    )

    await edit_to_text(
        query,
        context,
        text=f"{title}\n{hr()}\nНажмите на врача, чтобы открыть карточку.",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="HTML",
    )


async def show_doctor_card(query, context, doctor_id: int):
    row = get_doctor_by_id(doctor_id)
    if not row:
        await edit_to_text(
            query,
            context,
            text=f"❌ Врач не найден.\n{hr()}",
            reply_markup=back_to_menu_markup(),
            parse_mode="HTML",
        )
        return

    (
        _id,
        first_name,
        last_name,
        patronymic,
        specialization,
        short_description,
        experience,
        education,
        schedule,
        booking_url,
        photo_url,
    ) = row

    name_h = safe_html(full_name(row))
    spec_h = safe_html(specialization)
    short_desc_h = safe_html(short_description) if short_description else "—"
    exp_h = safe_html(experience) if experience else "—"
    edu_h = safe_html(education) if education else "—"
    schedule_h = safe_html(schedule) if schedule else "—"

    caption = (
        f"👨‍⚕️ <b>{name_h}</b>\n"
        f"{hr()}\n"
        f"📌 <b>Специализация</b>: {spec_h}\n"
        f"🧪 <b>Стаж</b>: {exp_h}\n"
        f"🎓 <b>Образование</b>:\n{edu_h}\n"
        f"🕒 <b>График приёма</b>:\n{schedule_h}\n"
        f"{hr()}\n"
        f"📝 <b>Кратко о враче</b>:\n{short_desc_h}"
    )

    last_list = context.chat_data.get(LAST_DOCTORS_LIST_KEY, "specs")

    buttons = []
    if booking_url:
        buttons.append(
            [InlineKeyboardButton("🛎 Записаться к врачу (сайт)", url=str(booking_url))]
        )

    buttons.append(
        [
            InlineKeyboardButton("⬅ К списку врачей", callback_data=last_list),
            InlineKeyboardButton("🏠 В меню", callback_data="back"),
        ]
    )

    await edit_to_photo(
        query,
        context,
        photo=photo_url,
        caption=caption,
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode="HTML",
    )


async def show_contacts(query, context):
    phone_link = (
        PHONE_TEXT.replace(" ", "")
        .replace("(", "")
        .replace(")", "")
        .replace("-", "")
    )
    text = (
        f"📞 <b>Контакты</b>\n"
        f"{hr()}\n"
        f"📱 <b>Call-центр</b>: "
        f"<a href=\"tel:{safe_html(phone_link)}\">{safe_html(PHONE_TEXT)}</a>\n"
        f"✉️ <b>Email</b>: "
        f"<a href=\"mailto:{safe_html(EMAIL_TEXT)}\">{safe_html(EMAIL_TEXT)}</a>\n"
        f"📍 <b>Адрес</b>: {safe_html(ADDRESS_TEXT)}\n"
        f"🕒 <b>Время работы</b>:\n{safe_html(WORKING_HOURS_TEXT)}"
    )
    await edit_to_text(
        query,
        context,
        text=text,
        reply_markup=back_to_menu_markup(),
        parse_mode="HTML",
    )


async def show_time(query, context):
    now = datetime.now(TZ)
    text = (
        f"🕒 <b>Местное время (Самара)</b>\n"
        f"{hr()}\n"
        f"📅 {now:%d.%m.%Y}\n"
        f"⏰ {now:%H:%M}\n"
    )
    await edit_to_text(
        query,
        context,
        text=text,
        reply_markup=back_to_menu_markup(),
        parse_mode="HTML",
    )


async def show_location(query, context):
    loc_msg = await context.bot.send_location(
        chat_id=query.message.chat_id,
        latitude=LAT,
        longitude=LON,
    )
    context.chat_data[LAST_LOCATION_MESSAGE_ID_KEY] = loc_msg.message_id

    directions_url = (
        f"https://www.google.com/maps/dir/?api=1&destination={LAT},{LON}"
    )

    text = (
        f"📍 <b>Как добраться</b>\n"
        f"{hr()}\n"
        f"Адрес: {safe_html(ADDRESS_TEXT)}\n\n"
        f"Нажмите кнопку ниже — откроется карта с построением маршрута."
    )

    rm = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🧭 Построить маршрут", url=directions_url)],
            [InlineKeyboardButton("⬅ В меню", callback_data="back")],
        ]
    )

    await edit_to_text(query, context, text=text, reply_markup=rm, parse_mode="HTML")


async def show_about(query, context):
    text = (
        f"🏥 <b>О клинике</b>\n"
        f"{hr()}\n"
        f"Клиника «Медгард» в Самаре.\n"
        f"Подробнее на сайте:\n{safe_html(ABOUT_URL)}"
    )
    await edit_to_text(
        query,
        context,
        text=text,
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🌐 О клинике (сайт)", url=ABOUT_URL)],
                [InlineKeyboardButton("⬅ В меню", callback_data="back")],
            ]
        ),
        parse_mode="HTML",
    )


# ---------- HANDLERS ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        f"🏥 <b>{CLINIC_NAME}</b>\n"
        f"{hr()}\n"
        f"Бот поможет подобрать врача по специализации, "
        f"посмотреть краткую информацию и перейти к записи на приём.\n\n"
        f"Нажмите кнопку ниже, чтобы начать."
    )
    await update.message.reply_photo(
        photo=LOGO_URL,
        caption=text,
        parse_mode="HTML",
        reply_markup=start_markup(),
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data

    await query.answer()

    if data == "go":
        await show_main_menu(query, context)

    elif data == "back":
        await delete_last_location_if_any(query, context)
        await show_main_menu(query, context)

    elif data == "specs":
        await show_specializations(query, context)

    elif data.startswith("spec:"):
        spec = data.split(":", 1)[1]
        await show_doctors_list(query, context, specialization=spec)

    elif data.startswith("doctor:"):
        doctor_id = int(data.split(":", 1)[1])
        row = get_doctor_by_id(doctor_id)
        if row:
            # короткий alert
            name_alert = full_name(row)
            specialization = row[4]
            experience = row[6]
            alert_text = (
                f"{name_alert}\n"
                f"{specialization}\n"
                f"Стаж: {experience}"
            )
            alert_text = str(alert_text)[:200]
            try:
                await query.answer(text=alert_text, show_alert=True)
            except Exception:
                pass

        await show_doctor_card(query, context, doctor_id)

    elif data == "contacts":
        await show_contacts(query, context)

    elif data == "time":
        await show_time(query, context)

    elif data == "location":
        await show_location(query, context)

    elif data == "about":
        await show_about(query, context)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.exception("Ошибка:", exc_info=context.error)


def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_error_handler(error_handler)

    print("Бот запущен")
    app.run_polling()


if __name__ == "__main__":
    main()
