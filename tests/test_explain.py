"""AI 詳解（pipeline.explain）的離線測試：API 一律 mock，不需要網路與 API key。"""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from types import SimpleNamespace

import pytest

from pipeline import config as C
from pipeline import explain as X
from tests.test_pipeline import _neuro_data, _setup_dirs


def _q(qid: str, accepted=("C",), voided=False, **kw) -> dict:
    *_, n = qid.split("-")
    q = {"id": qid, "number": int(n), "stem": f"題幹 {qid}", "options": {k: f"選項{k}" for k in "ABCD"},
         "official_answer": (accepted[0] if accepted else "A"), "accepted_answers": list(accepted), "is_voided": voided,
         "correction_note": None, "has_figure": False, "figure": None, "figure_kind": None,
         "group_id": None, "group_pos": None, "topic": "NEURO-STROKE"}
    q.update(kw)
    return q


def _write_paper(tmp_path, exam_dir: str, subject: str, qs: list[dict]) -> None:
    d = tmp_path / "json" / exam_dir
    d.mkdir(parents=True, exist_ok=True)
    y, r = exam_dir.split("-")
    (d / f"{subject}.json").write_text(json.dumps({"exam": {"id": f"{exam_dir}-{subject}", "roc_year": int(y), "round": int(r),
                                                            "subject_code": subject}, "questions": qs}, ensure_ascii=False), "utf-8")


def _entry(q: dict, status="pass", source="llm", stale=False, **kw) -> dict:
    wo = {k: f"{k} 不對" for k in "ABCD" if k not in q["accepted_answers"]}
    e = {"id": q["id"], "status": status, "source": source, "model": "m", "generated_at": "2026-11-03T00:00:00+00:00",
         "answers_hash": "000000000000" if stale else X.answers_hash(q),
         "why_correct": "因為如此。", "why_others": wo, "takeaway": "記得這個。", "review": {}}
    e.update(kw)
    return e


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "JSON_DIR", tmp_path / "json")
    monkeypatch.setattr(C, "EXPLANATION_DIR", tmp_path / "explanations")
    monkeypatch.setattr(C, "DATA_DIR", tmp_path)
    monkeypatch.setattr(C, "FIGURE_DIR", tmp_path / "figures")
    monkeypatch.setattr(C, "EXPLAIN_POLL_SEC", 0)
    return tmp_path


def test_answers_hash_changes_with_correction():
    q = _q("114-2-NEURO-001", accepted=("C",))
    h = X.answers_hash(q)
    assert len(h) == 12 and h == X.answers_hash(dict(q, accepted_answers=["C"]))
    assert h != X.answers_hash(dict(q, accepted_answers=["A", "C"]))
    assert X.answers_hash(dict(q, accepted_answers=["C", "A"])) == X.answers_hash(dict(q, accepted_answers=["A", "C"]))
    assert h != X.answers_hash(dict(q, accepted_answers=[], is_voided=True))


def test_text_len_counts_english_word_as_one():
    assert X.text_len("小洞中風（lacunar stroke）") == 4 + 2 + 2
    assert X.text_len("FEV1 下降 30%") == 1 + 2 + 2
    assert X.text_len("") == 0


def test_select_todo(dirs):
    qs = [_q(f"114-2-NEURO-{i:03d}") for i in range(1, 8)]
    _write_paper(dirs, "114-2", "NEURO", qs)
    _write_paper(dirs, "104-2", "NEURO", [_q("104-2-NEURO-001")])   # EXPLAIN_MIN_YEAR（105）以前不做
    X.save_explanations("114-2", "NEURO", {
        qs[0]["id"]: _entry(qs[0]),                                   # 通過、hash 一致 → 跳過
        qs[1]["id"]: _entry(qs[1], stale=True),                       # 答案被更正 → 重跑
        qs[2]["id"]: _entry(qs[2], source="human", stale=True),       # 人工寫的 → 永遠跳過
        qs[4]["id"]: _entry(qs[4], status="pending"),                 # 還沒審完 → 重跑
        qs[5]["id"]: _entry(qs[5], status="rejected"),                # 不通過、hash 一致 → 不加 --force 不重跑
    })
    ids = lambda todo: [q["id"][-3:] for _, _, q in todo]
    assert ids(X.select_todo()) == ["002", "004", "005", "007"]
    assert ids(X.select_todo(force=True)) == ["001", "002", "004", "005", "006", "007"]
    assert ids(X.select_todo(limit=2)) == ["002", "004"]
    assert ids(X.select_todo(only="104-2/NEURO")) == []
    assert ids(X.select_todo(only="114-2/NEURO", limit=1)) == ["002"]
    assert ids(X.select_todo(years=[113, 114])) == ["002", "004", "005", "007"]
    assert ids(X.select_todo(years=[113])) == []
    assert ids(X.select_todo(years=[109, 114], limit=1)) == ["002"]   # 109 低於門檻，給了也不做


