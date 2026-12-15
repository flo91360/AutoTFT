from datetime import date

from fastapi.testclient import TestClient

from autotft import quiz
from autotft.config import Settings
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import synthetic_boards


def stats_for(gamedata):
    return build_stats(synthetic_boards(80), gamedata, patches=["16.24"])


def test_questions_come_from_the_stats(gamedata):
    stats = stats_for(gamedata)
    questions = quiz.questions(stats)
    kinds = {q["kind"] for q in questions}
    assert {"Tier", "Levels"} <= kinds
    for q in questions:
        assert q["answer"] in q["choices"] and len(set(q["choices"])) == len(q["choices"]) >= 3
    again = quiz.questions(stats)
    assert [q["choices"] for q in again] == [q["choices"] for q in questions]  # stable order


def test_spaced_repetition(tmp_path, gamedata):
    path = tmp_path / "quiz.json"
    questions = quiz.questions(stats_for(gamedata))
    first = questions[0]
    day = date(2026, 12, 15)
    assert quiz.due(questions, {}, day)[0]["id"] == first["id"]
    assert quiz.record_answer(path, first, first["answer"], day)
    progress = quiz.load_progress(path)
    assert progress[first["id"]]["box"] == 1 and progress[first["id"]]["due"] == "2026-12-16"
    assert first["id"] not in {q["id"] for q in quiz.due(questions, progress, day)}
    assert first["id"] in {q["id"] for q in quiz.due(questions, progress, date(2026, 12, 16))}
    wrong = next(c for c in first["choices"] if c != first["answer"])
    assert not quiz.record_answer(path, first, wrong, date(2026, 12, 16))
    progress = quiz.load_progress(path)
    assert progress[first["id"]] == {"box": 0, "right": 1, "wrong": 1, "due": "2026-12-16"}
    assert quiz.summary(questions, progress, date(2026, 12, 16))["seen"] == 1


def test_quiz_page(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path)
    save_stats(stats_for(gamedata), settings.stats_path)
    client = TestClient(create_app(settings))
    page = client.get("/quiz").text
    assert 'name="given"' in page and "0 of" in page
    question = quiz.due(quiz.questions(stats_for(gamedata)), {})[0]
    response = client.post("/quiz", data={"q": question["id"], "given": question["answer"]},
                           headers={"origin": "http://testserver"})
    assert "Right." in response.text and "Next question" in response.text
    assert quiz.load_progress(settings.quiz_path)[question["id"]]["box"] == 1
