#!/usr/bin/env python3
"""
Продвинутый бот мониторинга + автобронирования слотов на визу
Посольство Латвии в Москве — https://pieraksts.mfa.gov.lv/ru/moskva

Что делает:
- Каждую минуту проверяет наличие свободных слотов на «Оформление визы»
- Заполняет форму данными:
  Имя: Daniels
  Фамилия: Senins
  Email: usergandon@gmail.com
  Телефон: +37127012071
- Если слоты появились — пытается сразу забронировать первый доступный
- Подробно логирует все действия (консоль + файл visa_bot_logs.txt + Telegram)
- Работает по username @snak777 (пользователь должен написать боту /start)

Запуск:
1. pip install selenium python-telegram-bot
2. python latvia_visa_bot_advanced.py
3. Напиши боту /start с аккаунта @snak777
"""

import time
import logging
import json
import os
import asyncio          # ← добавь эту строку
from datetime import datetime
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from telegram import Bot, Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from telegram.error import TelegramError
import threading

# ==================== НАСТРОЙКИ ====================
TARGET_USERNAME = "snak777"          # без @

FIRST_NAME = "Сергей"
LAST_NAME = "Сенин"
EMAIL = "ser49200960@gmail.com"
PHONE = "+79121259141"

CHECK_INTERVAL = 60  # секунды
LOG_FILE = "visa_bot_logs.txt"
CHAT_ID_FILE = "saved_chat_id.txt"

# ===================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

bot = Bot(token=TELEGRAM_TOKEN)
target_chat_id = None


def load_chat_id():
    global target_chat_id
    if os.path.exists(CHAT_ID_FILE):
        try:
            with open(CHAT_ID_FILE, "r") as f:
                target_chat_id = int(f.read().strip())
            logger.info(f"Загружен сохранённый chat_id: {target_chat_id}")
        except Exception:
            pass


def save_chat_id(chat_id: int):
    global target_chat_id
    target_chat_id = chat_id
    with open(CHAT_ID_FILE, "w") as f:
        f.write(str(chat_id))
    logger.info(f"Сохранён chat_id: {chat_id}")


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    username = (user.username or "").lower()
    if username == TARGET_USERNAME.lower():
        save_chat_id(update.effective_chat.id)
        await update.message.reply_text(
            f"✅ Привет, @{username}!\n"
            "Бот запомнил тебя. Теперь буду присылать отчёты о слотах на визу."
        )
        logger.info(f"Пользователь @{username} авторизован, chat_id={update.effective_chat.id}")
    else:
        await update.message.reply_text("Этот бот только для @snak777.")


async def any_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    username = (user.username or "").lower()
    if username == TARGET_USERNAME.lower() and target_chat_id is None:
        save_chat_id(update.effective_chat.id)
        await update.message.reply_text("✅ Чат сохранён. Мониторинг запущен.")


