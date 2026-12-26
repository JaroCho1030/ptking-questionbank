"""混合卷的申論題：切題、配分、附圖、交付檢查、build。題目都是自編的。"""
import json
import sqlite3

import pymupdf
import pytest

from pipeline import build as B, config as C, tag as T
from pipeline.paper_format import Line, split_essays
from pipeline.parse import _load_existing_tags, assemble, crop_figures, parse_pages
from pipeline.validate import validate_file
from tests.test_battle_pool import question

SUB1, SUB2 = "\ue129", "\ue12a"      # 紙筆格式的小題記號「㈠」「㈡」


def paper_essay(*body, head="甲、申論題部分：（50 分）"):
    """紙筆格式：題號「一、」和標題切齊（x=34），內文 x=62。"""
    return [Line("106年第一次考試試題", 137, 40), Line(head, 34, 100),
            Line(f"{SUB1}不必抄題，作答時請將試題題號及答案寫在試卷上。", 58, 115), Line(f"{SUB2}請以鋼筆作答。", 58, 130), *body]


def paper_mc(n=1):
    out = [Line("乙、測驗題部分：（50 分） 代號：1103", 34, 600)]
    for k in range(1, n + 1):
        out += [Line(f"{k} 題幹{k}", 41, 600 + 40 * k), Line("\ue18c甲 \ue18d乙 \ue18e丙 \ue18f丁", 62, 620 + 40 * k)]
    return out


def computer_paper():
    return [["考試時間：2小時", Line("一、申論題", 35, 90), Line("※本題為申論題，請使用鍵盤作答。", 35, 100),
             Line("1.某人30歲，測得2.5與", 35, 110), Line("3.1，請說明原因。（20", 48, 120), Line("分）", 48, 130),
             Line("2.請解釋下列名詞：（每小題5分，共10分）", 35, 140), Line("（一）alpha beta", 48, 150), Line("（二）gamma", 48, 160)],
            [Line("3.請說明（一）甲法與（二）乙法。（20分）", 35, 50), Line("二、測驗題", 35, 70),
             Line("1.題幹", 35, 80), "A.甲", "B.乙", "C.丙", "D.丁"]]


# ---------------------------------------------------------------- 切題

def test_paper_essays():
    pages = [paper_essay(Line("一、請詳述甲的功能，以及", 34, 150), Line("二、三項影響。（25 分）", 62, 165)),
             [Line("二、試述以下問題：（每小題 5 分，共 15 分）", 34, 50), Line(f"{SUB1} alpha 是什麼？", 62, 65),
              Line(f"{SUB2}乙為何", 62, 80), Line("重要？", 76, 95), Line("三、請計算。（10 分）", 34, 110),
              Line("Z=1.96", 87, 125), *paper_mc()]]
    header, questions, warnings = parse_pages(pages, 1)
    assert warnings == []
    assert [(e["number"], e["points"], e["page"]) for e in header["essays"]] == [(1, 25, 1), (2, 15, 2), (3, 10, 2)]
    assert header["essays"][0]["stem"] == "請詳述甲的功能，以及二、三項影響。（25 分）"
    assert header["essays"][1]["stem"] == "試述以下問題：（每小題 5 分，共 15 分）\n（一）alpha 是什麼？\n（二）乙為何重要？"
    assert header["essays"][2]["stem"] == "請計算。（10 分）\nZ=1.96"
    assert [(q["number"], q["stem"], q["options"]["D"]) for q in questions] == [(1, "題幹1", "丁")]


def test_computer_essays():
    header, questions, warnings = parse_pages(computer_paper(), 1)
    assert warnings == []
    assert [(e["number"], e["points"], e["page"]) for e in header["essays"]] == [(1, 20, 1), (2, 10, 1), (3, 20, 2)]
    assert header["essays"][0]["stem"] == "某人30歲，測得2.5與3.1，請說明原因。（20分）"
    assert header["essays"][1]["stem"] == "請解釋下列名詞：（每小題5分，共10分）\n（一）alpha beta\n（二）gamma"
    assert [q["stem"] for q in questions] == ["題幹"]


