"""交付檢查：同回合撞場、試題與答案檔的身分、缺卷、卷級警告、缺答案。文字都是自編的。"""
import copy
import hashlib

import pytest

from pipeline import config as C, parse as P
from pipeline.answers import identity_problems
from pipeline.fetch import claim_round
from pipeline.validate import drop_reviewed, load_reviewed, missing_papers, validate_file
from tests.test_battle_pool import question

EXAM_X = {"exam_code": "106110", "roc_year": 106, "round": 2, "title": "106年第二次甲考試"}
EXAM_Y = {"exam_code": "106111", "roc_year": 106, "round": 2, "title": "106年第二次乙考試..."}


# ---------------------------------------------------------------- 同回合撞場

def test_round_not_touched_by_exam_without_class():
    for index in ({"exams": {}}, {"exams": {"106-2": {"exam_code": "106110", "title": "甲", "subjects": {"NEURO": {}}}}}):
        before = copy.deepcopy(index)
        assert claim_round(index, "106-2", EXAM_Y, has_class=False) is False
        assert index == before


@pytest.mark.parametrize("first, second", [(EXAM_X, EXAM_Y), (EXAM_Y, EXAM_X)])
def test_round_conflict_stops(first, second):
    index = {"exams": {}}
    assert claim_round(index, "106-2", first, has_class=True) is True
    before = copy.deepcopy(index)
    with pytest.raises(ValueError) as e:
        claim_round(index, "106-2", second, has_class=True)
    assert "106110" in str(e.value) and "106111" in str(e.value)
    assert index == before


def test_same_exam_refresh_ok():
    index = {"exams": {"106-2": {"exam_code": "106110", "title": "舊名稱", "subjects": {"NEURO": {"s": "44"}}}}}
    assert claim_round(index, "106-2", EXAM_X, has_class=True) is True
    assert index["exams"]["106-2"] == {"exam_code": "106110", "title": EXAM_X["title"], "subjects": {"NEURO": {"s": "44"}}}


# ---------------------------------------------------------------- 試題與答案檔的身分

def q_text(subject="測試基礎學（包括甲學、乙學）", code="1106", exam="106年第二次專門職業考試試題"):
    return f"{exam} 代號：{code}\n等 別：高等考試\n類 科：測試師\n科 目：{subject}\n考試時間： 1 小時 座號：\n1 題幹"


def a_text(subject="測試基礎學(包括甲學、乙學)", code="（試題代號\n科目名稱：\n：1106)", exam="106年第二次專門職業考試"):
    """科目名稱太長時，標籤會被排到兩行名稱的中間。"""
    label = "" if "科目名稱" in code else "科目名稱："
    return (f"測驗式試題標準答案\n{exam}\n考試名稱：甲考試\n類科名稱：測試師\n{label}{subject}{code}\n"
            "單選題數：80題 單選每題配分：1.25分\n標準答案：\n題號 第1題\n答案 C")


def test_identity_same_paper():
    assert identity_problems(q_text(), a_text(), "S") == []


def test_identity_wrong_subject():
    problems = identity_problems(q_text(), a_text("測試行政學", "(試題代號：2106)"), "S")
    assert len(problems) == 1 and "1106" in problems[0] and "2106" in problems[0]


def test_identity_same_code_other_subject():
    # 有些類科整場共用一個代號，只能靠科目名稱分辨
    assert len(identity_problems(q_text(), a_text("測試行政學", "(試題代號：1106)"), "S")) == 1


def test_identity_makeup_exam():
    problems = identity_problems(q_text(), a_text(exam="106年第二次專門職業考試(花東補考)"), "S")
    assert len(problems) == 1 and "補考" in problems[0]
    assert len(identity_problems(q_text(exam="106 年第二次考試花東考區補辦考試試題"), a_text(), "S")) == 1
    assert identity_problems(q_text(exam="106 年第二次考試花東考區補辦考試試題"),
                             a_text(exam="106年第二次專門職業考試(花東補考)"), "S") == []


def test_identity_makeup_word_in_question_is_not_the_exam_name():
    assert identity_problems(q_text() + "\n2 學生補考的規定為何？", a_text(), "S") == []


def test_identity_wrong_year():
    problems = identity_problems(q_text(exam="109年第二次專門職業考試試題"), a_text(exam="108年第二次專門職業考試"), "S")
    assert len(problems) == 1 and "109" in problems[0] and "108" in problems[0]


def test_identity_exam_without_round():
    # 一年只辦一次的考試，名稱可能不寫「第X次」
    q = q_text(exam="110年專門職業考試試題")
    assert identity_problems(q, a_text(exam="110年專門職業考試"), "S") == []
    for other in ("109年專門職業考試", "110年第二次專門職業考試", "110年專門職業考試補考"):
        assert len(identity_problems(q, a_text(exam=other), "S")) == 1, other


