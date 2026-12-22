import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def register(username, role, password="secret1"):
    return client.post("/register", json={"username": username, "password": password, "role": role})


def auth(username, password="secret1"):
    r = client.post("/login", data={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def quiz_body(batch_id):
    return {"batch_id": batch_id, "topic": "Python",
            "questions": [{"question_text": "2+2?", "options": ["1", "2", "3", "4"], "correct_answer": "4"}]}


@pytest.fixture(scope="module")
def world():
    """One teacher, two batches (A, B), a quiz in each, one student in batch A."""
    for name, role in [("teacher1", "teacher"), ("student1", "student")]:
        assert register(name, role).status_code == 200
    teacher, student = auth("teacher1"), auth("student1")
    r = client.post("/teacher/complete_profile", headers=teacher,
                    json={"teacher_name": "T", "email": "t@x.com", "contact": "1", "department": "CS"})
    assert r.status_code == 200
    batch, quiz = {}, {}
    for name in ("A-1", "B-1"):
        batch[name] = client.post("/teacher/assign-batch", json={"batch_name": name}, headers=teacher).json()["batch_id"]
        quiz[name] = client.post("/save_quiz", json=quiz_body(batch[name]), headers=teacher).json()["quiz_id"]
    r = client.post("/student/complete_profile", headers=student,
                    json={"student_name": "S", "email": "s@x.com", "contact": "2", "batch_id": batch["A-1"]})
    assert r.status_code == 200
    return {"teacher": teacher, "student": student, "batch": batch, "quiz": quiz}


def test_health():
    assert client.get("/").json() == {"status": "ok"}


def test_short_password_rejected():
    assert register("someone", "student", "abc").status_code == 422


def test_empty_quiz_rejected(world):
    body = quiz_body(world["batch"]["A-1"]) | {"questions": []}
    assert client.post("/save_quiz", json=body, headers=world["teacher"]).status_code == 422


def test_student_can_open_own_batch_quiz_without_answers(world):
    r = client.get(f"/quiz/{world['quiz']['A-1']}", headers=world["student"])
    assert r.status_code == 200
    assert all("correct_answer" not in q for q in r.json()["questions"])


def test_student_cannot_open_other_batch_quiz(world):
    assert client.get(f"/quiz/{world['quiz']['B-1']}", headers=world["student"]).status_code == 403


def test_body_trick_cannot_bypass_batch_check(world):
    r = client.request("GET", f"/quiz/{world['quiz']['B-1']}",
                       json={"quiz_id": world["quiz"]["A-1"], "answers": []}, headers=world["student"])
    assert r.status_code == 403


def test_submit_scores_and_blocks_second_attempt(world):
    quiz_id = world["quiz"]["A-1"]
    qs = client.get(f"/quiz/{quiz_id}", headers=world["student"]).json()["questions"]
    body = {"quiz_id": quiz_id, "answers": [{"question_id": qs[0]["id"], "selected_option": "4"}]}
    first = client.post("/submit-quiz", json=body, headers=world["student"])
    assert first.status_code == 200 and first.json()["score"] == 1
    assert client.post("/submit-quiz", json=body, headers=world["student"]).status_code == 409


def test_student_cannot_use_teacher_routes(world):
    assert client.get("/my-quizzes", headers=world["student"]).status_code == 403


def test_bad_or_missing_token_rejected():
    assert client.get("/my-scores").status_code == 401
    bad = {"Authorization": "Bearer not.a.token"}
    assert client.get("/my-scores", headers=bad).status_code == 401


def test_duplicate_username_and_wrong_password():
    assert register("dupuser", "student").status_code == 200
    assert register("dupuser", "teacher").status_code == 409
    r = client.post("/login", data={"username": "dupuser", "password": "wrong-pass"})
    assert r.status_code == 401


def test_teacher_cannot_touch_another_teachers_data(world):
    assert register("teacher2", "teacher").status_code == 200
    other = auth("teacher2")
    r = client.post("/teacher/complete_profile", headers=other,
                    json={"teacher_name": "U", "email": "u@x.com", "contact": "3", "department": "CS"})
    assert r.status_code == 200
    assert client.get(f"/quiz/{world['quiz']['A-1']}/leaderboard", headers=other).status_code == 403
    assert client.post("/save_quiz", json=quiz_body(world["batch"]["A-1"]), headers=other).status_code == 403


def test_unanswered_and_unknown_questions_score_zero(world):
    assert register("student2", "student").status_code == 200
    student = auth("student2")
    r = client.post("/student/complete_profile", headers=student,
                    json={"student_name": "S2", "email": "s2@x.com", "contact": "4",
                          "batch_id": world["batch"]["A-1"]})
    assert r.status_code == 200
    body = {"quiz_id": world["quiz"]["A-1"], "answers": [{"question_id": 999999, "selected_option": "4"}]}
    r = client.post("/submit-quiz", json=body, headers=student)
    assert r.status_code == 200
    assert r.json()["score"] == 0 and r.json()["total_Questions"] == 1


def test_fourth_save_in_a_minute_is_rate_limited():
    assert register("teacher3", "teacher").status_code == 200
    teacher = auth("teacher3")
    r = client.post("/teacher/complete_profile", headers=teacher,
                    json={"teacher_name": "R", "email": "r@x.com", "contact": "5", "department": "CS"})
    assert r.status_code == 200
    r = client.post("/teacher/assign-batch", json={"batch_name": "R-1"}, headers=teacher)
    body = quiz_body(r.json()["batch_id"])
    codes = [client.post("/save_quiz", json=body, headers=teacher).status_code for _ in range(4)]
    # A fixed window can reset mid-loop, so only require that the limit kicks in by the 4th call
    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429