#!/usr/bin/env python3
"""
Продвинутый бот мониторинга + автобронирования слотов на визу
Посольство Латвии в Москве — https://pieraksts.mfa.gov.lv/ru/moskva

Что делает:
- Проверяет наличие свободных слотов на «Оформление визы»
- Заполняет форму данными:
  Имя: Сергей
  Фамилия: Сенин
  Email: helpersnak@gmail.com
  Телефон: +79121259141
- Если слоты появились — бронирует самую раннюю дату и самое раннее время
- Подробно логирует все действия (консоль + файл visa_bot_logs.txt + Telegram)
- Работает по username @snak777 и @jaydayoungan1
- Время по МСК
- Интервал: 40 сек обычно, 15 сек по понедельникам 08:30–10:30 МСК
"""

import time
import logging
import os
import re
import requests
from datetime import datetime, timezone, timedelta
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from telegram import Bot, Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
import threading

# ==================== НАСТРОЙКИ ====================
TELEGRAM_TOKEN = "9034548469:AAGV6t33PqhbJNhfg3A-UG8RiBHjisov92w"
TARGET_USERNAMES = ["snak777", "jaydayoungan1"]

FIRST_NAME = "Сергей"
LAST_NAME = "Сенин"
EMAIL = "helpersnak@gmail.com"
PHONE = "+79121259141"

LOG_FILE = "visa_bot_logs.txt"
CHAT_ID_FILE = "saved_chat_id.txt"

MSK = timezone(timedelta(hours=3))

INTERVAL_NORMAL = 40
INTERVAL_PEAK = 15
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
    now = get_msk_now()
    if now.weekday() == 0:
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
            payload = {"chat_id": chat_id, "text": text[:4000]}
            r = requests.post(url, json=payload, timeout=15)
            if r.status_code == 200:
                logger.info(f"Сообщение отправлено в {chat_id}")
            else:
                logger.error(f"Ошибка отправки в {chat_id}: {r.text}")
        except Exception as e:
            logger.error(f"Не удалось отправить сообщение в {chat_id}: {e}")


def create_driver():
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-software-rasterizer")
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-background-networking")
    options.add_argument("--disable-sync")
    options.add_argument("--disable-translate")
    options.add_argument("--no-first-run")
    options.add_argument("--disable-default-apps")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--disable-setuid-sandbox")
    options.add_argument("--window-size=1280,720")
    options.add_argument("--disable-features=VizDisplayCompositor")
    options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
    driver = webdriver.Chrome(options=options)
    driver.set_page_load_timeout(40)
    return driver


def parse_time_to_minutes(text: str) -> int:
    """Превращает '09:30' или '9:30' в минуты от полуночи для сортировки."""
    match = re.search(r"(\d{1,2}):(\d{2})", text)
    if match:
        return int(match.group(1)) * 60 + int(match.group(2))
    return 9999


