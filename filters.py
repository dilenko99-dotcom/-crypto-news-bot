from __future__ import annotations
import re
from typing import Iterable, Tuple, Set, Dict

# Базовые «сильные» триггеры, которые чаще всего двигают цену краткосрок
BASE_STRONG_KEYWORDS = [
    # Списки/делисты/торговые события
    r"binance\s+lists?", r"listing", r"delisting", r"will\s+list", r"adds?\s+support",
    r"trading\s+start", r"trading\s+begins", r"perpetuals?", r"margin\s+trading",
    # Сетевые события
    r"hard\s*fork", r"upgrade", r"network\s+(halt|pause|resumed?)", r"mainnet",
    r"snapshot", r"airdrop", r"token\s*unlock", r"burn",
    # Риски/инциденты
    r"hack", r"exploit", r"vulnerability", r"breach", r"incident", r"compromis(?:e|ed)",
    r"rug\s*pull", r"phishing",
    # Биржевые статусы
    r"deposits?\s+(suspend|resume|halt)", r"withdrawals?\s+(suspend|resume|halt)",
    # Регуляторные
    r"\bsec\b", r"\bcftc\b", r"lawsuit", r"settlement", r"subpoena", r"etf", r"approval",
]

# Дополнительные «слабые» ключи (в «широком» режиме достаточно одного совпадения)
BASE_WEAK_KEYWORDS = [
    r"partnership", r"integration", r"listing\s+proposal", r"roadmap", r"tokenomics",
    r"launch", r"release", r"bridge", r"merge", r"testnet",
]

WORD_BOUNDARY = r"(?<![A-Z0-9]){sym}(?![A-Z0-9])"

def compile_keywords(extra_keywords: Iterable[str]) -> Tuple[re.Pattern, re.Pattern]:
    strong = BASE_STRONG_KEYWORDS + [re.escape(k) for k in extra_keywords]
    weak = BASE_WEAK_KEYWORDS + [re.escape(k) for k in extra_keywords]
    strong_rx = re.compile("|".join(strong), re.IGNORECASE)
    weak_rx = re.compile("|".join(weak), re.IGNORECASE)
    return strong_rx, weak_rx

def find_tickers(text: str, binance_tickers: Set[str], name_map: Dict[str, str]) -> Set[str]:
    """Ищем тикеры (BTC, ETH, SOL, ...) и несколько распространенных синонимов по именам проектов."""
    hits: Set[str] = set()
    if not text:
        return hits
    # Быстрый поиск по тикерам с учетом границ «слов» (для заглавных тикеров)
    upper_text = text.upper()
    for sym in binance_tickers:
        # игнорируем очевидный шум
        if sym in {"USD", "USDT", "USDC", "TRY", "EUR", "BUSD"}:
            continue
        rx = re.compile(WORD_BOUNDARY.format(sym=re.escape(sym)))
        if rx.search(upper_text):
            hits.add(sym)
    # Синонимы по именам (ethereum -> ETH)
    lower_text = text.lower()
    for name, sym in name_map.items():
        if name in lower_text:
            hits.add(sym.upper())
    return hits

def is_price_moving(text: str, strong_rx: re.Pattern, weak_rx: re.Pattern, tickers: Set[str], strict: bool) -> Tuple[bool, str]:
    """Возвращает (совпадение?, причина). strict=True требует сильное слово ИЛИ явную "lists/delisting/binance".
       В широком режиме хватит любого из (сильное слово, слабое слово, тикер)."""
    if not text:
        return False, "empty"
    strong = bool(strong_rx.search(text))
    weak = bool(weak_rx.search(text))
    has_ticker = bool(tickers)
    if strong and has_ticker:
        return True, "strong+tickers"
    # Явные кейсы листинга/делиста даже без тикера в заголовке
    explicit = re.search(r"binance\s+(lists?|delist|delisting)", text, re.IGNORECASE) is not None
    if explicit:
        return True, "explicit_binance_list_delist"
    if strict:
        return False, "strict_no_match"
    # широк. режим
    if strong or weak or has_ticker:
        return True, "wide_match"
    return False, "no_match"