def test_identity_correction_without_code():
    assert identity_problems(q_text(), a_text(code=""), "M") == []
    assert len(identity_problems(q_text(), a_text("測試行政學", ""), "M")) == 1


def test_identity_truncated_name():
    assert identity_problems(q_text(), a_text("測試基礎學(包括甲學、", ""), "S") == []
    assert identity_problems(q_text(), a_text(code="（試題代號：11"), "S") == []


def test_identity_long_exam_name_spills_below_class_name():
    answer = a_text(code="(試題代號：1106)").replace("類科名稱：測試師\n", "類科名稱：測試師\n年乙師考試\n")
    assert identity_problems(q_text(), answer, "S") == []


def test_identity_unreadable_header_is_a_problem():
    assert identity_problems(q_text(), "", "S")


def test_parse_one_stops_on_wrong_answer_file(monkeypatch):
    monkeypatch.setattr(P, "extract_pages", lambda path, warnings=None: [q_text().split("\n")])
    monkeypatch.setattr(P, "extract_answer_text", lambda path: a_text("測試行政學", "(試題代號：2106)"))
    sub = {"q": {"path": "x.Q.pdf"}, "s_file": {"path": "x.S.pdf"}}
    with pytest.raises(ValueError, match="106-2/NEURO.*2106"):
        P.parse_one("106-2", "NEURO", sub, "106110")


# ---------------------------------------------------------------- 缺卷、卷級警告、缺答案

def test_strict_fails_on_missing_paper(monkeypatch):
    subjects = [s["code"] for s in C.SUBJECTS]
    papers = {("106-1", s) for s in subjects}
    monkeypatch.setattr(C, "EXPECTED_ROUNDS", ["106-1"])
    assert missing_papers(papers) == []
    errors = missing_papers(papers - {("106-1", "NEURO")})
    assert len(errors) == 1 and "106-1-NEURO" in errors[0]
    errors = missing_papers(papers | {("106-2", "NEURO")})
    assert len(errors) == 1 and "106-2" in errors[0]
    monkeypatch.setattr(C, "EXPECTED_ROUNDS", None)
    assert missing_papers({("106-2", "NEURO")}) == []


def paper(warnings=(), **changes):
    qs = [question(id=f"113-2-NEURO-{n:03d}", number=n, stem=f"題幹{n}", topic=None, **changes) for n in range(1, 81)]
    return {"exam": {"id": "113-2-NEURO", "roc_year": 113, "round": 2, "subject_code": "NEURO", "warnings": list(warnings)},
            "questions": qs}


def test_exam_warnings_enter_review_queue():
    assert validate_file(paper(), {}) == ([], [])
    rows, errors = validate_file(paper(["第 3 題有怪字"]), {})
    assert errors == []
    assert [(r["id"], r["reasons"]) for r in rows] == [("113-2-NEURO", "第 3 題有怪字")]


def test_missing_answer_is_error():
    data = paper()
    data["questions"][4]["accepted_answers"] = []
    data["questions"][5].update(accepted_answers=[], is_voided=True)
    _, errors = validate_file(data, {})
    assert len(errors) == 1 and "113-2-NEURO-005" in errors[0]


# ---------------------------------------------------------------- 人工謄本（掃描卷沒有文字層）

MANUAL = """=== PAGE 1 ===
106年第二次專門職業考試試題 代號：1106
科 目：測試基礎學（包括甲學、乙學）
考試時間：1小時 座號：
1.題幹甲
A.一
B.二
C.三
D.四
=== PAGE 2 ===
情況題：某人就醫，依此情況回答第2題至第3題。
2.83歲的人如何？
A.甲 A.
B.乙
C.丙
D.丁
3.題幹丙
A.子
B.丑
C.寅
D.卯
"""


def manual_paper(tmp_path, monkeypatch, sha=None):
    pdf = tmp_path / "x.Q.pdf"
    pdf.write_bytes(b"%PDF scan")
    folder = tmp_path / "manual_text" / "106-2"
    folder.mkdir(parents=True)
    sha = sha or hashlib.sha256(b"%PDF scan").hexdigest()
    (folder / "NEURO.txt").write_text(f"sha256: {sha}\n{MANUAL}", "utf-8")
    monkeypatch.setattr(C, "MANUAL_DIR", tmp_path / "manual_text")
    monkeypatch.setattr(C, "JSON_DIR", tmp_path / "json")
    monkeypatch.setattr(C, "FIGURE_DIR", tmp_path / "figures")
    monkeypatch.setattr(C, "paper_rule", lambda *a: {"questions": 3, "minutes": 60})
    answers = a_text(code="（試題代號：1106)").replace("題號 第1題\n答案 C", "題號 第1題 第2題 第3題\n答案 C A B").replace("80題", "3題")
    monkeypatch.setattr(P, "extract_answer_text", lambda path: answers)
    return P.parse_one("106-2", "NEURO", {"q": {"path": str(pdf)}, "s_file": {"path": "x.S.pdf"}}, "106110")