def test_select_format_rejects_after_rule_change(dirs):
    qs = [_q(f"114-2-NEURO-{i:03d}") for i in range(1, 4)]
    _write_paper(dirs, "114-2", "NEURO", qs)
    fmt = lambda q, n, fails: _entry(q, status="rejected", review={"fails": fails},
                                      why_others={"A": "字" * n, "B": "b", "D": "d"})
    X.save_explanations("114-2", "NEURO", {
        qs[0]["id"]: fmt(qs[0], 46, ["format"]),                      # 現在規則下合格、沒審過 → 重跑
        qs[1]["id"]: fmt(qs[1], 60, ["format"]),                      # 還是超過 → 不重跑
        qs[2]["id"]: fmt(qs[2], 46, ["format", "blind_mismatch"]),    # 盲解也錯 → 不重跑
    })
    assert [q["id"][-3:] for _, _, q in X.select_todo()] == ["001"]


def test_judge():
    q = _q("114-2-NEURO-001", accepted=("C",))
    w = {"why_correct": "因為。", "why_others": {"A": "a", "B": "b", "D": "d"}, "takeaway": "記。"}
    ok = {"verdict": "pass", "reason": "ok"}
    assert X.judge(q, w, {"answer": ["C"], "confidence": 0.9}, ok) == ("pass", [])
    assert X.judge(q, w, {"answer": ["B"], "confidence": 0.9}, ok) == ("rejected", ["blind_mismatch"])
    # 盲解多選：要整組都在承認答案裡
    assert X.judge(q, w, {"answer": ["B", "C"], "confidence": 0.5}, ok)[0] == "rejected"
    multi = _q("114-2-NEURO-053", accepted=("A", "B"))
    wm = {"why_correct": "A 與 B 都成立。", "why_others": {"C": "c", "D": "d"}, "takeaway": "記。"}
    assert X.judge(multi, wm, {"answer": ["A"], "confidence": 0.6}, ok) == ("pass", [])
    assert X.judge(multi, wm, {"answer": ["A", "B"], "confidence": 0.6}, ok) == ("pass", [])
    # 送分題不比答案
    voided = _q("114-2-NEURO-043", accepted=(), voided=True)
    wv = {"why_correct": "考選部公告一律給分。題意不清。", "why_others": {}, "takeaway": "記。"}
    assert X.judge(voided, wv, {"answer": ["A"], "confidence": 0.3}, ok) == ("pass", [])
    # verdict 不是 pass
    assert X.judge(q, w, {"answer": ["C"], "confidence": 0.9}, {"verdict": "reasoning_error", "reason": "x"}) == \
        ("rejected", ["reasoning_error"])
    assert X.judge(q, w, {"answer": ["A"], "confidence": 0.9}, {"verdict": "answer_disputed", "reason": "x"}) == \
        ("rejected", ["blind_mismatch", "answer_disputed"])
    # 格式不合格：不送比對、直接不通過
    bad = dict(w, why_others={"A": "a", "B": "b"})
    assert X.judge(q, bad, {"answer": ["C"], "confidence": 0.9}, None) == ("rejected", ["format"])
    # 結果不齊 → pending
    assert X.judge(q, w, None, None) == ("pending", ["missing"])
    assert X.judge(q, w, {"answer": ["C"], "confidence": 0.9}, None) == ("pending", ["missing"])


