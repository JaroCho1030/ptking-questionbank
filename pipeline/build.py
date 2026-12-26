"""把 data/json + taxonomy 打包成 SQLite 題庫、manifest.json 與對戰題目池。

用法：
    python -m pipeline.build --version 2026.10.16-1 \
        --release-base-url https://github.com/<owner>/ptking-questionbank/releases/download/v2026.10.16-1
產出：
    dist/questions.sqlite   App 內建與遠端更新都用這個檔（含附圖 BLOB）
    dist/manifest.json      App 啟動時先抓這個檔比版本號
    dist/battle_pool.json   對戰出題與判分用的題目 ID、承認答案
    dist/question_catalog.json   全部題目 ID 與選項數

版本號規則：YYYY.MM.DD-N（同一天第 N 次），App 端用字串比較（新版 > 舊版）即可，所以要補零。
schema_version 只在資料表結構不相容時才 +1，App 用它決定能不能吃這份題庫。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path


from . import config as C
from .explain import (answers_hash, display_flags, extras_problems, is_human, iter_explanation_files, reference_problems,
                      shown_references)
from .key_points import essay_ids, load_key_points

SCHEMA_VERSION = 1
BATTLE_MAX_CHARS = 150

SCHEMA_SQL = """
PRAGMA journal_mode = DELETE;
PRAGMA page_size = 4096;

CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE subjects (
    code       TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    full_name  TEXT NOT NULL,
    short_name TEXT NOT NULL,
    sort_order INTEGER NOT NULL,
    min_score  INTEGER,                  -- 單科及格門檻：未滿此分整場不及格；NULL＝只看平均與零分
    paper_questions INTEGER NOT NULL,    -- 目前每卷題數（隨機組卷用；舊卷以 exams.question_count 為準）
    paper_minutes   INTEGER NOT NULL     -- 目前每卷考試時間（分鐘）
);

-- 類科與及格方式（一份題庫一個類科，只有一列）
CREATE TABLE exam_rules (
    class_code TEXT PRIMARY KEY,         -- PT
    class_name TEXT NOT NULL,            -- 物理治療師
    pass_score INTEGER NOT NULL,         -- 各科平均滿此分及格
    zero_fails INTEGER NOT NULL          -- 1＝任一科 0 分不及格
);

CREATE TABLE topics (
    code         TEXT PRIMARY KEY,
    subject_code TEXT NOT NULL REFERENCES subjects(code),
    name         TEXT NOT NULL,
    grp          TEXT,
    sort_order   INTEGER NOT NULL
);

CREATE TABLE exams (
    id             TEXT PRIMARY KEY,   -- 108-1-NEURO
    roc_year       INTEGER NOT NULL,
    round          INTEGER NOT NULL,
    subject_code   TEXT NOT NULL REFERENCES subjects(code),
    paper_code     TEXT,
    question_count INTEGER NOT NULL,
    source_q       TEXT,
    source_s       TEXT,
    source_m       TEXT,
    duration_minutes INTEGER NOT NULL    -- 這份試卷的考試時間（分鐘）
);

CREATE TABLE questions (
    id               TEXT PRIMARY KEY,   -- 108-1-NEURO-023
    exam_id          TEXT NOT NULL REFERENCES exams(id),
    subject_code     TEXT NOT NULL REFERENCES subjects(code),
    topic_code       TEXT REFERENCES topics(code),
    number           INTEGER NOT NULL,
    stem             TEXT NOT NULL,
    option_a         TEXT NOT NULL,
    option_b         TEXT NOT NULL,
    option_c         TEXT NOT NULL,
    option_d         TEXT NOT NULL,
    accepted_answers TEXT NOT NULL,      -- "D" 或 "A,C"；送分題為 ""
    official_answer  TEXT,
    is_voided        INTEGER NOT NULL DEFAULT 0,
    correction_note  TEXT,
    has_figure       INTEGER NOT NULL DEFAULT 0,
    group_id         TEXT,               -- 題組第一題的 id；非題組為 NULL
    group_pos        INTEGER,            -- 組內順序 1..n
    tags             TEXT NOT NULL DEFAULT '[]'   -- JSON array
);
CREATE INDEX idx_questions_exam    ON questions(exam_id, number);
CREATE INDEX idx_questions_subject ON questions(subject_code);
CREATE INDEX idx_questions_topic   ON questions(topic_code);
CREATE INDEX idx_questions_group   ON questions(group_id, group_pos);

