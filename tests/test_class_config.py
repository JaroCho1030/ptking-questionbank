"""類科設定檔（class.yaml）：讀取、檢查、每卷規則與分類表一致性。"""
import copy
import json
import re
import sqlite3

import pytest
import yaml

from pipeline import build as B, config as C, explain as X
from pipeline.fetch import parse_exam_options
from pipeline.parse import exam_minutes
from tests.test_battle_pool import question


def write_cfg(tmp_path, cfg):
    p = tmp_path / "class.yaml"
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True), "utf-8")
    return p


def test_pt_config_matches_exam_rules():
    # 考試規則第 12 條、附表七（2026-12-18 查證）
    assert (C.CLASS_CODE, C.CLASS_NAME, C.DISCIPLINE) == ("PT", "物理治療師", "物理治療")
    assert [s["code"] for s in C.SUBJECTS] == ["BASIC", "INTRO", "TECH", "NEURO", "ORTHO", "CARDPED"]
    assert [s["sort"] for s in C.SUBJECTS] == [1, 2, 3, 4, 5, 6]
    assert {s["code"] for s in C.SUBJECTS if s.get("min_score") == 60} == {"NEURO", "ORTHO", "CARDPED"}
    assert (C.PASS_SCORE, C.ZERO_FAILS) == (60, True)
    assert C.paper_rule(105, 1, "BASIC") == C.paper_rule(115, 2, "CARDPED") == {"questions": 80, "minutes": 60, "essay_points": 50}
    assert C.EXAM_TITLE_RE.search("105年第一次專技高考物理職能呼吸治療師")
    assert C.subject_code_for("物理治療基礎學（包括解剖學）") == "BASIC"


def test_paper_overrides(monkeypatch):
    cfg = copy.deepcopy(C.CLASS)
    cfg["paper"]["overrides"] = [
        {"from": "111-2", "subjects": ["BASIC"], "questions": 50},
        {"from": "112-3", "questions": 50},
        {"until": "105-2", "subjects": ["TECH"], "minutes": 90},
    ]
    monkeypatch.setattr(C, "CLASS", cfg)
    assert C.paper_rule(111, 1, "BASIC")["questions"] == 80
    assert C.paper_rule(111, 2, "BASIC")["questions"] == 50
    assert C.paper_rule(112, 2, "INTRO")["questions"] == 80
    assert C.paper_rule(112, 3, "INTRO")["questions"] == 50
    assert C.paper_rule(105, 2, "TECH") == {"questions": 80, "minutes": 90, "essay_points": 50}
    assert C.paper_rule(106, 1, "TECH") == {"questions": 80, "minutes": 60, "essay_points": 50}


@pytest.mark.parametrize("change, msg", [
    (lambda c: c.pop("passing"), "缺 passing"),
    (lambda c: c["subjects"].append(dict(c["subjects"][0])), "科目代碼重複"),
    (lambda c: c["subjects"][0].update(code="A-B"), "不可含 -"),
    (lambda c: c["subjects"][0].pop("short_name"), "缺 short_name"),
    (lambda c: c["paper"].update(overrides=[{"from": "112-3"}]), "questions、minutes 或 essay_points"),
    (lambda c: c["paper"].update(overrides=[{"subjects": ["NOPE"], "questions": 50}]), "不在 subjects"),
    (lambda c: c["paper"].update(overrides=[{"from": "112-3", "questions": "50"}]), "正整數"),
    (lambda c: c["paper"].update(questions=0), "paper.questions 要是正整數"),
    (lambda c: c["paper"].update(minutes=True), "paper.minutes 要是正整數"),
    (lambda c: c["passing"].update(zero_fails="false"), "true 或 false"),
    (lambda c: c["passing"].update(pass_score=60.5), "pass_score"),
    (lambda c: c["subjects"][3].update(min_score="60"), "min_score"),
    (lambda c: c.update(explain_limits={"why_correct": 0}), "explain_limits"),
    (lambda c: c.update(explain_limits={"summary": 80}), "explain_limits"),
    (lambda c: c["moex"].update(rounds=["106-1", "1062"]), "moex.rounds"),
    (lambda c: c["moex"].update(rounds=["106-1", "106-1"]), "moex.rounds"),
    (lambda c: c["moex"].update(exclude_exam_codes=[106111]), "exclude_exam_codes"),
    (lambda c: c["moex"].update(exclude_exam_codes="106111"), "exclude_exam_codes"),
])
def test_load_class_config_rejects_bad_config(tmp_path, change, msg):
    cfg = copy.deepcopy(C.CLASS)
    change(cfg)
    with pytest.raises(ValueError, match=msg):
        C.load_class_config(write_cfg(tmp_path, cfg))