def test_format_problems():
    q = _q("114-2-NEURO-001", accepted=("C",))
    good = {"why_correct": "因為。", "why_others": {"A": "a", "B": "b", "D": "d"}, "takeaway": "記。"}
    assert X.format_problems(q, good) == []
    assert any("缺選項 D" in p for p in X.format_problems(q, dict(good, why_others={"A": "a", "B": "b"})))
    assert any("正解選項 C" in p for p in X.format_problems(q, dict(good, why_others={**good["why_others"], "C": "c"})))
    assert any("不存在的選項 E" in p for p in X.format_problems(q, dict(good, why_others={**good["why_others"], "E": "e"})))
    # 字數容許超過上限 20%：120 → 144、40 → 48、50 → 60
    assert X.format_problems(q, dict(good, why_correct="字" * 144)) == []
    assert any("why_correct 145 字 > 144" in p for p in X.format_problems(q, dict(good, why_correct="字" * 145)))
    assert any("takeaway" in p for p in X.format_problems(q, dict(good, takeaway="")))
    assert X.format_problems(q, dict(good, takeaway="字" * 60)) == []
    assert any("takeaway" in p for p in X.format_problems(q, dict(good, takeaway="字" * 61)))
    assert X.format_problems(q, dict(good, why_others={**good["why_others"], "A": "字" * 48})) == []
    assert any("why_others A" in p for p in X.format_problems(q, dict(good, why_others={**good["why_others"], "A": "字" * 49})))
    # 多正解：why_correct 上限 160（容許到 192）
    multi = _q("114-2-NEURO-053", accepted=("A", "B"))
    gm = {"why_correct": "字" * 192, "why_others": {"C": "c", "D": "d"}, "takeaway": "記。"}
    assert X.format_problems(multi, gm) == []
    assert any("why_correct 193 字 > 192" in p for p in X.format_problems(multi, dict(gm, why_correct="字" * 193)))
    # 人工詳解的字數只是建議值，其他檢查照舊；label = ai（只改錯字）照 AI 的上限
    long = dict(why_correct="字" * 500, takeaway="字" * 200, why_others={k: "字" * 200 for k in "ABD"}, source="human")
    assert X.format_problems(q, long) == X.format_problems(q, dict(long, label="human")) == []
    assert len(X.format_problems(q, dict(long, label="ai"))) == len(X.format_problems(q, dict(long, source="llm"))) == 5
    assert X.format_problems(q, dict(long, takeaway=" ")) == ["takeaway 空白"]
    voided = _q("114-2-NEURO-043", accepted=(), voided=True)
    assert X.format_problems(voided, dict(good, why_others={})) == []


def test_parse_tool_output():
    w, err = X.parse_tool_output("writer", {"why_correct": " 因為 ", "takeaway": "記",
                                            "why_others": [{"option": "a", "reason": "不對"}, {"option": "B", "reason": "也不對"}]})
    assert err is None and w == {"why_correct": "因為", "why_others": {"A": "不對", "B": "也不對"}, "takeaway": "記"}
    assert X.parse_tool_output("writer", {"why_correct": "x", "takeaway": "y",
                                          "why_others": [{"option": "A", "reason": "1"}, {"option": "A", "reason": "2"}]})[1]
    assert X.parse_tool_output("blind", {"answer": ["C", "A", "C"], "confidence": 1.7})[0] == {"answer": ["A", "C"], "confidence": 1.0}
    assert X.parse_tool_output("blind", {"answer": [], "confidence": 0.5})[1]
    assert X.parse_tool_output("check", {"verdict": "maybe", "reason": "?"})[1]
    # 模型偶爾輸出 HTML 跳脫字元
    assert X.parse_tool_output("check", {"verdict": "pass", "reason": "Kleim &amp; Jones"})[0]["reason"] == "Kleim & Jones"


def test_prompts_group_figure_and_option_images(dirs):
    (dirs / "figures").mkdir()
    (dirs / "figures" / "114-2-NEURO-002.webp").write_bytes(b"RIFF....WEBP")
    first = _q("114-2-NEURO-001", group_id="114-2-NEURO-001", group_pos=1, stem="個案資料……請依序回答下列2題。第一問？")
    second = _q("114-2-NEURO-002", group_id="114-2-NEURO-001", group_pos=2, stem="承上，第二問？",
                figure="figures/114-2-NEURO-002.webp", options={k: "" for k in "ABCD"})
    _write_paper(dirs, "114-2", "NEURO", [first, second])
    idx = X.QuestionIndex()
    prev = idx.group_prev(idx.by_id[second["id"]])
    assert [x["id"] for x in prev] == [first["id"]]
    text = X.writer_prompt(second, prev, "腦中風")
    assert "個案資料" in text and "題組的第 2 題" in text and "由上而下依序是 A、B、C、D" in text
    assert "承認答案：C" in text and "主題：腦中風" in text
    blind = X.blind_prompt(second, prev)
    assert "承認答案" not in blind and "答案" not in blind.replace("你的答案", "")
    params = X.request_params("blind", second, blind, prev)
    content = params["messages"][0]["content"]
    assert [c["type"] for c in content] == ["text", "image", "text"] and content[0]["text"] == "（本題附圖）"
    assert content[1]["source"]["media_type"] == "image/webp"
    assert params["tool_choice"] == {"type": "auto"}               # Opus 5.5 不接受強制 tool_choice
    assert params["tools"][0]["strict"] is True and params["model"] == C.EXPLAIN_MODEL
    # 更正過與送分的答案說明
    corrected = _q("114-2-NEURO-053", accepted=("A", "B"), official_answer="B", correction_note="第53題答Ａ或Ｂ者均給分")
    assert "承認答案：A、B（以上都給分）；原公布答案 B" in X.answer_text(corrected)
    assert "一律給分" in X.answer_text(_q("114-2-NEURO-043", accepted=(), voided=True, official_answer="C"))


