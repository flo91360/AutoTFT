import asyncio

import httpx
from autotft.config import Settings
from autotft.riot.client import RiotClient, backoff_delay
from autotft.riot.ratelimit import RateLimiter
from autotft.riot.usage import ApiUsage, load_usage, usage_report
from autotft.store import Store


def test_usage_counts_answers_by_kind_and_merges_on_save(tmp_path):
    path = tmp_path / "api_usage.json"
    usage = ApiUsage(today=lambda: "2026-12-14")
    usage.record("europe.api.riotgames.com", 200, {"X-App-Rate-Limit": "20:1,100:120", "X-App-Rate-Limit-Count": "1:1,3:120"})
    usage.record("europe.api.riotgames.com", 404, {})
    usage.record("euw1.api.riotgames.com", 429, {"X-Rate-Limit-Type": "method"})
    usage.record("euw1.api.riotgames.com", 429, {})  # no type: the service behind the endpoint
    usage.record("euw1.api.riotgames.com", 503, {})
    usage.record("euw1.api.riotgames.com", 0)
    usage.save(path)
    again = ApiUsage(today=lambda: "2026-12-14")
    again.record("europe.api.riotgames.com", 200, {})
    again.save(path)
    days = load_usage(path)["days"]
    assert days["2026-12-14"]["europe.api.riotgames.com"] == {"requests": 3, "ok": 2, "not_found": 1}
    euw = days["2026-12-14"]["euw1.api.riotgames.com"]
    assert euw["rate_limited_method"] == 1 and euw["rate_limited_service"] == 1 and euw["server_errors"] == 1
    assert euw["network_errors"] == 1 and euw["requests"] == 3  # a network error is no answer
    report = usage_report(path)
    assert report["rate_limited"] == 2 and report["days"][0]["total"]["requests"] == 6
    assert report["limits"][0]["limit"] == "20:1,100:120"
    assert "RGAPI" not in path.read_text()


def test_service_429_waits_longer_than_a_key_429():
    assert backoff_delay(429, {"Retry-After": "3", "X-Rate-Limit-Type": "application"}, 1) == 3.0
    assert backoff_delay(429, {"X-Rate-Limit-Type": "service"}, 1) == 10.0
    assert backoff_delay(429, {}, 2) == 20.0  # no type: the service, doubling
    assert backoff_delay(429, {}, 9) == 120.0  # capped
    assert backoff_delay(429, {"X-Rate-Limit-Type": "service", "Retry-After": "300"}, 1) == 300.0
    assert backoff_delay(503, {}, 1) == 2.0


def test_client_saves_its_counters_on_close(tmp_path):
    answers = iter([httpx.Response(429, headers={"X-Rate-Limit-Type": "service"}), httpx.Response(200, json=[])])
    slept: list[float] = []
    now = [0.0]

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    transport = httpx.MockTransport(lambda request: next(answers))
    path = tmp_path / "api_usage.json"

    async def main():
        factory = lambda: RateLimiter(sleep=sleep, clock=lambda: now[0])  # noqa: E731
        async with RiotClient("RGAPI-test", transport=transport, usage_path=path, limiter_factory=factory) as client:
            return await client.match_ids("europe", "puuid")

    assert asyncio.run(main()) == []
    assert slept[0] == 10.0  # the service 429 paused the host for at least 10 s
    row = next(iter(load_usage(path)["days"].values()))["europe.api.riotgames.com"]
    assert row == {"requests": 2, "rate_limited_service": 1, "ok": 1}
    assert "RGAPI" not in path.read_text()


def test_data_page(tmp_path):
    from fastapi.testclient import TestClient

    from autotft.web.app import create_app

    settings = Settings(data_dir=tmp_path)
    client = TestClient(create_app(settings))
    page = client.get("/data").text
    assert "No request counted yet" in page and "No game in the last 14 days" in page
    usage = ApiUsage()
    usage.record("euw1.api.riotgames.com", 429, {"X-Rate-Limit-Type": "application"})
    usage.save(settings.api_usage_path)
    with Store(settings.db_path) as store:
        assert store.daily_matches() == []
    page = client.get("/data").text
    assert "1 rate-limit answer over these days" in page and "euw1" in page