def test_points_of_subquestions_are_added():
    pages = [paper_essay(Line("一、試述下列三種方式：", 34, 150), Line(f"{SUB1}甲（5 分）", 62, 165), Line(f"{SUB2}乙平均數=74 分（10 分）", 62, 180),
                         *paper_mc())]
    essays, _ = split_essays(pages)
    assert [e["points"] for e in essays] == [15]


def test_wrapped_line_is_not_a_new_paragraph():
    # 折行剛好落在句中的「（三）」或配分後面，不是新的一段
    pages = [paper_essay(Line("一、請說明：（一）甲；（二）乙；", 34, 150), Line("（三）丙。（20 分）", 62, 165),
                         Line("二、何謂甲？（10 分）", 34, 180), Line("何謂乙？（10 分）", 62, 195), Line("何謂丙？（10 分）", 62, 210), *paper_mc())]
    essays, _ = split_essays(pages)
    assert [len(e["paragraphs"]) for e in essays] == [1, 1]


def test_subquestion_on_the_number_line_and_notes():
    pages = [paper_essay(Line(f"一、{SUB1}甲為何？（10 分）", 34, 150), Line(f"{SUB2}乙為", 62, 165), Line("何？（10 分）", 76, 180), Line("Z=1.96", 76, 195),
                         Line("二、何謂丙？請", 34, 210), Line("說明。（30 分）", 62, 225), Line("（註：Z=1）", 62, 240), *paper_mc())]
    essays, _ = split_essays(pages)
    assert [e["paragraphs"] for e in essays] == [[f"{SUB1}甲為何？（10 分）", f"{SUB2}乙為\n何？（10 分）", "Z=1.96"],
                                                 ["何謂丙？請\n說明。（30 分）", "（註：Z=1）"]]


def test_essay_end_is_the_mc_heading():
    essays, end = split_essays(computer_paper())
    assert end == (2, 70)
    assert [(e["page"], e["top"]) for e in essays] == [(1, 110), (1, 140), (2, 50)]


def test_paper_without_essay():
    assert split_essays([paper_mc()[1:]]) == (None, None)
    header, questions, _ = parse_pages([paper_mc()[1:]], 1)
    assert header["essays"] is None and len(questions) == 1
    assert "essays" not in assemble(header, questions, {}, [], 113, 2, "NEURO", {}, "1")


def test_unknown_private_use_character_is_warned():
    pages = [paper_essay(Line("一、請說明\uf8f0。（50 分）", 34, 150), *paper_mc())]
    _, _, warnings = parse_pages(pages, 1)
    assert len(warnings) == 1 and "申論第 1 題" in warnings[0] and "U+F8F0" in warnings[0]


def test_essay_json():
    header, questions, _ = parse_pages(computer_paper(), 1)
    data = assemble(header, questions, {}, [], 113, 2, "NEURO", {}, "1")
    assert data["essays"][1] == {
        "id": "113-2-NEURO-E02", "number": 2, "stem": header["essays"][1]["stem"], "points": 10,
        "has_figure": False, "figure": None, "figure_kind": None, "page": 1, "review_flags": []}
    assert data["questions"][0]["id"] == "113-2-NEURO-001"


# ---------------------------------------------------------------- 附圖

def test_essay_figure_belongs_to_its_essay(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(100, 200, 300, 280), color=(0, 0, 0))
    page.draw_rect(pymupdf.Rect(100, 420, 300, 500), color=(0, 0, 0))      # 選擇題的圖
    doc.save(tmp_path / "x.pdf")
    essays = [{"number": n, "stem": "說明", "page": 1, "top": top, "start": (0, top), "has_figure": False, "review_flags": []}
              for n, top in ((1, 100), (2, 180), (3, 300))]
    crop_figures(tmp_path / "x.pdf", essays, tmp_path / "fig", lambda n: f"E{n:02d}", end_at=(0, 400))
    assert [e["figure"] for e in essays] == [None, "figures/E02.webp", None]


# ---------------------------------------------------------------- 交付檢查

