"""Release 說明：和上一版逐題比，寫出這版真正改了什麼。"""
import shutil
import sqlite3

import pytest

from pipeline import build as B
from pipeline import release_notes as R

MAN = {"bank_version": "2026.12.26-2", "schema_version": 1, "question_count": 3, "explanation_count": 3,
       "exams": [{"id": "114-1-AAA", "roc_year": 114, "round": 1, "question_count": 3}], "sqlite": {"sha256": "x"}}


@pytest.fixture
def dbs(tmp_path):
    """上一版：三題都有詳解，q3 帶標示。回傳 (上一版, 這一版)，一開始內容相同。"""
    old, new = tmp_path / "old.sqlite", tmp_path / "new.sqlite"
    with sqlite3.connect(old) as con:
        con.executescript(B.SCHEMA_SQL)
        con.execute("INSERT INTO exams(id,roc_year,round,subject_code,question_count,duration_minutes) VALUES('114-1-AAA',114,1,'AAA',3,60)")
        for i in (1, 2, 3):
            con.execute("INSERT INTO questions(id,exam_id,subject_code,topic_code,number,stem,option_a,option_b,option_c,option_d,accepted_answers)"
                        " VALUES(?,'114-1-AAA','AAA','T1',?,'題','a','b','c','d','A')", (f"q{i}", i))
            con.execute("INSERT INTO question_topics VALUES(?,'T1',0)", (f"q{i}",))
        con.executemany("INSERT INTO explanations VALUES(?,'因為','{}','記得','m','2026-01-01')", [("q1",), ("q2",)])
        con.execute("INSERT INTO explanations_flagged VALUES('q3','因為','{}','記得','m','2026-01-01','blind_mismatch')")
    shutil.copy(old, new)
    return old, new


def lines(dbs, *sql):
    old, new = dbs
    with sqlite3.connect(new) as con:
        for s in sql:
            con.execute(s)
    return R._changes(MAN, {**MAN, "bank_version": "2026.12.26-1"}, (R.displayed_explanations(old), R.displayed_explanations(new)),
                      R.compare(new, old))[:-1]


HUMAN = "INSERT INTO explanation_extras VALUES('q1',1,NULL)"


@pytest.mark.parametrize("sql,want", [
    (["UPDATE explanations SET takeaway='新' WHERE question_id='q1'"], ["更新詳解 1 題。"]),
    (["UPDATE explanations SET takeaway='新' WHERE question_id='q1'", HUMAN], ["更新詳解 1 題。"]),
    ([HUMAN], ["更新詳解 1 題。"]),
    (["UPDATE explanations SET model='z', generated_at='z'"], ["內容和上一版相同，只更新題庫格式。"]),
    (["DELETE FROM explanations_flagged", "INSERT INTO explanations VALUES('q3','因為','{}','記得','m','x')"], ["更新詳解 1 題。"]),
    (["DELETE FROM explanations WHERE question_id='q1'"], ["詳解減少 1 題，共 2 題。"]),
    (["DELETE FROM explanations WHERE question_id='q1'", "UPDATE explanations SET takeaway='新'"], ["詳解減少 1 題，共 2 題。", "更新詳解 1 題。"]),
    (["UPDATE questions SET accepted_answers='A,C' WHERE id='q2'"], ["修正題目或答案 1 題。"]),
    (["INSERT INTO figures VALUES('q2',x'00',NULL)"], ["修正題目或答案 1 題。"]),
    (["UPDATE questions SET topic_code='T2' WHERE id='q2'", "UPDATE question_topics SET topic_code='T2' WHERE question_id='q2'"], ["調整主題分類 1 題。"]),
    (["INSERT INTO question_topics VALUES('q2','T3',1)"], ["調整主題分類 1 題。"]),
])
def test_changes_say_what_changed(dbs, sql, want):
    assert lines(dbs, *sql) == want


def test_new_paper_is_not_a_correction(dbs):
    """新題只算在新增試卷，不重複算成修正。"""
    assert lines(dbs, "INSERT INTO questions(id,exam_id,subject_code,topic_code,number,stem,option_a,option_b,option_c,option_d,accepted_answers)"
                 " VALUES('q4','115-1-AAA','AAA','T1',1,'題','a','b','c','d','A')", "INSERT INTO question_topics VALUES('q4','T1',0)",
                 "INSERT INTO explanations VALUES('q4','因為','{}','記得','m','x')") == ["詳解增加 1 題，共 4 題。"]


def test_old_bank_without_new_tables(dbs):
    old, _ = dbs
    with sqlite3.connect(old) as con:
        con.execute("DROP TABLE explanation_extras")
        con.execute("DROP TABLE explanations_flagged")
    assert lines(dbs) == ["詳解增加 1 題，共 3 題。"]


def test_human_explanations_are_not_called_ai(dbs):
    _, new = dbs
    ai = R.render(MAN, R.collect_stats(new))
    assert "**詳解**：3 題附有三段詳解" in ai and "由 AI 產生" in ai and "人工" not in ai.split("**詳解**")[1].split("\n")[0]
    with sqlite3.connect(new) as con:
        con.execute(HUMAN)
        con.execute("INSERT INTO explanation_extras VALUES('q2',0,'[]')")      # 只有參考資料，不是人工詳解
    text = R.render(MAN, R.collect_stats(new)).split("**詳解**")[1].split("\n")[0]
    assert "1 題是人工詳解" in text and "其餘 2 題由 AI 產生" in text and "有疑義的 1 題在 App 內標示「可能有誤」" in text
