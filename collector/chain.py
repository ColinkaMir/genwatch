#!/usr/bin/env python3
"""Чтение валидаторского набора GenLayer напрямую из стейкинг-контракта.

Зачем: всё, что мы собирали до сих пор, было агрегатом портала, то есть вторичным.
Здесь мы спрашиваем цепочку. Это позволяет (1) не зависеть от чужого конвейера и
(2) видеть расхождение между тем, что говорит портал, и тем, что записано в контракте.

Адреса и RPC взяты из официального пакета `genlayer-js@1.1.8`
(`dist/chunk-XCQTIUTU.js`, объекты `STAKING_CONTRACT` в описаниях сетей), а не выдуманы.

Зависимостей нет: селекторы считает `keccak.py`, ABI-разбор ручной и покрывает
ровно те типы, которые нам нужны (uint256 и address[]).
"""
import json
import urllib.request

from keccak import selector

UA = "GenWatch/0.1 (+https://genwatch.prooflines.org) read-only"
TIMEOUT = 30

NETWORKS = {
    "asimov": {
        "rpc": "https://rpc-asimov.genlayer.com",
        "staking": "0x63Fa5E0bb10fb6fA98F44726C5518223F767687A",
    },
    "bradbury": {
        "rpc": "https://rpc-bradbury.genlayer.com",
        "staking": "0x4A4449E617F8D10FDeD0b461CadEf83939E821A5",
    },
}

# view-функции без аргументов, которые нам интересны
COUNTERS = ("validatorsCount()", "activeValidatorsCount()", "validatorsJoinedCount()",
            "validatorMinStake()")


def rpc(url, method, params):
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "content-type": "application/json",
        # без осмысленного User-Agent RPC отвечает 403: поймано при первом же вызове
        "User-Agent": UA,
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.load(r)


def call(url, to, signature, args_hex=""):
    r = rpc(url, "eth_call", [{"to": to, "data": selector(signature) + args_hex}, "latest"])
    if "error" in r:
        raise RuntimeError(f"{signature}: {r['error'].get('message')}")
    return r.get("result") or "0x"


def as_uint(hexstr):
    return int(hexstr, 16) if hexstr and hexstr != "0x" else None


def as_address_array(hexstr):
    """Декодирует ABI-ответ вида (address[]): смещение, длина, затем слова."""
    if not hexstr or hexstr == "0x":
        return []
    b = hexstr[2:]
    n = int(b[64:128], 16)
    return ["0x" + b[128 + i * 64 + 24: 128 + (i + 1) * 64] for i in range(n)]


def read_network(name):
    cfg = NETWORKS[name]
    out = {"network": name, "chain_id": None, "error": None}
    try:
        out["chain_id"] = as_uint(rpc(cfg["rpc"], "eth_chainId", [])["result"])
        for sig in COUNTERS:
            out[sig[:-2]] = as_uint(call(cfg["rpc"], cfg["staking"], sig))
        q = as_address_array(call(cfg["rpc"], cfg["staking"], "getValidatorQuarantineList()"))
        out["quarantined"] = len(q)
        out["quarantine_list"] = sorted(q)
    except Exception as e:  # noqa: BLE001 — любая сеть или контракт
        out["error"] = str(e)[:300]
    return out


def read_all():
    return {n: read_network(n) for n in NETWORKS}


if __name__ == "__main__":
    for name, d in read_all().items():
        if d["error"]:
            print(f"{name}: ОШИБКА {d['error']}")
            continue
        print(f"{name} (chain id {d['chain_id']}): всего {d['validatorsCount']}, "
              f"активных {d['activeValidatorsCount']}, вступивших за всё время {d['validatorsJoinedCount']}, "
              f"в карантине {d['quarantined']}, минимальный стейк "
              f"{d['validatorMinStake'] / 10**18:,.0f} GEN")