# ---------------------------------------------------------------- 假的 Batch API

class FakeBatches:
    """模擬 client.messages.batches：create 存請求、retrieve 立刻 ended、results 依 responder 產生結果（順序打亂）。"""

    def __init__(self, responder):
        self.responder = responder
        self.batches: dict[str, list[dict]] = {}
        self.created = 0

    def create(self, requests):
        self.created += 1
        bid = f"msgbatch_{self.created}"
        self.batches[bid] = requests
        return SimpleNamespace(id=bid, processing_status="in_progress")

    def retrieve(self, bid):
        n = len(self.batches[bid])
        return SimpleNamespace(processing_status="ended",
                               request_counts=SimpleNamespace(succeeded=n, errored=0, canceled=0, expired=0, processing=0))

    def results(self, bid):
        for req in reversed(self.batches[bid]):
            role, qid = req["custom_id"].split("_", 1)
            out = self.responder(role, qid, req["params"])
            if out is None:
                yield SimpleNamespace(custom_id=req["custom_id"],
                                      result=SimpleNamespace(type="errored", error=SimpleNamespace(type="api_error")))
                continue
            tool = req["params"]["tools"][0]["name"]
            msg = SimpleNamespace(model="claude-opus-5-5", stop_reason="tool_use",
                                  usage=SimpleNamespace(input_tokens=100, output_tokens=50,
                                                        cache_creation_input_tokens=0, cache_read_input_tokens=0),
                                  content=[SimpleNamespace(type="thinking"),
                                           SimpleNamespace(type="tool_use", name=tool, input=out)])
            yield SimpleNamespace(custom_id=req["custom_id"], result=SimpleNamespace(type="succeeded", message=msg))


def _fake_client(responder):
    return SimpleNamespace(messages=SimpleNamespace(batches=FakeBatches(responder)))


def _responder(blind_answers: dict[str, list[str]], verdicts: dict[str, str], bad_format: set[str] = frozenset()):
    def respond(role, qid, params):
        if role == "writer":
            others = [{"option": k, "reason": f"{k} 不對"} for k in "ABD"]
            if qid in bad_format:
                others = others[:1]
            return {"why_correct": "因為如此。", "why_others": others, "takeaway": "記得。"}
        if role == "blind":
            return {"answer": blind_answers.get(qid, ["C"]), "confidence": 0.9}
        return {"verdict": verdicts.get(qid, "pass"), "reason": "理由。"}
    return respond


def test_run_end_to_end_with_fake_batches(dirs, capsys):
    qs = [_q(f"114-2-NEURO-{i:03d}") for i in range(1, 6)]
    _write_paper(dirs, "114-2", "NEURO", qs)
    client = _fake_client(_responder({"114-2-NEURO-002": ["A"]}, {"114-2-NEURO-003": "reasoning_error",
                                                                     "114-2-NEURO-004": "answer_disputed"},
                                     bad_format={"114-2-NEURO-005"}))
    state = X.new_state(X.select_todo())
    X.save_state(state)
    X.run(client, state)
    entries = X.load_explanations("114-2", "NEURO")
    st = {k[-3:]: (e["status"], e["review"].get("fails")) for k, e in entries.items()}
    assert st == {"001": ("pass", None), "002": ("rejected", ["blind_mismatch"]), "003": ("rejected", ["reasoning_error"]),
                  "004": ("rejected", ["answer_disputed"]), "005": ("rejected", ["format"])}
    e1 = entries["114-2-NEURO-001"]
    assert e1["why_others"] == {"A": "A 不對", "B": "B 不對", "D": "D 不對"} and e1["answers_hash"] == X.answers_hash(qs[0])
    assert e1["review"] == {"blind_answer": ["C"], "blind_confidence": 0.9, "verdict": "pass", "reason": "理由。"}
    # 格式不合格的題不送比對：第二批只有 4 題
    assert len(client.messages.batches.batches["msgbatch_2"]) == 4
    out = capsys.readouterr().out
    assert "通過 1、不通過 4" in out and "reasoning_error 1、answer_disputed 1、盲解答錯 1、格式不符 1" in out
    assert not (X.state_dir() / "state.json").exists() and list(X.state_dir().glob("run-*.json"))
    # 再跑一次：通過的與 hash 一致的不通過都不再選
    assert X.select_todo() == []