-- 每題的全部主題：rank 0 = 主要主題（同 questions.topic_code），1–2 = 次要主題（可跨科，見 docs/PIPELINE.md）
CREATE TABLE question_topics (
    question_id TEXT NOT NULL REFERENCES questions(id),
    topic_code  TEXT NOT NULL REFERENCES topics(code),
    rank        INTEGER NOT NULL,
    PRIMARY KEY (question_id, topic_code)
);
CREATE INDEX idx_question_topics_topic ON question_topics(topic_code);

CREATE TABLE figures (
    question_id TEXT PRIMARY KEY REFERENCES questions(id),
    image       BLOB NOT NULL,   -- WebP
    kind        TEXT
);

-- AI 詳解：只放審稿通過（status = pass）且答案沒被更正過的題；App 以「有沒有這筆」決定有沒有詳解鈕（docs/PIPELINE.md「詳解生成」）
CREATE TABLE explanations (
    question_id  TEXT PRIMARY KEY REFERENCES questions(id),
    why_correct  TEXT NOT NULL,
    why_others   TEXT NOT NULL,      -- JSON 物件 {"A": "…"}，只含非正解選項；送分題可為 {}
    takeaway     TEXT NOT NULL,
    model        TEXT,
    generated_at TEXT
);

-- 帶標示的詳解（盲解不符、答案有疑義；ARCHITECTURE 11）：另開一張表，舊 App 不讀就不會當正常詳解顯示
CREATE TABLE explanations_flagged (
    question_id  TEXT PRIMARY KEY REFERENCES questions(id),
    why_correct  TEXT NOT NULL,
    why_others   TEXT NOT NULL,
    takeaway     TEXT NOT NULL,
    model        TEXT,
    generated_at TEXT,
    flags        TEXT NOT NULL       -- answer_disputed、blind_mismatch，逗號分隔
);

-- 人工詳解與參考資料：只放 App 看得到詳解、而且是人工詳解或開了參考資料的題；舊 App 不讀這張表
CREATE TABLE explanation_extras (
    question_id TEXT PRIMARY KEY REFERENCES questions(id),
    is_human    INTEGER NOT NULL,   -- 1＝人工詳解
    refs        TEXT                -- JSON 陣列 [{title,url,locator,note}]；沒開顯示就是 NULL
);

-- 全文搜尋：trigram 讓中文子字串搜尋不用斷詞；iOS 17 內建 SQLite 支援 FTS5 + trigram
CREATE VIRTUAL TABLE questions_fts USING fts5(
    id UNINDEXED, stem, option_a, option_b, option_c, option_d,
    tokenize = 'trigram'
);
"""


# 申論題（混合卷）：有收申論題的題庫才加這張表與欄位，其他題庫的結構不變
ESSAY_SQL = """
ALTER TABLE exams ADD COLUMN essay_points INTEGER NOT NULL DEFAULT 0;   -- 申論題配分；選擇題滿分＝100 減它
CREATE TABLE essay_questions (
    id           TEXT PRIMARY KEY,   -- 113-2-NEURO-E01
    exam_id      TEXT NOT NULL REFERENCES exams(id),
    subject_code TEXT NOT NULL REFERENCES subjects(code),
    number       INTEGER NOT NULL,
    stem         TEXT NOT NULL,      -- 含小題，段落以換行分開
    points       INTEGER NOT NULL,
    figure       BLOB,               -- WebP
    figure_kind  TEXT,
    key_points   TEXT                -- 參考要點；還沒整理是 NULL
);
CREATE INDEX idx_essay_questions_exam ON essay_questions(exam_id, number);