def test_manual_text_replaces_pdf(tmp_path, monkeypatch):
    # x.Q.pdf 不是真的 PDF：有去抽字或裁圖就會丟錯
    data = manual_paper(tmp_path, monkeypatch)
    qs = data["questions"]
    assert data["exam"]["warnings"] == [] and data["exam"]["paper_code"] == "1106"
    assert [q["accepted_answers"] for q in qs] == [["C"], ["A"], ["B"]]
    assert qs[0]["options"] == {"A": "一", "B": "二", "C": "三", "D": "四"}
    assert qs[1]["stem"] == "情況題：某人就醫，依此情況回答第2題至第3題。\n83歲的人如何？"
    assert qs[1]["options"]["A"] == "甲 A."
    assert [(q["page"], q["group_id"], q["group_pos"]) for q in qs] == [
        (1, None, None), (2, "106-2-NEURO-002", 1), (2, "106-2-NEURO-002", 2)]
    assert not (tmp_path / "figures").exists()


def test_manual_text_of_another_pdf_stops(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="謄本"):
        manual_paper(tmp_path, monkeypatch, sha="0" * 64)


# ---------------------------------------------------------------- 人工改寫題目文字

def _exam_data():
    q = {"id": "110-1-PHSTAT-001", "stem": "舊題幹", "options": {"A": "甲", "B": "乙", "C": "丙", "D": "丁"},
         "official_answer": "C", "accepted_answers": ["C"]}
    return {"exam": {"id": "110-1-PHSTAT"}, "questions": [q],
            "essays": [{"id": "110-1-PHSTAT-E01", "stem": "舊申論"}]}


def _row(**kw):
    return {"id": "110-1-PHSTAT-001", "field": "B", "text": "x̄ − μ", "pdf_sha256": "abc", **kw}


def test_text_override_replaces_field():
    data, before = _exam_data(), _exam_data()
    P.apply_text_overrides(data, [_row(), _row(id="110-1-PHSTAT-E01", field="stem", text="新申論"),
                                  _row(id="110-1-PHEPI-001", pdf_sha256="別卷")], "abc")
    before["questions"][0]["options"]["B"] = "x̄ − μ"
    before["essays"][0]["stem"] = "新申論"
    assert data == before


def test_text_override_removes_redundant_figure():
    # 圖的內容題幹或選項已經有文字時，用 field=figure、text=remove 拿掉附圖
    data = _exam_data()
    for q in (data["questions"][0], data["essays"][0]):
        q.update(has_figure=True, figure=f"figures/{q['id']}.webp", figure_kind="graphic")
    ids = [data["questions"][0]["id"], data["essays"][0]["id"]]
    P.apply_text_overrides(data, [_row(id=i, field="figure", text="remove") for i in ids], "abc")
    for q in (data["questions"][0], data["essays"][0]):
        assert (q["has_figure"], q["figure"], q["figure_kind"]) == (False, None, None)


@pytest.mark.parametrize("row", [_row(pdf_sha256="舊版"), _row(id="110-1-PHSTAT-041"), _row(field="E"),
                                 _row(field="figure", text="remove"), _row(field="figure", text="x"),
                                 _row(id="110-1-PHSTAT-E01", field="A"), _row(text="")])
def test_bad_text_override_stops(row):
    with pytest.raises(ValueError):
        P.apply_text_overrides(_exam_data(), [row], "abc")


@pytest.mark.parametrize("raw,char", [("\uf02d", "−"), ("\uf03e", ">"), ("\uf062", "β"), ("\uf073", "σ"),
                                      ("\uf0b3", "≥"), ("\uf0b9", "≠"), ("\uf0e5", "∑")])
def test_symbol_font_chars(raw, char):
    from pipeline.textnorm import clean_text
    assert clean_text(f"a{raw}b") == f"a{char}b"


def test_reviewed_reason_with_trailing_space_is_dropped(tmp_path):
    # 原因尾端帶空白（截斷的題幹片段）時，已審紀錄也要對得上
    reason = "共用題幹範圍不明：( = 2 = "
    path = tmp_path / "reviewed.csv"
    path.write_text(f"id,reasons\n110-1-X,{reason}\n", encoding="utf-8")
    kept, n = drop_reviewed([{"id": "110-1-X", "reasons": reason}], load_reviewed(path))
    assert (kept, n) == ([], 1)


def test_invisible_private_use_char_is_removed():
    # 句尾看不見的 U+F8F8（原卷畫面上沒有東西），留著會在 App 顯示成方框
    from pipeline.textnorm import clean_text
    assert clean_text("無法舉高\uf8f8") == "無法舉高"
