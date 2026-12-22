import pytest
from app.services.mcq_validator import hard_checks, validate_question, deduplicate_llm_quiz


def q(options, answer, text="What is 2+2?"):
    return {"question_text": text, "options": options, "correct_answer": answer}


def test_valid_question_passes_and_keeps_answer():
    out = validate_question(q(["1", "2", "3", "4"], "4"))
    assert out["correct_answer"] == "4"
    assert sorted(out["options"]) == ["1", "2", "3", "4"]


def test_labels_are_stripped():
    opts, idx = hard_checks(["A) red", "B) green", "C) blue", "D) pink"], "C) blue")
    assert opts[idx] == "blue"


@pytest.mark.parametrize("options,answer,msg", [
    (["1", "2", "3"], "1", "4 non-empty"),
    (["1", "1", "2", "3"], "1", "Duplicate"),
    (["1", "2", "3", "4"], "9", "exactly one"),
])
def test_hard_checks_reject(options, answer, msg):
    with pytest.raises(ValueError, match=msg):
        hard_checks(options, answer)


def test_all_of_the_above_rejected():
    with pytest.raises(ValueError):
        validate_question(q(["a", "b", "c", "All of the above"], "a"))


def test_empty_question_rejected():
    with pytest.raises(ValueError, match="Empty"):
        validate_question(q(["1", "2", "3", "4"], "1", text="   "))


def test_deduplicate_drops_near_duplicates():
    a = {"question_text": "What is the capital of France?"}
    b = {"question_text": "What is the capital of France ?"}
    c = {"question_text": "Who wrote Hamlet?"}
    assert len(deduplicate_llm_quiz([b, c], existing_questions=[a])) == 2


def test_options_differing_only_by_case_or_spacing_are_duplicates():
    with pytest.raises(ValueError, match="Duplicate"):
        hard_checks(["Paris", " paris. ", "Rome", "Oslo"], "Rome")


def test_symbols_and_signs_are_not_treated_as_duplicates():
    opts, idx = hard_checks(["a+b", "a-b", "5", "-5"], "-5")
    assert opts[idx] == "-5"


def test_blank_option_rejected():
    with pytest.raises(ValueError, match="4 non-empty"):
        hard_checks(["1", "2", "3", "   "], "1")


def test_much_longer_correct_answer_rejected():
    long_answer = "A very detailed and carefully qualified correct answer"
    with pytest.raises(ValueError, match="much longer"):
        validate_question(q([long_answer, "short one", "another", "third"], long_answer))


def test_deduplicate_removes_repeats_inside_one_batch():
    a = {"question_text": "What is a Python list?"}
    b = {"question_text": "WHAT IS A PYTHON LIST?"}
    assert deduplicate_llm_quiz([a, b]) == [a]
    assert deduplicate_llm_quiz([]) == []