-- 申論題的主題，rank 同 question_topics；分開存，主題題數與正確率才不會算進申論題
CREATE TABLE essay_question_topics (
    question_id TEXT NOT NULL REFERENCES essay_questions(id),
    topic_code  TEXT NOT NULL REFERENCES topics(code),
    rank        INTEGER NOT NULL,
    PRIMARY KEY (question_id, topic_code)
);
CREATE INDEX idx_essay_question_topics_topic ON essay_question_topics(topic_code);
"""


def is_battle_eligible(question: dict) -> bool:
    """依題庫原始字元數篩選對戰題目，不修改題目或答案。"""
    if (question.get("group_id") is not None
            or question["is_voided"] or question["has_figure"]):
        return False
    return (len(question["stem"])
            + sum(len(question["options"][k]) for k in C.OPTION_LETTERS)
            <= BATTLE_MAX_CHARS)


def make_battle_pool(version: str, entries: Iterable[tuple[str, dict]]) -> dict:
    """科目取自所屬試卷，答案維持原順序，題目依 ID 排序。"""
    counts = {s["code"]: 0 for s in C.SUBJECTS}
    questions = []
    for subject_code, question in entries:
        if is_battle_eligible(question):
            counts[subject_code] += 1
            # chars：題幹＋四選項字元數（與篩選同口徑），伺服器用來估電腦對手的作答時間
            chars = (len(question["stem"])
                     + sum(len(question["options"][k]) for k in C.OPTION_LETTERS))
            questions.append({"id": question["id"],
                              "accepted_answers": list(question["accepted_answers"]),
                              "chars": chars})
    questions.sort(key=lambda q: q["id"])
    return {"bank_version": version, "max_chars": BATTLE_MAX_CHARS,
            "question_count": len(questions), "subject_counts": counts,
            "questions": questions}


def make_question_catalog(version: str, entries: Iterable[dict]) -> dict:
    """全部題目皆納入；選項鍵決定數量，空文字仍是有效選項。"""
    questions = []
    seen = set()
    for q in entries:
        qid = q["id"]
        if qid in seen:
            raise ValueError(f"重複題目 ID：{qid}")
        seen.add(qid)
        # SQLite 目前只有 A–D；不讓額外選項在建庫時被默默丟掉。
        if set(q["options"]) != set(C.OPTION_LETTERS):
            raise ValueError(f"{qid} 的選項必須是 A–D")
        questions.append({"id": qid, "option_count": len(q["options"])})
    questions.sort(key=lambda q: q["id"])
    return {"bank_version": version, "question_count": len(questions), "questions": questions}


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def explanation_row(q: dict | None, e: dict) -> dict | None:
    """一則詳解要寫進題庫的內容；App 看不到的（題目不存在、不通過、答案被更正）回 None。
    status = pass 進 explanations；不通過但可帶標示顯示的（display_flags）進 explanations_flagged。"""
    flags = display_flags(e)
    if q is None or (e.get("status") != "pass" and flags is None) or e.get("answers_hash") != answers_hash(q):
        return None
    qid = q["id"]
    row = (qid, e["why_correct"], json.dumps(e.get("why_others") or {}, ensure_ascii=False, sort_keys=True),
           e["takeaway"], e.get("model"), e.get("generated_at"))
    human, refs = is_human(e), shown_references(e)
    extra = (qid, int(human), json.dumps(refs, ensure_ascii=False) if refs else None) if human or refs else None
    if flags is None:
        return {"table": "explanations", "row": row, "extra": extra}
    return {"table": "explanations_flagged", "row": (*row, flags), "extra": extra}


def _insert_explanations(con: sqlite3.Connection, questions: dict[str, dict]) -> tuple[int, int, int]:
    """照 explanation_row 寫進各表。回傳 (正常數, 帶標示數, 因答案更正略過數)。"""
    n = n_flag = stale = 0
    for _, _, entries in iter_explanation_files():
        for qid, e in sorted(entries.items()):
            q = questions.get(qid)
            out = explanation_row(q, e)
            if out is None:
                if q is not None and (e.get("status") == "pass" or display_flags(e)):
                    stale += 1   # 本來會顯示，只差答案被更正
                continue
            con.execute(f"INSERT INTO {out['table']} VALUES ({','.join('?' * len(out['row']))})", out["row"])
            if out["table"] == "explanations":
                n += 1
            else:
                n_flag += 1
            if out["extra"]:
                con.execute("INSERT INTO explanation_extras VALUES (?,?,?)", out["extra"])
    return n, n_flag, stale


def read_figure(q: dict) -> bytes | None:
    """題目的附圖內容；檔案不存在回 None。"""
    fig = (C.DATA_DIR / q["figure"]).resolve()
    # 防呆：figure 路徑必須落在 data/figures/ 內，擋掉被污染的 ../ 路徑把任意檔案讀進 BLOB
    if not fig.is_relative_to(C.FIGURE_DIR.resolve()):
        raise ValueError(f"{q['id']} 的 figure 路徑超出 data/figures/：{q['figure']!r}")
    return fig.read_bytes() if fig.exists() else None


def topic_rows(q: dict, valid: set[str]) -> list[tuple[str, str, int]]:
    """一題的 (題目, 主題, rank)：rank 0 是主要主題，1–2 是次要；沒標主題就沒有。"""
    if not q.get("topic"):
        return []
    extra = [c for c in dict.fromkeys((q.get("secondary_topics") or [])[:2]) if c in valid and c != q["topic"]]
    return [(q["id"], c, i) for i, c in enumerate([q["topic"], *extra])]


def _insert_essays(con: sqlite3.Connection, papers: list[tuple[dict, list[dict]]], key_points: dict[str, str],
                   valid_topics: set[str]) -> int:
    """papers：[(exam, essays)]，只有混合卷；key_points：{id: 參考要點}。沒有申論題時什麼都不改。回傳題數。"""
    if not papers:
        return 0
    con.executescript(ESSAY_SQL)
    for ex, essays in papers:
        con.execute("UPDATE exams SET essay_points = ? WHERE id = ?", (sum(e["points"] for e in essays), ex["id"]))
        for e in essays:
            con.execute("INSERT INTO essay_questions VALUES (?,?,?,?,?,?,?,?,?)",
                        (e["id"], ex["id"], ex["subject_code"], e["number"], e["stem"], e["points"],
                         read_figure(e) if e.get("figure") else None, e.get("figure_kind"), key_points.get(e["id"])))
            con.executemany("INSERT INTO essay_question_topics VALUES (?,?,?)", topic_rows(e, valid_topics))
    return sum(len(essays) for _, essays in papers)


def current_paper_rule(subject_code: str, latest: dict | None) -> dict:
    """subjects 的「目前每卷題數與時間」：以實際入庫的最新一次考試為準；題庫沒有試卷時用 paper 預設值。"""
    if latest is None:
        return {"questions": C.QUESTIONS_PER_PAPER, "minutes": C.MINUTES_PER_PAPER}
    return C.paper_rule(latest["roc_year"], latest["round"], subject_code)


def build(version: str, release_base_url: str | None) -> None:
    # 直接執行 build 也要擋下缺少出處的爭議詳解與不完整的參考資料，並保留上次建置。
    for _, _, entries in iter_explanation_files():
        for qid, entry in entries.items():
            if entry.get("status") == "pass" or display_flags(entry):   # 會顯示的都要檢查
                problems = list(dict.fromkeys(reference_problems(entry) + extras_problems(entry)))
                if problems:
                    raise ValueError(f"{qid}: " + "；".join(problems))
    key_points, problems = load_key_points(essay_ids())
    if problems:
        raise ValueError("；".join(problems))
    C.DIST_DIR.mkdir(parents=True, exist_ok=True)
    db_path = C.DIST_DIR / "questions.sqlite"
    # 連同殘留的 -journal／-wal／-shm 一起刪，否則新檔開啟時會被當成 hot journal 回滾
    for p in (db_path, *(db_path.with_name(db_path.name + suf) for suf in ("-journal", "-wal", "-shm"))):
        if p.exists():
            p.unlink()
    tax = C.load_taxonomy()

    con = sqlite3.connect(str(db_path))
    con.executescript(SCHEMA_SQL)

    con.execute("INSERT INTO exam_rules VALUES (?,?,?,?)", (C.CLASS_CODE, C.CLASS_NAME, C.PASS_SCORE, int(C.ZERO_FAILS)))

    valid_topics = {t["code"] for sx in tax["subjects"] for t in sx["topics"]}
    exams_summary = []
    q_total = 0
    all_questions: dict[str, dict] = {}
    catalog_entries = []
    battle_entries = []
    essay_papers = []
    for p in sorted(C.JSON_DIR.glob("*/*.json")):
        data = json.loads(p.read_text("utf-8"))
        ex, qs = data["exam"], data["questions"]
        if ex["roc_year"] < C.BUILD_MIN_YEAR:
            continue
        battle_entries.extend((ex["subject_code"], q) for q in qs)
        con.execute("INSERT INTO exams VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (ex["id"], ex["roc_year"], ex["round"], ex["subject_code"], ex.get("paper_code"),
                     len(qs), ex.get("source_q"), ex.get("source_s"), ex.get("source_m"),
                     C.paper_rule(ex["roc_year"], ex["round"], ex["subject_code"])["minutes"]))
        for q in qs:
            catalog_entries.append(q)
            all_questions[q["id"]] = q
            con.execute(
                "INSERT INTO questions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (q["id"], ex["id"], ex["subject_code"], q.get("topic"), q["number"], q["stem"],
                 q["options"]["A"], q["options"]["B"], q["options"]["C"], q["options"]["D"],
                 ",".join(q["accepted_answers"]), q.get("official_answer"), int(q["is_voided"]),
                 q.get("correction_note"), int(bool(q.get("figure"))), q.get("group_id"), q.get("group_pos"), json.dumps(q.get("tags") or [], ensure_ascii=False)))
            con.executemany("INSERT INTO question_topics VALUES (?,?,?)", topic_rows(q, valid_topics))
            con.execute("INSERT INTO questions_fts VALUES (?,?,?,?,?,?)",
                        (q["id"], q["stem"], q["options"]["A"], q["options"]["B"], q["options"]["C"], q["options"]["D"]))
            if q.get("figure") and (image := read_figure(q)) is not None:
                con.execute("INSERT INTO figures VALUES (?,?,?)", (q["id"], image, q.get("figure_kind")))
        if data.get("essays"):
            essay_papers.append((ex, data["essays"]))
        exams_summary.append({"id": ex["id"], "roc_year": ex["roc_year"], "round": ex["round"],
                              "subject_code": ex["subject_code"], "question_count": len(qs)})
        q_total += len(qs)

    # 科目與主題在試卷之後寫：subjects 的目前規則要用實際入庫的最新一次考試（和 manifest 的 latest_exam 同一份）
    latest = max(exams_summary, key=lambda e: (e["roc_year"], e["round"]), default=None)
    for s in C.SUBJECTS:
        tax_s = next(x for x in tax["subjects"] if x["code"] == s["code"])
        rule = current_paper_rule(s["code"], latest)
        con.execute("INSERT INTO subjects VALUES (?,?,?,?,?,?,?,?)",
                    (s["code"], s["name"], s["full_name"], s["short_name"], s["sort"], s.get("min_score"),
                     rule["questions"], rule["minutes"]))
        for i, t in enumerate(tax_s["topics"], start=1):
            con.execute("INSERT INTO topics VALUES (?,?,?,?,?)", (t["code"], s["code"], t["name"], t.get("group"), i))

    n_essays = _insert_essays(con, essay_papers, key_points, valid_topics)
    catalog = make_question_catalog(version, catalog_entries)
    n_expl, n_flag, n_stale = _insert_explanations(con, all_questions)
    if n_stale:
        print(f"[warn] {n_stale} 則詳解的答案已被更正（answers_hash 不符），沒有收錄；重跑 explain")

    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta = {
        "schema_version": str(SCHEMA_VERSION), "bank_version": version, "built_at": built_at,
        "question_count": str(q_total), "explanation_count": str(n_expl), "flagged_explanation_count": str(n_flag), "taxonomy_version": str(tax.get("version", 1)),
        "source": "考選部考畢試題查詢平臺 https://wwwq.moex.gov.tw/exam/wFrmExamQandASearch.aspx",
    }
    con.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
    con.commit()
    con.execute("VACUUM")
    con.close()

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "bank_version": version,
        "released_at": built_at,
        "question_count": q_total,
        "explanation_count": n_expl,
        "latest_exam": f"{latest['roc_year']}-{latest['round']}" if latest else None,
        "min_app_version": "1.0.0",
        "sqlite": {
            "file": "questions.sqlite",
            "url": f"{release_base_url.rstrip('/')}/questions.sqlite" if release_base_url else None,
            "sha256": _sha256_file(db_path),
            "size": db_path.stat().st_size,
        },
        "exams": exams_summary,
    }
    (C.DIST_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
    battle_pool = make_battle_pool(version, battle_entries)
    (C.DIST_DIR / "battle_pool.json").write_text(json.dumps(battle_pool, ensure_ascii=False, indent=2), "utf-8")
    (C.DIST_DIR / "question_catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2), "utf-8")
    print(f"question_catalog → {C.DIST_DIR / 'question_catalog.json'}（{catalog['question_count']} 題）")
    print(f"questions.sqlite {db_path.stat().st_size / 1e6:.1f} MB，{q_total} 題（詳解 {n_expl} 題），版本 {version}"
          + (f"，申論 {n_essays} 題（有要點 {sum(e['id'] in key_points for _, es in essay_papers for e in es)} 題、有主題 {sum(bool(e.get('topic')) for _, es in essay_papers for e in es)} 題）" if n_essays else ""))
    print(f"manifest → {C.DIST_DIR / 'manifest.json'}")
    print(f"battle_pool → {C.DIST_DIR / 'battle_pool.json'}（{battle_pool['question_count']} 題）")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", default=os.environ.get("BANK_VERSION") or datetime.now().strftime("%Y.%m.%d-1"))
    ap.add_argument("--release-base-url", default=os.environ.get("RELEASE_BASE_URL"))
    args = ap.parse_args(argv)
    build(args.version, args.release_base_url)


if __name__ == "__main__":
    main()