def send_message(text: str):
    if not target_chat_id:
        logger.warning("chat_id ещё не известен — сообщение не отправлено")
        return

    async def _send():
        try:
            await bot.send_message(chat_id=target_chat_id, text=text, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Не удалось отправить сообщение: {e}")

    try:
        # Берём основной event loop бота и отправляем туда задачу
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.run_coroutine_threadsafe(_send(), loop)
        else:
            loop.run_until_complete(_send())
    except RuntimeError:
        # Если в потоке нет loop — создаём новый
        asyncio.run(_send())
    except Exception as e:
        logger.error(f"Ошибка отправки: {e}")


def create_driver():
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
    driver = webdriver.Chrome(options=options)
    driver.set_page_load_timeout(45)
    return driver


def try_book_slot(driver) -> str:
    report = []
    try:
        available_dates = driver.find_elements(
            By.CSS_SELECTOR,
            "td[data-date]:not(.cal-outside)"
        )
        available_dates = [d for d in available_dates if d.get_attribute("data-date")]

        if not available_dates:
            return "Слоты формально есть, но кликабельных дат не найдено."

        first_date = available_dates[0]
        date_value = first_date.get_attribute("data-date")
        report.append(f"Найдена доступная дата: {date_value}")
        logger.info(f"Кликаю по дате: {date_value}")

        driver.execute_script("arguments[0].click();", first_date)
        time.sleep(3)

        time_slots = driver.find_elements(
            By.CSS_SELECTOR,
            ".time-slot, .slot, button.time, [class*='time'], input[type='radio']"
        )
        if not time_slots:
            time_slots = driver.find_elements(By.CSS_SELECTOR, "button:not([disabled])")

        if time_slots:
            first_time = time_slots[0]
            time_text = first_time.text or first_time.get_attribute("value") or "неизвестно"
            report.append(f"Выбран слот времени: {time_text}")
            logger.info(f"Кликаю по времени: {time_text}")
            driver.execute_script("arguments[0].click();", first_time)
            time.sleep(2)
        else:
            report.append("Времена не найдены.")

        confirm_buttons = driver.find_elements(
            By.CSS_SELECTOR,
            "button.btn-next-step, button[type='submit']"
        )
        if confirm_buttons:
            btn = confirm_buttons[0]
            report.append("Нажимаю кнопку подтверждения...")
            logger.info("Нажимаю кнопку подтверждения брони")
            driver.execute_script("arguments[0].disabled = false; arguments[0].click();", btn)
            time.sleep(5)

            final_text = driver.find_element(By.TAG_NAME, "body").text
            report.append(f"Финальная страница:\n{final_text[:800]}")

            if any(word in final_text.lower() for word in ["успешно", "подтвержден", "забронирован", "success", "booked"]):
                report.append("✅ БРОНИРОВАНИЕ УСПЕШНО!")
            else:
                report.append("⚠️ Бронирование отправлено, но подтверждение не распознано. Проверь почту и сайт.")
        else:
            report.append("Кнопка подтверждения не найдена.")

    except Exception as e:
        report.append(f"Ошибка при попытке брони: {e}")
        logger.exception("Ошибка в try_book_slot")

    return "\n".join(report)


def check_and_book():
    driver = None
    log_lines = []
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_lines.append(f"\n{'='*50}\nПроверка: {now}")

    try:
        driver = create_driver()
        driver.get("https://pieraksts.mfa.gov.lv/ru/moskva")
        time.sleep(2)
        log_lines.append("Страница открыта")

        driver.find_element(By.NAME, "Persons[0][first_name]").send_keys(FIRST_NAME)
        driver.find_element(By.NAME, "Persons[0][last_name]").send_keys(LAST_NAME)
        driver.find_element(By.NAME, "e_mail").send_keys(EMAIL)
        driver.find_element(By.NAME, "e_mail_repeat").send_keys(EMAIL)
        driver.find_element(By.NAME, "phone").send_keys(PHONE)
        driver.find_element(By.CSS_SELECTOR, "button.btn-next-step").click()
        time.sleep(3)
        log_lines.append("Шаг 1 (личные данные) пройден")

        driver.find_element(By.CSS_SELECTOR, ".js-services").click()
        time.sleep(1)
        cb = driver.find_element(By.CSS_SELECTOR, "input[value='625']")
        driver.execute_script(
            "arguments[0].checked = true; arguments[0].dispatchEvent(new Event('change', {bubbles: true}));",
            cb
        )
        time.sleep(1)
        next_btn = driver.find_element(By.CSS_SELECTOR, "button.btn-next-step")
        driver.execute_script("arguments[0].disabled = false; arguments[0].click();", next_btn)
        time.sleep(5)
        log_lines.append("Шаг 2 (выбор услуги «Оформление визы») пройден")

        body_text = driver.find_element(By.TAG_NAME, "body").text
        log_lines.append(f"Текст календаря (фрагмент): {body_text[:300]}")

        no_slots_phrases = [
            "visi pieejamie laiki ir aizņemti",
            "все доступные времена заняты",
            "нет свободных",
        ]
        has_no_slots = any(phrase.lower() in body_text.lower() for phrase in no_slots_phrases)

        if has_no_slots:
            log_lines.append("Слотов нет.")
            logger.info("Слотов нет")
            return "Слотов нет", False

        log_lines.append("СЛОТЫ ОБНАРУЖЕНЫ! Начинаю бронирование...")
        logger.warning("СЛОТЫ ОБНАРУЖЕНЫ — попытка брони")
        booking_report = try_book_slot(driver)
        log_lines.append(booking_report)

        success = "УСПЕШНО" in booking_report.upper() or "забронирован" in booking_report.lower()
        return booking_report, success

    except Exception as e:
        err = f"Критическая ошибка: {e}"
        log_lines.append(err)
        logger.exception("Ошибка в check_and_book")
        return err, False
    finally:
        if driver:
            driver.quit()
        full_log = "\n".join(log_lines)
        logger.info(full_log)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(full_log + "\n")


def monitoring_loop():
    logger.info("Цикл мониторинга запущен")
    while True:
        if not target_chat_id:
            logger.info("Жду, пока @snak777 напишет боту /start ...")
            time.sleep(15)
            continue

        start = time.time()
        result, success = check_and_book()
        now = datetime.now().strftime("%d.%m %H:%M")

        if success:
            msg = (
                f"🎉 <b>СЛОТ ЗАБРОНИРОВАН!</b>\n\n"
                f"{result}\n\n"
                f"Время: {now}\n"
                f"@{TARGET_USERNAME} — проверь почту {EMAIL}!"
            )
        elif "СЛОТЫ ОБНАРУЖЕНЫ" in result or "Найдена доступная дата" in result:
            msg = (
                f"🚨 <b>СЛОТЫ ПОЯВИЛИСЬ!</b>\n\n"
                f"{result}\n\n"
                f"Время: {now}\n"
                f"@{TARGET_USERNAME} — проверь сайт вручную, если бронь не прошла."
            )
        else:
            msg = f"📋 Отчёт {now}\n{result}"

        send_message(msg)

        elapsed = time.time() - start
        sleep_time = max(10, CHECK_INTERVAL - elapsed)
        time.sleep(sleep_time)


def main():
    load_chat_id()

    application = Application.builder().token(TELEGRAM_TOKEN).build()
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, any_message))

    # Запускаем мониторинг в отдельном потоке
    monitor_thread = threading.Thread(target=monitoring_loop, daemon=True)
    monitor_thread.start()

    logger.info("Бот запущен. Жду /start от @snak777")
    print("Бот запущен. Напиши ему /start с аккаунта @snak777")

    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
