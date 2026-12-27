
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
            return float(data["dash"]["usd"])


def calculate_dash(usd, price):
    return float(
        (Decimal(str(usd)) / Decimal(str(price))).quantize(
            Decimal("0.00000001"),
            rounding=ROUND_UP
        )
    )


async def check_dash_payment(address, expected_amount):
    rpc_url = os.getenv("DASH_RPC_URL")
    rpc_user = os.getenv("DASH_RPC_USER")
    rpc_password = os.getenv("DASH_RPC_PASSWORD")

    if not all([rpc_url, rpc_user, rpc_password]):
        return None

    payload = {
        "jsonrpc": "1.0",
        "id": "shop",
        "method": "listtransactions",
        "params": ["*", 1000, 0, True]
    }

    timeout = aiohttp.ClientTimeout(total=20)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            rpc_url,
            json=payload,
            auth=aiohttp.BasicAuth(rpc_user, rpc_password),
            timeout=timeout
        ) as response:
            response.raise_for_status()
            result = await response.json()

    if result.get("error"):
        raise RuntimeError("DASH RPC error")

    confirmations_needed = int(
        os.getenv("DASH_CONFIRMATIONS", "6")
    )

    for tx in result.get("result", []):
        if (
            tx.get("category") == "receive"
            and tx.get("address") == address
            and tx.get("confirmations", 0) >= confirmations_needed
            and Decimal(str(tx.get("amount", 0)))
                == Decimal(str(expected_amount))
        ):
            return tx.get("txid")

    return None
