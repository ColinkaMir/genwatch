#!/usr/bin/env python3
"""Офлайновый смоук-тест GenWatch.

Ничего не скачивает и не требует собранной базы: работает на образце из
`data/sample/genwatch.json`. Задача теста не в покрытии, а в том, чтобы человек,
который клонировал репозиторий, за десять секунд убедился, что у него всё
запускается, и чтобы CI ловил поломки декодера и экспорта.

Запуск: python3 tests/smoke.py
"""
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "collector"))

import chain  # noqa: E402
from keccak import keccak256, selector  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("  OK   " if cond else "  FAIL ") + name + (f" ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def main():
    print("keccak")
    check("пустая строка даёт известный вектор",
          keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
    check("селектор transfer(address,uint256) = 0xa9059cbb",
          selector("transfer(address,uint256)") == "0xa9059cbb")
    check("селектор activeValidatorsCount() стабилен",
          selector("activeValidatorsCount()").startswith("0x"))

    print("\nдекодер ответов контракта")
    # address[] из двух элементов, собранный вручную: смещение, длина, два слова
    blob = "0x" + "00" * 31 + "20" + "00" * 31 + "02" + "00" * 12 + "11" * 20 + "00" * 12 + "22" * 20
    got = chain.as_address_array(blob)
    check("address[] раскладывается в два адреса", got == ["0x" + "11" * 20, "0x" + "22" * 20], str(got))
    check("пустой ответ даёт пустой список", chain.as_address_array("0x") == [])
    check("uint256 читается", chain.as_uint("0x2a") == 42)

    print("\nконфигурация сетей")
    check("две сети описаны", set(chain.NETWORKS) == {"asimov", "bradbury"})
    for net, cfg in chain.NETWORKS.items():
        check(f"{net}: адрес контракта похож на адрес",
              cfg["staking"].startswith("0x") and len(cfg["staking"]) == 42)
        check(f"{net}: RPC по https", cfg["rpc"].startswith("https://"))

    print("\nобразец данных")
    sample_path = os.path.join(ROOT, "data", "sample", "genwatch.json")
    check("образец на месте", os.path.exists(sample_path))
    if os.path.exists(sample_path):
        d = json.load(open(sample_path, encoding="utf-8"))
        for key in ("collection", "now", "series", "telemetry", "chain", "churn", "events"):
            check(f"в образце есть раздел {key}", key in d)
        check("серия непустая", len(d.get("series", [])) > 0)
        check("в разделе chain обе сети", set(d.get("chain", {})) == {"asimov", "bradbury"})

    print("\nсхема базы")
    con = sqlite3.connect(":memory:")
    schema_src = open(os.path.join(ROOT, "collector", "genwatch_collect.py"), encoding="utf-8").read()
    start = schema_src.index('SCHEMA = """') + len('SCHEMA = """')
    con.executescript(schema_src[start:schema_src.index('"""', start)])
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ("runs", "stats", "node_state", "node_events", "telemetry_state",
              "telemetry_events", "chain_stats", "chain_quarantine"):
        check(f"таблица {t} создаётся", t in tables)

    print()
    if FAILS:
        print(f"ПРОВАЛЕНО {len(FAILS)}: {', '.join(FAILS)}")
        return 1
    print("все проверки пройдены")
    return 0


if __name__ == "__main__":
    sys.exit(main())