def test_run_resumes_after_interruption(dirs):
    qs = [_q(f"114-2-NEURO-{i:03d}") for i in range(1, 3)]
    _write_paper(dirs, "114-2", "NEURO", qs)
    client = _fake_client(_responder({}, {}))
    state = X.new_state(X.select_todo())
    X.save_state(state)
    # 第一批送出後就斷掉
    bid = client.messages.batches.create(requests=X.build_requests("writer", state["ids"], X.QuestionIndex(), state)
                                         + X.build_requests("blind", state["ids"], X.QuestionIndex(), state)).id
    state["phase1_batch"] = bid
    X.save_state(state)
    # 續跑：不重送第一批
    X.run(client, X.load_state())
    assert client.messages.batches.created == 2
    assert {e["status"] for e in X.load_explanations("114-2", "NEURO").values()} == {"pass"}


def test_run_errored_requests_stay_pending(dirs):
    qs = [_q("114-2-NEURO-001"), _q("114-2-NEURO-002")]
    _write_paper(dirs, "114-2", "NEURO", qs)
    base = _responder({}, {})
    client = _fake_client(lambda role, qid, p: None if (role == "blind" and qid.endswith("002")) else base(role, qid, p))
    state = X.new_state(X.select_todo())
    X.save_state(state)
    X.run(client, state)
    entries = X.load_explanations("114-2", "NEURO")
    assert entries["114-2-NEURO-001"]["status"] == "pass"
    assert entries["114-2-NEURO-002"]["status"] == "pending"
    assert [q["id"] for _, _, q in X.select_todo()] == ["114-2-NEURO-002"]   # 下次會重跑


def test_human_entry_never_overwritten(dirs):
    q = _q("114-2-NEURO-001")
    _write_paper(dirs, "114-2", "NEURO", [q])
    X.save_explanations("114-2", "NEURO", {q["id"]: _entry(q, source="human", why_correct="人工寫的。")})
    assert X.select_todo(force=True) == []
    # 執行途中才被人工改寫：寫回時也不蓋掉
    state = X.new_state([("114-2", "NEURO", q)])
    state["results"] = {"writer": {q["id"]: {"why_correct": "llm", "why_others": {"A": "a", "B": "b", "D": "d"}, "takeaway": "t"}},
                        "blind": {q["id"]: {"answer": ["C"], "confidence": 1}}, "check": {q["id"]: {"verdict": "pass", "reason": ""}}}
    X.write_entries(state, X.QuestionIndex())
    assert X.load_explanations("114-2", "NEURO")[q["id"]]["why_correct"] == "人工寫的。"


def test_dry_run_prints_three_prompts(dirs, capsys):
    _write_paper(dirs, "114-2", "NEURO", [_q("114-2-NEURO-001")])
    X.main(["--only", "114-2/NEURO", "--dry-run"])
    out = capsys.readouterr().out
    assert "會送出 1 題" in out
    assert out.count("[system]") == 3 and "write_explanation" in out and "submit_answer" in out and "submit_review" in out


# ---------------------------------------------------------------- validate／build

def _with_explanations(tmp_path, monkeypatch, mutate):
    data = _neuro_data()
    qs = data["questions"]
    entries = mutate(qs)
    dist_dir, review_dir = _setup_dirs(tmp_path, monkeypatch, data)
    X.save_explanations("108-1", "NEURO", entries)
    return qs, dist_dir, review_dir


def test_validate_explanations(tmp_path, monkeypatch, capsys):
    from pipeline import validate as V

    def mutate(qs):
        return {
            qs[0]["id"]: _entry(qs[0]),                                                      # 合格
            qs[1]["id"]: _entry(qs[1], why_correct="字" * 200),                              # 字數超過
            qs[2]["id"]: _entry(qs[2], why_others={qs[2]["accepted_answers"][0]: "x"}),      # 含正解、缺選項
            qs[3]["id"]: _entry(qs[3], stale=True),                                          # 答案被更正
            qs[4]["id"]: _entry(qs[4], status="rejected", why_correct="字" * 200),          # 不通過的不檢查格式
            "108-1-NEURO-099": _entry(dict(qs[0], id="108-1-NEURO-099")),                    # 題目不存在
        }

    qs, _, review_dir = _with_explanations(tmp_path, monkeypatch, mutate)
    V.main([])
    out = capsys.readouterr().out
    assert f"{qs[1]['id']}: 詳解why_correct 200 字" in out
    assert f"{qs[2]['id']}: 詳解why_others 含正解選項" in out and "缺選項" in out
    assert "108-1-NEURO-099: 詳解對應的題目不存在" in out
    assert qs[0]["id"] + ":" not in out and qs[4]["id"] + ":" not in out
    rows = {r["id"]: r["reasons"] for r in csv.DictReader(io.StringIO((review_dir / "review_queue.csv").read_text("utf-8-sig")))}
    assert "explanation_stale" in rows[qs[3]["id"]]
    assert sum("explanation_stale" in r for r in rows.values()) == 1
    with pytest.raises(SystemExit):
        V.main(["--strict"])


