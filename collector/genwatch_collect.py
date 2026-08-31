#!/usr/bin/env python3
"""GenWatch — сбор истории по валидаторскому набору GenLayer.

Читает два ПУБЛИЧНЫХ эндпоинта портала (авторизация не нужна):
  /api/v1/validators/wallets/            — 135 кошельков нод: статус, сеть, оператор, стейк
  /api/v1/validators/wallets/wall-of-shame/ — телеметрия активных нод: метрики, логи, версия, серии

Зачем: портал показывает только СРЕЗ на сейчас, истории нет ни у кого снаружи, а страница
Wall of Shame в интерфейсе вообще заперта для не-валидаторов. Начинаем копить историю сейчас,
чтобы к запуску дашборда там были недели наблюдений, а не пустые графики.

Только чтение. Ничего никуда не отправляет.

Запуск:
  python3 genwatch_collect.py            собрать и записать
  python3 genwatch_collect.py --report   показать текущее состояние и свежесть данных
"""
import gzip
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

import chain
from datetime import datetime, timezone

BASE = "https://portal-admin.genlayer.foundation/api/v1"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DB = os.path.join(ROOT, "data", "genwatch.db")
RAW = os.path.join(ROOT, "data", "raw")
UA = "GenWatch/0.1 (+https://genwatch.prooflines.org) read-only collector"
TIMEOUT = 30
RETRIES = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, ok INTEGER NOT NULL, error TEXT,
  wallets_n INTEGER, shame_n INTEGER, duration_ms INTEGER);
CREATE TABLE IF NOT EXISTS stats (
  ts TEXT PRIMARY KEY, total INTEGER, active INTEGER, quarantined INTEGER,
  banned INTEGER, inactive INTEGER);
CREATE TABLE IF NOT EXISTS node_state (
  address TEXT NOT NULL, network TEXT NOT NULL,
  first_seen TEXT, last_seen TEXT, moniker TEXT,
  operator_name TEXT, operator_address TEXT,
  status TEXT, v_stake TEXT, d_stake TEXT,
  PRIMARY KEY (address, network));
CREATE TABLE IF NOT EXISTS node_events (
  ts TEXT NOT NULL, address TEXT NOT NULL, network TEXT,
  moniker TEXT, field TEXT NOT NULL, old TEXT, new TEXT);
CREATE INDEX IF NOT EXISTS ix_node_events_ts ON node_events(ts);
CREATE TABLE IF NOT EXISTS telemetry_state (
  address TEXT NOT NULL, network TEXT NOT NULL, moniker TEXT,
  metrics_status TEXT, logs_status TEXT, clean_streak_days INTEGER,
  metrics_shame_started_at TEXT, logs_shame_started_at TEXT,
  version_shame_started_at TEXT, last_grafana_check_at TEXT, last_seen TEXT,
  PRIMARY KEY (address, network));
CREATE TABLE IF NOT EXISTS chain_stats (
  ts TEXT NOT NULL, network TEXT NOT NULL,
  validators_count INTEGER, active_count INTEGER, joined_count INTEGER,
  quarantined INTEGER, min_stake TEXT, error TEXT,
  PRIMARY KEY (ts, network));
CREATE TABLE IF NOT EXISTS chain_quarantine (
  ts TEXT NOT NULL, network TEXT NOT NULL, address TEXT NOT NULL,
  PRIMARY KEY (ts, network, address));
CREATE TABLE IF NOT EXISTS telemetry_events (
  ts TEXT NOT NULL, address TEXT NOT NULL, network TEXT, moniker TEXT,
  field TEXT NOT NULL, old TEXT, new TEXT);
