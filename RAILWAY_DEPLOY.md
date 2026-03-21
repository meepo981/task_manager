# Railway Deploy

## 1. Залей проект в GitHub
- В репозитории должны быть:
  - `Procfile`
  - `requirements.txt`
  - `task_manager/main.py`

## 2. Создай проект в Railway
- Открой Railway
- Нажми `New Project`
- Выбери `Deploy from GitHub repo`
- Подключи свой репозиторий

## 3. Настрой запуск
- Railway должен поднять один worker-процесс
- Если нужно вручную указать старт:
  - `cd task_manager && python main.py`

## 4. Добавь переменные окружения
- В сервисе открой `Variables`
- Добавь:
  - `TOKEN=твой_токен_бота`
  - `APP_TIMEZONE=Europe/Moscow`
  - `PYTHONUNBUFFERED=1`

## 5. Подключи постоянное хранилище для SQLite
- Добавь `Volume` к сервису
- Укажи mount path:
  - `/app/task_manager/data`

База будет храниться в volume и не пропадет после redeploy.

## 6. Проверь после деплоя
- Напиши боту `/start`
- Добавь задачу на сегодня
- Проверь, что задача остается после redeploy
- Проверь утренние и временные уведомления

## 7. Важно
- Не храни `token.txt` на Railway
- Если папки `task_manager/gifs/` нет, бот все равно запустится: он просто пропустит gif в `/start`
- Держи только один инстанс сервиса, иначе напоминания могут дублироваться