def test_build_only_pass_explanations(tmp_path, monkeypatch):
    from pipeline import build as B

    def mutate(qs):
        return {
            qs[0]["id"]: _entry(qs[0]),
            qs[1]["id"]: _entry(qs[1], status="rejected"),
            qs[2]["id"]: _entry(qs[2], status="pending"),
            qs[3]["id"]: _entry(qs[3], stale=True),            # 答案被更正 → 不收錄
            qs[4]["id"]: _entry(qs[4], source="human"),
        }

    qs, dist_dir, _ = _with_explanations(tmp_path, monkeypatch, mutate)
    B.build("2026.11.03-1", None)
    con = sqlite3.connect(str(dist_dir / "questions.sqlite"))
    rows = con.execute("SELECT question_id, why_others, takeaway FROM explanations ORDER BY question_id").fetchall()
    assert [r[0] for r in rows] == [qs[0]["id"], qs[4]["id"]]
    assert json.loads(rows[0][1]) == {k: f"{k} 不對" for k in "ABCD" if k not in qs[0]["accepted_answers"]}
    assert con.execute("SELECT value FROM meta WHERE key='explanation_count'").fetchone()[0] == "2"
    assert con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "1"
    manifest = json.loads((dist_dir / "manifest.json").read_text("utf-8"))
    assert manifest["explanation_count"] == 2 and manifest["schema_version"] == 1

    from pipeline.release_notes import collect_stats, render
    stats = collect_stats(dist_dir / "questions.sqlite")
    assert stats["explanations"] == 2
    text = render(dict(manifest, bank_version="2026.11.03-1"), stats)
    assert "**AI 詳解**：2 題" in text
    assert "AI 詳解" not in render(dict(manifest, bank_version="x"), dict(stats, explanations=0))


def test_group_figure_on_earlier_question_is_passed_along(dirs):
    """題組的圖掛在第一題，「承上題」的題沒有自己的圖 → 三個角色都要看得到第一題的圖。"""
    (dirs / "figures").mkdir()
    (dirs / "figures" / "108-2-NEURO-079.webp").write_bytes(b"RIFF....WEBP")
    first = _q("108-2-NEURO-079", group_id="108-2-NEURO-079", group_pos=1, number=79,
               stem="下圖為 MRI……請回答下列 2 題。病灶在？", figure="figures/108-2-NEURO-079.webp", has_figure=True)
    second = _q("108-2-NEURO-080", group_id="108-2-NEURO-079", group_pos=2, number=80, stem="承上題，最可能出現？")
    _write_paper(dirs, "108-2", "NEURO", [first, second])
    idx = X.QuestionIndex()
    prev = idx.group_prev(idx.by_id[second["id"]])
    assert [(x["id"], label) for x, label in X.figure_sources(second, prev)] == [(first["id"], "同組第 79 題的附圖")]
    text = X.blind_prompt(second, prev)
    assert "（同組第 79 題的附圖如上）" in text and "本題附圖" not in text
    content = X.request_params("blind", second, text, prev)["messages"][0]["content"]
    assert [c["type"] for c in content] == ["text", "image", "text"] and content[0]["text"] == "（同組第 79 題的附圖）"
    # 本題自己也有圖（inherited 同一張）就不重複；不同張才兩張都給
    same = dict(second, figure="figures/108-2-NEURO-079.webp")
    assert [label for _, label in X.figure_sources(same, prev)] == ["本題附圖"]
    (dirs / "figures" / "108-2-NEURO-080.webp").write_bytes(b"RIFF....WEBP")
    own = dict(second, figure="figures/108-2-NEURO-080.webp")
    assert [label for _, label in X.figure_sources(own, prev)] == ["同組第 79 題的附圖", "本題附圖"]
    # --ids：只做指定的題、而且重做
    X.save_explanations("108-2", "NEURO", {second["id"]: _entry(second)})
    assert [q["id"] for _, _, q in X.select_todo(ids={second["id"]})] == [second["id"]]
    assert [q["id"] for _, _, q in X.select_todo()] == [first["id"]]


def _disputed(q):
    return _entry(q, why_correct="官方採計原答案。【爭議】適用範圍不同。〔來源：測試規範第 2 條〕",
                  references=[dict(title="測試規範", url="https://example.org/rule#2",
                                   locator="第 2 條", note="說明適用範圍。")])


@pytest.mark.parametrize("refs", [None, [], {}, [None], ["網址"]])
def test_dispute_needs_references(refs):
    q = _q("114-2-NEURO-001")
    e = _disputed(q)
    e["references"] = refs
    assert X.judge(q, e, {"answer": ["C"]}, {"verdict": "pass"}) == ("rejected", ["format"])