CREATE INDEX IF NOT EXISTS ix_tel_events_ts ON telemetry_events(ts);
"""

TRACK_NODE = ("status", "v_stake", "d_stake", "moniker", "operator_name")
TRACK_TEL = ("metrics_status", "logs_status", "clean_streak_days",
             "metrics_shame_started_at", "logs_shame_started_at",
             "version_shame_started_at")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch(path):
    """GET с повторами. Транзиентную ошибку подтверждаем повтором, а не объявляем сразу."""
    last = None
    for attempt in range(RETRIES):
        try:
            req = urllib.request.Request(BASE + path, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return json.loads(r.read().decode())
        except Exception as e:  # noqa: BLE001 — сеть, нас интересует любой сбой
            last = e
            if attempt < RETRIES - 1:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{path}: {last}")


def save_raw(ts, name, payload):
    day = ts[:10]
    d = os.path.join(RAW, day)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{ts[11:16].replace(':','')}-{name}.json.gz")
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump(payload, f)


def upsert(cur, ts, table, key, row, tracked, ev_table):
    """Пишет текущее состояние и лог изменений по отслеживаемым полям."""
    cur.execute(f"SELECT * FROM {table} WHERE address=? AND network=?", key)
    prev = cur.fetchone()
    cols = [c[0] for c in cur.description] if prev else []
    old = dict(zip(cols, prev)) if prev else {}
    for field in tracked:
        if field not in row:
            continue
        new_v = row[field]
        if prev and str(old.get(field)) != str(new_v):
            cur.execute(
                f"INSERT INTO {ev_table} (ts,address,network,moniker,field,old,new) VALUES (?,?,?,?,?,?,?)",
                (ts, key[0], key[1], row.get("moniker"), field, str(old.get(field)), str(new_v)))
    fields = list(row.keys())
    ph = ",".join("?" * len(fields))
    cur.execute(
        f"INSERT INTO {table} ({','.join(fields)}) VALUES ({ph}) "
        f"ON CONFLICT(address,network) DO UPDATE SET " +
        ",".join(f"{f}=excluded.{f}" for f in fields if f not in ("address", "network", "first_seen")),
        [row[f] for f in fields])


def collect():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    os.makedirs(RAW, exist_ok=True)
    con = sqlite3.connect(DB)
    con.executescript(SCHEMA)
    cur = con.cursor()
    ts = now()
    t0 = time.time()
    try:
        wallets = fetch("/validators/wallets/")
        shame = fetch("/validators/wallets/wall-of-shame/")
    except Exception as e:  # noqa: BLE001
        cur.execute("INSERT INTO runs (ts,ok,error,duration_ms) VALUES (?,0,?,?)",
                    (ts, str(e)[:400], int((time.time() - t0) * 1000)))
        con.commit()
        print(f"СБОЙ {ts}: {e}", file=sys.stderr)
        return 1

    # Сырьё держим не каждый час: полный слепок 35 KB на прогон дал бы 600 MB в год
    # при том, что данные меняются редко. Пишем первый прогон суток (базовая линия)
    # и любой прогон, где что-то изменилось (решение принимается ниже, после diff).
    raw_needed = not os.path.exists(os.path.join(RAW, ts[:10]))

    st = wallets.get("stats") or {}
    cur.execute("INSERT OR REPLACE INTO stats VALUES (?,?,?,?,?,?)",
                (ts, st.get("total"), st.get("active"), st.get("quarantined"),
                 st.get("banned"), st.get("inactive")))

    for w in wallets.get("wallets", []):
        op = w.get("operator_user") or {}
        row = dict(address=w["address"], network=w["network"], last_seen=ts,
                   first_seen=ts, moniker=w.get("moniker"),
                   operator_name=op.get("name"), operator_address=w.get("operator_address"),
                   status=w.get("status"), v_stake=str(w.get("v_stake")), d_stake=str(w.get("d_stake")))
        upsert(cur, ts, "node_state", (row["address"], row["network"]), row, TRACK_NODE, "node_events")

    for s in shame.get("wallets", []):
        row = dict(address=s["address"], network=s["network"], moniker=s.get("moniker"),
                   metrics_status=s.get("metrics_status"), logs_status=s.get("logs_status"),
                   clean_streak_days=s.get("clean_streak_days"),
                   metrics_shame_started_at=s.get("metrics_shame_started_at"),
                   logs_shame_started_at=s.get("logs_shame_started_at"),
                   version_shame_started_at=s.get("version_shame_started_at"),
                   last_grafana_check_at=s.get("last_grafana_check_at"), last_seen=ts)
        upsert(cur, ts, "telemetry_state", (row["address"], row["network"]), row,
               TRACK_TEL, "telemetry_events")

    # Второй источник, первичный: сам стейкинг-контракт. Портал это агрегат фонда,
    # цепочка это запись. Расхождение между ними само по себе информация.
    ch = chain.read_all()
    for net, d in ch.items():
        cur.execute("INSERT OR REPLACE INTO chain_stats VALUES (?,?,?,?,?,?,?,?)",
                    (ts, net, d.get("validatorsCount"), d.get("activeValidatorsCount"),
                     d.get("validatorsJoinedCount"), d.get("quarantined"),
                     str(d.get("validatorMinStake")), d.get("error")))
        for a in d.get("quarantine_list", []):
            cur.execute("INSERT OR REPLACE INTO chain_quarantine VALUES (?,?,?)", (ts, net, a))

    changed = cur.execute("SELECT COUNT(*) FROM node_events WHERE ts=?", (ts,)).fetchone()[0] \
        + cur.execute("SELECT COUNT(*) FROM telemetry_events WHERE ts=?", (ts,)).fetchone()[0]
    if raw_needed or changed:
        save_raw(ts, "wallets", wallets)
        save_raw(ts, "wall-of-shame", shame)

    cur.execute("INSERT INTO runs (ts,ok,wallets_n,shame_n,duration_ms) VALUES (?,1,?,?,?)",
                (ts, len(wallets.get("wallets", [])), len(shame.get("wallets", [])),
                 int((time.time() - t0) * 1000)))
    con.commit()

    ev = cur.execute("SELECT COUNT(*) FROM node_events WHERE ts=?", (ts,)).fetchone()[0]
    tev = cur.execute("SELECT COUNT(*) FROM telemetry_events WHERE ts=?", (ts,)).fetchone()[0]
    ch_line = ", ".join(
        f"{n}: {d.get('activeValidatorsCount')}/{d.get('validatorsCount')} акт., карантин {d.get('quarantined')}"
        if not d.get("error") else f"{n}: ОШИБКА" for n, d in ch.items())
    print(f"{ts} ok: нод {len(wallets.get('wallets', []))}, телеметрия {len(shame.get('wallets', []))}, "
          f"изменений по нодам {ev}, по телеметрии {tev} | цепочка -> {ch_line}")
    con.close()
    return 0


def report():
    if not os.path.exists(DB):
        print("базы ещё нет, запусти сбор без ключей")
        return 1
    con = sqlite3.connect(DB)
    cur = con.cursor()
    last = cur.execute("SELECT ts,ok,error FROM runs ORDER BY run_id DESC LIMIT 1").fetchone()
    ok_runs = cur.execute("SELECT COUNT(*) FROM runs WHERE ok=1").fetchone()[0]
    fail = cur.execute("SELECT COUNT(*) FROM runs WHERE ok=0").fetchone()[0]
    first = cur.execute("SELECT MIN(ts) FROM runs WHERE ok=1").fetchone()[0]
    print(f"прогонов удачных {ok_runs}, неудачных {fail}, первый {first}, последний {last[0]}")
    # свежесть: молчание не является успехом, поэтому проверяем возраст последнего удачного прогона
    lastok = cur.execute("SELECT ts FROM runs WHERE ok=1 ORDER BY run_id DESC LIMIT 1").fetchone()
    if lastok:
        age = (datetime.now(timezone.utc) - datetime.strptime(lastok[0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() / 3600
        flag = "СТАРЫЕ ДАННЫЕ" if age > 3 else "свежие"
        print(f"возраст последнего удачного сбора {age:.1f} ч ({flag})")
    s = cur.execute("SELECT * FROM stats ORDER BY ts DESC LIMIT 1").fetchone()
    if s:
        print(f"срез {s[0]}: всего {s[1]}, активных {s[2]}, карантин {s[3]}, бан {s[4]}, неактивных {s[5]}")
    print("\nтелеметрия активных:")
    for label, q in (("метрики выключены", "metrics_status='shame'"),
                     ("логи выключены", "logs_status='shame'"),
                     ("устаревшая версия", "version_shame_started_at IS NOT NULL"),
                     ("чистая серия обнулена", "clean_streak_days=0")):
        n = cur.execute(f"SELECT COUNT(*) FROM telemetry_state WHERE {q}").fetchone()[0]
        tot = cur.execute("SELECT COUNT(*) FROM telemetry_state").fetchone()[0]
        print(f"  {label}: {n} из {tot}")
    ev = cur.execute("SELECT ts,moniker,network,field,old,new FROM node_events "
                     "ORDER BY ts DESC LIMIT 10").fetchall()
    if ev:
        print("\nпоследние изменения по нодам:")
        for e in ev:
            print(f"  {e[0]} {e[1]} ({e[2]}) {e[3]}: {e[4]} -> {e[5]}")
    tev = cur.execute("SELECT ts,moniker,field,old,new FROM telemetry_events "
                      "ORDER BY ts DESC LIMIT 10").fetchall()
    if tev:
        print("\nпоследние изменения по телеметрии:")
        for e in tev:
            print(f"  {e[0]} {e[1]} {e[2]}: {e[3]} -> {e[4]}")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(report() if "--report" in sys.argv else collect())
