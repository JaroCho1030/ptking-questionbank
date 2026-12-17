"""對戰題目池規則、輸出與舊版題庫相容性。"""
import copy
import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
import yaml

from pipeline import build as B, config as C


SUBJECT_CODES = ["BASIC", "INTRO", "TECH", "NEURO", "ORTHO", "CARDPED"]
# 實作前的 schema 與所有 table_info 快照雜湊，不能由待測版 DDL 產生預期值。
# schema_version 1 的欄位（已安裝的 App 讀這些）：PRAGMA table_info 的 (名稱, 型別, NOT NULL, 預設值, PK)。
# 只能往後加欄位、加表，不能改名、刪除、換順序或改屬性
V1_COLUMNS = {
    "exams": [
        ('id', 'TEXT', 0, None, 1),
        ('roc_year', 'INTEGER', 1, None, 0),
        ('round', 'INTEGER', 1, None, 0),
        ('subject_code', 'TEXT', 1, None, 0),
        ('paper_code', 'TEXT', 0, None, 0),
        ('question_count', 'INTEGER', 1, None, 0),
        ('source_q', 'TEXT', 0, None, 0),
        ('source_s', 'TEXT', 0, None, 0),
        ('source_m', 'TEXT', 0, None, 0),
    ],
    "explanations": [
        ('question_id', 'TEXT', 0, None, 1),
        ('why_correct', 'TEXT', 1, None, 0),
        ('why_others', 'TEXT', 1, None, 0),
        ('takeaway', 'TEXT', 1, None, 0),
        ('model', 'TEXT', 0, None, 0),
        ('generated_at', 'TEXT', 0, None, 0),
    ],
    "figures": [
        ('question_id', 'TEXT', 0, None, 1),
        ('image', 'BLOB', 1, None, 0),
        ('kind', 'TEXT', 0, None, 0),
    ],
    "meta": [
        ('key', 'TEXT', 0, None, 1),
        ('value', 'TEXT', 1, None, 0),
    ],
    "question_topics": [
        ('question_id', 'TEXT', 1, None, 1),
        ('topic_code', 'TEXT', 1, None, 2),
        ('rank', 'INTEGER', 1, None, 0),
    ],
    "questions": [
        ('id', 'TEXT', 0, None, 1),
        ('exam_id', 'TEXT', 1, None, 0),
        ('subject_code', 'TEXT', 1, None, 0),
        ('topic_code', 'TEXT', 0, None, 0),
        ('number', 'INTEGER', 1, None, 0),
        ('stem', 'TEXT', 1, None, 0),
        ('option_a', 'TEXT', 1, None, 0),
        ('option_b', 'TEXT', 1, None, 0),
        ('option_c', 'TEXT', 1, None, 0),
        ('option_d', 'TEXT', 1, None, 0),
        ('accepted_answers', 'TEXT', 1, None, 0),
        ('official_answer', 'TEXT', 0, None, 0),
        ('is_voided', 'INTEGER', 1, '0', 0),
        ('correction_note', 'TEXT', 0, None, 0),
        ('has_figure', 'INTEGER', 1, '0', 0),
        ('group_id', 'TEXT', 0, None, 0),
        ('group_pos', 'INTEGER', 0, None, 0),
        ('tags', 'TEXT', 1, "'[]'", 0),
    ],
    "questions_fts": [
        ('id', '', 0, None, 0),
        ('stem', '', 0, None, 0),
        ('option_a', '', 0, None, 0),
        ('option_b', '', 0, None, 0),
        ('option_c', '', 0, None, 0),
        ('option_d', '', 0, None, 0),
    ],
    "subjects": [
        ('code', 'TEXT', 0, None, 1),
        ('name', 'TEXT', 1, None, 0),
        ('full_name', 'TEXT', 1, None, 0),
        ('short_name', 'TEXT', 1, None, 0),
        ('sort_order', 'INTEGER', 1, None, 0),
    ],
    "topics": [
        ('code', 'TEXT', 0, None, 1),
        ('subject_code', 'TEXT', 1, None, 0),
        ('name', 'TEXT', 1, None, 0),
        ('grp', 'TEXT', 0, None, 0),
        ('sort_order', 'INTEGER', 1, None, 0),
    ],
}
# 13.4 加的考試規則欄位與表
ADDED_COLUMNS = {
    "exams": ["duration_minutes"],
    "subjects": ["min_score", "paper_questions", "paper_minutes"],
    "exam_rules": ["class_code", "class_name", "pass_score", "zero_fails"],
}


