import re # regex
import random  # for shuffling
import difflib # sequence similarity:- compares text for similarity

LABEL = re.compile(r"^\s*\(?[A-Da-d][\).:]\s+")
BAD_PHRASES = ("all of the above", "none of the above", "both a and b", "both a & b",
               "all of these", "none of these", "both of the above", "neither of the above")

def clean(s: str):
    return LABEL.sub("", str(s)).strip()

def norm(s: str) -> str:
    # Keep punctuation intact for CS quizzes (a+b != a-b, -5 != 5)
    return " ".join(s.lower().split()).rstrip(". ")

# checks:-
# 4 non-empty options
# No duplicate options
# exact 1 correct answer match in options.
def hard_checks(options: list[str], answer: str):
    opts = [clean(o) for o in options]
    if len(opts) != 4 or not all(opts):
        raise ValueError("Must have 4 non-empty options")
    if len({norm(o) for o in opts}) != 4:
        raise ValueError("Duplicate options")
    hits = [i for i, o in enumerate(opts) if norm(o) == norm(clean(answer))]
    if len(hits) != 1:
        raise ValueError("Correct answer must match exactly one option")
    return opts, hits[0]

#checks:-
# checks for typicall bad phrases.
# lenght bias ion options like correct ans longer and distractors smaller in length.
def soft_checks(opts: list[str], ans_i: int):
    if any(p in norm(o) for o in opts for p in BAD_PHRASES):
        raise ValueError("'All of the above' style option")

    # Word-by-word similarity for multi-word options (skips short tokens like "10" vs "100")
    for i in range(4):
        for j in range(i + 1, 4):
            w1, w2 = norm(opts[i]).split(), norm(opts[j]).split()
            if min(len(w1), len(w2)) >= 4:
                if difflib.SequenceMatcher(None, w1, w2).ratio() >= 0.85:
                    raise ValueError("Near-identical options")

    # Length-bias guard (only for descriptive options >= 25 chars)
    lens = [len(o) for o in opts]
    wrong_lens = [l for i, l in enumerate(lens) if i != ans_i]
    if max(lens) >= 25 and lens[ans_i] > 1.5 * max(wrong_lens):
        raise ValueError("Correct answer is much longer than distractors")

# checks all the constraint we set on the each question :- hard_checks & soft_checks
def validate_question(q: dict):
    text = q["question_text"].strip()
    if not text:
        raise ValueError("Empty question")
    opts, ans_i = hard_checks(q["options"], q["correct_answer"])
    soft_checks(opts, ans_i)
    answer = opts[ans_i]
    random.shuffle(opts)
    return {"question_text": text, "options": opts, "correct_answer": answer}

#  Question-level deduplication (checks for duplicate question and return list of unique questions)
def deduplicate_llm_quiz(new_batch, existing_questions=None, threshold=0.8):
    accepted_questions = list(existing_questions or [])
    
    for new_q in new_batch:
        is_duplicate = False
        new_text = new_q['question_text'].lower()
        
        # Check against the ones we've already approved in previous loops
        for approved_q in accepted_questions:
            approved_text = approved_q['question_text'].lower()
            if difflib.SequenceMatcher(None, new_text, approved_text).ratio() >= threshold:
                is_duplicate = True
                break
                
        if not is_duplicate:
            accepted_questions.append(new_q)
            
    return accepted_questions