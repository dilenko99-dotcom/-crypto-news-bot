from __future__ import annotations
import time, random, hashlib, json, logging
from typing import Dict, Iterable, List, Tuple, Optional
import requests
import feedparser

logger = logging.getLogger(__name__)

def _hash_id(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        if p:
            h.update(p.encode("utf-8"))
    return h.hexdigest()[:32]

def load_binance_tickers() -> Tuple[set, dict]:
    """
    Грузим тикеры из Binance Spot exchangeInfo.
    Возвращаем (множество_тикеров, простая_карта_синонимов_имя->тикер) для часто встречающихся имен.
    """
    urls = [
        "https://api.binance.com/api/v3/exchangeInfo",
        "https://api1.binance.com/api/v3/exchangeInfo",
        "https://api2.binance.com/api/v3/exchangeInfo",
        "https://api3.binance.com/api/v3/exchangeInfo",
    ]
    last_err = None
    for url in urls:
        try:
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            symbols = data.get("symbols", [])
            tickers = {s["baseAsset"].upper() for s in symbols if s.get("status") == "TRADING"}
            # Простейшая карта имен (можно расширять руками)
            name_map = {
                "bitcoin": "BTC", "btc": "BTC",
                "ethereum": "ETH", "ether": "ETH", "eth": "ETH",
                "solana": "SOL", "sol": "SOL",
                "xrp": "XRP", "ripple": "XRP",
                "cardano": "ADA", "ada": "ADA",
                "dogecoin": "DOGE", "doge": "DOGE",
                "tron": "TRX", "polkadot": "DOT", "litecoin": "LTC",
                "matic": "MATIC", "polygon": "MATIC",
                "binance coin": "BNB", "bnb": "BNB",
                "chainlink": "LINK", "aptos": "APT", "arbitrum": "ARB",
                "optimism": "OP",
            }
            return tickers, name_map
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Failed to load Binance exchangeInfo: {last_err}")

def fetch_rss(url: str, source_name: str) -> List[dict]:
    feed = feedparser.parse(url)
    items = []
    for e in feed.entries:
        item = {
            "id": e.get("id") or e.get("link"),
            "title": e.get("title", ""),
            "link": e.get("link", ""),
            "summary": e.get("summary", ""),
            "published": e.get("published") or e.get("updated"),
            "source": source_name,
        }
        # fallback id
        if not item["id"]:
            item["id"] = _hash_id(source_name, item["title"], item["link"])
        items.append(item)
    return items

def fetch_binance_announcements() -> List[dict]:
    """
    Публичный CMS JSON, который использует фронтенд Binance. Может меняться со временем.
    Стараемся брать «объявления» из раздела Support.
    """
    endpoints = [
        # Общий лист статей
        "https://www.binance.com/bapi/composite/v1/public/cms/article/list?type=1&page=1&rows=20",
        # Лист по категории «Latest»/«Announcement» может отличаться, пробуем общий
    ]
    items: List[dict] = []
    for url in endpoints:
        try:
            resp = requests.get(url, timeout=10, headers={"User-Agent":"Mozilla/5.0"})
            resp.raise_for_status()
            data = resp.json()
            rows = data.get("data", {}).get("articles", []) or data.get("data", {}).get("list", [])
            for r in rows:
                title = r.get("title", "")
                code = r.get("code") or r.get("id") or r.get("articleCode")
                link = "https://www.binance.com/en/support/announcement/" + (r.get("code") or r.get("id") or "")
                items.append({
                    "id": code or _hash_id("binance_ann", title, link),
                    "title": title,
                    "link": link,
                    "summary": r.get("summary") or r.get("brief") or "",
                    "published": r.get("releaseDate") or r.get("publishDate") or "",
                    "source": "Binance Announcements",
                })
        except Exception as e:
            logger.warning("Binance CMS fetch failed: %s", e)
    return items

def fetch_from_config_entry(entry: dict) -> List[dict]:
    t = entry.get("type")
    name = entry.get("name") or t
    url = entry.get("url")
    if t == "rss":
        return fetch_rss(url, name)
    elif t == "binance_announcements":
        return fetch_binance_announcements()
    else:
        return []