def test_taxonomy_subjects_follow_class_config(tmp_path, monkeypatch):
    tax = C.load_taxonomy()
    assert tax["subjects"][0]["short_name"] == "基礎學"
    raw = yaml.safe_load(C.TAXONOMY_PATH.read_text("utf-8"))
    assert all("name" not in s for s in raw["subjects"]), "科目名稱只寫在 class.yaml"

    bad = tmp_path / "taxonomy.yaml"
    monkeypatch.setattr(C, "TAXONOMY_PATH", bad)
    raw["subjects"] = list(reversed(raw["subjects"]))
    bad.write_text(yaml.safe_dump(raw, allow_unicode=True), "utf-8")
    with pytest.raises(ValueError, match="不一致"):
        C.load_taxonomy()
    raw["subjects"] = list(reversed(raw["subjects"]))
    raw["subjects"][0]["name"] = "物理治療基礎學"   # 和 class.yaml 同值也不行：名稱只寫一處
    bad.write_text(yaml.safe_dump(raw, allow_unicode=True), "utf-8")
    with pytest.raises(ValueError, match="只寫在 class.yaml"):
        C.load_taxonomy()


@pytest.mark.parametrize("text, minutes", [
    ("考試時間：1 小時 ", 60), ("考試時間： 1小時30分", 90), ("考試時間：90 分鐘", 90), ("考試時間：９０分鐘", 90), ("座號：", None),
])
def test_exam_minutes_from_header(text, minutes):
    assert exam_minutes(text) == minutes


def build_with(tmp_path, monkeypatch, overrides, papers):
    """papers：[(年, 次)]，每份放一題 NEURO；回傳 (subjects 的目前規則, manifest)。"""
    for name, path in [("JSON_DIR", tmp_path / "json"), ("DIST_DIR", tmp_path / "dist"),
                       ("DATA_DIR", tmp_path), ("FIGURE_DIR", tmp_path / "figures"),
                       ("EXPLANATION_DIR", tmp_path / "explanations")]:
        monkeypatch.setattr(C, name, path)
    cfg = copy.deepcopy(C.CLASS)
    cfg["paper"]["overrides"] = overrides
    monkeypatch.setattr(C, "CLASS", cfg)
    C.JSON_DIR.mkdir(parents=True)
    for y, r in papers:
        d = C.JSON_DIR / f"{y}-{r}"
        d.mkdir()
        q = question(id=f"{y}-{r}-NEURO-001")
        paper = {"exam": {"id": f"{y}-{r}-NEURO", "roc_year": y, "round": r, "subject_code": "NEURO"}, "questions": [q]}
        (d / "NEURO.json").write_text(json.dumps(paper, ensure_ascii=False), "utf-8")
    (C.JSON_DIR / "116-1").mkdir(exist_ok=True)        # 還沒放試卷的下一次考試
    (C.JSON_DIR / "json-backup").mkdir()               # 無關的資料夾
    B.build("2026.12.18-1", None)
    with sqlite3.connect(C.DIST_DIR / "questions.sqlite") as con:
        rules = con.execute("SELECT DISTINCT paper_questions, paper_minutes FROM subjects").fetchall()
    manifest = json.loads((C.DIST_DIR / "manifest.json").read_text("utf-8"))
    return rules, manifest


def test_current_rule_follows_latest_paper_in_bank(tmp_path, monkeypatch):
    # 116-1 起改 50 題，但題庫最新只到 115-2：目前規則仍是 80 題，和 manifest 的 latest_exam 同一次
    rules, manifest = build_with(tmp_path, monkeypatch, [{"from": "116-1", "questions": 50}], [(115, 1), (115, 2)])
    assert rules == [(80, 60)]
    assert manifest["latest_exam"] == "115-2"


def test_current_rule_switches_when_new_paper_lands(tmp_path, monkeypatch):
    rules, manifest = build_with(tmp_path, monkeypatch, [{"from": "116-1", "questions": 50}], [(115, 2), (116, 1)])
    assert rules == [(50, 60)]
    assert manifest["latest_exam"] == "116-1"