def question(**changes):
    q = {"id": "108-1-NEURO-001", "number": 1, "stem": "題幹",
         "options": {"A": "甲", "B": "乙", "C": "丙", "D": "丁"},
         "accepted_answers": ["A"], "is_voided": False, "has_figure": False,
         "figure": None, "group_id": None}
    q.update(changes)
    return q


@pytest.mark.parametrize("changes", [
    {"group_id": "108-1-NEURO-001"}, {"group_id": ""},
    {"is_voided": True}, {"has_figure": True, "figure": None},
    {"stem": "題" * 147},
])
def test_exclusions_are_independent(changes):
    assert B.is_battle_eligible(question())
    assert not B.is_battle_eligible(question(**changes))


@pytest.mark.parametrize("length,eligible", [(150, True), (151, False)])
@pytest.mark.parametrize("field", ["stem", "A", "B", "C", "D"])
def test_total_length_boundary(length, eligible, field):
    q = question(stem="", options={k: "" for k in "ABCD"})
    target = q if field == "stem" else q["options"]
    target[field] = "字" * length
    assert B.is_battle_eligible(q) is eligible


@pytest.mark.parametrize("text", ["English word", "12345", " \n\t", "e\u0301", "😀"])
def test_raw_python_length(text):
    q = question(stem="字" * (150 - len(text)),
                 options={"A": text, "B": "", "C": "", "D": ""})
    assert B.is_battle_eligible(q)
    q["options"]["D"] = " "
    assert not B.is_battle_eligible(q)


def test_answers_preserved_and_updated_without_mutating_input():
    q = question(accepted_answers=["C", "A"])
    before = copy.deepcopy(q)
    pool = B.make_battle_pool("v1", [("NEURO", q)])
    assert pool["questions"] == [{"id": q["id"], "accepted_answers": ["C", "A"], "chars": 6}]
    assert q == before
    pool["questions"][0]["accepted_answers"].append("D")
    assert q == before
    q["accepted_answers"] = ["B", "D"]
    assert B.make_battle_pool("v2", [("NEURO", q)])["questions"] == [
        {"id": q["id"], "accepted_answers": ["B", "D"], "chars": 6}]


def test_order_counts_and_exam_subject():
    entries = [
        ("NEURO", question(id="108-1-NEURO-002", topic="BASIC-ANA-NEU")),
        ("BASIC", question(id="108-1-BASIC-001")),
        ("NEURO", question()),
        ("ORTHO", question(id="108-1-ORTHO-001", is_voided=True)),
    ]
    before = copy.deepcopy(entries)
    pool = B.make_battle_pool("version", iter(entries))
    assert entries == before
    assert pool == {"bank_version": "version", "max_chars": 150, "question_count": 3,
                    "subject_counts": dict(zip(SUBJECT_CODES, [1, 0, 0, 2, 0, 0])),
                    "questions": [{"id": qid, "accepted_answers": ["A"], "chars": 6} for qid in
                                  ["108-1-BASIC-001", "108-1-NEURO-001", "108-1-NEURO-002"]]}
    assert list(pool["subject_counts"]) == SUBJECT_CODES
    assert sum(pool["subject_counts"].values()) == pool["question_count"]


def test_empty_pool():
    pool = B.make_battle_pool("empty", [])
    assert pool["questions"] == [] and pool["question_count"] == 0
    assert list(pool["subject_counts"]) == SUBJECT_CODES
    assert list(pool["subject_counts"].values()) == [0] * 6


