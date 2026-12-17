"""IP-калькулятор подсетей — API-сервис (ДЗ-6).

Расчёт сети по IP-адресу или адресу сети с префиксом; для публичных адресов
определяется страна (IPinfo Lite) с кэшированием в SQLite и историей запросов.
БД хранится на PVC (ceph-block) — stateful-компонент приложения.

Переменные окружения:
    IPCALC_IPINFO_TOKEN    токен IPinfo (в кластере — из Secret; в репозитории нет);
    IPCALC_DB_PATH         файл SQLite (в кластере — /data/ipcalc.db на PVC);
    IPCALC_IPINFO_TIMEOUT  таймаут запроса к IPinfo в секундах (по умолчанию 5);
    IPCALC_GEO_TTL         время жизни кэша геоданных в секундах (по умолчанию 86400).
    PROMETHEUS_MULTIPROC_DIR  каталог multiprocess-режима prometheus_client
                              (в кластере - emptyDir /tmp/prom; без переменной
                              метрики живут в памяти процесса - этого достаточно
                              для gunicorn --workers 1; режим корректен и при
                              нескольких воркерах).

Эндпоинты:
    GET  /healthz              liveness/readiness probe;
    GET  /metrics              метрики Prometheus (RED: счётчик запросов и
                               гистограмма задержек; /healthz и /metrics
                               из счётчика исключены);
    POST /api/calculate        {"input": "192.168.1.0/24" | "8.8.8.8"} -> расчёт + geo;
    GET  /api/history?limit=N  история запросов (последние N, по умолчанию 20, макс. 100);
    GET  /api/geo/<ip>         геолокация одиночного публичного адреса (отладка).

Особенности расчёта:
    * ввод без префикса считается одиночным адресом (/32 для IPv4, /128 для IPv6);
    * для IPv4 /31 (RFC 3021) и /32 широковещательный адрес условен — в ответе есть note;
    * для IPv6 broadcast отсутствует, «хостов доступно» равно числу адресов
      (упрощение: без учёта subnet-router anycast);
    * целые больше 2^53 сериализуются строкой (защита точности в браузере);
    * ошибки IPinfo (429, таймауты) не кэшируются и не роняют расчёт.
"""
from __future__ import annotations

import ipaddress
import os
import sqlite3
import time
from datetime import datetime, timezone

import requests
from flask import Flask, Response, g, jsonify, request
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Histogram,
    generate_latest,
)

app = Flask(__name__)

JS_SAFE_INT_MAX = 2 ** 53

# --- Метрики Prometheus (ДЗ-8, этап 2) ---------------------------------------
# RED: счётчик запросов (handler/method/status) и гистограмма задержки.
# Метка service намеренно НЕ задаётся в приложении: её добавляет слой
# мониторинга (relabeling ServiceMonitor - задание 1), иначе конфликт меток.
# Multiprocess-режим: при заданном PROMETHEUS_MULTIPROC_DIR prometheus_client
# переключает хранилище значений метрик на mmap-файлы (по одному на процесс),
# а endpoint /metrics собирает их через MultiProcessCollector - корректно
# при любом числе воркеров gunicorn; без переменной - in-memory registry.
PROM_MULTIPROC_DIR = os.environ.get("PROMETHEUS_MULTIPROC_DIR", "").strip()

