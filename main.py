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
- Работает по username @snak777 и @jaydayoungan1 (пользователь должен написать боту /start)

Запуск:
1. pip install selenium python-telegram-bot
2. python latvia_visa_bot_advanced.py
3. Напиши боту /start с аккаунта @snak777 или @jaydayoungan1
"""

import time
import logging
import json
import os
import requests
import asyncio
from datetime import datetime, timezone, timedelta
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from telegram import Bot, Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from telegram.error import TelegramError
import threading

# ==================== НАСТРОЙКИ ====================
TELEGRAM_TOKEN = "9034548469:AAGV6t33PqhbJNhfg3A-UG8RiBHjisov92w"
TARGET_USERNAMES = ["snak777", "jaydayoungan1"]  # без @

FIRST_NAME = "Сергей"
LAST_NAME = "Сенин"
EMAIL = "ser49200960@gmail.com"
PHONE = "+79121259141"

LOG_FILE = "visa_bot_logs.txt"
CHAT_ID_FILE = "saved_chat_id.txt"

MSK = timezone(timedelta(hours=3))

# Интервалы (секунды)
INTERVAL_NORMAL = 20      # обычное время
INTERVAL_PEAK = 10        # понедельник 08:30–10:30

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
target_chat_ids = []


def get_msk_now() -> datetime:
    return datetime.now(MSK)


def get_interval() -> int:
    """Возвращает интервал проверки в зависимости от дня и времени."""
    now = get_msk_now()
    # Понедельник = 0
    if now.weekday() == 0:
        if 8 <= now.hour < 10 or (now.hour == 10 and now.minute <= 30) or (now.hour == 8 and now.minute >= 30):
            return INTERVAL_PEAK
        # Уточнённая проверка 08:30–10:30
        peak_start = now.replace(hour=8, minute=30, second=0, microsecond=0)
        peak_end = now.replace(hour=10, minute=30, second=0, microsecond=0)
        if peak_start <= now <= peak_end:
            return INTERVAL_PEAK
    return INTERVAL_NORMAL


def load_chat_ids():
    global target_chat_ids
    if os.path.exists(CHAT_ID_FILE):
        try:
            with open(CHAT_ID_FILE, "r") as f:
                data = f.read().strip()
                if data:
                    target_chat_ids = [int(x) for x in data.split(",") if x.strip()]
            logger.info(f"Загружены сохранённые chat_id: {target_chat_ids}")
        except Exception:
            pass


def save_chat_id(chat_id: int):
    global target_chat_ids
    if chat_id not in target_chat_ids:
        target_chat_ids.append(chat_id)
        with open(CHAT_ID_FILE, "w") as f:
            f.write(",".join(str(cid) for cid in target_chat_ids))
        logger.info(f"Сохранён chat_id: {chat_id}. Все: {target_chat_ids}")


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    username = (user.username or "").lower()
    if username in [u.lower() for u in TARGET_USERNAMES]:
        save_chat_id(update.effective_chat.id)
        await update.message.reply_text(
            f"✅ Привет, @{username}!\n"
            "Бот запомнил тебя. Теперь буду присылать отчёты о слотах на визу."
        )
        logger.info(f"Пользователь @{username} авторизован, chat_id={update.effective_chat.id}")
    else:
        await update.message.reply_text("Этот бот только для @snak777 и @jaydayoungan1.")


async def any_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    username = (user.username or "").lower()
    if username in [u.lower() for u in TARGET_USERNAMES] and update.effective_chat.id not in target_chat_ids:
        save_chat_id(update.effective_chat.id)
        await update.message.reply_text("✅ Чат сохранён. Мониторинг запущен.")


def send_message(text: str):
    if not target_chat_ids:
        logger.warning("chat_id ещё не известны — сообщение не отправлено")
        return
    for chat_id in target_chat_ids:
        try:
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
            payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
            r = requests.post(url, json=payload, timeout=15)
            if r.status_code == 200:
                logger.info(f"Сообщение отправлено в {chat_id}")
            else:
                logger.error(f"Ошибка отправки в {chat_id}: {r.text}")
        except Exception as e:
            logger.error(f"Не удалось отправить сообщение в {chat_id}: {e}")

    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.run_coroutine_threadsafe(_send_to_all(), loop)
        else:
            loop.run_until_complete(_send_to_all())
    except RuntimeError:
        asyncio.run(_send_to_all())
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
            return "Слотов нет."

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
    now = get_msk_now().strftime("%Y-%m-%d %H:%M:%S")
    log_lines.append(f"\n{'='*50}\nПроверка: {now} MSK")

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
        if not target_chat_ids:
            logger.info("Жду, пока @snak777 или @jaydayoungan1 напишет боту /start ...")
            time.sleep(15)
            continue

        interval = get_interval()
        start = time.time()
        result, success = check_and_book()
        now = get_msk_now().strftime("%d.%m %H:%M")

        tags = " ".join(f"@{u}" for u in TARGET_USERNAMES)

        if success:
            msg = (
                f"🎉 <b>СЛОТ ЗАБРОНИРОВАН!</b>\n\n"
                f"{result}\n\n"
                f"Время: {now} MSK\n"
                f"{tags} — проверь почту {EMAIL}!"
            )
        elif "СЛОТЫ ОБНАРУЖЕНЫ" in result or "Найдена доступная дата" in result:
            msg = (
                f"🚨 <b>СЛОТЫ ПОЯВИЛИСЬ!</b>\n\n"
                f"{result}\n\n"
                f"Время: {now} MSK\n"
                f"{tags} — проверь сайт вручную, если бронь не прошла."
            )
        else:
            msg = f"📋 Отчёт {now} MSK\n{result}"

        send_message(msg)

        elapsed = time.time() - start
        sleep_time = max(5, interval - elapsed)
        logger.info(f"Следующая проверка через {sleep_time:.0f} сек (интервал {interval} сек)")
        time.sleep(sleep_time)


def main():
    load_chat_ids()

    application = Application.builder().token(TELEGRAM_TOKEN).build()
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, any_message))

    monitor_thread = threading.Thread(target=monitoring_loop, daemon=True)
    monitor_thread.start()

    logger.info("Бот запущен. Жду /start от @snak777 или @jaydayoungan1")
    print("Бот запущен. Напиши ему /start с аккаунта @snak777 или @jaydayoungan1")

    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
