#!/usr/bin/env python3
"""Готовит JSON для страницы GenWatch из собранной SQLite.

Читает ../data/genwatch.db, пишет ../data/export/genwatch.json.
Ничего не скачивает: работает только с тем, что уже собрано коллектором.
"""
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DB = os.path.join(ROOT, "data", "genwatch.db")
OUT_DIR = os.path.join(ROOT, "data", "export")
OUT = os.path.join(OUT_DIR, "genwatch.json")


def main():
    if not os.path.exists(DB):
        print("базы нет, сначала коллектор", file=sys.stderr)
        return 1
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    runs_ok = cur.execute("SELECT COUNT(*) c FROM runs WHERE ok=1").fetchone()["c"]
    runs_fail = cur.execute("SELECT COUNT(*) c FROM runs WHERE ok=0").fetchone()["c"]
    first = cur.execute("SELECT MIN(ts) t FROM runs WHERE ok=1").fetchone()["t"]
    last = cur.execute("SELECT MAX(ts) t FROM runs WHERE ok=1").fetchone()["t"]
    age_h = None
    if last:
        age_h = round((datetime.now(timezone.utc)
                       - datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                       ).total_seconds() / 3600, 2)

    series = [dict(r) for r in cur.execute(
        "SELECT ts, active, quarantined, inactive, total FROM stats ORDER BY ts")]
    now = series[-1] if series else {}

    tel_rows = [dict(r) for r in cur.execute(
        "SELECT moniker, network, metrics_status, logs_status, clean_streak_days,"
        " metrics_shame_started_at, logs_shame_started_at, version_shame_started_at"
        " FROM telemetry_state ORDER BY clean_streak_days ASC, moniker")]
    n = len(tel_rows)
    tel = {
        "n": n,
        "metrics_off": sum(1 for r in tel_rows if r["metrics_status"] == "shame"),
        "logs_off": sum(1 for r in tel_rows if r["logs_status"] == "shame"),
        "stale_version": sum(1 for r in tel_rows if r["version_shame_started_at"]),
        "streak_zero": sum(1 for r in tel_rows if r["clean_streak_days"] == 0),
        "rows": tel_rows,
    }

    chain = {}
    for r in cur.execute(
            "SELECT network, ts, validators_count, active_count, joined_count, quarantined, min_stake, error"
            " FROM chain_stats WHERE ts=(SELECT MAX(ts) FROM chain_stats) "):
        chain[r["network"]] = dict(r)
    chain_series = [dict(r) for r in cur.execute(
        "SELECT ts, network, active_count, quarantined FROM chain_stats ORDER BY ts")]

    # Оборот статусов: сколько нод меняли статус в каждом прогоне. Это и есть
    # главный сюжет данных, а не единичный «инцидент»: набор колеблется.
    churn = [dict(r) for r in cur.execute(
        "SELECT ts, COUNT(*) AS n FROM node_events WHERE field='status' GROUP BY ts ORDER BY ts")]

    events = []
    for r in cur.execute(
            "SELECT ts, moniker, network, field, old, new FROM node_events "
            "UNION ALL SELECT ts, moniker, network, field, old, new FROM telemetry_events "
            "ORDER BY ts DESC LIMIT 200"):
        events.append(dict(r))

    doc = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": {
            "wallets": "https://portal-admin.genlayer.foundation/api/v1/validators/wallets/",
            "telemetry": "https://portal-admin.genlayer.foundation/api/v1/validators/wallets/wall-of-shame/",
            "note": "Second-hand: these are the Foundation's own aggregates, not our own measurement.",
        },
        "collection": {"runs_ok": runs_ok, "runs_failed": runs_fail,
                       "first": first, "last": last, "age_hours": age_h},
        "now": now,
        "series": series,
        "telemetry": tel,
        "chain": chain,
        "chain_series": chain_series,
        "churn": churn,
        "events": events,
    }
    # Отдельный health-эндпоинт: его проверяет наш же контракт на Studionet.
    # Значение status не константа, иначе проверять было бы нечего: оно зависит
    # от того, был ли удачный сбор за последние три часа.
    healthy = age_h is not None and age_h <= 3 and runs_ok > 0
    health = {
        "status": "ok" if healthy else "degraded",
        "last_collection": last,
        "age_hours": age_h,
        "runs_ok": runs_ok,
        "runs_failed": runs_fail,
        "service": "genwatch-collector",
    }

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "health.json"), "w", encoding="utf-8") as f:
        json.dump(health, f, ensure_ascii=False)

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{OUT}: точек {len(series)}, нод в телеметрии {n}, событий {len(events)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