HTTP_REQUESTS = Counter(
    "ipcalc_http_requests_total",
    "HTTP-запросы к API в разрезе handler/method/status",
    ["handler", "method", "status"],
)
HTTP_DURATION = Histogram(
    "ipcalc_http_request_duration_seconds",
    "Задержка обработки HTTP-запросов, секунды",
    ["handler", "method"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
# Служебные эндпоинты (probes и сам /metrics) исключены из счётчика -
# иначе скрейп Prometheus и пробы kubelet создавали бы постоянный шум.
METRICS_EXCLUDED_PATHS = frozenset({"/healthz", "/metrics"})

SCHEMA = """
CREATE TABLE IF NOT EXISTS geo_cache (
    ip         TEXT PRIMARY KEY,
    country    TEXT,
    org        TEXT,
    fetched_at REAL
);
CREATE TABLE IF NOT EXISTS history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT,
    input       TEXT,
    network     TEXT,
    is_public   INTEGER,
    geo_country TEXT,
    geo_error   TEXT
);
"""


def _db_path() -> str:
    return os.environ.get("IPCALC_DB_PATH", "/data/ipcalc.db")


def _token() -> str:
    return os.environ.get("IPCALC_IPINFO_TOKEN", "").strip()


def _timeout() -> float:
    try:
        return float(os.environ.get("IPCALC_IPINFO_TIMEOUT", "5"))
    except ValueError:
        return 5.0


def _geo_ttl() -> float:
    try:
        return float(os.environ.get("IPCALC_GEO_TTL", "86400"))
    except ValueError:
        return 86400.0


def get_db() -> sqlite3.Connection:
    """Соединение с SQLite; схема идемпотентна (IF NOT EXISTS) на каждое подключение."""
    path = _db_path()
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(SCHEMA)
    return conn


def _json_num(value: int):
    """Целые больше 2^53 отдаём строкой — иначе браузер теряет точность."""
    return value if value <= JS_SAFE_INT_MAX else str(value)


def calculate_network(raw: str) -> dict:
    """Расчёт сети по строке ввода: адрес, адрес/префикс или адрес с хост-битами."""
    raw = raw.strip()
    if "/" in raw:
        net = ipaddress.ip_network(raw, strict=False)
    else:
        addr = ipaddress.ip_address(raw)
        net = ipaddress.ip_network(f"{addr}/{addr.max_prefixlen}", strict=False)

    prefix = net.prefixlen
    num_addresses = net.num_addresses
    is_ipv4 = net.version == 4

    result = {
        "input": raw,
        "network": str(net.network_address),
        "cidr": str(net),
        "prefixlen": prefix,
        "version": net.version,
        "num_addresses": _json_num(num_addresses),
        "is_public": not net.network_address.is_private,
    }

    if is_ipv4:
        result["netmask"] = str(net.netmask)
        result["broadcast"] = str(net.broadcast_address)
        if prefix >= 31:
            # /31 — точка-точка (RFC 3021), /32 — одиночный адрес:
            # классического деления на network/broadcast здесь нет.
            result["hosts_available"] = 1 if prefix == 32 else 2
            result["first_host"] = str(net.network_address)
            result["last_host"] = str(net.broadcast_address)
            result["note"] = (
                "одиночный адрес /32"
                if prefix == 32
                else "/31: точка-точка по RFC 3021, сетевые/широковещательные адреса не выделяются"
            )
        else:
            result["hosts_available"] = _json_num(num_addresses - 2)
            result["first_host"] = str(net.network_address + 1)
            result["last_host"] = str(net.broadcast_address - 1)
    else:
        result["broadcast"] = None
        result["hosts_available"] = _json_num(num_addresses)
        result["first_host"] = str(net.network_address)
        result["last_host"] = str(net.network_address + num_addresses - 1)
    return result


def geo_lookup(ip_str: str) -> dict:
    """Страна и org для публичного адреса; кэш в SQLite; ошибки не кэшируются."""
    ip_str = ip_str.strip()
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT country, org, fetched_at FROM geo_cache WHERE ip = ?", (ip_str,)
        ).fetchone()
        if row and (time.time() - row["fetched_at"]) < _geo_ttl():
            return {"country": row["country"], "org": row["org"], "cached": True, "error": None}

        token = _token()
        if not token:
            return {
                "country": None,
                "org": None,
                "cached": False,
                "error": "токен IPinfo не настроен (переменная IPCALC_IPINFO_TOKEN)",
            }

        error = None
        country = org = None
        try:
            resp = requests.get(
                f"https://ipinfo.io/{ip_str}",
                params={"token": token},
                timeout=_timeout(),
            )
            if resp.status_code == 200:
                data = resp.json()
                country = data.get("country")
                org = data.get("org")
            elif resp.status_code == 429:
                error = "превышен лимит запросов IPinfo (HTTP 429)"
            else:
                error = f"IPinfo вернул HTTP {resp.status_code}"
        except requests.RequestException as exc:
            error = f"сетевая ошибка при обращении к IPinfo: {exc.__class__.__name__}"
        except ValueError:
            error = "IPinfo вернул некорректный JSON"

        if error is None:
            conn.execute(
                "INSERT OR REPLACE INTO geo_cache (ip, country, org, fetched_at) VALUES (?, ?, ?, ?)",
                (ip_str, country, org, time.time()),
            )
            conn.commit()
        return {"country": country, "org": org, "cached": False, "error": error}
    finally:
        conn.close()


@app.before_request
def _metrics_start_timer():
    g.prom_start = time.perf_counter()


@app.after_request
def _metrics_observe(response):
    if request.path in METRICS_EXCLUDED_PATHS:
        return response
    # handler = правило маршрута (ограниченная кардинальность); для
    # несматчившихся путей (404) - фиксированное значение "unmapped".
    handler = request.url_rule.rule if request.url_rule else "unmapped"
    HTTP_REQUESTS.labels(
        handler=handler, method=request.method, status=str(response.status_code)
    ).inc()
    start = getattr(g, "prom_start", None)
    if start is not None:
        HTTP_DURATION.labels(handler=handler, method=request.method).observe(
            time.perf_counter() - start
        )
    return response


@app.get("/metrics")
def metrics():
    # multiprocess-режим: registry с MultiProcessCollector читает mmap-файлы
    # всех процессов (значения не дублируются: метрики живут в default
    # registry, а сбор идёт через отдельный registry); иначе - in-memory.
    if PROM_MULTIPROC_DIR:
        from prometheus_client import CollectorRegistry, multiprocess

        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
    else:
        # Явный REGISTRY: generate_latest(None) в prometheus_client >= 0.27
        # не подставляет дефолтный registry (инцидент локального прогона:
        # AttributeError 'NoneType' object has no attribute 'collect')
        from prometheus_client import REGISTRY

        registry = REGISTRY
    return Response(generate_latest(registry), mimetype=CONTENT_TYPE_LATEST)


@app.get("/healthz")
def healthz():
    return jsonify({"status": "ok"})


@app.post("/api/calculate")
def api_calculate():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": 'ожидается JSON-тело вида {"input": "192.168.1.0/24"}'}), 400
    raw = payload.get("input")
    if not isinstance(raw, str) or not raw.strip():
        return jsonify({
            "error": "укажите input: IP-адрес или адрес сети с префиксом "
                     "(например 192.168.1.0/24 или 8.8.8.8)"
        }), 400
    try:
        result = calculate_network(raw)
    except ValueError as exc:
        return jsonify({"error": f"некорректный ввод: {exc}"}), 400

    geo = None
    geo_country = None
    geo_error = None
    if result["is_public"]:
        # Целимся введённый адрес; если введён только адрес сети — адрес сети.
        target = ipaddress.ip_address(raw.split("/")[0].strip())
        geo = geo_lookup(str(target))
        geo_country = geo["country"]
        geo_error = geo["error"]
    result["geo"] = geo

    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO history (ts, input, network, is_public, geo_country, geo_error) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                raw.strip(),
                result["cidr"],
                1 if result["is_public"] else 0,
                geo_country,
                geo_error,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify(result)


@app.get("/api/history")
def api_history():
    try:
        limit = int(request.args.get("limit", "20"))
    except ValueError:
        limit = 20
    limit = max(1, min(limit, 100))
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT ts, input, network, is_public, geo_country, geo_error "
            "FROM history ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()
    return jsonify([
        {
            "ts": r["ts"],
            "input": r["input"],
            "network": r["network"],
            "is_public": bool(r["is_public"]),
            "geo_country": r["geo_country"],
            "geo_error": r["geo_error"],
        }
        for r in rows
    ])


@app.get("/api/geo/<ip>")
def api_geo(ip):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return jsonify({"error": f"некорректный IP-адрес: {ip}"}), 400
    if addr.is_private:
        return jsonify({"error": "адрес приватный — геолокация не выполняется"}), 400
    return jsonify({"ip": str(addr), **geo_lookup(str(addr))})
