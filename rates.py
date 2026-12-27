"""DASH/USD փոխարժեք՝ 3 անվճար API, եթե մեկը չաշխատի՝ փորձում է հաջորդը։"""
import logging
import time
from decimal import Decimal, ROUND_UP

import aiohttp

SOURCES = [
    ("https://api.coingecko.com/api/v3/simple/price?ids=dash&vs_currencies=usd",
     lambda j: j["dash"]["usd"]),
    ("https://api.coinbase.com/v2/prices/DASH-USD/spot",
     lambda j: j["data"]["amount"]),
    ("https://api.kraken.com/0/public/Ticker?pair=DASHUSD",
     lambda j: next(iter(j["result"].values()))["c"][0]),
]
_cache = (0.0, None)


async def dash_usd() -> Decimal:
    global _cache
    if _cache[1] and time.time() - _cache[0] < 60:
        return _cache[1]
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
        for url, parse in SOURCES:
            try:
                async with session.get(url) as resp:
                    resp.raise_for_status()
                    rate = Decimal(str(parse(await resp.json())))
                if rate > 0:
                    _cache = (time.time(), rate)
                    return rate
            except Exception as exc:  # հաջորդ աղբյուրը
                logging.warning("rate source failed %s: %s", url, exc)
    raise RuntimeError("no DASH rate")


def to_dash(cents: int, rate: Decimal) -> str:
    return str((Decimal(cents) / 100 / rate).quantize(Decimal("0.00000001"), rounding=ROUND_UP))
