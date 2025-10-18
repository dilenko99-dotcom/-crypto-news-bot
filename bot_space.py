# -*- coding: utf-8 -*-
"""
bot_space.py — запуск Telegram-бота для Deta Space
- стартует aiogram-бот (из bot_v10.py) в отдельном потоке
- поднимает FastAPI (healthcheck) чтобы сервис жил и был доступен
"""

from __future__ import annotations
import os, threading, asyncio, logging
from pathlib import Path
import importlib.util

# Загружаем основной код бота
BOT_FILE = Path(__file__).with_name("bot_v10.py")
if not BOT_FILE.exists():
    raise SystemExit("Файл bot_v10.py не найден рядом с bot_space.py")

spec = importlib.util.spec_from_file_location("bot_v10", str(BOT_FILE))
bot_v10 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot_v10)

# FastAPI
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
import uvicorn

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("deta-space")

app = FastAPI(title="Crypto News Bot (Deta Space)")

@app.get("/")
def root():
    return {"ok": True, "service": "crypto-news-bot", "status": "running"}

@app.get("/health", response_class=PlainTextResponse)
def health():
    return "OK"

def run_bot_in_thread():
    def _runner():
        try:
            asyncio.run(bot_v10.main())
        except Exception as e:
            log.exception("Bot crashed: %s", e)
    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    return t

if __name__ == "__main__":
    run_bot_in_thread()
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
