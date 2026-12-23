#!/usr/bin/env python3
"""Создаёт .env со случайными секретами и config.json из примера. Существующие файлы не трогает."""
import os
import secrets
from pathlib import Path

here = Path(__file__).resolve().parent
env, config = here / ".env", here / "config.json"
if env.exists():
    print(".env уже есть, оставлен без изменений.")
else:
    with os.fdopen(os.open(env, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        for key in ("POSTGRES_PASSWORD", "GUARD_API_TOKEN", "N8N_ENCRYPTION_KEY"):
            out.write(f"{key}={secrets.token_hex(32)}\n")
        out.write("MAIL_MODE=dry-run\nSMTP_HOST=\nSMTP_PORT=587\nSMTP_USER=\nSMTP_PASSWORD=\nMAIL_FROM=\n"
                  "OLLAMA_URL=\nTELEGRAM_BOT_TOKEN=\nTELEGRAM_CHAT_ID=\nTELEGRAM_APPROVER_ID=\n")
if config.exists():
    print("config.json уже есть, оставлен без изменений.")
else:
    with config.open("xb") as out:  # читается непривилегированным контейнером, секретов внутри нет
        out.write((here / "config.example.json").read_bytes())
    print("Создан config.json с учебным прайсом.")
print("Файл .env не добавляйте в Git и архивы.")
