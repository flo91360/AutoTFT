import asyncio

from autotft.riot.ratelimit import WINDOW_MARGIN, RateLimiter, parse_limit_header

from conftest import FakeClock


def test_parse_limit_header():
    assert parse_limit_header("20:1,100:120") == [(20, 1.0), (100, 120.0)]
    assert parse_limit_header("") == []
    assert parse_limit_header("abc,5:10") == [(5, 10.0)]


def test_short_window_forces_a_wait():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)

    async def run():
        for _ in range(21):
            await limiter.acquire()

    asyncio.run(run())
    assert clock.now >= 1.0 * WINDOW_MARGIN - 1e-9


def test_long_window_caps_two_minutes():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)

    async def run():
        for _ in range(101):
            await limiter.acquire()

    asyncio.run(run())
    assert clock.now >= 120.0 * WINDOW_MARGIN - 1e-9


def test_headers_update_limits_and_method_limits():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)
    limiter.update_from_headers({"X-App-Rate-Limit": "500:10", "X-Method-Rate-Limit": "2:10"}, "match")

    async def run():
        await limiter.acquire("match")  # the header-carrying request already counted one
        await limiter.acquire("match")

    asyncio.run(run())
    assert clock.now >= 10.0 * WINDOW_MARGIN - 1e-9


def test_block_for_retry_after():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)
    limiter.block_for(5)
    asyncio.run(limiter.acquire())
    assert clock.now >= 5
