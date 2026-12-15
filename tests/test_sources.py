from datetime import datetime, timedelta, timezone

import httpx

from autotft import sources


def _client(broken: str | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if broken and broken in url:
            return httpx.Response(503)
        if url.endswith("versions.json"):
            return httpx.Response(200, json=["16.24.1"])
        if "tft-champion" in url:
            return httpx.Response(200, json={"data": {f"c{i}": {"name": f"C{i}", "cost": 1} for i in range(60)}})
        if "tft-unlockable" in url:
            return httpx.Response(404)
        if "communitydragon" in url and request.method == "HEAD":
            return httpx.Response(200)
        if "communitydragon" in url:
            return httpx.Response(200, json={"TFTSet18": []})
        if "metatft" in url and "lookups" in url:
            return httpx.Response(200, json={"units": [{"apiName": "TFT19_Ahri", "codeValue": 1001}]})
        if "metatft" in url:
            return httpx.Response(200, json={})
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_a_broken_source_shows_as_a_problem(tmp_path):
    path = tmp_path / "sources.json"
    report = sources.check_if_due(path, "TFTSet19", client=_client(broken="metatft"))
    states = {r["source"]: r["ok"] for r in report["results"]}
    assert states["Data Dragon"] and states["CommunityDragon"]
    assert not states["MetaTFT"]
    assert [p["source"] for p in sources.problems(path)] == ["MetaTFT"]
    assert "TFTSet19" in report["results"][1]["detail"]  # CommunityDragon has no Set 19 planner yet


def test_sources_are_checked_once_a_day(tmp_path):
    path = tmp_path / "sources.json"
    assert sources.check_if_due(path, None, client=_client(broken="ddragon")) is not None
    later = datetime.now(timezone.utc) + timedelta(hours=2)
    assert sources.check_if_due(path, None, client=_client(), now=later) is None
    assert sources.problems(path)  # the old report stays until the next check
    tomorrow = datetime.now(timezone.utc) + timedelta(hours=25)
    assert sources.check_if_due(path, None, client=_client(), now=tomorrow) is not None


def test_a_missing_report_has_no_problem(tmp_path):
    assert sources.problems(tmp_path / "nope.json") == []
