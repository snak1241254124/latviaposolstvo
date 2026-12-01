#!/usr/bin/env python3
"""
Следит за окошками на визу в посольстве Латвии в Москве.
Когда дата появляется, бронирует ОДНО ближайшее время и пишет в Telegram.

Запись идёт той же формой, что и на сайте:
https://pieraksts.mfa.gov.lv/ru/moskva
"""

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import http.cookiejar
from datetime import datetime, timedelta, timezone

# ==================== НАСТРОЙКИ ====================
TELEGRAM_TOKEN = "9034548469:AAGYG12zDqesbC2oNpcGH_Wy13QxocohHqI"
TARGET_USERNAMES = ["snak777", "jaydayoungan1"]

FIRST_NAME = "Сергей"
LAST_NAME = "Сенин"
EMAIL = "helpersnak@gmail.com"
PHONE = "+79121259141"

BASE = "https://pieraksts.mfa.gov.lv"
START_URL = BASE + "/ru/moskva"
VISA_LABEL = "Оформление визы"
# Одно окошко за всё время работы. Повторно не бронирует.
BOOK_ONE = True

ROOT = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(ROOT, "visa_bot_logs.txt")
CHAT_ID_FILE = os.path.join(ROOT, "saved_chat_id.txt")
BOOKED_FILE = os.path.join(ROOT, "booked_slot.txt")

MSK = timezone(timedelta(hours=3))
INTERVAL_NORMAL = 40
INTERVAL_PEAK = 15
REPEAT_ALERT_SEC = 10 * 60
ERROR_ALERT_SEC = 30 * 60
# ===================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger("visa-notify")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)

_lock = threading.Lock()
target_chat_ids = []
state = {
    "dates": [],
    "alerted_at": 0.0,
    "error": None,
    "error_alerted_at": 0.0,
    "checked_at": None,
    "booked": None,
}


def msk_now() -> datetime:
    return datetime.now(MSK)


def get_interval() -> int:
    now = msk_now()
    if now.weekday() == 0:
        start = now.replace(hour=8, minute=30, second=0, microsecond=0)
        end = now.replace(hour=10, minute=30, second=0, microsecond=0)
        if start <= now <= end:
            return INTERVAL_PEAK
    return INTERVAL_NORMAL


def load_chat_ids():
    global target_chat_ids
    if not os.path.exists(CHAT_ID_FILE):
        return
    try:
        raw = open(CHAT_ID_FILE, encoding="utf-8").read().strip()
        if raw:
            target_chat_ids = [int(x) for x in raw.split(",") if x.strip()]
        logger.info("Загружены chat_id: %s", target_chat_ids)
    except Exception:
        logger.exception("Не прочитал %s", CHAT_ID_FILE)


def load_booked():
    if not os.path.exists(BOOKED_FILE):
        return
    try:
        raw = open(BOOKED_FILE, encoding="utf-8").read().strip()
        if raw:
            state["booked"] = raw
            logger.info("Уже есть бронь, вторую не ставлю: %s", raw)
    except Exception:
        logger.exception("Не прочитал %s", BOOKED_FILE)


def save_booked(text: str):
    state["booked"] = text
    with open(BOOKED_FILE, "w", encoding="utf-8") as f:
        f.write(text)


def save_chat_id(chat_id: int):
    with _lock:
        if chat_id in target_chat_ids:
            return
        target_chat_ids.append(chat_id)
        with open(CHAT_ID_FILE, "w", encoding="utf-8") as f:
            f.write(",".join(str(x) for x in target_chat_ids))
    logger.info("Сохранён chat_id %s", chat_id)


def chats():
    with _lock:
        return list(target_chat_ids)


def tg(method: str, http_timeout: int = 20, **params):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    data = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}).encode()
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=http_timeout) as resp:
        body = json.loads(resp.read().decode())
    if not body.get("ok"):
        raise RuntimeError(body)
    return body["result"]


def send_message(text: str, chat_id=None):
    ids = [chat_id] if chat_id is not None else chats()
    if not ids:
        logger.warning("chat_id ещё нет, сообщение не отправлено")
        return
    for cid in ids:
        try:
            tg("sendMessage", chat_id=cid, text=text[:4000])
            logger.info("Сообщение отправлено в %s", cid)
        except Exception as exc:
            logger.error("Не отправилось в %s: %s", cid, exc)


