#!/usr/bin/env python3
"""Внешние вызовы: отправка письма, локальная модель Ollama, Telegram."""
import json
import os
import smtplib
import ssl
import urllib.request
from email.message import EmailMessage


def _post(url, payload, timeout):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.load(res)


def make_sender():
    """По умолчанию учебный режим: письма не уходят, в журнал пишется строка."""
    if os.getenv("MAIL_MODE", "dry-run") != "smtp":
        def dry_run(email, subject, body, tag):
            print(f"DRY-RUN {tag} -> {email}: {subject}", flush=True)
        return dry_run

    host, port = os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587"))
    user, password, sender = os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"], os.environ["MAIL_FROM"]

    def smtp_send(email, subject, body, tag):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"], msg["X-Campaign"] = sender, email, subject, tag
        unsubscribe = os.getenv("UNSUBSCRIBE_MAILTO", sender)
        msg["List-Unsubscribe"] = f"<mailto:{unsubscribe}?subject=unsubscribe>"
        msg.set_content(body)
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(user, password)
            refused = smtp.send_message(msg)
        if refused:
            raise RuntimeError("адрес отклонён сервером")
    return smtp_send


def ollama_typos(text):
    """Список подозрительных фрагментов или None, если модель недоступна. Только подсказка."""
    url = os.getenv("OLLAMA_URL", "")
    if not url:
        return None
    prompt = ("Найди орфографические опечатки в тексте письма. Ответь только JSON вида "
              '{"typos": ["слово"]}. Если опечаток нет, верни пустой список.\n\n' + text[:4000])
    try:
        answer = _post(url.rstrip("/") + "/api/generate", {
            "model": os.getenv("OLLAMA_MODEL", "qwen2.5:3b"), "prompt": prompt,
            "stream": False, "format": "json", "options": {"temperature": 0}}, 120)
        found = json.loads(answer["response"]).get("typos", [])
        # берём только то, что действительно есть в письме
        return [str(w)[:60] for w in found if str(w) and str(w) in text][:10]
    except Exception:
        return None


def telegram(method, payload, timeout=20):
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token:
        return None
    try:
        answer = _post(f"https://api.telegram.org/bot{token}/{method}", payload, timeout)
    except Exception:
        raise RuntimeError("Telegram недоступен") from None  # токен не должен попасть в журнал
    if not answer.get("ok"):
        raise RuntimeError("Telegram отклонил запрос")
    return answer.get("result")


def approval_message(report, subject, body):
    lines = [f"Кампания {report['campaign_id']} · версия {report['check_id']}",
             f"Получателей с согласием: {report['recipients']}", f"Состояние: {report['state']}"]
    lines += [f"ОШИБКА: {e}" for e in report["errors"]] + [f"Подсказка: {w}" for w in report["warnings"]]
    lines += ["", f"Тема: {subject}", "", body]
    message = {"text": "\n".join(lines)[:4000], "disable_web_page_preview": True}
    if report["state"] == "CHECKED":
        key = f"{report['campaign_id']}:{report['check_id']}"
        message["reply_markup"] = {"inline_keyboard": [[
            {"text": "Подтвердить", "callback_data": "a:" + key},
            {"text": "На исправление", "callback_data": "f:" + key}]]}
    return message
