
import os
import aiohttp
from decimal import Decimal, ROUND_UP


async def get_dash_price():
    url = (
        "https://api.coingecko.com/api/v3/simple/price"
        "?ids=dash&vs_currencies=usd"
    )

    timeout = aiohttp.ClientTimeout(total=15)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url) as response:
            response.raise_for_status()
            data = await response.json()
            return Decimal(str(data["dash"]["usd"]))


def calculate_dash(usd, price):
    return (
        Decimal(str(usd)) / Decimal(str(price))
    ).quantize(Decimal("0.00000001"), rounding=ROUND_UP)


async def rpc_call(method, params=None):
    url = os.environ["DASH_RPC_URL"]
    user = os.environ["DASH_RPC_USER"]
    password = os.environ["DASH_RPC_PASSWORD"]

    payload = {
        "jsonrpc": "1.0",
        "id": "dash-shop",
        "method": method,
        "params": params or []
    }

    timeout = aiohttp.ClientTimeout(total=20)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            url,
            json=payload,
            auth=aiohttp.BasicAuth(user, password)
        ) as response:
            response.raise_for_status()
            data = await response.json()

    if data.get("error"):
        raise RuntimeError(str(data["error"]))

    return data.get("result")


async def check_payment(address, amount, created_at):
    transactions = await rpc_call(
        "listtransactions",
        ["*", 1000, 0, True]
    )

    confirmations = int(os.getenv("DASH_CONFIRMATIONS", "6"))
    expected = Decimal(str(amount))

    for tx in transactions:
        if tx.get("category") != "receive":
            continue

        if tx.get("address") != address:
            continue

        if int(tx.get("time", 0)) < int(created_at):
            continue

        if int(tx.get("confirmations", 0)) < confirmations:
            continue

        received = Decimal(str(tx.get("amount", 0)))

        if received != expected:
            continue

        txid = tx.get("txid")

        if txid:
            return txid

    return None
