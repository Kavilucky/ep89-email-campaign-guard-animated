#!/usr/bin/env python3
"""Внутренний API для n8n и приём нажатий кнопок в Telegram (без публичного вебхука)."""
import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import adapters
from engine import Engine
from links import check_link
from store import PgStore

LOCK = threading.Lock()  # один шаг кампании за раз
MAX_BODY = 1_000_000


def build_engine():
    config = json.loads(Path(os.getenv("CONFIG_FILE", "/app/config.json")).read_text(encoding="utf-8"))
    return Engine(PgStore(), config["pricelist"], set(config["allowed_hosts"]), adapters.make_sender(), check_link,
                  adapters.ollama_typos if os.getenv("OLLAMA_URL") else None,
                  int(config.get("pilot_percent", 5)), int(config.get("wait_seconds", 600)), int(config.get("batch", 50)),
                  live=os.getenv("MAIL_MODE") == "smtp")


def notify(payload):
    chat = os.getenv("TELEGRAM_CHAT_ID", "")
    if chat:
        try:
            adapters.telegram("sendMessage", {"chat_id": chat, **payload})
        except RuntimeError as exc:
            print(exc, file=sys.stderr)


def handle(engine, path, body):
    if path == "/check":
        report = engine.check(body)
        notify(adapters.approval_message(report, body["subject"], body["body"]))
        return report
    cid = str(body.get("campaign_id", ""))
    if path == "/approve":
        engine.approve(cid, str(body.get("check_id", "")))
    elif path == "/stop":
        engine.stop(cid, str(body.get("reason", "остановлено вручную"))[:200])
    elif path == "/delivery-error":
        engine.delivery_error(cid, str(body.get("email") or ""), str(body.get("detail", "")))
    elif path == "/status":
        return engine.store.campaign(cid) or {"state": None}
    elif path == "/tick":
        result = {}
        for name in engine.store.active():
            before = engine.store.campaign(name)["state"]
            result[name] = engine.tick(name, time.time())
            if result[name] != before:
                reason = engine.store.campaign(name)["reason"] or ""
                notify({"text": f"Кампания {name}: {result[name]} {reason}".strip()})
        return result
    else:
        raise LookupError(path)
    return {"state": engine.store.campaign(cid)["state"]}


def poll_buttons(engine):
    """Нажатия принимаются только из TELEGRAM_CHAT_ID и только от TELEGRAM_APPROVER_ID."""
    chat, approver = os.getenv("TELEGRAM_CHAT_ID", ""), os.getenv("TELEGRAM_APPROVER_ID", "")
    offset = 0
    while True:
        try:
            updates = adapters.telegram("getUpdates", {"offset": offset, "timeout": 25,
                                                       "allowed_updates": ["callback_query"]}, 40) or []
            for update in updates:
                offset = update["update_id"] + 1
                query = update.get("callback_query") or {}
                allowed = (str(query.get("message", {}).get("chat", {}).get("id")) == chat
                           and str(query.get("from", {}).get("id")) == approver)
                answer = "Нет прав"
                if allowed:
                    action, cid, check_id = query["data"].split(":", 2)
                    try:
                        with LOCK:
                            (engine.approve if action == "a" else engine.reject)(cid, check_id)
                        answer = "Одобрено" if action == "a" else "Отправлено на исправление"
                    except ValueError as exc:
                        answer = str(exc)
                adapters.telegram("answerCallbackQuery", {"callback_query_id": query["id"], "text": answer[:190]})
        except Exception as exc:
            print("Telegram:", type(exc).__name__, file=sys.stderr)
            time.sleep(5)


def make_handler(engine):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, data):
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            token = os.getenv("GUARD_API_TOKEN", "")
            given = self.headers.get("Authorization", "").encode("utf-8", "replace")
            if not token or not hmac.compare_digest(given, f"Bearer {token}".encode()):
                return self.reply(401, {"error": "unauthorized"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 <= size <= MAX_BODY:
                    return self.reply(413, {"error": "body too large"})
                body = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("нужен объект JSON")
                with LOCK:
                    return self.reply(200, handle(engine, self.path, body))
            except LookupError:
                return self.reply(404, {"error": "not found"})
            except (ValueError, TypeError) as exc:
                return self.reply(400, {"error": str(exc)[:200]})
            except Exception as exc:
                print("Ошибка сервиса:", type(exc).__name__, file=sys.stderr)
                return self.reply(502, {"error": "temporary failure"})
    return Handler


if __name__ == "__main__":
    if not os.getenv("GUARD_API_TOKEN"):
        raise SystemExit("нужен GUARD_API_TOKEN")
    engine = build_engine()
    if os.getenv("TELEGRAM_BOT_TOKEN"):
        threading.Thread(target=poll_buttons, args=(engine,), daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8080), make_handler(engine)).serve_forever()