@pytest.mark.parametrize("field", ["title", "url", "locator", "note"])
def test_every_source_requires_all_fields(field):
    q = _q("114-2-NEURO-001")
    e = _disputed(q)
    e["references"].append({**e["references"][0], field: "  "})
    assert any(f"references[1].{field}" in p for p in X.format_problems(q, e))


@pytest.mark.parametrize("url", ["javascript:alert(1)", "https://", "http://[", "https://a:bad", "https://a b"])
def test_dispute_url(url):
    e = _disputed(_q("114-2-NEURO-001"))
    e["references"][0]["url"] = url
    assert X.reference_problems(e)


def test_inline_source_and_verdict():
    q = _q("114-2-NEURO-001")
    e = _disputed(q)
    assert not X.format_problems(q, e)
    assert X.judge(q, e, {"answer": ["C"]}, {"verdict": "answer_disputed"}) == ("rejected", ["answer_disputed"])
    for text in ["官方採計 C。【爭議】有疑義", "採計 C。【爭議】理由。〔來源： 〕", "〔來源：規範〕【爭議】理由"]:
        assert X.reference_problems(dict(e, why_correct=text))
    assert X.reference_problems(_entry(q, takeaway="【爭議】待查"))
    assert X.reference_problems(_entry(q, why_others={"A": "【爭議】"}))
    assert not X.reference_problems(_entry(q, takeaway="爭議點已說明。"))


def test_dispute_strict_and_build_block_missing_source(tmp_path, monkeypatch):
    from pipeline import build, validate

    def mutate(qs):
        e = _disputed(qs[0])
        del e["references"]
        return {e["id"]: dict(e, source="human")}

    qs, dist, _ = _with_explanations(tmp_path, monkeypatch, mutate)
    with pytest.raises(SystemExit):
        validate.main(["--strict"])
    dist.mkdir(exist_ok=True)
    db = dist / "questions.sqlite"
    db.write_bytes(b"previous")
    with pytest.raises(ValueError, match="references"):
        build.build("test", None)
    assert db.read_bytes() == b"previous"
    e = _disputed(qs[0])
    X.save_explanations("108-1", "NEURO", {e["id"]: e})
    build.build("test", None)
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT why_correct FROM explanations").fetchone()[0] == e["why_correct"]


def test_display_flags():
    rej = lambda fails, human=None: {"status": "rejected", "review": {"fails": fails, **({"human": {"decision": human}} if human else {})}}
    assert X.display_flags({"status": "pass", "review": {}}) is None
    assert X.display_flags({"status": "pending", "review": {"fails": ["missing"]}}) is None
    assert X.display_flags(rej(["blind_mismatch"])) == "blind_mismatch"
    assert X.display_flags(rej(["blind_mismatch", "answer_disputed"])) == "answer_disputed,blind_mismatch"
    assert X.display_flags(rej(["answer_disputed"])) == "answer_disputed"
    assert X.display_flags(rej(["blind_mismatch", "reasoning_error"])) is None   # 推理有錯不出
    assert X.display_flags(rej(["blind_mismatch", "format"])) is None
    assert X.display_flags(rej(["blind_mismatch"], human="exclude")) is None      # 人工暫不收錄
    assert X.display_flags(rej(["blind_mismatch"], human="rewrite")) is None      # 人工退回改寫
    assert X.display_flags(rej(["blind_mismatch"], human="dispute")) == "blind_mismatch"
    assert X.display_flags(rej([])) is None                                        # 沒有原因的不猜


def test_build_flagged_explanations(tmp_path, monkeypatch):
    from pipeline import build as B
    flag = lambda *f: {"fails": list(f)}

    def mutate(qs):
        return {
            qs[0]["id"]: _entry(qs[0]),
            qs[1]["id"]: _entry(qs[1], status="rejected", review=flag("blind_mismatch")),
            qs[2]["id"]: _entry(qs[2], status="rejected", review=flag("answer_disputed", "blind_mismatch")),
            qs[3]["id"]: _entry(qs[3], status="rejected", review=flag("reasoning_error")),
            qs[4]["id"]: _entry(qs[4], status="rejected", stale=True, review=flag("blind_mismatch")),  # 答案被更正 → 不收錄
        }

    qs, dist_dir, _ = _with_explanations(tmp_path, monkeypatch, mutate)
    B.build("2026.12.21-1", None)
    con = sqlite3.connect(str(dist_dir / "questions.sqlite"))
    assert [r[0] for r in con.execute("SELECT question_id FROM explanations")] == [qs[0]["id"]]
    rows = con.execute("SELECT question_id, flags, why_others FROM explanations_flagged ORDER BY question_id").fetchall()
    assert [(r[0], r[1]) for r in rows] == [(qs[1]["id"], "blind_mismatch"), (qs[2]["id"], "answer_disputed,blind_mismatch")]
    assert json.loads(rows[0][2]) == {k: f"{k} 不對" for k in "ABCD" if k not in qs[1]["accepted_answers"]}
    manifest = json.loads((dist_dir / "manifest.json").read_text("utf-8"))
    assert manifest["explanation_count"] == 1 and "flagged_explanation_count" not in manifest   # manifest 欄位不變
    assert con.execute("SELECT value FROM meta WHERE key='flagged_explanation_count'").fetchone()[0] == "2"