def test_build_preserves_existing_formats(tmp_path, monkeypatch):
    for name, path in [("JSON_DIR", tmp_path / "json"), ("DIST_DIR", tmp_path / "dist"),
                       ("DATA_DIR", tmp_path), ("FIGURE_DIR", tmp_path / "figures"),
                       ("EXPLANATION_DIR", tmp_path / "explanations")]:
        monkeypatch.setattr(C, name, path)
    paper_dir = C.JSON_DIR / "108-1"
    paper_dir.mkdir(parents=True)
    qs = [question(number=i, id=f"108-1-NEURO-{i:03d}", **changes)
          for i, changes in enumerate([
              {"accepted_answers": ["C", "A"]}, {"group_id": "108-1-NEURO-002"},
              {"is_voided": True, "accepted_answers": []}, {"has_figure": True},
              {"stem": "字" * 147}, {"stem": "字" * 146},
          ], 1)]
    paper = {"exam": {"id": "108-1-NEURO", "roc_year": 108, "round": 1,
                      "subject_code": "NEURO"}, "questions": list(reversed(qs))}
    (paper_dir / "NEURO.json").write_text(json.dumps(paper, ensure_ascii=False), "utf-8")
    B.build("2026.11.04-1", "https://example.com/release")
    pool = json.loads((C.DIST_DIR / "battle_pool.json").read_text("utf-8"))
    assert pool == {
        "bank_version": "2026.11.04-1", "max_chars": 150, "question_count": 2,
        "subject_counts": dict(zip(SUBJECT_CODES, [0, 0, 0, 2, 0, 0])),
        "questions": [{"id": qs[0]["id"], "accepted_answers": ["C", "A"], "chars": 6},
                      {"id": qs[5]["id"], "accepted_answers": ["A"], "chars": 150}],
    }
    assert list(pool["subject_counts"]) == SUBJECT_CODES
    manifest = json.loads((C.DIST_DIR / "manifest.json").read_text("utf-8"))
    assert set(manifest) == {"schema_version", "bank_version", "released_at", "question_count",
                             "explanation_count", "latest_exam", "min_app_version", "sqlite", "exams"}
    assert set(manifest["sqlite"]) == {"file", "url", "sha256", "size"}
    assert set(manifest["exams"][0]) == {"id", "roc_year", "round", "subject_code", "question_count"}
    assert manifest["bank_version"] == pool["bank_version"]
    assert manifest["schema_version"] == B.SCHEMA_VERSION == 1
    assert manifest["question_count"] == 6
    catalog = json.loads((C.DIST_DIR / "question_catalog.json").read_text("utf-8"))
    assert catalog == {"bank_version": "2026.11.04-1", "question_count": 6,
                       "questions": [{"id": q["id"], "option_count": 4} for q in qs]}
    db = C.DIST_DIR / "questions.sqlite"
    assert manifest["sqlite"]["sha256"] == hashlib.sha256(db.read_bytes()).hexdigest()
    assert manifest["sqlite"]["size"] == db.stat().st_size
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT id FROM questions ORDER BY id").fetchall() == [(q["id"],) for q in qs]
        assert con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == ("1",)
        columns = {name: [tuple(r[1:]) for r in con.execute(f'PRAGMA table_info("{name}")')]
                   for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        fts_sql = con.execute("SELECT sql FROM sqlite_master WHERE name='questions_fts'").fetchone()[0]
        # trigram：中文子字串不用斷詞就搜得到（App 的搜尋靠這個）
        hits = con.execute("SELECT id FROM questions_fts WHERE questions_fts MATCH ? ORDER BY id", ("字字字",)).fetchall()
        rules = con.execute("SELECT * FROM exam_rules").fetchall()
        subjects = con.execute("SELECT code, short_name, min_score, paper_questions, paper_minutes "
                               "FROM subjects ORDER BY sort_order").fetchall()
        durations = con.execute("SELECT DISTINCT duration_minutes FROM exams").fetchall()
    for table, cols in V1_COLUMNS.items():
        assert columns[table][:len(cols)] == cols, table
    for table, cols in ADDED_COLUMNS.items():
        assert [c[0] for c in columns[table]] == [c[0] for c in V1_COLUMNS.get(table, [])] + cols, table
    assert "tokenize = 'trigram'" in fts_sql
    assert hits == [(qs[4]["id"],), (qs[5]["id"],)]
    assert rules == [("PT", "物理治療師", 60, 1)]
    assert subjects == [("BASIC", "基礎學", None, 80, 60), ("INTRO", "概論", None, 80, 60),
                        ("TECH", "技術學", None, 80, 60), ("NEURO", "神經", 60, 80, 60),
                        ("ORTHO", "骨科", 60, 80, 60), ("CARDPED", "心肺小兒", 60, 80, 60)]
    assert durations == [(60,)]


def test_release_includes_all_build_artifacts():
    path = Path(__file__).resolve().parents[1] / ".github/workflows/release.yml"
    workflow = yaml.safe_load(path.read_text("utf-8"))
    release = next(step for step in workflow["jobs"]["build"]["steps"]
                   if step.get("uses", "").startswith("softprops/action-gh-release@"))
    assert release["with"]["files"].splitlines() == [
        "dist/questions.sqlite", "dist/manifest.json", "dist/battle_pool.json",
        "dist/question_catalog.json"]