def _csrf(html: str) -> str:
    match = re.search(r'name="_csrf-mfa-scheduler"\s+value="([^"]+)"', html)
    if not match:
        raise RuntimeError("Сайт не отдал форму записи")
    return match.group(1)


def _visa_service_id(html: str) -> str:
    match = re.search(
        r'<label[^>]*for="([^"]+)"[^>]*>\s*Оформление визы',
        html,
        re.I,
    )
    if not match:
        if re.search(r'value="625"', html):
            return "625"
        raise RuntimeError("На странице нет услуги «Оформление визы»")
    field_id = match.group(1)
    tag = re.search(rf'<input\b[^>]*id="{re.escape(field_id)}"[^>]*>', html)
    if not tag:
        raise RuntimeError("Не нашёл чекбокс услуги")
    value = re.search(r'value="(\d+)"', tag.group(0))
    if not value:
        raise RuntimeError("У чекбокса визы нет value")
    return value.group(1)


def _dates_from_payload(raw: bytes) -> list:
    data = json.loads(raw.decode())
    found = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, str):
                found.extend(re.findall(r"\d{4}-\d{2}-\d{2}", item))
            elif isinstance(item, dict):
                blob = json.dumps(item, ensure_ascii=False)
                found.extend(re.findall(r"\d{4}-\d{2}-\d{2}", blob))
    elif isinstance(data, str):
        found.extend(re.findall(r"\d{4}-\d{2}-\d{2}", data))
    elif isinstance(data, dict):
        found.extend(re.findall(r"\d{4}-\d{2}-\d{2}", json.dumps(data)))
    return sorted(set(found))


def _unpadded(day: str) -> str:
    year, month, dom = day[:10].split("-")
    return f"{int(year)}-{int(month)}-{int(dom)}"


