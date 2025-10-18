# -*- coding: utf-8 -*-
"""
bot_v10.py — новостной бот со скорингом + мониторингом влиятельных персон (Influencers)
- aiogram v3
- RSS официальных источников + посты лидеров мнений (через публичные RSS-зеркала X/Twitter)
- скоринг события: категория, источник, тикер-матч, срочность, рыночный контекст
"""

from __future__ import annotations
import asyncio, os, re, time, random, logging, sqlite3, json
from typing import List, Tuple, Dict, Any, Optional, Iterable
from pathlib import Path

import yaml
from dotenv import load_dotenv
import feedparser
import requests

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import Message

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("bot")

# -------------------- БД --------------------
DB_PATH = Path("data") / "storage.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

def conn_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""CREATE TABLE IF NOT EXISTS chats(
        chat_id INTEGER PRIMARY KEY,
        strict_mode INTEGER DEFAULT 1
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS keywords(
        chat_id INTEGER,
        phrase TEXT,
        UNIQUE(chat_id, phrase)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS seen(
        chat_id INTEGER,
        item_id TEXT,
        PRIMARY KEY(chat_id, item_id)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS events(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts_utc INTEGER NOT NULL,
        source TEXT,
        url TEXT,
        title TEXT,
        category TEXT,
        matched_tickers TEXT,
        score REAL DEFAULT 0
    )""")
    conn.commit()
    return conn

def ensure_chat(conn: sqlite3.Connection, chat_id: int):
    conn.execute("INSERT OR IGNORE INTO chats(chat_id) VALUES(?)", (chat_id,))
    conn.commit()

def get_strict_mode(conn: sqlite3.Connection, chat_id: int) -> bool:
    row = conn.execute("SELECT strict_mode FROM chats WHERE chat_id=?", (chat_id,)).fetchone()
    return bool(row[0]) if row else True

def toggle_strict_mode(conn: sqlite3.Connection, chat_id: int) -> bool:
    cur = get_strict_mode(conn, chat_id)
    conn.execute("UPDATE chats SET strict_mode=? WHERE chat_id=?", (0 if cur else 1, chat_id))
    conn.commit()
    return not cur

def add_kw(conn: sqlite3.Connection, chat_id: int, phrase: str) -> bool:
    try:
        conn.execute("INSERT OR IGNORE INTO keywords(chat_id, phrase) VALUES(?,?)", (chat_id, phrase))
        conn.commit()
        return True
    except Exception:
        return False

def rm_kw(conn: sqlite3.Connection, chat_id: int, phrase: str) -> int:
    cur = conn.execute("DELETE FROM keywords WHERE chat_id=? AND phrase=?", (chat_id, phrase))
    conn.commit()
    return cur.rowcount

def list_kw(conn: sqlite3.Connection, chat_id: int) -> List[str]:
    rows = conn.execute("SELECT phrase FROM keywords WHERE chat_id IN (?,0)", (chat_id,)).fetchall()
    return sorted(set([r[0] for r in rows]))

def mark_seen(conn: sqlite3.Connection, chat_id: int, item_id: str):
    conn.execute("INSERT OR IGNORE INTO seen(chat_id, item_id) VALUES(?,?)", (chat_id, item_id))
    conn.commit()

def is_seen(conn: sqlite3.Connection, chat_id: int, item_id: str) -> bool:
    r = conn.execute("SELECT 1 FROM seen WHERE chat_id=? AND item_id=?", (chat_id, item_id)).fetchone()
    return bool(r)

def log_event(conn: sqlite3.Connection, ts_utc: int, source: str, url: str, title: str,
              category: str, tickers: Iterable[str], score: float = 0.0):
    conn.execute("""INSERT INTO events (ts_utc, source, url, title, category, matched_tickers, score)
                    VALUES (?,?,?,?,?,?,?)""",
                 (int(ts_utc), source, url, title, category,
                  ",".join(sorted(set(t.upper() for t in tickers))), float(score)))
    conn.commit()

# -------------------- Конфиг и источники --------------------
DEFAULT_SOURCES = [
    {"type": "rss", "name": "Binance Announcements (RSS)", "url": "https://www.binance.com/en/support/announcement/rss"},
    {"type": "rss", "name": "Coinbase Blog", "url": "https://www.coinbase.com/blog/rss"},
    {"type": "rss", "name": "Kraken Blog", "url": "https://blog.kraken.com/feed"},
    {"type": "rss", "name": "OKX Newsroom", "url": "https://www.okx.com/rss"},
    {"type": "rss", "name": "Tether Blog", "url": "https://tether.to/feed/"},
    {"type": "rss", "name": "Circle Blog", "url": "https://www.circle.com/blog/rss.xml"},
    {"type": "rss", "name": "Ethereum Blog", "url": "https://blog.ethereum.org/feed.xml"},
    {"type": "rss", "name": "Solana Status", "url": "https://status.solana.com/history.atom"},
    {"type": "rss", "name": "Polygon Blog", "url": "https://blog.polygon.technology/rss/"},
    {"type": "rss", "name": "Arbitrum Blog", "url": "https://arbitrum.foundation/blog/rss.xml"},
    {"type": "rss", "name": "Optimism Blog", "url": "https://blog.optimism.io/feed"},
    {"type": "rss", "name": "Messari Intel", "url": "https://messari.io/rss"},
    {"type": "rss", "name": "DeFiLlama News", "url": "https://defillama.com/news/rss"},
    {"type": "rss", "name": "SEC Press Releases", "url": "https://www.sec.gov/news/pressreleases.rss"},
    {"type": "rss", "name": "CFTC Press Releases", "url": "https://www.cftc.gov/PressRoom/PressReleases/rss.xml"},
    # Influencers (официальные аккаунты через публичные RSS-зеркала X/Twitter)
    {"type": "rss", "name": "Elon Musk (X)", "url": "https://nitter.net/elonmusk/rss"},
    {"type": "rss", "name": "Donald Trump (X)", "url": "https://nitter.net/realDonaldTrump/rss"},
    {"type": "rss", "name": "CZ Binance (X)", "url": "https://nitter.net/cz_binance/rss"},
    {"type": "rss", "name": "Vitalik Buterin (X)", "url": "https://nitter.net/VitalikButerin/rss"},
    {"type": "rss", "name": "Justin Sun (X)", "url": "https://nitter.net/justinsuntron/rss"},
    {"type": "rss", "name": "Michael Saylor (X)", "url": "https://nitter.net/saylor/rss"},
    {"type": "rss", "name": "Nayib Bukele (X)", "url": "https://nitter.net/nayibbukele/rss"},
    {"type": "rss", "name": "BlackRock (X)", "url": "https://nitter.net/BlackRock/rss"},
]

# Список имён источников, которые считаем «влиятельными личностями»
INFLUENCER_SOURCES = {
    "Elon Musk (X)",
    "Donald Trump (X)",
    "CZ Binance (X)",
    "Vitalik Buterin (X)",
    "Justin Sun (X)",
    "Michael Saylor (X)",
    "Nayib Bukele (X)",
    "BlackRock (X)",
}

DEFAULT_KEYWORDS = [
    "listing","listed on","relisting","delist","delisted","new pair","trading pair",
    "suspend trading","resume trading","suspend deposits","suspend withdrawals","maintenance","emergency maintenance",
    "futures","perpetual","perp","options listed","margin","leverage","funding rate","risk limit",
    "hard fork","soft fork","chain split","protocol upgrade","network upgrade","mainnet launch","mainnet","testnet",
    "migration","token migration","contract migration","chain halt","halted","outage","reorg","congestion","gas spike",
    "hack","exploited","exploit","vulnerability","security incident","phishing","rug pull","freeze funds","seizure",
    "ETF approval","ETF approved","ETF denied","ETF filing","SEC","CFTC","lawsuit","settlement","injunction","sanctions",
    "depeg","repeg","attestation","reserve report","blacklist address","freeze address",
    "token unlock","vesting","supply increase","supply decrease","circulating supply","buyback","token burn","mint",
    "redenomination","rebase","token split",
    "staking","unstaking","slashing","validator slashed","APR change",
    "bridge paused","bridge resume","bridge exploit","oracle failure","liquidation cascade","open interest",
    "governance proposal","proposal passed","vote passed","parameter change","fee change","emissions change","incentives",
    "integration","partnership","launch","launchpad","launchpool","airdrop","snapshot","whitelist",
    "halving","difficulty adjustment","hashrate record","miner capitulation"
]

DEFAULT_CONFIG: Dict[str, Any] = {
    "poll_interval_sec_min": 20,
    "poll_interval_sec_max": 45,
    "max_age_hours": 24,
    "sources": DEFAULT_SOURCES,
    "default_keywords": DEFAULT_KEYWORDS,
    "score_high": 8.0,
    "score_medium": 5.0,
    "recent_minutes_boost_1": 15,
    "recent_minutes_boost_2": 60,
    "market_context_interval": "5m",
    "market_context_candles": 24,
}

SOURCE_WEIGHTS = {
    # очень надёжные
    "Binance Announcements (RSS)": 4,
    "SEC Press Releases": 4,
    "CFTC Press Releases": 4,
    "Ethereum Blog": 3,
    "Solana Status": 3,
    "Tether Blog": 3,
    "Circle Blog": 3,
    # биржи/медиа
    "Coinbase Blog": 2,
    "Kraken Blog": 2,
    "OKX Newsroom": 2,
    "Messari Intel": 2,
    "DeFiLlama News": 2,
    "Polygon Blog": 1,
    "Arbitrum Blog": 1,
    "Optimism Blog": 1,
    # влиятельные персоны
    "Elon Musk (X)": 4,
    "Donald Trump (X)": 4,
    "CZ Binance (X)": 4,
    "Vitalik Buterin (X)": 3,
    "Justin Sun (X)": 3,
    "Michael Saylor (X)": 3,
    "Nayib Bukele (X)": 3,
    "BlackRock (X)": 3,
}

CATEGORY_WEIGHTS = {
    "listing": 5,
    "delisting": 5,
    "security": 5,     # hack/exploit
    "regulatory": 6,   # ETF/SEC/CFTC/суды
    "upgrade": 3,      # mainnet/upgrade
    "outage": 4,       # сеть легла/chain halt
    "unlock": 3,       # token unlock/vesting
    "tokenomics": 3,   # burn/buyback/emissions
    "airdrop": 2,
    "partnership": 2,
    "influencer": 6,   # новая категория
    "other": 0
}

# -------------------- Загрузка конфига --------------------
def load_config() -> Dict[str, Any]:
    p = Path("config.yaml")
    if p.exists():
        try:
            cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            merged = DEFAULT_CONFIG.copy()
            for k, v in cfg.items():
                merged[k] = v
            if not merged.get("sources"): merged["sources"] = DEFAULT_SOURCES
            if not merged.get("default_keywords"): merged["default_keywords"] = DEFAULT_KEYWORDS
            return merged
        except Exception as e:
            logger.warning("Config load failed -> defaults: %s", e)
    return DEFAULT_CONFIG

# -------------------- RSS utils --------------------
def rss_fetch(url: str) -> List[dict]:
    fp = feedparser.parse(url)
    return fp.entries or []

def entry_id(entry: dict) -> str:
    for k in ("id","guid","link"):
        if k in entry and entry[k]: return str(entry[k])
    return json.dumps(entry, sort_keys=True)

def entry_ts(entry: dict) -> Optional[int]:
    for k in ("published_parsed","updated_parsed"):
        if k in entry and entry[k]:
            try:
                import time as _t
                return int(_t.mktime(entry[k]))
            except Exception:
                pass
    return None

# -------------------- Категоризация --------------------
def classify_category(text: str, source_name: str) -> str:
    if source_name in INFLUENCER_SOURCES:
        return "influencer"
    t = text.lower()
    def any_of(keys): return any(k in t for k in keys)
    if any_of(["listing","listed on","relisting","new pair","trading pair"]): return "listing"
    if any_of(["delist","delisted","remove trading","terminate trading"]): return "delisting"
    if any_of(["exploit","exploited","hack","security incident","vulnerability","breach"]): return "security"
    if any_of(["hard fork","network upgrade","protocol upgrade","mainnet","testnet"]): return "upgrade"
    if any_of(["chain halt","halted","outage","reorg","congestion"]): return "outage"
    if any_of(["token unlock","vesting","unlock schedule"]): return "unlock"
    if any_of(["etf","sec","cftc","lawsuit","sanctions","approval","denied","license"]): return "regulatory"
    if any_of(["airdrop","snapshot"]): return "airdrop"
    if any_of(["token burn","buyback","emissions","fee change","parameter change","tokenomics"]): return "tokenomics"
    if any_of(["integration","partnership","collaboration","strategic"]): return "partnership"
    return "other"

# -------------------- Binance контекст --------------------
def binance_klines(symbol: str, interval: str, limit: int = 60) -> List[list]:
    url = "https://api.binance.com/api/v3/klines"
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    return r.json()

def market_context_boost(base: str, cfg: Dict[str, Any]) -> float:
    try:
        interval = cfg.get("market_context_interval","5m")
        n = int(cfg.get("market_context_candles", 24))
        symbol = base.upper()+"USDT"
        data = binance_klines(symbol, interval, limit=max(n, 12)+1)
        if len(data) < 13:
            return 0.0
        vols = [float(k[5]) for k in data[:-1]]
        last = data[-1]
        last_vol = float(last[5])
        avg_vol = sum(vols[-n:]) / min(len(vols), n)
        vol_boost = 1.0 if avg_vol>0 and last_vol/avg_vol>=2.0 else (0.5 if avg_vol>0 and last_vol/avg_vol>=1.4 else 0.0)
        last_open = float(last[1]); last_close = float(last[4])
        ret = abs((last_close-last_open)/last_open) if last_open>0 else 0.0
        price_boost = 1.0 if ret>=0.01 else (0.5 if ret>=0.005 else 0.0)
        return min(2.0, vol_boost + price_boost)
    except Exception:
        return 0.0

# -------------------- Скоринг --------------------
def compute_score(title: str, summary: str, source_name: str, ts_pub: int, cfg: Dict[str, Any]) -> Tuple[float, str, List[str], Dict[str,float]]:
    content = f"{title}\n{summary}"
    category = classify_category(content, source_name)
    base_weight = CATEGORY_WEIGHTS.get(category, 0)
    source_weight = SOURCE_WEIGHTS.get(source_name, 0)

    # тикер-матч
    raw_tickers = [m for m in re.findall(r"\b[A-Z]{2,6}\b", title.upper()) if m not in {"HTTP","HTTPS","RSS","ETF","USDT","BLOG"}]
    tick_match = 0.0
    base_for_context = None
    if raw_tickers:
        tick_match += 2.0
        if ("USDT" in title.upper()) or (f"{raw_tickers[0]}USDT" in title.upper()):
            tick_match += 1.0
        base_for_context = raw_tickers[0]

    # срочность
    minutes_ago = (time.time() - ts_pub) / 60.0 if ts_pub else 9999
    recency = 0.0
    if minutes_ago <= cfg.get("recent_minutes_boost_1", 15):
        recency = 2.0
    elif minutes_ago <= cfg.get("recent_minutes_boost_2", 60):
        recency = 1.0

    # рыночный контекст
    context = 0.0
    if base_for_context:
        context = market_context_boost(base_for_context, cfg)

    hist = 0.0  # зарезервировано под будущее улучшение

    score = base_weight + source_weight + tick_match + recency + context + hist

    parts = {
        "cat": float(base_weight),
        "src": float(source_weight),
        "ticker": float(tick_match),
        "recency": float(recency),
        "context": float(context),
        "hist": float(hist),
    }
    return score, category, raw_tickers, parts

def level_from_score(score: float, cfg: Dict[str, Any]) -> str:
    if score >= float(cfg.get("score_high", 8.0)): return "HIGH"
    if score >= float(cfg.get("score_medium", 5.0)): return "MEDIUM"
    return "LOW"

# -------------------- Бот --------------------
async def send_help(message: Message):
    await message.answer(
        "Привет! Я присылаю важные новости (биржи/регуляторы/сети) и посты влиятельных персон.\n\n"
        "Команды:\n"
        "/status — состояние бота\n"
        "/fast — включить/выключить широкий режим фильтра\n"
        "/keywords — показать ваши ключевые слова\n"
        "/addkw <фраза> — добавить слово/фразу\n"
        "/rmkw <фраза> — удалить слово/фразу\n"
    )

async def main():
    load_dotenv()
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN не найден в .env")

    cfg = load_config()
    conn = conn_db()

    # seed дефолтных ключей (chat_id=0) при пустой БД
    if not conn.execute("SELECT COUNT(*) FROM keywords").fetchone()[0]:
        for kw in cfg["default_keywords"]:
            add_kw(conn, 0, kw)
        logger.info("Default keywords seeded: %d", len(cfg["default_keywords"]))

    bot = Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()

    @dp.message(Command("start"))
    async def cmd_start(m: Message):
        ensure_chat(conn, m.chat.id)
        await m.answer("Готово! Я начну присылать важные новости и посты лидеров мнений. /help — список команд.")

    @dp.message(Command("help"))
    async def cmd_help(m: Message):
        await send_help(m)

    @dp.message(Command("status"))
    async def cmd_status(m: Message):
        ensure_chat(conn, m.chat.id)
        strict = get_strict_mode(conn, m.chat.id)
        kws = list_kw(conn, m.chat.id)
        await m.answer(
            "<b>Состояние</b>\n"
            f"Источников: <code>{len(cfg['sources'])}</code>\n"
            f"Режим: <code>{'строгий' if strict else 'широкий'}</code>\n"
            "Ключевые слова:\n" + ("• " + "\n• ".join(kws) if kws else "—")
        )

    @dp.message(Command("fast"))
    async def cmd_fast(m: Message):
        ensure_chat(conn, m.chat.id)
        mode = toggle_strict_mode(conn, m.chat.id)
        await m.answer(f"Режим фильтра: <b>{'строгий' if mode else 'широкий'}</b>")

    @dp.message(Command("keywords"))
    async def cmd_keywords(m: Message):
        kws = list_kw(conn, m.chat.id)
        await m.answer("Ключевые слова:\n" + ("• " + "\n• ".join(kws) if kws else "—"))

    @dp.message(Command("addkw"))
    async def cmd_addkw(m: Message):
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            await m.answer("Использование: /addkw <слово или фраза>")
            return
        phrase = parts[1].strip()
        ok = add_kw(conn, m.chat.id, phrase)
        await m.answer(("Добавлено: " if ok else "Уже есть: ") + f"<code>{phrase}</code>")

    @dp.message(Command("rmkw"))
    async def cmd_rmkw(m: Message):
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            await m.answer("Использование: /rmkw <слово или фраза>")
            return
        phrase = parts[1].strip()
        cnt = rm_kw(conn, m.chat.id, phrase)
        await m.answer(("Удалено: " if cnt else "Не найдено: ") + f"<code>{phrase}</code>")

    # ------------------- Мониторинг -------------------
    async def monitor_loop():
        last_rx = 0.0
        strong_rx = weak_rx = None
        max_age_sec = int(cfg.get("max_age_hours", 24)) * 3600

        while True:
            if time.time() - last_rx > 60:
                kws = [r[0] for r in conn.execute("SELECT DISTINCT phrase FROM keywords").fetchall()]
                strong = r"\b(etf|listing|delist|halving|hard\s*fork|mainnet|testnet|migration|token\s*burn|buyback|airdrop|snapshot|unlock|vesting|exploit|hack|breach|lawsuit|sec\b|cftc|sanction|blacklist|regulation)\b"
                strong_rx = re.compile(strong, re.IGNORECASE)
                weak_rx = re.compile("|".join([strong] + [re.escape(k) for k in (kws or [])]), re.IGNORECASE)
                last_rx = time.time()

            for src in cfg["sources"]:
                if src.get("type") != "rss":
                    continue
                name = src["name"]; url = src["url"]
                try:
                    entries = rss_fetch(url)
                except Exception as e:
                    logger.warning("RSS fail %s: %s", name, e)
                    continue

                random.shuffle(entries)
                for e in entries[:25]:
                    _id = entry_id(e)
                    ts = entry_ts(e)
                    if ts is None: 
                        continue
                    if time.time() - ts > max_age_sec:
                        continue

                    title = str(e.get("title") or "")
                    summary = str(e.get("summary") or "")
                    link = str(e.get("link") or "")
                    content = f"{title}\n{summary}"

                    # фильтруем по ключам (в строгом режиме — только strong)
                    hit_strong = bool(strong_rx.search(content)) if strong_rx else False
                    hit_weak = bool(weak_rx.search(content)) if weak_rx else False

                    chats = conn.execute("SELECT chat_id, strict_mode FROM chats").fetchall()
                    for chat_id, strict in chats:
                        if is_seen(conn, chat_id, _id):
                            continue

                        pass_filter = hit_strong or (hit_weak and not strict) or (name in INFLUENCER_SOURCES)
                        if not pass_filter:
                            continue

                        score, category, tickers, parts = compute_score(title, summary, name, ts, cfg)
                        level = level_from_score(score, cfg)
                        if level == "LOW":
                            continue

                        log_event(conn, ts, name, link, title, category, tickers, score)
                        try:
                            reason = f"(Cat:+{parts['cat']}, Src:+{parts['src']}, Ticker:+{parts['ticker']}, New:+{parts['recency']}, Ctx:+{parts['context']})"
                            icon = "💬" if category=="influencer" else ("🚨" if level=="HIGH" else "⚡")
                            msg = (
                                f"{icon} <b>{name}</b>\n"
                                f"{title}\n"
                                f"<i>Категория:</i> <code>{category}</code> | <i>Score:</i> <b>{score:.1f}</b> <code>{level}</code> {reason}"
                                + (f"\n<i>Tickers:</i> <code>{', '.join(sorted(set(tickers)))}</code>" if tickers else "")
                                + (f"\n<a href=\"{link}\">Источник</a>" if link else "")
                            )
                            await bot.send_message(chat_id, msg, disable_web_page_preview=False)
                            mark_seen(conn, chat_id, _id)
                        except Exception as e:
                            logger.warning("send fail to %s: %s", chat_id, e)

            await asyncio.sleep(random.randint(int(cfg["poll_interval_sec_min"]), int(cfg["poll_interval_sec_max"])))

    logger.info("Config loaded: sources=%d, max_age_hours=%s",
                len(load_config().get("sources", [])), load_config().get("max_age_hours"))

    asyncio.create_task(monitor_loop())
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped")
