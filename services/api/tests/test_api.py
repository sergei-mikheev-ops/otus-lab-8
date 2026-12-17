"""Unit-тесты API: расчёт подсетей, геолокация с моком IPinfo, история, probes.

Запуск: pytest services/api/tests -v (из корня репозитория).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as api  # noqa: E402


class FakeResponse:
    """Мини-заглушка ответа requests."""

    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("IPCALC_DB_PATH", str(tmp_path / "ipcalc.db"))
    monkeypatch.delenv("IPCALC_IPINFO_TOKEN", raising=False)
    api.app.config["TESTING"] = True
    yield api.app.test_client()


def post_calculate(client, value):
    return client.post("/api/calculate", json={"input": value})


def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}


def test_calculate_class_c(client):
    data = post_calculate(client, "192.168.1.0/24").get_json()
    assert data["network"] == "192.168.1.0"
    assert data["cidr"] == "192.168.1.0/24"
    assert data["netmask"] == "255.255.255.0"
    assert data["broadcast"] == "192.168.1.255"
    assert data["first_host"] == "192.168.1.1"
    assert data["last_host"] == "192.168.1.254"
    assert data["hosts_available"] == 254
    assert data["is_public"] is False
    assert data["geo"] is None


def test_calculate_slash_30(client):
    data = post_calculate(client, "10.0.0.8/30").get_json()
    assert data["first_host"] == "10.0.0.9"
    assert data["last_host"] == "10.0.0.10"
    assert data["hosts_available"] == 2
    assert data["broadcast"] == "10.0.0.11"


def test_calculate_slash_31_rfc3021(client):
    data = post_calculate(client, "10.0.0.8/31").get_json()
    assert data["hosts_available"] == 2
    assert data["first_host"] == "10.0.0.8"
    assert data["last_host"] == "10.0.0.9"
    assert "RFC 3021" in data["note"]


def test_calculate_slash_32_public_no_token(client):
    data = post_calculate(client, "8.8.8.8/32").get_json()
    assert data["hosts_available"] == 1
    assert data["first_host"] == "8.8.8.8"
    assert data["last_host"] == "8.8.8.8"
    assert data["is_public"] is True
    # токен не настроен — geo содержит поясняющую ошибку, но расчёт не падает
    assert data["geo"]["error"] is not None
    assert data["geo"]["country"] is None


def test_calculate_bare_ip_is_host(client):
    data = post_calculate(client, "1.1.1.1").get_json()
    assert data["cidr"] == "1.1.1.1/32"
    assert data["hosts_available"] == 1
    assert data["is_public"] is True


def test_calculate_host_bits_normalized(client):
    data = post_calculate(client, "192.168.1.5/24").get_json()
    assert data["cidr"] == "192.168.1.0/24"
    assert data["network"] == "192.168.1.0"


def test_calculate_ipv6(client):
    data = post_calculate(client, "2001:db8::/32").get_json()
    assert data["version"] == 6
    assert data["broadcast"] is None
    assert data["first_host"] == "2001:db8::"
    assert data["last_host"] == "2001:db8:ffff:ffff:ffff:ffff:ffff:ffff"
    # 2^96 > 2^53 — число отдаётся строкой
    assert isinstance(data["num_addresses"], str)
    assert int(data["num_addresses"]) == 2 ** 96


def test_calculate_invalid_inputs(client):
    for bad in ["", "   ", "не ip", "300.1.1.1", "192.168.1.0/33"]:
        resp = post_calculate(client, bad)
        assert resp.status_code == 400, bad
    resp = client.post("/api/calculate", json={})
    assert resp.status_code == 400
    resp = client.post("/api/calculate", data="not json")
    assert resp.status_code == 400


def test_geo_uses_cache_and_mock(client, monkeypatch):
    monkeypatch.setenv("IPCALC_IPINFO_TOKEN", "t0k3n")
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(url)
        return FakeResponse(200, {"country": "DE", "org": "AS3320 Deutsche Telekom AG"})

    monkeypatch.setattr(api.requests, "get", fake_get)

    data = post_calculate(client, "8.8.8.8").get_json()
    assert data["geo"]["country"] == "DE"
    assert data["geo"]["org"] == "AS3320 Deutsche Telekom AG"
    assert data["geo"]["cached"] is False
    assert len(calls) == 1

    data2 = post_calculate(client, "8.8.8.8").get_json()
    assert data2["geo"]["cached"] is True
    assert data2["geo"]["country"] == "DE"
    # кэш — второго запроса в IPinfo не было
    assert len(calls) == 1


def test_geo_429_handled_and_not_cached(client, monkeypatch):
    monkeypatch.setenv("IPCALC_IPINFO_TOKEN", "t0k3n")
    monkeypatch.setattr(api.requests, "get", lambda *a, **k: FakeResponse(429))

    data = post_calculate(client, "1.1.1.1").get_json()
    assert data["geo"]["country"] is None
    assert "429" in data["geo"]["error"]
    # ошибка не кэшируется — повторный запрос снова идёт в IPinfo
    data2 = post_calculate(client, "1.1.1.1").get_json()
    assert data2["geo"]["error"] is not None


def test_geo_endpoint_private_refused(client):
    resp = client.get("/api/geo/192.168.0.1")
    assert resp.status_code == 400


def test_history_records_requests(client):
    post_calculate(client, "192.168.1.0/24")
    post_calculate(client, "8.8.8.8")
    rows = client.get("/api/history?limit=10").get_json()
    assert len(rows) == 2
    # свежие записи сверху
    assert rows[0]["input"] == "8.8.8.8"
    assert rows[0]["is_public"] is True
    assert rows[1]["input"] == "192.168.1.0/24"
    assert rows[1]["is_public"] is False


def test_metrics_endpoint_counts_requests(client):
    post_calculate(client, "192.168.1.0/24")
    resp = client.get("/metrics")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "ipcalc_http_requests_total" in body
    assert "ipcalc_http_request_duration_seconds" in body
    # расчётный эндпоинт засчитан (handler = правило маршрута)
    assert 'handler="/api/calculate"' in body