def _page_text(html: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _looks_booked(url: str, html: str) -> bool:
    if "mfa-form4" in html or "mfa-form3" in html:
        return False
    blob = (url + " " + _page_text(html)).lower()
    markers = (
        "подтвержд",
        "успешно",
        "на вашу почту",
        "электронн",
        "pieraksts ir",
        "apstiprin",
        "confirmation",
        "step5",
    )
    return any(m in blob for m in markers)


class SlotChecker:
    def __init__(self, first_name, last_name, email, phone):
        self.first_name = first_name
        self.last_name = last_name
        self.email = email
        self.phone = phone
        jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        self.step3_url = None
        self.service_id = None

    def _request(self, url, data=None, referer=None, xhr=False, timeout=40):
        headers = {"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"}
        if referer:
            headers["Referer"] = referer
        if data is not None:
            headers["Origin"] = BASE
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urllib.parse.urlencode(data, doseq=True).encode()
        else:
            body = None
        if xhr:
            headers["Accept"] = "application/json, text/javascript, */*; q=0.01"
            headers["X-Requested-With"] = "XMLHttpRequest"
        else:
            headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                return resp.geturl(), resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:180].decode("utf-8", "replace")
            raise RuntimeError(f"Сайт ответил HTTP {exc.code}: {detail}") from exc

    def _months(self, last_day: str):
        now = msk_now()
        year, month = now.year, now.month
        try:
            end = datetime.strptime(last_day[:10], "%Y-%m-%d")
        except ValueError:
            end = now + timedelta(days=70)
        limit = 0
        while limit < 8 and (year, month) <= (end.year, end.month):
            yield year, month
            limit += 1
            if month == 12:
                year, month = year + 1, 1
            else:
                month += 1

    def open_calendar(self) -> str:
        final, raw = self._request(START_URL)
        html = raw.decode("utf-8", "replace")
        final, raw = self._request(
            final,
            data={
                "_csrf-mfa-scheduler": _csrf(html),
                "branch_office_id": "22",
                "Persons[0][first_name]": self.first_name,
                "Persons[0][last_name]": self.last_name,
                "e_mail": self.email,
                "e_mail_repeat": self.email,
                "phone": self.phone,
            },
            referer=START_URL,
        )
        html = raw.decode("utf-8", "replace")
        if "mfa-form2" not in html:
            raise RuntimeError("Не открылся шаг выбора услуги")
        self.service_id = _visa_service_id(html)
        logger.info("Услуга «%s», id=%s", VISA_LABEL, self.service_id)

        step3, raw = self._request(
            final,
            data={
                "_csrf-mfa-scheduler": _csrf(html),
                "Persons[0][service_ids][]": self.service_id,
            },
            referer=final,
        )
        html = raw.decode("utf-8", "replace")
        if "step3" not in step3 and "mfa-form3" not in html:
            raise RuntimeError("Не открылся календарь")
        self.step3_url = step3
        self._step3_html = html
        return html

    def list_dates(self) -> list:
        html = self.open_calendar()
        _status, last_raw = self._request(
            BASE + "/ru/calendar/last-available-date",
            referer=self.step3_url,
            xhr=True,
        )
        last_day = json.loads(last_raw.decode())
        if not isinstance(last_day, str):
            last_day = str(last_day)
        logger.info("Календарь открыт до %s", last_day)

        dates = []
        for year, month in self._months(last_day):
            _url, payload = self._request(
                f"{BASE}/ru/calendar/available-month-dates?year={year}&month={month}",
                referer=self.step3_url,
                xhr=True,
            )
            month_dates = _dates_from_payload(payload)
            logger.info("%04d-%02d: %s", year, month, month_dates or "пусто")
            dates.extend(month_dates)
        return sorted(set(dates))

    def _times_for(self, day: str) -> list:
        _url, payload = self._request(
            f"{BASE}/ru/calendar/available-time-slots?date={_unpadded(day)}",
            referer=self.step3_url,
            xhr=True,
        )
        data = json.loads(payload.decode())
        slots = []
        if not isinstance(data, list):
            return slots
        for index, group in enumerate(data):
            if not isinstance(group, dict):
                continue
            times = group.get("times") or []
            services = group.get("service_ids") or []
            service_ids = []
            for item in services:
                if isinstance(item, dict) and item.get("id") is not None:
                    service_ids.append(str(item["id"]))
                elif isinstance(item, (str, int)):
                    service_ids.append(str(item))
            if not service_ids:
                service_ids = [self.service_id]
            for clock in times:
                if isinstance(clock, str) and clock.strip():
                    slots.append((index, service_ids, clock.strip()))
        return slots

    def _confirm_page(self, url: str, html: str):
        fields = {}

        def put(name, value):
            if name not in fields:
                fields[name] = []
            fields[name].append(value)

        for tag in re.findall(r"<input\b[^>]*>", html, re.I):
            name_m = re.search(r'name="([^"]+)"', tag)
            if not name_m:
                continue
            name = name_m.group(1)
            type_m = re.search(r'type="([^"]+)"', tag, re.I)
            kind = (type_m.group(1) if type_m else "text").lower()
            value_m = re.search(r'value="([^"]*)"', tag)
            value = value_m.group(1) if value_m else ""
            if kind in ("checkbox", "radio"):
                put(name, value or "on")
            elif kind == "hidden":
                put(name, value)
        if "_csrf-mfa-scheduler" not in fields:
            put("_csrf-mfa-scheduler", _csrf(html))
        data = {k: (v if len(v) > 1 else v[0]) for k, v in fields.items()}
        return self._request(url, data=data, referer=url)

    def book_earliest(self, dates) -> dict:
        """Бронирует самое раннее время. Не подтверждает пустую дату."""
        if not self.step3_url:
            self.open_calendar()
        for day in dates:
            slots = self._times_for(day)
            logger.info("%s слоты: %s", day, [s[2] for s in slots] or "нет времени")
            if not slots:
                continue
            index, service_ids, clock = slots[0]
            visit_date = _unpadded(day)
            data = {"_csrf-mfa-scheduler": _csrf(self._step3_html)}
            data[f"ServiceGroups[{index}][visit_date]"] = visit_date
            data[f"ServiceGroups[{index}][visit_time]"] = clock
            for n, service_id in enumerate(service_ids):
                data[f"ServiceGroups[{index}][service_ids][{n}]"] = service_id
            final, raw = self._request(self.step3_url, data=data, referer=self.step3_url)
            html = raw.decode("utf-8", "replace")
            if "mfa-form3" in html and "mfa-form4" not in html:
                data[f"ServiceGroups[{index}][visit_date]"] = day[:10]
                data["_csrf-mfa-scheduler"] = _csrf(html)
                final, raw = self._request(final, data=data, referer=self.step3_url)
                html = raw.decode("utf-8", "replace")
            if "mfa-form4" in html or "/step4" in final:
                final, raw = self._confirm_page(final, html)
                html = raw.decode("utf-8", "replace")
            snippet = _page_text(html)[:500]
            logger.info("Ответ после брони %s: %s", final, snippet)
            low = snippet.lower()
            still_form = "mfa-form3" in html or "mfa-form4" in html
            failed = any(w in low for w in ("ошиб", "error", "aizņemt", "не удалось", "недоступ"))
            if still_form or (failed and not _looks_booked(final, html)):
                raise RuntimeError(
                    "Сайт не подтвердил запись. Если окошко ещё висит — бронируй руками. "
                    + snippet[:240]
                )
            return {"date": day[:10], "time": clock, "url": final, "snippet": snippet}
        raise RuntimeError("Даты есть, но свободного времени на них уже нет")


