import pytest

from autotft.planner import PlannerCodeError, decode_team, encode_team


def test_matches_the_documented_format(gamedata):
    # Ahri=1, Akali=2, Evelynn=3, Jhin=4 (alphabetical planner indexes in the fixture)
    code = encode_team(["TFT19_Ahri", "TFT19_Akali", "TFT19_Evelynn", "TFT19_Jhin"], gamedata)
    assert code == "01" + "01020304" + "00" * 6 + "TFTSet19"


def test_uppercase_hex_and_roundtrip(gamedata):
    team = sorted(gamedata.champions)[:10]
    code = encode_team(team, gamedata)
    assert code[2:22] == "0102030405060708090A"
    assert decode_team(code, gamedata) == team


def test_duplicates_dropped_and_capped_at_ten(gamedata):
    team = sorted(gamedata.champions)
    code = encode_team(team + team[:2], gamedata)
    assert len(decode_team(code, gamedata)) == 10


def test_unknown_champions(gamedata):
    assert decode_team(encode_team(["TFT19_Nope", "TFT19_Ahri"], gamedata), gamedata) == ["TFT19_Ahri"]
    with pytest.raises(PlannerCodeError):
        encode_team(["TFT19_Nope"], gamedata, strict=True)


def test_rejects_bad_codes(gamedata):
    with pytest.raises(PlannerCodeError):
        decode_team("hello", gamedata)
    with pytest.raises(PlannerCodeError):
        decode_team("01" + "00" * 10 + "TFTSet18", gamedata)