def test_empty_bank_uses_paper_defaults(tmp_path, monkeypatch):
    # 只有 until 的規則不能套到「沒有試卷」上
    rules, manifest = build_with(tmp_path, monkeypatch, [{"until": "115-2", "minutes": 90}], [])
    assert rules == [(80, 60)]
    assert manifest["latest_exam"] is None


def test_excluded_exam_title(monkeypatch):
    monkeypatch.setattr(C, "EXAM_TITLE_RE", re.compile("測試師"))
    monkeypatch.setattr(C, "EXAM_EXCLUDE_RE", re.compile("補辦|補考"))
    html = ('<select id="x_ddlExamCode"><option value="106110">106年第二次測試師考試</option>'
            '<option value="106111">106年第二次測試師考試花東考區補辦考試</option></select>')
    assert [e["exam_code"] for e in parse_exam_options(html)] == ["106110"]
    monkeypatch.setattr(C, "EXAM_EXCLUDE_RE", None)
    assert len(parse_exam_options(html)) == 2


def test_excluded_exam_code(monkeypatch):
    # 兩場的名稱都被網站截斷成一樣，只能靠考試代碼分
    monkeypatch.setattr(C, "EXAM_TITLE_RE", re.compile("測試師"))
    monkeypatch.setattr(C, "EXAM_EXCLUDE_CODES", ["106111"])
    html = ('<select id="x_ddlExamCode"><option value="106111">106年第二次測試師考試...</option>'
            '<option value="106110">106年第二次測試師考試...</option></select>')
    assert [e["exam_code"] for e in parse_exam_options(html)] == ["106110"]


def test_subject_match_prefers_longest(monkeypatch):
    # 一科的名稱是另一科的開頭：不能因為排在前面就先對到
    monkeypatch.setattr(C, "SUBJECTS", [{"code": "SHORT", "match": "社會工作"}, {"code": "LONG", "match": "社會工作直接服務"}])
    assert C.subject_code_for("社會工作") == "SHORT"
    assert C.subject_code_for("社會工作直接服務") == "LONG"
    assert C.subject_code_for("國文（作文）") is None


def test_discontinued_subject(monkeypatch):
    from pipeline.validate import missing_papers
    subjects = [{"code": "A"}, {"code": "OLD", "until": "114-2"}]
    monkeypatch.setattr(C, "SUBJECTS", subjects)
    monkeypatch.setattr(C, "SUBJECT_BY_CODE", {s["code"]: s for s in subjects})
    monkeypatch.setattr(C, "EXPECTED_ROUNDS", ["114-2", "115-1"])
    papers = {("114-2", "A"), ("114-2", "OLD"), ("115-1", "A")}
    assert missing_papers(papers) == []
    assert len(missing_papers(papers - {("114-2", "OLD")})) == 1      # 停考前缺卷照樣要報
    assert len(missing_papers(papers | {("115-1", "OLD")})) == 1      # 停考後不該有


def test_essay_points_override(monkeypatch):
    """申論配分中途改制（50 → 40）：依回合套用，前後都不能互相放行。"""
    from pipeline.validate import check_essays
    monkeypatch.setitem(C.CLASS, "paper", {"questions": 40, "minutes": 120, "overrides": [{"from": "115-1", "essay_points": 40}]})
    def errors(year, points):
        essays = [{"id": f"E{i}", "number": i, "stem": "題目", "points": p, "review_flags": []} for i, p in enumerate(points, 1)]
        return check_essays({"id": "x", "roc_year": year, "round": 1, "subject_code": "NEURO"}, essays, {})[1]
    assert errors(114, [25, 25]) == [] and errors(115, [20, 20]) == []
    assert errors(114, [20, 20]) and errors(115, [25, 25])


def test_explain_limits_override():
    base = {"why_correct": 120, "why_correct_multi": 160, "why_others": 40, "takeaway": 50}
    assert C.EXPLAIN_LIMITS == C.explain_limits({}) == base and not C.EXPLAIN_LONG
    limits = C.explain_limits({"explain_limits": {"why_correct": 200}})
    assert limits == {**base, "why_correct": 200}
    q = {"accepted_answers": ["A"], "is_voided": False}
    e = {"why_correct": "字" * 200, "why_others": {k: "不對" for k in "BCD"}, "takeaway": "記得"}
    assert X.format_problems(q, e) == ["why_correct 200 字 > 144"]
    assert X.format_problems(q, e, limits) == []
