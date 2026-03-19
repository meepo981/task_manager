import asyncio
import sqlite3
from aiogram import Bot,Dispatcher,types
from aiogram.filters import Command 
from aiogram.exceptions import TelegramBadRequest
 


with open("token.txt","r") as f:
    TOKEN = f.read().strip()

conn = sqlite3.connect("tasks.db")
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    title TEXT,
    type TEXT,
    status INTEGER
)               
""")

conn.commit()

bot = Bot(token=TOKEN)
dp = Dispatcher()


@dp.message(Command("add"))
async def add_task(message: types.Message):
    if len(message.text.split()) < 2:
        await message.answer("Используй: /add Сделать дз")
        return

    text = message.text.split(maxsplit=1)[1]

    cursor.execute(
        "INSERT INTO tasks (user_id , title, type, status) VALUES (?, ?, ?, 0)",
        (message.from_user.id, text, "day")
    )
    conn.commit()

    await message.answer("✅ Задача добавлена")


@dp.message(Command("list"))
async def list_tasks(message: types.Message):
    cursor.execute(
        'SELECT id, title, status FROM tasks WHERE user_id=?',
        (message.from_user.id,)
    )

    tasks = cursor.fetchall()

    if not tasks:
        await message.answer("Задач нету")
        return 
    
    text = " Твоя задача:\n\n"

    for task in tasks:
        status = "✅" if task[2] else "❌"
        text += f"{task[0]}.{task[1]} {status}\n"

    await message.answer(text)



@dp.message(Command("done"))
async def done_task(message: types.Message):
    try:
        task_id = int(message.text.split()[1])

        cursor.execute(
            "UPDATE tasks SET status = 1 WHERE id=? AND user_id=?",
            (task_id, message.from_user.id,)
        )
        conn.commit()

        if cursor.rowcount == 0:
            await message.answer("Задача не найдена")
            return

        await message.answer("Выполнено")
    except (IndexError, ValueError):
        await message.answer("Используй /done 1")

@dp.message(Command("delete"))
async def delete_task(message: types.Message):
    try:
        task_id = int(message.text.split()[1])

        cursor.execute(
            "DELETE FROM tasks WHERE id=? AND user_id=?",
            (task_id,message.from_user.id,)
        )
        conn.commit()

        if cursor.rowcount == 0:
            await message.answer("Задача не найдена")
            return

        await message.answer("Задача удалена")
    except (IndexError, ValueError):
        await message.answer("Используй /delete 1")



@dp.message(Command("clear"))
async def cmd_clear(message: types.Message, bot: Bot):
    for i in range(message.message_id - 1, 0, -1):
        try:
            await bot.delete_message(message.chat.id, i)
        except TelegramBadRequest:
            continue

    await bot.send_message(message.chat.id, "Чат очищен")
    await bot.delete_message(message.chat.id, message.message_id)


async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