def try_book_slot(driver) -> str:
    report = []
    try:
        # Берём все доступные даты и сортируем по значению data-date (самая ранняя первая)
        available_dates = driver.find_elements(
            By.CSS_SELECTOR,
            "td[data-date]:not(.cal-outside)"
        )
        available_dates = [d for d in available_dates if d.get_attribute("data-date")]

        if not available_dates:
            return "Слотов нет."

        # Сортируем по дате — самая ранняя первая
        available_dates.sort(key=lambda el: el.get_attribute("data-date"))

        first_date = available_dates[0]
        date_value = first_date.get_attribute("data-date")
        report.append(f"Самая ранняя дата: {date_value}")
        logger.info(f"Кликаю по дате: {date_value}")

        driver.execute_script("arguments[0].click();", first_date)
        time.sleep(3)

        # Ищем слоты времени
        time_slots = driver.find_elements(
            By.CSS_SELECTOR,
            ".time-slot, .slot, button.time, [class*='time'], input[type='radio']"
        )
        if not time_slots:
            time_slots = driver.find_elements(By.CSS_SELECTOR, "button:not([disabled])")

        if time_slots:
            # Сортируем по времени — самое раннее первое
            time_slots_with_text = []
            for slot in time_slots:
                txt = slot.text or slot.get_attribute("value") or ""
                time_slots_with_text.append((slot, txt, parse_time_to_minutes(txt)))

            time_slots_with_text.sort(key=lambda x: x[2])
            earliest_slot, time_text, _ = time_slots_with_text[0]

            report.append(f"Самое раннее время: {time_text or 'неизвестно'}")
            logger.info(f"Кликаю по времени: {time_text}")
            driver.execute_script("arguments[0].click();", earliest_slot)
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

        def has_no_slots_text():
            body_text = driver.find_element(By.TAG_NAME, "body").text
            no_slots_phrases = [
                "visi pieejamie laiki ir aizņemti",
                "все доступные времена заняты",
                "нет свободных",
                "aizņemti",
            ]
            return any(phrase.lower() in body_text.lower() for phrase in no_slots_phrases)

        def get_available_dates():
            dates = driver.find_elements(By.CSS_SELECTOR, "td[data-date]:not(.cal-outside)")
            return [d for d in dates if d.get_attribute("data-date")]

        # === Текущий месяц ===
        if has_no_slots_text():
            log_lines.append("Текущий месяц: слотов нет.")
        else:
            dates = get_available_dates()
            if dates:
                log_lines.append(f"Текущий месяц: найдено дат: {len(dates)}. Бронирую...")
                logger.warning(f"СЛОТЫ в текущем месяце — {len(dates)} дат")
                booking_report = try_book_slot(driver)
                log_lines.append(booking_report)
                success = "УСПЕШНО" in booking_report.upper() or "забронирован" in booking_report.lower()
                return booking_report, success

        # === Следующий месяц ===
        try:
            # Ищем кнопку «вперёд» (обычно > или стрелка)
            next_month_btns = driver.find_elements(
                By.CSS_SELECTOR,
                ".cal-next, .next, [class*='next'], button, a"
            )
            clicked = False
            for btn in next_month_btns:
                txt = (btn.text or "").strip()
                if txt in (">", "›", "»", "Next") or "next" in (btn.get_attribute("class") or "").lower():
                    driver.execute_script("arguments[0].click();", btn)
                    clicked = True
                    break
            if not clicked and next_month_btns:
                # запасной вариант — кликаем последний найденный элемент с >
                for btn in next_month_btns:
                    if ">" in (btn.text or ""):
                        driver.execute_script("arguments[0].click();", btn)
                        clicked = True
                        break

            if clicked:
                time.sleep(3)
                log_lines.append("Перешёл на следующий месяц.")

                if has_no_slots_text():
                    log_lines.append("Следующий месяц: слотов нет.")
                else:
                    dates = get_available_dates()
                    if dates:
                        log_lines.append(f"Следующий месяц: найдено дат: {len(dates)}. Бронирую...")
                        logger.warning(f"СЛОТЫ в следующем месяце — {len(dates)} дат")
                        booking_report = try_book_slot(driver)
                        log_lines.append(booking_report)
                        success = "УСПЕШНО" in booking_report.upper() or "забронирован" in booking_report.lower()
                        return booking_report, success
                    else:
                        log_lines.append("Следующий месяц: слотов нет.")

                # Возврат на текущий месяц
                prev_btns = driver.find_elements(
                    By.CSS_SELECTOR,
                    ".cal-prev, .prev, [class*='prev'], button, a"
                )
                for btn in prev_btns:
                    txt = (btn.text or "").strip()
                    if txt in ("<", "‹", "«", "Prev") or "prev" in (btn.get_attribute("class") or "").lower():
                        driver.execute_script("arguments[0].click();", btn)
                        time.sleep(2)
                        log_lines.append("Вернулся на текущий месяц.")
                        break
            else:
                log_lines.append("Не нашёл кнопку перехода на следующий месяц.")

        except Exception as e:
            log_lines.append(f"Ошибка при проверке следующего месяца: {e}")

        log_lines.append("Слотов нет.")
        logger.info("Слотов нет")
        return "Слотов нет", False

    except Exception as e:
        err = f"Критическая ошибка: {e}"
        log_lines.append(err)
        logger.exception("Ошибка в check_and_book")
        return err, False
    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass
        time.sleep(2)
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
                f"🎉 СЛОТ ЗАБРОНИРОВАН!\n\n"
                f"{result}\n\n"
                f"Время: {now} MSK\n"
                f"{tags} — проверь почту {EMAIL}!"
            )
        elif "Самая ранняя дата" in result or "СЛОТЫ ОБНАРУЖЕНЫ" in result:
            msg = (
                f"🚨 СЛОТЫ ПОЯВИЛИСЬ!\n\n"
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