def mixed(points=(20, 30), numbers=None, **changes):
    essays = [{"id": f"113-2-NEURO-E{n:02d}", "number": n, "stem": f"申論{n}", "points": p, "has_figure": False, "figure": None,
               "figure_kind": None, "page": 1, "review_flags": [], **changes} for n, p in zip(numbers or range(1, 9), points)]
    qs = [question(id=f"113-2-NEURO-{n:03d}", number=n, stem=f"題幹{n}", topic=None) for n in range(1, 81)]
    return {"exam": {"id": "113-2-NEURO", "roc_year": 113, "round": 2, "subject_code": "NEURO", "warnings": []},
            "questions": qs, "essays": essays}


def test_good_essays_pass():
    assert validate_file(mixed(), {}) == ([], [])


@pytest.mark.parametrize("data, word", [
    (mixed(points=(20, 20)), "配分"), (mixed(numbers=(1, 3)), "題號"), (mixed(points=()), "申論題"), (mixed(points=(0, 50)), "配分"),
])
def test_bad_essays_are_errors(data, word):
    _, errors = validate_file(data, {})
    assert len(errors) == 1 and "113-2-NEURO" in errors[0] and word in errors[0]


def test_essay_flags_enter_review_queue():
    rows, errors = validate_file(mixed(review_flags=["附圖：要看"]), {})
    assert errors == [] and [(r["id"], r["reasons"]) for r in rows] == [("113-2-NEURO-E01", "附圖：要看"), ("113-2-NEURO-E02", "附圖：要看")]
    rows, _ = validate_file(mixed(stem=" "), {})
    assert "題目空白" in rows[0]["reasons"]


# ---------------------------------------------------------------- build

def built(tmp_path, monkeypatch, *papers):
    for name, path in [("JSON_DIR", tmp_path / "json"), ("DIST_DIR", tmp_path / "dist"), ("DATA_DIR", tmp_path),
                       ("FIGURE_DIR", tmp_path / "figures"), ("EXPLANATION_DIR", tmp_path / "explanations")]:
        monkeypatch.setattr(C, name, path)
    for data in papers:
        folder = C.JSON_DIR / f"{data['exam']['roc_year']}-{data['exam']['round']}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "NEURO.json").write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    (tmp_path / "figures").mkdir(exist_ok=True)
    (tmp_path / "figures" / "a.webp").write_bytes(b"webp")
    B.build("2026.12.18-1", None)
    return sqlite3.connect(C.DIST_DIR / "questions.sqlite")


def test_build_writes_essays(tmp_path, monkeypatch):
    data = mixed(figure="figures/a.webp", figure_kind="graphic", has_figure=True)
    plain = {"exam": {**data["exam"], "id": "112-1-NEURO", "roc_year": 112, "round": 1},
             "questions": [question(id="112-1-NEURO-001", topic=None)]}
    con = built(tmp_path, monkeypatch, data, plain)
    assert con.execute("SELECT id, exam_id, subject_code, number, stem, points, figure, figure_kind, key_points FROM essay_questions ORDER BY id").fetchall() == [
        ("113-2-NEURO-E01", "113-2-NEURO", "NEURO", 1, "申論1", 20, b"webp", "graphic", None),
        ("113-2-NEURO-E02", "113-2-NEURO", "NEURO", 2, "申論2", 30, b"webp", "graphic", None)]
    assert con.execute("SELECT id, essay_points, question_count FROM exams ORDER BY id").fetchall() == [("112-1-NEURO", 0, 1), ("113-2-NEURO", 50, 80)]
    assert con.execute("SELECT value FROM meta WHERE key IN ('schema_version', 'question_count') ORDER BY key").fetchall() == [("81",), ("1",)]
    assert con.execute("SELECT count(*) FROM questions WHERE id LIKE '%-E%'").fetchone() == (0,)
    for name in ("question_catalog.json", "battle_pool.json", "manifest.json"):
        assert "NEURO-E0" not in (C.DIST_DIR / name).read_text("utf-8")


