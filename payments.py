from decimal import Decimal
import os
import aiohttp

DEFAULT_DASH_ADDRESS = "XrNmF7NxwcaBjnJYEMWvm6tQM57TPNGDet"

EXPLORERS = [
    "https://insight.dash.org/insight-api/tx/{txid}",
    "https://dashblockexplorer.com/api/tx/{txid}",
]


def _get_dash_address() -> str:
    return (os.getenv("DASH_ADDRESS") or DEFAULT_DASH_ADDRESS).strip()


def _get_min_confirmations() -> int:
    try:
        return int(os.getenv("DASH_CONFIRMATIONS", "1"))
    except ValueError:
        return 1


def _extract_output_dash(data: dict, target_address: str) -> Decimal:
    total = Decimal("0")

    vouts = data.get("vout")
    if isinstance(vouts, list):
        for out in vouts:
            if not isinstance(out, dict):
                continue
            spk = out.get("scriptPubKey") or {}
            addrs = spk.get("addresses") or []
            if target_address in addrs:
                val = out.get("value")
                if val is not None:
                    total += Decimal(str(val))
                else:
                    sat = out.get("valueSat")
                    if sat is not None:
                        total += Decimal(str(sat)) / Decimal("100000000")
        return total

    outputs = data.get("outputs")
    if isinstance(outputs, list):
        for out in outputs:
            if not isinstance(out, dict):
                continue
            addrs = out.get("addresses") or []
            if target_address in addrs:
                val = out.get("value")
                if val is not None:
                    total += Decimal(str(val))
    return total


def _extract_confirmations(data: dict) -> int:
    for key in ("confirmations", "confirmationsFromCache"):
        if key in data and data[key] is not None:
            try:
                return int(data[key])
            except (ValueError, TypeError):
                pass
    return 0


async def verify_dash_txid(
    txid: str,
    expected_dash: Decimal,
    address: str | None = None,
    min_confirmations: int | None = None,
) -> tuple[bool, str, Decimal]:
    """Ստուգում է DASH txid-ն հանրային explorer API-ներով։"""
    target_address = (address or _get_dash_address()).strip()
    required_confs = (
        _get_min_confirmations() if min_confirmations is None else int(min_confirmations)
    )

    clean_txid = (txid or "").strip().lower()
    if len(clean_txid) != 64:
        return False, "Սխալ txid ձևաչափ (պետք է լինի 64 նիշ)։", Decimal("0")

    timeout = aiohttp.ClientTimeout(total=15)
    last_error = "Explorer-ները հասանելի չեն։"

    async with aiohttp.ClientSession(timeout=timeout) as session:
        for template in EXPLORERS:
            url = template.format(txid=clean_txid)
            try:
                async with session.get(url) as resp:
                    if resp.status == 404:
                        last_error = "Տրանզակցիան բլոկչեյնում չի գտնվել։"
                        continue
                    if resp.status >= 400:
                        last_error = f"Explorer HTTP {resp.status}"
                        continue
                    data = await resp.json()
            except Exception as exc:
                last_error = f"Կապի սխալ՝ {exc}"
                continue

            if not isinstance(data, dict) or not (
                data.get("txid") or data.get("vout") or data.get("outputs")
            ):
                last_error = "Անվավեր տրանզակցիայի տվյալներ։"
                continue

            received = _extract_output_dash(data, target_address)
            if received <= 0:
                return (
                    False,
                    f"Այս txid-ում {target_address} հասցեին մուտք չկա։",
                    Decimal("0"),
                )

            confs = _extract_confirmations(data)
            if confs < required_confs:
                return (
                    False,
                    f"Հաստատումները քիչ են ({confs}/{required_confs})։",
                    received,
                )

            expected = Decimal(str(expected_dash))
            if received + Decimal("0.00000001") < expected:
                return (
                    False,
                    f"Գումարը քիչ է՝ ստացվել է {received:.8f} DASH, պահանջվում է {expected:.8f} DASH։",
                    received,
                )

            return True, "OK", received

    return False, last_error, Decimal("0")
