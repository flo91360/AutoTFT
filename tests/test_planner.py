from dataclasses import replace

import pytest

from autotft.planner import PlannerCodeError, decode_team, encode_team


def as_set(gamedata, number):
    return replace(gamedata, set_number=number, set_mutator=f"TFTSet{number}")


def test_v1_format_before_set_18(gamedata):
    old = as_set(gamedata, 13)
    # Ahri=1, Akali=2, Evelynn=3, Jhin=4 (alphabetical planner indexes in the fixture)
    code = encode_team(["TFT19_Ahri", "TFT19_Akali", "TFT19_Evelynn", "TFT19_Jhin"], old)
    assert code == "01" + "01020304" + "00" * 6 + "TFTSet13"


def test_v1_uppercase_hex_and_roundtrip(gamedata):
    old = as_set(gamedata, 13)
    team = sorted(old.champions)[:10]
    code = encode_team(team, old)
    assert code[2:22] == "0102030405060708090A"
    assert decode_team(code, old) == team


def test_v2_format_from_set_18(gamedata):
    code = encode_team(["TFT19_Ahri", "TFT19_Akali"], gamedata)
    assert code == "02" + "001002" + "000" * 8 + "TFTSet19"
    assert decode_team(code, gamedata) == ["TFT19_Ahri", "TFT19_Akali"]


def test_v2_three_digit_indexes(gamedata):
    champions = dict(gamedata.champions)
    champions["TFT19_Ahri"] = replace(champions["TFT19_Ahri"], planner_code=1015)  # 0x3f7
    gd = replace(gamedata, champions=champions)
    code = encode_team(["TFT19_Ahri"], gd)
    assert code == "02" + "3f7" + "000" * 9 + "TFTSet19"
    assert decode_team(code.upper().replace("TFTSET19", "TFTSet19"), gd) == ["TFT19_Ahri"]


def test_no_code_without_any_index(gamedata):
    champions = {k: replace(c, planner_code=None) for k, c in gamedata.champions.items()}
    with pytest.raises(PlannerCodeError):
        encode_team(list(champions), replace(gamedata, champions=champions))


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