def test_build_without_essays_keeps_the_schema(tmp_path, monkeypatch):
    data = mixed()
    del data["essays"]
    con = built(tmp_path, monkeypatch, data)
    assert "essay" not in " ".join(sql for (sql,) in con.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"))


def test_essay_figure_outside_folder_is_rejected(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="figure"):
        built(tmp_path, monkeypatch, mixed(figure="../secret.txt"))


# ---------------------------------------------------------------- 主題

TAGGED = {"topic": "NEURO-STROKE", "secondary_topics": ["NEURO-SCI"], "tags": ["甲"], "topic_confidence": 0.8, "topic_source": "llm", "alt_topic": None}


def two_topics():
    return [t["code"] for t in C.load_taxonomy()["subjects"][0]["topics"][:2]]


def test_build_writes_essay_topics_apart(tmp_path, monkeypatch):
    a, b = two_topics()
    data = mixed()
    data["essays"][0].update(TAGGED, topic=a, secondary_topics=[b, a])
    con = built(tmp_path, monkeypatch, data)
    assert con.execute("SELECT * FROM essay_question_topics ORDER BY rank").fetchall() == [
        ("113-2-NEURO-E01", a, 0), ("113-2-NEURO-E01", b, 1)]
    assert con.execute("SELECT count(*) FROM question_topics").fetchone() == (0,)


def test_bad_essay_topics_enter_review_queue():
    data = mixed()
    data["essays"][0].update(TAGGED, topic_confidence=0.3)
    data["essays"][1].update(TAGGED, topic="NOPE", secondary_topics=[])
    rows, errors = validate_file(data, {"NEURO-STROKE": {}, "NEURO-SCI": {}})
    assert errors == [] and [r["reasons"] for r in rows] == ["主題信心低 0.30", "topic 不在分類表：NOPE"]


def test_reparse_keeps_essay_topics(tmp_path):
    header, questions, _ = parse_pages(computer_paper(), 1)
    data = assemble(header, questions, {}, [], 113, 2, "NEURO", {}, "1")
    data["essays"][0].update(TAGGED)
    path = tmp_path / "NEURO.json"
    path.write_text(json.dumps(data), "utf-8")
    header, questions, _ = parse_pages(computer_paper(), 1)
    again = assemble(header, questions, {}, [], 113, 2, "NEURO", {}, "1", _load_existing_tags(path))
    assert again["essays"] == data["essays"]
    assert "topic" not in again["essays"][1]


def test_tag_essays_round_trip(tmp_path, monkeypatch):
    """匯出一科一檔（跨考期）→ 收件 → 匯入 → 人工覆寫；選擇題不動。"""
    a, b = two_topics()
    monkeypatch.setattr(C, "JSON_DIR", tmp_path / "json")
    monkeypatch.setattr(C, "REVIEW_DIR", tmp_path)
    for year in (112, 113):
        data = json.loads(json.dumps(mixed()).replace("113-2-", f"{year}-2-"))
        (tmp_path / f"json/{year}-2").mkdir(parents=True)
        (tmp_path / f"json/{year}-2/NEURO.json").write_text(json.dumps(data), "utf-8")
    batches, results = tmp_path / "batches", tmp_path / "results"
    T.main(["--export-batches", str(batches), "--essays"])
    ids = json.loads((batches / "manifest.json").read_text())["essays_NEURO"]["ids"]
    assert ids == [f"{y}-2-NEURO-E0{n}" for y in (112, 113) for n in (1, 2)]
    text = (batches / "essays_NEURO.md").read_text()
    assert "申論題補充" in text and "答案：" not in text and all(f"### {i}（" in text for i in ids)
    results.mkdir()
    (results / "essays_NEURO.json").write_text(json.dumps({"batch": "essays_NEURO", "results": [
        {"id": i, "topic": a, "confidence": 0.8, "tags": ["x"], "alt_topic": b, "secondary_topics": []} for i in ids]}))
    assert T.check_results(results, batches) == 0
    T.main(["--import-results", str(results), "--batches-dir", str(batches)])
    (tmp_path / "topic_overrides.csv").write_text(f"id,topic,tags,secondary\n113-2-NEURO-E02,{b},,\n")
    T.main(["--apply-overrides"])
    got = {e["id"]: (e["topic"], e["topic_source"]) for y in (112, 113)
           for e in json.loads((tmp_path / f"json/{y}-2/NEURO.json").read_text())["essays"]}
    assert got == {**{i: (a, "llm") for i in ids[:3]}, ids[3]: (b, "human")}
    assert not any(q["topic"] for q in json.loads((tmp_path / "json/113-2/NEURO.json").read_text())["questions"])