# ---------------------------------------------------------------- 人工詳解與 App 顯示的參考資料（explanation_extras）

REF = {"title": "指引", "url": "https://example.com/a", "locator": "第 2 節", "note": "支持正解"}


def test_build_extras(tmp_path, monkeypatch):
    from pipeline import build as B

    def mutate(qs):
        e = [_entry(q) for q in qs[:6]]
        e[1].update(source="human")                                        # 舊資料沒有 label
        e[2].update(source="human", label="ai")
        e[3].update(references=[REF], show_references=True)
        e[4].update(references=[REF])                                      # 沒開
        e[5].update(source="human", label="human", status="rejected", review={"fails": ["blind_mismatch"]})
        return {x["id"]: x for x in e}

    qs, dist, _ = _with_explanations(tmp_path, monkeypatch, mutate)
    B.build("2026.12.26-1", None)
    rows = dict((r[0], r[1:]) for r in sqlite3.connect(dist / "questions.sqlite").execute(
        "SELECT question_id, is_human, refs FROM explanation_extras"))
    assert rows == {qs[1]["id"]: (1, None), qs[3]["id"]: (0, json.dumps([REF], ensure_ascii=False)), qs[5]["id"]: (1, None)}


def test_explanation_row_skips_what_app_cannot_see():
    from pipeline.build import explanation_row
    q = _q("114-2-NEURO-001")
    human = dict(source="human", references=[REF], show_references=True)
    assert explanation_row(None, _entry(q, **human)) is None
    assert explanation_row(q, _entry(q, stale=True, **human)) is None
    assert explanation_row(q, _entry(q, status="rejected", review={"fails": ["format"]}, **human)) is None
    got = explanation_row(q, _entry(q, references=[dict(REF, checked="x")], show_references=True))
    assert got["table"] == "explanations" and got["row"][0] == q["id"]
    assert got["extra"] == (q["id"], 0, json.dumps([REF], ensure_ascii=False))   # 只留固定四欄


BAD_SHOWN = [dict(references=[{**REF, "url": "javascript:alert(1)"}], show_references=True),
             dict(references=[{**REF, "locator": ""}], show_references=True),
             dict(references=[{**REF, "note": 5}], show_references=True),
             dict(show_references=True), dict(references=[], show_references=True)]


@pytest.mark.parametrize("bad", BAD_SHOWN)
@pytest.mark.parametrize("flagged", [False, True])
def test_shown_references_must_be_complete(tmp_path, monkeypatch, bad, flagged):
    from pipeline import build as B
    from pipeline import validate as V
    state = dict(status="rejected", review={"fails": ["blind_mismatch"]}) if flagged else {}
    qs, _, _ = _with_explanations(tmp_path, monkeypatch, lambda qs: {qs[0]["id"]: _entry(qs[0], **state, **bad)})
    with pytest.raises(ValueError, match="references"):
        B.build("2026.12.26-1", None)
    assert any("references" in p for p in V.check_explanation(qs[0], _entry(qs[0], **state, **bad))[1])


@pytest.mark.parametrize("ref", [{**REF, "note": ""}, {**REF, "note": None}, {k: v for k, v in REF.items() if k != "note"}])
def test_note_is_optional_except_disputes(ref):
    """說明選填，題庫裡一律存空字串；【爭議】題每筆都要寫支持哪個論點。"""
    from pipeline import validate as V
    from pipeline.build import explanation_row
    q = _q("114-2-NEURO-001")
    e = _entry(q, references=[ref], show_references=True)
    assert V.check_explanation(q, e)[1] == []
    assert json.loads(explanation_row(q, e)["extra"][2]) == [{**REF, "note": ""}]
    assert X.reference_problems({**_disputed(q), "references": [ref]}) == ["references[0].note 須為非空文字"]


@pytest.mark.parametrize("bad", [dict(label="robot"), dict(show_references="yes")])
def test_new_fields_have_fixed_values(bad):
    from pipeline import validate as V
    q = _q("114-2-NEURO-001")
    assert V.check_explanation(q, _entry(q, **bad))[1]
    assert V.check_explanation(q, _entry(q, label="human", show_references=False))[1] == []