def format_found(dates) -> str:
    shown = dates[:25]
    extra = len(dates) - len(shown)
    lines = "\n".join(f"• {d}" for d in shown)
    if extra > 0:
        lines += f"\n• и ещё {extra}"
    tags = " ".join(f"@{u}" for u in TARGET_USERNAMES)
    now = msk_now().strftime("%d.%m %H:%M")
    return (
        "Окошко на визу появилось.\n\n"
        f"{lines}\n\n"
        f"{START_URL}\n\n"
        f"{now} МСК\n{tags}"
    )


def format_booked(booking, dates) -> str:
    tags = " ".join(f"@{u}" for u in TARGET_USERNAMES)
    now = msk_now().strftime("%d.%m %H:%M")
    others = ""
    rest = [d for d in dates if d != booking["date"]]
    if rest:
        others = "\nДругие даты на сайте ещё были:\n" + "\n".join(f"• {d}" for d in rest[:10])
    return (
        "Забронировал одно окошко.\n\n"
        f"Дата: {booking['date']}\n"
        f"Время: {booking['time']}\n"
        f"Имя: {FIRST_NAME} {LAST_NAME}\n\n"
        f"Проверь почту {EMAIL} — подтверждение должно прийти туда.\n"
        "Если письма нет в течение нескольких минут, запись могла не сохраниться, зайди на сайт и проверь.\n"
        f"{others}\n\n"
        f"{now} МСК\n{tags}"
    )


def format_book_failed(dates, error) -> str:
    now = msk_now().strftime("%d.%m %H:%M")
    lines = "\n".join(f"• {d}" for d in dates[:15])
    return (
        "Окошко появилось, но автоматически забронировать не получилось.\n"
        "Зайди на сайт и бронируй руками, пока не разобрали.\n\n"
        f"{lines}\n\n"
        f"{START_URL}\n\n"
        f"{error}\n{now} МСК"
    )


def format_gone() -> str:
    now = msk_now().strftime("%d.%m %H:%M")
    return f"Окошки на визу снова разобрали. Свободных дат нет.\n{now} МСК"


def format_status() -> str:
    when = state["checked_at"] or "ещё не проверял"
    booked = state["booked"]
    head = f"Бронь: {booked}\n" if booked else "Брони ещё нет. Как появится время — заберу одно.\n"
    if state["error"]:
        return head + f"Последняя проверка {when} МСК упала:\n{state['error']}"
    if state["dates"]:
        return head + "Сейчас есть даты:\n" + "\n".join(state["dates"][:25]) + f"\nПроверка: {when} МСК"
    return head + f"Свободных дат нет.\nПоследняя проверка: {when} МСК"


