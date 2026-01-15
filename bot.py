import os
import logging
import sqlite3
from contextlib import closing

from dotenv import load_dotenv
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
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
BOOKING_SECTION_URL = "https://samara.medguard.ru/record/"
ABOUT_URL = "https://samara.medguard.ru/about/"

ADDRESS_TEXT = "г. Самара, ул. Гагарина, 20Б"
WORKING_HOURS_TEXT = (
    "пн.-пт. с 8:00 до 20:00\n"
    "сб.-вс. с 8:00 до 15:00"
)
PHONE_TEXT = "8 (846) 260-76-76"
EMAIL_TEXT = "office@medguard.ru"

LOGO_URL = "https://ul.medguard.ru/upload/medguard.jpg"

# ссылка для Яндекс.Карт с адресом клиники
YANDEX_MAPS_URL = "https://yandex.ru/maps/?text=Самара,+Гагарина+20Б"

SPECIALIZATIONS_CACHE: list[str] = []

LAST_BOT_MESSAGE_ID = "last_bot_message_id"

# ---------- UI HELPERS ----------
def hr() -> str:
    return " "


def safe_html(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main_menu_text() -> str:
    return (
        f"🏥 <b>{CLINIC_NAME}</b>\n"
                f"{hr()}\n"
        f"Бот клиники «Медгард». Здесь можно:\n"
        f"• подобрать врача по специализации;\n"
        f"• посмотреть краткую информацию о приёме;\n"
        f"• перейти к онлайн-записи или контактам клиники."
    )


def full_name(row) -> str:
    _id, first_name, last_name, patronymic, *_ = row
    parts = [p for p in [last_name, first_name, patronymic] if p]
    return " ".join(parts)


# ---------- DATABASE ----------
def get_specializations():
    global SPECIALIZATIONS_CACHE
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT DISTINCT specialization FROM doctors ORDER BY specialization;"
        )
        SPECIALIZATIONS_CACHE = [row[0] for row in cur.fetchall()]
    return SPECIALIZATIONS_CACHE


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
            InlineKeyboardButton("🧭 Как добраться", callback_data="route"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def back_to_menu_markup():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("⬅ В меню", callback_data="back")]]
    )


# ---------- CLEAN SEND HELPERS ----------
async def send_clean_message(context, chat_id: int, text: str, reply_markup=None):
    chat_data = context.chat_data
    last_mid = chat_data.get(LAST_BOT_MESSAGE_ID)
    if last_mid:
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=last_mid)
        except Exception:
            pass

    msg = await context.bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=reply_markup,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    chat_data[LAST_BOT_MESSAGE_ID] = msg.message_id


async def send_clean_photo(context, chat_id: int, photo: str, caption: str, reply_markup=None):
    chat_data = context.chat_data
    last_mid = chat_data.get(LAST_BOT_MESSAGE_ID)
    if last_mid:
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=last_mid)
        except Exception:
            pass

    msg = await context.bot.send_photo(
        chat_id=chat_id,
        photo=photo,
        caption=caption,
        parse_mode="HTML",
        reply_markup=reply_markup,
    )
    chat_data[LAST_BOT_MESSAGE_ID] = msg.message_id


# ---------- SCREENS ----------
async def show_main_menu_from_message(message, context):
    caption = main_menu_text()
    await send_clean_photo(
        context,
        chat_id=message.chat_id,
        photo=LOGO_URL,
        caption=caption,
        reply_markup=main_menu_markup(),
    )


async def show_main_menu_from_query(query, context):
    caption = main_menu_text()
    await send_clean_photo(
        context,
        chat_id=query.message.chat_id,
        photo=LOGO_URL,
        caption=caption,
        reply_markup=main_menu_markup(),
    )


async def show_specializations(query, context):
    specs = get_specializations()
    if not specs:
        await send_clean_message(
            context,
            chat_id=query.message.chat_id,
            text=f"❌ Специализации не найдены.\n{hr()}",
            reply_markup=back_to_menu_markup(),
        )
        return

    keyboard = []
    for idx, spec in enumerate(specs):
        keyboard.append([InlineKeyboardButton(spec, callback_data=f"specid:{idx}")])
    keyboard.append([InlineKeyboardButton("⬅ В меню", callback_data="back")])

    text = (
        f"👨‍⚕️ <b>Выбор специализации</b>\n"
        f"{hr()}\n"
        f"Выберите нужную специализацию врача."
    )
    await send_clean_message(
        context,
        chat_id=query.message.chat_id,
        text=text,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def show_first_doctor_in_spec(query, context, specialization: str):
    doctors = get_doctors_by_specialization(specialization)
    if not doctors:
        await send_clean_message(
            context,
            chat_id=query.message.chat_id,
            text=(
                f"👨‍⚕️ <b>{safe_html(specialization)}</b>\n"
                f"{hr()}\n"
                f"❌ Врачи этой специализации не найдены."
            ),
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "🛎 Записаться на приём (сайт)", url=BOOKING_SECTION_URL
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            "⬅ Назад к специализациям", callback_data="specs"
                        )
                    ],
                    [InlineKeyboardButton("🏠 В меню", callback_data="back")],
                ]
            ),
        )
        return

    first_doctor_id = doctors[0][0]
    await show_doctor_card(query, context, first_doctor_id)


