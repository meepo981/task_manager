import asyncio
import logging
import os
import random
import re
import sqlite3
from contextlib import suppress
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import Bot,Dispatcher,types,html,F
from aiogram.filters import Command 
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.enums import ParseMode
from aiogram.types import FSInputFile



logging.basicConfig(level=logging.INFO)# логирование 

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("RAILWAY_VOLUME_MOUNT_PATH", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
TOKEN_FILE_PATH = BASE_DIR / "token.txt"
DB_PATH = DATA_DIR / "tasks.db"
APP_TIMEZONE_NAME = os.getenv("APP_TIMEZONE", "Europe/Moscow")


def load_timezone():
    try:
        return ZoneInfo(APP_TIMEZONE_NAME)
    except ZoneInfoNotFoundError:
        logging.warning("Таймзона %s не найдена, использую UTC", APP_TIMEZONE_NAME)
        return ZoneInfo("UTC")


def get_now():
    return datetime.now(APP_TIMEZONE)


def get_today():
    return get_now().date()


def load_token():
    token = os.getenv("TOKEN")
    if token:
        return token.strip()

    if TOKEN_FILE_PATH.exists():
        return TOKEN_FILE_PATH.read_text(encoding="utf-8").strip()

    raise RuntimeError(
        "Не найден TOKEN в переменных окружения и отсутствует token.txt"
    )


APP_TIMEZONE = load_timezone()
TOKEN = load_token()

conn = sqlite3.connect(DB_PATH)
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    title TEXT,
    type TEXT,
    status INTEGER,
    start_time TEXT,
    end_time TEXT
)               
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    period TEXT,
    title TEXT,
    status INTEGER DEFAULT 0,
    created_at TEXT,
    UNIQUE(user_id, period)
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS notification_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    notify_key TEXT,
    created_at TEXT,
    UNIQUE(user_id, notify_key)
)
""")

conn.commit()


def ensure_tasks_time_columns():
    cursor.execute("PRAGMA table_info(tasks)")
    columns = {column[1] for column in cursor.fetchall()}

    if "start_time" not in columns:
        cursor.execute("ALTER TABLE tasks ADD COLUMN start_time TEXT")

    if "end_time" not in columns:
        cursor.execute("ALTER TABLE tasks ADD COLUMN end_time TEXT")

    conn.commit()


def ensure_goals_status_column():
    cursor.execute("PRAGMA table_info(goals)")
    columns = {column[1] for column in cursor.fetchall()}

    if "status" not in columns:
        cursor.execute("ALTER TABLE goals ADD COLUMN status INTEGER DEFAULT 0")
        conn.commit()


ensure_tasks_time_columns()
ensure_goals_status_column()

bot = Bot(token=TOKEN)
dp = Dispatcher()
USER_ACTIONS = {}
CLEAR_MESSAGES_LIMIT = 200
MORNING_NOTIFICATION_HOUR = 8
SCHEDULER_POLL_SECONDS = 20

WEEK_DAYS = [
    ("monday", "Понедельник"),
    ("tuesday", "Вторник"),
    ("wednesday", "Среда"),
    ("thursday", "Четверг"),
    ("friday", "Пятница"),
    ("saturday", "Суббота"),
    ("sunday", "Воскресенье"),
]

WEEK_DAY_SHORT = {
    "monday": "ПН",
    "tuesday": "ВТ",
    "wednesday": "СР",
    "thursday": "ЧТ",
    "friday": "ПТ",
    "saturday": "СБ",
    "sunday": "ВС",
}

WEEKDAY_ALIASES = {
    "понедельник": "monday",
    "пн": "monday",
    "monday": "monday",
    "вторник": "tuesday",
    "вт": "tuesday",
    "tuesday": "tuesday",
    "среда": "wednesday",
    "ср": "wednesday",
    "wednesday": "wednesday",
    "четверг": "thursday",
    "чт": "thursday",
    "thursday": "thursday",
    "пятница": "friday",
    "пт": "friday",
    "friday": "friday",
    "суббота": "saturday",
    "сб": "saturday",
    "saturday": "saturday",
    "воскресенье": "sunday",
    "вс": "sunday",
    "sunday": "sunday",
}

GOAL_PERIOD_NAMES = {
    "month": "Месяц",
    "year": "Год",
}

GOAL_PERIOD_TEXT = {
    "month": "месяц",
    "year": "год",
}

GOAL_PERIOD_ALIASES = {
    "месяц": "month",
    "мес": "month",
    "month": "month",
    "год": "year",
    "year": "year",
}


def get_week_dates():
    today = get_today()
    monday = today - timedelta(days=today.weekday())
    return [monday + timedelta(days=offset) for offset in range(7)]


def parse_weekday(value: str):
    return WEEKDAY_ALIASES.get(value.strip().lower())


def parse_goal_period(value: str):
    return GOAL_PERIOD_ALIASES.get(value.strip().lower())


def get_today_weekday():
    return WEEK_DAYS[get_today().weekday()]


def get_weekday_info(day_key: str):
    for current_day_key, day_name in WEEK_DAYS:
        if current_day_key == day_key:
            return current_day_key, day_name
    return None


def resolve_requested_day(value: str):
    normalized_value = value.strip().lower()

    if normalized_value == "сегодня":
        return get_today_weekday()

    if normalized_value == "завтра":
        tomorrow = get_today() + timedelta(days=1)
        return WEEK_DAYS[tomorrow.weekday()]

    day_key = parse_weekday(value)
    if not day_key:
        return None

    return get_weekday_info(day_key)


def is_past_start_time_for_today(day_key: str, start_time: str):
    today_key, _ = get_today_weekday()
    if day_key != today_key:
        return False

    return start_time <= get_now().strftime("%H:%M")


def get_main_keyboard():
    kb = [
        [
            types.KeyboardButton(text="Сегодня"),
            types.KeyboardButton(text="Неделя")
        ],
        [
            types.KeyboardButton(text="Цель"),
            types.KeyboardButton(text="Добавить")
        ],
        [
            types.KeyboardButton(text="Удалить"),
            types.KeyboardButton(text="Сделано")
        ],
        [
            types.KeyboardButton(text="Очистить чат")
        ]
    ]
    return types.ReplyKeyboardMarkup(
        keyboard=kb,
        resize_keyboard=True,
        input_field_placeholder="Выбери действие"
    )


def get_day_selection_keyboard():
    kb = [
        [
            types.KeyboardButton(text="Сегодня"),
            types.KeyboardButton(text="Завтра")
        ],
        [
            types.KeyboardButton(text="Понедельник"),
            types.KeyboardButton(text="Вторник")
        ],
        [
            types.KeyboardButton(text="Среда"),
            types.KeyboardButton(text="Четверг")
        ],
        [
            types.KeyboardButton(text="Пятница"),
            types.KeyboardButton(text="Суббота")
        ],
        [
            types.KeyboardButton(text="Воскресенье")
        ],
        [
            types.KeyboardButton(text="Назад")
        ]
    ]
    return types.ReplyKeyboardMarkup(
        keyboard=kb,
        resize_keyboard=True,
        input_field_placeholder="Выбери день для задачи"
    )


def get_goal_keyboard():
    kb = [
        [
            types.KeyboardButton(text="Месяц"),
            types.KeyboardButton(text="Год")
        ],
        [
            types.KeyboardButton(text="Сделана"),
            types.KeyboardButton(text="Не сделана")
        ],
        [
            types.KeyboardButton(text="Удалить цель")
        ],
        [
            types.KeyboardButton(text="Назад")
        ]
    ]
    return types.ReplyKeyboardMarkup(
        keyboard=kb,
        resize_keyboard=True,
        input_field_placeholder="Выбери действие для цели"
    )


def clear_user_action(user_id: int):
    USER_ACTIONS.pop(user_id, None)


def set_user_action(user_id: int, action: str):
    USER_ACTIONS[user_id] = action


def parse_task_with_time(text: str):
    match = re.fullmatch(r"(\d{2}:\d{2})-(\d{2}:\d{2})\s+(.+)", text.strip())
    if not match:
        return None

    start_time, end_time, title = match.groups()

    try:
        start_hours, start_minutes = map(int, start_time.split(":"))
        end_hours, end_minutes = map(int, end_time.split(":"))
    except ValueError:
        return None

    if not (
        0 <= start_hours <= 23 and
        0 <= start_minutes <= 59 and
        0 <= end_hours <= 23 and
        0 <= end_minutes <= 59
    ):
        return None

    if (end_hours, end_minutes) <= (start_hours, start_minutes):
        return None

    return start_time, end_time, title.strip()


def format_task_text(
    task_id: int,
    title: str,
    status: int,
    start_time: str | None = None,
    end_time: str | None = None,
    display_number: int | None = None,
):
    status_icon = "✅" if status else "❌"
    task_number = display_number if display_number is not None else task_id
    if start_time and end_time:
        return f"  • {task_number}. {start_time}-{end_time} | {title} {status_icon}"
    return f"  • {task_number}. {title} {status_icon}"

GIFS = [
    BASE_DIR / "gifs" / "start_1.gif",
    BASE_DIR / "gifs" / "start_2.gif",
    BASE_DIR / "gifs" / "start_3.gif",
    BASE_DIR / "gifs" / "start_4.gif",
    BASE_DIR / "gifs" / "start_5.gif",
]
AVAILABLE_GIFS = [gif_path for gif_path in GIFS if gif_path.exists()]

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    if AVAILABLE_GIFS:
        gif_path = random.choice(AVAILABLE_GIFS)
        animation = FSInputFile(str(gif_path))
        try:
            await message.answer_animation(animation)
        except (TelegramBadRequest, TelegramRetryAfter, FileNotFoundError) as ex:
            logging.warning("Не удалось отправить стартовую gif: %s", ex)

    clear_user_action(message.from_user.id)
    await message.answer(
        f"Hello, {html.bold(html.quote(message.from_user.full_name))}",
        parse_mode=ParseMode.HTML,
        reply_markup=get_main_keyboard()
    )




async def add_week_task_for_day(
    user_id: int,
    day_key: str,
    title: str,
    start_time: str | None = None,
    end_time: str | None = None,
):
    cursor.execute(
        """
        INSERT INTO tasks (user_id, title, type, status, start_time, end_time)
        VALUES (?, ?, ?, 0, ?, ?)
        """,
        (user_id, title, f"week_{day_key}", start_time, end_time)
    )
    conn.commit()


async def mark_week_task_done(user_id: int, task_id: int, day_key: str | None = None):
    if day_key is None:
        cursor.execute(
            "UPDATE tasks SET status = 1 WHERE id=? AND user_id=? AND type LIKE ?",
            (task_id, user_id, "week_%")
        )
    else:
        cursor.execute(
            "UPDATE tasks SET status = 1 WHERE id=? AND user_id=? AND type=?",
            (task_id, user_id, f"week_{day_key}")
        )
    conn.commit()
    return cursor.rowcount


async def delete_week_task(user_id: int, task_id: int, day_key: str | None = None):
    if day_key is None:
        cursor.execute(
            "DELETE FROM tasks WHERE id=? AND user_id=? AND type LIKE ?",
            (task_id, user_id, "week_%")
        )
    else:
        cursor.execute(
            "DELETE FROM tasks WHERE id=? AND user_id=? AND type=?",
            (task_id, user_id, f"week_{day_key}")
        )
    conn.commit()
    return cursor.rowcount


async def safe_delete_message(bot: Bot, chat_id: int, message_id: int):
    try:
        await bot.delete_message(chat_id, message_id)
    except TelegramBadRequest:
        pass


async def save_goal(user_id: int, period: str, title: str):
    cursor.execute(
        """
        INSERT INTO goals (user_id, period, title, status, created_at)
        VALUES (?, ?, ?, 0, ?)
        ON CONFLICT(user_id, period) DO UPDATE SET
            title=excluded.title,
            status=0,
            created_at=excluded.created_at
        """,
        (user_id, period, title, get_today().isoformat())
    )
    conn.commit()


async def update_goal_status(user_id: int, period: str, status: int):
    cursor.execute(
        "UPDATE goals SET status=? WHERE user_id=? AND period=?",
        (status, user_id, period)
    )
    conn.commit()
    return cursor.rowcount


async def delete_goal(user_id: int, period: str):
    cursor.execute(
        "DELETE FROM goals WHERE user_id=? AND period=?",
        (user_id, period)
    )
    conn.commit()
    return cursor.rowcount


async def get_goals_text(user_id: int):
    cursor.execute(
        """
        SELECT period, title, COALESCE(status, 0)
        FROM goals
        WHERE user_id=?
        ORDER BY CASE period
            WHEN 'month' THEN 1
            WHEN 'year' THEN 2
            ELSE 3
        END
        """,
        (user_id,)
    )
    goals = cursor.fetchall()

    if not goals:
        return "Цели пока не добавлены."

    lines = ["Твои цели:"]
    for period, title, status in goals:
        status_icon = "✅" if status else "❌"
        lines.append(f"{GOAL_PERIOD_NAMES.get(period, period)}: {title} {status_icon}")

    return "\n".join(lines)


async def send_goals_menu(message: types.Message, header_text: str | None = None):
    clear_user_action(message.from_user.id)
    goals_text = await get_goals_text(message.from_user.id)

    lines = []
    if header_text:
        lines.extend([header_text, ""])

    lines.extend([
        goals_text,
        "",
        "Месяц/Год — добавить или обновить цель",
        "Сделана/Не сделана — поменять статус",
        "Удалить цель — убрать цель",
    ])

    await message.answer(
        "\n".join(lines).strip(),
        reply_markup=get_goal_keyboard()
    )


async def apply_goal_period_action(message: types.Message, period: str):
    action = USER_ACTIONS.get(message.from_user.id)
    period_text = GOAL_PERIOD_TEXT[period]

    if action == "goal_done_select_period":
        updated_rows = await update_goal_status(message.from_user.id, period, 1)
        if updated_rows == 0:
            await message.answer(
                f"Цель на {period_text} не найдена",
                reply_markup=get_goal_keyboard()
            )
            return True

        await send_goals_menu(message, f"✅ Цель на {period_text} отмечена выполненной")
        return True

    if action == "goal_not_done_select_period":
        updated_rows = await update_goal_status(message.from_user.id, period, 0)
        if updated_rows == 0:
            await message.answer(
                f"Цель на {period_text} не найдена",
                reply_markup=get_goal_keyboard()
            )
            return True

        await send_goals_menu(message, f"❌ Цель на {period_text} отмечена как не выполненная")
        return True

    if action == "goal_delete_select_period":
        deleted_rows = await delete_goal(message.from_user.id, period)
        if deleted_rows == 0:
            await message.answer(
                f"Цель на {period_text} не найдена",
                reply_markup=get_goal_keyboard()
            )
            return True

        await send_goals_menu(message, f"🗑 Цель на {period_text} удалена")
        return True

    return False


def get_today_tasks(user_id: int):
    day_key, day_name = get_today_weekday()
    cursor.execute(
        """
        SELECT id, title, status, start_time, end_time
        FROM tasks
        WHERE user_id=? AND type=?
        ORDER BY start_time IS NULL, start_time, id
        """,
        (user_id, f"week_{day_key}")
    )
    return day_key, day_name, cursor.fetchall()


def resolve_today_task_id(user_id: int, task_number: int):
    if task_number < 1:
        return None

    _, _, tasks = get_today_tasks(user_id)
    if task_number > len(tasks):
        return None

    return tasks[task_number - 1][0]


def get_today_task_number(user_id: int, task_id: int):
    _, _, tasks = get_today_tasks(user_id)
    for index, task in enumerate(tasks, start=1):
        if task[0] == task_id:
            return index
    return None


def build_today_tasks_text(user_id: int):
    today = get_today()
    day_key, day_name, week_tasks = get_today_tasks(user_id)
    day_short = WEEK_DAY_SHORT[day_key]
    day_date = today.strftime("%d.%m.%Y")

    if not week_tasks:
        return f"На сегодня задач нету\n\n{day_short}. {day_name} ({day_date})"

    lines = [f"Задачи на сегодня:\n{day_short}. {day_name} ({day_date})\n"]
    for index, (task_id, title, status, start_time, end_time) in enumerate(week_tasks, start=1):
        lines.append(
            format_task_text(
                task_id,
                title,
                status,
                start_time,
                end_time,
                display_number=index,
            )
        )

    return "\n".join(lines).strip()


def try_mark_notification_sent(user_id: int, notify_key: str):
    cursor.execute(
        """
        INSERT OR IGNORE INTO notification_logs (user_id, notify_key, created_at)
        VALUES (?, ?, ?)
        """,
        (user_id, notify_key, get_now().isoformat())
    )
    conn.commit()
    return cursor.rowcount > 0


async def send_message_safe(chat_id: int, text: str):
    try:
        await bot.send_message(chat_id, text, reply_markup=get_main_keyboard())
    except TelegramBadRequest:
        pass


async def send_morning_today_tasks():
    today_key, _, = get_today_weekday()
    today_str = get_today().isoformat()

    cursor.execute(
        "SELECT DISTINCT user_id FROM tasks WHERE type=?",
        (f"week_{today_key}",)
    )
    users = cursor.fetchall()

    for (user_id,) in users:
        notify_key = f"daily:{today_str}"
        if not try_mark_notification_sent(user_id, notify_key):
            continue

        text = "Доброе утро!\n\n" + build_today_tasks_text(user_id)
        await send_message_safe(user_id, text)


async def send_task_time_notifications():
    now = get_now().strftime("%H:%M")
    today_key, _ = get_today_weekday()
    today_str = get_today().isoformat()

    cursor.execute(
        """
        SELECT id, user_id, title, status, start_time, end_time
        FROM tasks
        WHERE type=?
        """,
        (f"week_{today_key}",)
    )
    tasks = cursor.fetchall()

    for task_id, user_id, title, status, start_time, end_time in tasks:
        if start_time == now:
            notify_key = f"start:{task_id}:{today_str}"
            if try_mark_notification_sent(user_id, notify_key):
                task_number = get_today_task_number(user_id, task_id)
                text = (
                    "Напоминание: время делать задание.\n\n" +
                    format_task_text(
                        task_id,
                        title,
                        status,
                        start_time,
                        end_time,
                        display_number=task_number,
                    ).strip()
                )
                await send_message_safe(user_id, text)

        if end_time == now and not status:
            notify_key = f"end:{task_id}:{today_str}"
            if try_mark_notification_sent(user_id, notify_key):
                task_number = get_today_task_number(user_id, task_id)
                text = (
                    "Время задачи закончилось.\n"
                    "Ты сделал таск?\n\n" +
                    format_task_text(
                        task_id,
                        title,
                        status,
                        start_time,
                        end_time,
                        display_number=task_number,
                    ).strip() +
                    "\n\nЕсли сделал, нажми `Сделано задание` и отправь номер."
                )
                await send_message_safe(user_id, text)


async def notification_scheduler():
    while True:
        try:
            now = get_now()

            if now.hour == MORNING_NOTIFICATION_HOUR and now.minute == 0:
                await send_morning_today_tasks()

            await send_task_time_notifications()
        except Exception:
            logging.exception("Ошибка в scheduler")

        await asyncio.sleep(SCHEDULER_POLL_SECONDS)


async def send_today_tasks_list(message: types.Message):
    clear_user_action(message.from_user.id)
    await message.answer(build_today_tasks_text(message.from_user.id))


async def send_week_tasks_list(message: types.Message):
    clear_user_action(message.from_user.id)
    cursor.execute(
        """
        SELECT id, title, type, status, start_time, end_time
        FROM tasks
        WHERE user_id=? AND type LIKE ?
        ORDER BY start_time IS NULL, start_time, id
        """,
        (message.from_user.id, "week_%")
    )
    tasks = cursor.fetchall()

    grouped_tasks = {day_key: [] for day_key, _ in WEEK_DAYS}
    for task_id, title, task_type, status, start_time, end_time in tasks:
        day_key = task_type.replace("week_", "", 1)
        if day_key in grouped_tasks:
            grouped_tasks[day_key].append((task_id, title, status, start_time, end_time))

    week_dates = get_week_dates()
    today_key, today_name = get_today_weekday()
    today_index = get_today().weekday()
    today_date = week_dates[today_index].strftime("%d.%m.%Y")
    lines = [
        "Задания на неделю:",
        f"Сегодня: {WEEK_DAY_SHORT[today_key]}. {today_name} ({today_date})",
        ""
    ]

    for index, (day_key, day_name) in enumerate(WEEK_DAYS):
        day_date = week_dates[index].strftime("%d.%m.%Y")
        day_tasks = grouped_tasks[day_key]
        day_short = WEEK_DAY_SHORT[day_key]
        day_header = f"{day_short}. {day_name} ({day_date})"

        if day_key == today_key:
            day_header += " ☑️"

        lines.append(day_header)
        if not day_tasks:
            lines.append("  —")
        else:
            for task_id, title, status, start_time, end_time in day_tasks:
                lines.append(format_task_text(task_id, title, status, start_time, end_time))
        lines.append("")

    await message.answer("\n".join(lines).strip())


@dp.message(Command("list"))
async def list_tasks(message: types.Message):
    await send_today_tasks_list(message)


@dp.message(lambda message: message.text in {"Мои задания", "Мои задания сегодня", "Задание на сегодня", "Сегодня"})
async def my_tasks_button(message: types.Message):
    await send_today_tasks_list(message)


@dp.message(lambda message: message.text in {"Задание на неделю", "Задания на неделю", "Неделя"})
async def week_tasks_button(message: types.Message):
    await send_week_tasks_list(message)


@dp.message(lambda message: message.text == "Цель")
async def goal_button(message: types.Message):
    await send_goals_menu(message)


@dp.message(lambda message: message.text == "Назад")
async def back_button(message: types.Message):
    clear_user_action(message.from_user.id)
    await message.answer("Возвращаю в главное меню", reply_markup=get_main_keyboard())


@dp.message(lambda message: message.text == "Месяц")
async def goal_month_button(message: types.Message):
    handled = await apply_goal_period_action(message, "month")
    if handled:
        return

    clear_user_action(message.from_user.id)
    set_user_action(message.from_user.id, "add_goal_month")
    await message.answer(
        "Напиши цель на месяц",
        reply_markup=get_goal_keyboard()
    )


@dp.message(lambda message: message.text == "Год")
async def goal_year_button(message: types.Message):
    handled = await apply_goal_period_action(message, "year")
    if handled:
        return

    clear_user_action(message.from_user.id)
    set_user_action(message.from_user.id, "add_goal_year")
    await message.answer(
        "Напиши цель на год",
        reply_markup=get_goal_keyboard()
    )


@dp.message(lambda message: message.text == "Сделана")
async def goal_done_status_button(message: types.Message):
    clear_user_action(message.from_user.id)
    set_user_action(message.from_user.id, "goal_done_select_period")
    await message.answer(
        "Выбери период цели: Месяц или Год",
        reply_markup=get_goal_keyboard()
    )


@dp.message(lambda message: message.text == "Не сделана")
async def goal_not_done_status_button(message: types.Message):
    clear_user_action(message.from_user.id)
    set_user_action(message.from_user.id, "goal_not_done_select_period")
    await message.answer(
        "Выбери период цели: Месяц или Год",
        reply_markup=get_goal_keyboard()
    )


@dp.message(lambda message: message.text == "Удалить цель")
async def delete_goal_button(message: types.Message):
    clear_user_action(message.from_user.id)
    set_user_action(message.from_user.id, "goal_delete_select_period")
    await message.answer(
        "Выбери период цели: Месяц или Год",
        reply_markup=get_goal_keyboard()
    )


@dp.message(lambda message: message.text in {"Добавить задание", "Добавить"})
async def add_task_button(message: types.Message):
    clear_user_action(message.from_user.id)
    set_user_action(message.from_user.id, "select_day_for_add_task")
    await message.answer(
         "Выбери день, на который добавить задачу",
         reply_markup=get_day_selection_keyboard()
    )


@dp.message(lambda message: message.text in {"Удалить задание", "Удалить"})
async def delete_task_button(message: types.Message):
    clear_user_action(message.from_user.id)
    day_key, day_name = get_today_weekday()
    day_short = WEEK_DAY_SHORT[day_key]
    set_user_action(message.from_user.id, "delete_today_task")
    await message.answer(f"Напиши номер задачи на сегодня, которую удалить\n\n{day_short}. {day_name}")


@dp.message(lambda message: message.text in {"Сделано задание", "Сделано"})
async def done_task_button(message: types.Message):
    clear_user_action(message.from_user.id)
    day_key, day_name = get_today_weekday()
    day_short = WEEK_DAY_SHORT[day_key]
    set_user_action(message.from_user.id, "done_today_task")
    await message.answer(f"Напиши номер задачи на сегодня, которую отметить выполненной\n\n{day_short}. {day_name}")


@dp.message(lambda message: message.from_user.id in USER_ACTIONS)
async def process_user_action(message: types.Message):
    action = USER_ACTIONS.get(message.from_user.id)
    day_key, _ = get_today_weekday()
    text = message.text.strip()

    if action in {
        "goal_done_select_period",
        "goal_not_done_select_period",
        "goal_delete_select_period",
    }:
        period = parse_goal_period(text)
        if not period:
            await message.answer(
                "Напиши или выбери: Месяц / Год",
                reply_markup=get_goal_keyboard()
            )
            return

        await apply_goal_period_action(message, period)
        return

    if action == "add_goal_month":
        if not text:
            await message.answer("Напиши цель на месяц")
            return

        await save_goal(message.from_user.id, "month", text)
        await send_goals_menu(message, f"🎯 Цель на месяц сохранена:\n{text}")
        return

    if action == "add_goal_year":
        if not text:
            await message.answer("Напиши цель на год")
            return

        await save_goal(message.from_user.id, "year", text)
        await send_goals_menu(message, f"🎯 Цель на год сохранена:\n{text}")
        return

    if action == "select_day_for_add_task":
        selected_day = resolve_requested_day(text)
        if not selected_day:
            await message.answer(
                "Выбери: Сегодня, Завтра или любой день недели",
                reply_markup=get_day_selection_keyboard()
            )
            return

        selected_day_key, selected_day_name = selected_day
        selected_day_short = WEEK_DAY_SHORT[selected_day_key]
        set_user_action(message.from_user.id, f"add_task_for_day:{selected_day_key}")

        prompt_lines = [
            "Напиши задачу в формате:",
            "09:00-11:00 Сделать дз",
            "",
            f"{selected_day_short}. {selected_day_name}",
        ]
        if selected_day_key == day_key:
            prompt_lines.extend([
                "",
                "Для сегодняшнего дня нельзя указать уже прошедшее время начала.",
            ])

        await message.answer("\n".join(prompt_lines), reply_markup=get_main_keyboard())
        return

    if action.startswith("add_task_for_day:"):
        if not text:
            await message.answer("Напиши задачу в формате 09:00-11:00 Сделать дз")
            return

        task_data = parse_task_with_time(text)
        if not task_data:
            await message.answer(
                "Неправильный формат.\nНапиши так: 09:00-11:00 Сделать дз"
            )
            return

        start_time, end_time, title = task_data
        selected_day_key = action.split(":", 1)[1]
        selected_day_info = get_weekday_info(selected_day_key)
        if not selected_day_info:
            clear_user_action(message.from_user.id)
            await message.answer("Не удалось определить день задачи", reply_markup=get_main_keyboard())
            return

        _, selected_day_name = selected_day_info

        if is_past_start_time_for_today(selected_day_key, start_time):
            await message.answer(
                "Нельзя добавить задачу на сегодня на уже прошедшее время.\n"
                "Укажи время позже текущего."
            )
            return

        await add_week_task_for_day(
            message.from_user.id,
            selected_day_key,
            title,
            start_time,
            end_time,
        )
        clear_user_action(message.from_user.id)
        if selected_day_key == day_key:
            await message.answer("✅ Задача на сегодня добавлена")
            await send_today_tasks_list(message)
        else:
            await message.answer(f"✅ Задача на {selected_day_name.lower()} добавлена")
            await send_week_tasks_list(message)
        return

    try:
        task_number = int(text)
    except ValueError:
        await message.answer("Напиши номер числом, например: 1")
        return

    if action == "delete_today_task":
        task_id = resolve_today_task_id(message.from_user.id, task_number)
        if task_id is None:
            await message.answer("Задача на сегодня не найдена")
            return

        deleted_rows = await delete_week_task(message.from_user.id, task_id, day_key)
        if deleted_rows == 0:
            await message.answer("Задача на сегодня не найдена")
            return

        clear_user_action(message.from_user.id)
        await message.answer("🗑 Задача удалена")
        await send_today_tasks_list(message)
        return

    if action == "done_today_task":
        task_id = resolve_today_task_id(message.from_user.id, task_number)
        if task_id is None:
            await message.answer("Задача на сегодня не найдена")
            return

        updated_rows = await mark_week_task_done(message.from_user.id, task_id, day_key)
        if updated_rows == 0:
            await message.answer("Задача на сегодня не найдена")
            return

        clear_user_action(message.from_user.id)
        await message.answer("✅ Задача выполнена")
        await send_today_tasks_list(message)
        return




@dp.message(Command("done"))
async def done_task(message: types.Message):
    try:
        task_id = int(message.text.split()[1])
        updated_rows = await mark_week_task_done(message.from_user.id, task_id)
        if updated_rows == 0:
            await message.answer("Задача не найдена")
            return

        await message.answer("Выполнено")
    except (IndexError, ValueError):
        await message.answer("Используй /done 1")



@dp.message(Command("delete"))
async def delete_task(message: types.Message):
    try:
        task_id = int(message.text.split()[1])
        deleted_rows = await delete_week_task(message.from_user.id, task_id)
        if deleted_rows == 0:
            await message.answer("Задача не найдена")
            return

        await message.answer("Задача удалена")
    except (IndexError, ValueError):
        await message.answer("Используй /delete 1")



@dp.message(Command("clear"))
@dp.message(lambda message: message.text == "Очистить чат")
async def cmd_clear(message: types.Message, bot: Bot):
    clear_user_action(message.from_user.id)
    first_message_id = max(1, message.message_id - CLEAR_MESSAGES_LIMIT + 1)
    message_ids = list(range(first_message_id, message.message_id + 1))

    for index in range(0, len(message_ids), 25):
        chunk = message_ids[index:index + 25]
        await asyncio.gather(
            *(safe_delete_message(bot, message.chat.id, message_id) for message_id in chunk)
        )

    await bot.send_message(
        message.chat.id,
        "Чат очищен",
        reply_markup=get_main_keyboard()
    )



@dp.message(Command("task-weeks"))
async def cmd_weeks(message: types.Message):
    parts = message.text.split(maxsplit=2)

    if len(parts) < 3:
        await message.answer(
            "Используй: /task-weeks понедельник Купить продукты"
        )
        return

    day_key = parse_weekday(parts[1])
    if not day_key:
        await message.answer(
            "День недели не распознан. Пример: понедельник, вт, friday"
        )
        return

    title = parts[2].strip()
    if not title:
        await message.answer("Напиши текст задачи после дня недели")
        return

    await add_week_task_for_day(message.from_user.id, day_key, title)
    await message.answer("✅ Недельная задача добавлена")

async def main():
    scheduler_task = asyncio.create_task(notification_scheduler())
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler_task

if __name__ == "__main__":
    asyncio.run(main())