def handle_update(update):
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    user = message.get("from") or {}
    username = (user.get("username") or "").lower()
    text = (message.get("text") or "").strip()
    chat_id = chat.get("id")
    if not chat_id or username not in [u.lower() for u in TARGET_USERNAMES]:
        if chat_id and text:
            try:
                tg("sendMessage", chat_id=chat_id, text="Этот бот только для @snak777 и @jaydayoungan1.")
            except Exception:
                logger.exception("Отказ чужому пользователю")
        return
    save_chat_id(chat_id)
    if text.startswith("/start"):
        send_message(
            "Привет. Слежу за окошками на визу и забронирую одно ближайшее, когда появится.\n"
            "Второе сам не беру. /status — что было на последней проверке.",
            chat_id=chat_id,
        )
    elif text.startswith("/status"):
        send_message(format_status(), chat_id=chat_id)
    else:
        send_message("Слежу за окошками. /status — последняя проверка.", chat_id=chat_id)


def telegram_loop():
    offset = None
    while True:
        try:
            params = {"timeout": 25}
            if offset is not None:
                params["offset"] = offset
            updates = tg("getUpdates", http_timeout=40, **params)
            for update in updates:
                offset = update["update_id"] + 1
                handle_update(update)
        except Exception:
            logger.exception("Telegram getUpdates")
            time.sleep(5)


def monitoring_loop():
    logger.info("Мониторинг запущен, бронь одного окошка включена")
    while True:
        if not chats():
            logger.info("Жду /start от @snak777 или @jaydayoungan1")
            time.sleep(15)
            continue

        interval = get_interval()
        started = time.time()
        try:
            checker = SlotChecker(FIRST_NAME, LAST_NAME, EMAIL, PHONE)
            dates = checker.list_dates()
            state["error"] = None
            state["checked_at"] = msk_now().strftime("%d.%m %H:%M:%S")
            if dates and BOOK_ONE and not state["booked"]:
                try:
                    booking = checker.book_earliest(dates)
                    line = f"{booking['date']} {booking['time']}"
                    save_booked(line)
                    send_message(format_booked(booking, dates))
                    state["dates"] = dates
                    state["alerted_at"] = time.time()
                    logger.info("Забронировано %s", line)
                except Exception as exc:
                    logger.exception("Бронь не прошла")
                    changed = dates != state["dates"]
                    stale = time.time() - state["alerted_at"] >= REPEAT_ALERT_SEC
                    if changed or stale:
                        send_message(format_book_failed(dates, exc))
                        state["dates"] = dates
                        state["alerted_at"] = time.time()
            elif dates:
                changed = dates != state["dates"]
                stale = time.time() - state["alerted_at"] >= REPEAT_ALERT_SEC
                if changed or stale:
                    extra = ""
                    if state["booked"]:
                        extra = f"\n\nУже забронировано: {state['booked']}. Второе не беру."
                    send_message(format_found(dates) + extra)
                    state["dates"] = dates
                    state["alerted_at"] = time.time()
                else:
                    logger.info("Те же даты, повторно не пишу: %s", dates)
            else:
                if state["dates"]:
                    send_message(format_gone())
                state["dates"] = []
                logger.info("Свободных дат нет")
        except Exception as exc:
            state["error"] = str(exc)
            state["checked_at"] = msk_now().strftime("%d.%m %H:%M:%S")
            logger.exception("Проверка слотов")
            if time.time() - state["error_alerted_at"] >= ERROR_ALERT_SEC:
                send_message(f"Проверка слотов сломалась.\n{exc}")
                state["error_alerted_at"] = time.time()

        sleep_for = max(5, interval - (time.time() - started))
        logger.info("Следующая проверка через %.0f сек", sleep_for)
        time.sleep(sleep_for)


def main():
    load_chat_ids()
    load_booked()
    threading.Thread(target=telegram_loop, daemon=True).start()
    if chats():
        booked = f"\nУже есть бронь: {state['booked']}. Вторую не ставлю." if state["booked"] else ""
        send_message(
            "Слежу за окошками на визу (Москва).\n"
            "Как появится время — забронирую одно ближайшее и напишу сюда."
            + booked
            + "\n/status — что на сайте сейчас."
        )
    monitoring_loop()


if __name__ == "__main__":
    main()