async def show_doctor_card(query, context, doctor_id: int):
    row = get_doctor_by_id(doctor_id)
    if not row:
        await send_clean_message(
            context,
            chat_id=query.message.chat_id,
            text=f"❌ Врач не найден.\n{hr()}",
            reply_markup=back_to_menu_markup(),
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
        f"📝 <b>Кратко о специализации</b>:\n{short_desc_h}"
    )

    buttons = []
    if booking_url:
        buttons.append(
            [InlineKeyboardButton("🛎 Записаться к врачу (сайт)", url=str(booking_url))]
        )

    buttons.append(
        [
            InlineKeyboardButton("⬅ К специализациям", callback_data="specs"),
            InlineKeyboardButton("🏠 В меню", callback_data="back"),
        ]
    )

    await send_clean_photo(
        context,
        chat_id=query.message.chat_id,
        photo=photo_url,
        caption=caption,
        reply_markup=InlineKeyboardMarkup(buttons),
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
    await send_clean_message(
        context,
        chat_id=query.message.chat_id,
        text=text,
        reply_markup=back_to_menu_markup(),
    )


async def show_about(query, context):
    text = (
        f"🏥 <b>О клинике</b>\n"
        f"{hr()}\n"
        f"Возможности и оснащение многопрофильного лечебно-диагностического "
        f"комплекса «Медгард» позволяют комплексно подходить к вопросам диагностики "
        f"и лечения пациентов, проводя все необходимые процедуры в одном месте.\n\n"
        f"Лабораторная, ультразвуковая, лучевая, эндоскопическая и функциональная "
        f"диагностика, врачи более чем пяти десятков специальностей, оснащённые "
        f"операционные и круглосуточный стационар позволяют решать самые сложные "
        f"задачи и делать всё необходимое для сохранения и восстановления здоровья.\n\n"
        f"Поликлиника для детей и взрослых, КТ, МРТ, УЗИ, собственная лаборатория, "
        f"врачи более чем 40 специальностей — для крепкого здоровья всех членов семьи.\n"
        f"<b>Медгард: лечиться, а не ходить по врачам!</b>\n\n"
        f"💬 <b>Вопросы врачебного приёма, рекомендаций и назначений</b>:\n"
        f"Главный врач, кардиолог, к.м.н. Андрей Геннадьевич Мокеев,\n"
        f"каб. 604, телефон приёмной: 260-09-35\n\n"
        f"💬 <b>Вопросы сестринского дела и санитарного режима</b>:\n"
        f"Заместитель главного врача по работе со средним медицинским персоналом "
        f"Оксана Петровна Пензина,\n"
        f"каб. 605, телефон приёмной: 260-09-35"
    )
    await send_clean_message(
        context,
        chat_id=query.message.chat_id,
        text=text,
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("⬅ В меню", callback_data="back")]]
        ),
    )


async def show_route(query, context):
    text = (
        f"🧭 <b>Как добраться</b>\n"
        f"{hr()}\n"
        f"Адрес: {safe_html(ADDRESS_TEXT)}\n\n"
        f"Нажмите кнопку ниже — откроется Яндекс.Карта с клиникой."
    )
    await send_clean_message(
        context,
        chat_id=query.message.chat_id,
        text=text,
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🗺 Открыть в Яндекс.Картах", url=YANDEX_MAPS_URL)],
                [InlineKeyboardButton("⬅ В меню", callback_data="back")],
            ]
        ),
    )


# ---------- HANDLERS ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await show_main_menu_from_message(update.message, context)


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data

    await query.answer()

    if data == "back":
        await show_main_menu_from_query(query, context)

    elif data == "specs":
        await show_specializations(query, context)

    elif data.startswith("specid:"):
        idx = int(data.split(":", 1)[1])
        specs = SPECIALIZATIONS_CACHE
        if 0 <= idx < len(specs):
            spec = specs[idx]
            await show_first_doctor_in_spec(query, context, specialization=spec)
        else:
            await query.answer("Специализация не найдена", show_alert=True)

    elif data.startswith("doctor:"):
        doctor_id = int(data.split(":", 1)[1])
        row = get_doctor_by_id(doctor_id)
        if row:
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

    elif data == "about":
        await show_about(query, context)

    elif data == "route":
        await show_route(query, context)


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
