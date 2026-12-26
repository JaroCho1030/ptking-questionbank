"""產生 GitHub Release 的對外說明 dist/RELEASE_NOTES.md（給考生與一般人看）。

用法（在 build 之後）：
    python -m pipeline.release_notes [--previous-manifest prev_manifest.json --previous-db prev_questions.sqlite]

內容全部從 dist/questions.sqlite 與 dist/manifest.json 算出來，不用手寫；
有上一版的 manifest 時列出新增的試卷，沒有就當成第一版。
詳解題數＝App 看得到的：正常的加上帶標示的（explanations＋explanations_flagged）；帶標示的不在 manifest，
所以增減要拿上一版的 SQLite 比，沒給就只比 manifest 的正常詳解。
有上一版的 SQLite 時也逐題比，寫出這版改了幾題題目、詳解、主題（compare）。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path

from . import config as C

SOURCE_URL = "https://wwwq.moex.gov.tw/exam/wFrmExamQandASearch.aspx"
ROUND_NAME = {1: "第一次", 2: "第二次"}


def _exam_label(roc_year: int, rnd: int) -> str:
    return f"{roc_year} 年{ROUND_NAME.get(rnd, f'第{rnd}次')}"


def explanation_counts(con: sqlite3.Connection) -> tuple[int, int]:
    """(正常詳解, 帶標示詳解)；沒有那張表（舊題庫）算 0。"""
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    n, flagged = (con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] if t in tables else 0
                  for t in ("explanations", "explanations_flagged"))
    return n, flagged


def displayed_explanations(db_path: Path) -> int:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return sum(explanation_counts(con))
    finally:
        con.close()


def _content(con: sqlite3.Connection) -> dict[str, dict]:
    """{題目｜主題｜詳解: {題號: 內容}}；建置時間、模型名稱這類 App 不顯示的不算。沒有的表當作空的。"""
    con.row_factory = sqlite3.Row
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    rows = lambda t: [dict(r) for r in con.execute(f"SELECT * FROM {t}")] if t in tables else []
    figures = {r["question_id"]: r["image"] for r in rows("figures")}
    questions, topics, explanations = {}, {}, {}
    for r in rows("questions"):
        topics[r["id"]] = {(0, r.pop("topic_code"))}
        questions[r["id"]] = {**r, "figure": figures.get(r["id"])}
    for r in rows("question_topics"):
        topics[r["question_id"]].add((r["rank"], r["topic_code"]))
    extras = {r["question_id"]: (r["is_human"], r["refs"]) for r in rows("explanation_extras")}
    for r in rows("explanations") + rows("explanations_flagged"):
        explanations[r["question_id"]] = (r["why_correct"], r["why_others"], r["takeaway"], r.get("flags"),
                                          extras.get(r["question_id"], (0, None)))
    return {"questions": questions, "topics": topics, "explanations": explanations}


def compare(db_path: Path, previous_db: Path) -> dict:
    """和上一版逐題比：兩版都有的題改了幾題，以及詳解多了、少了幾題。"""
    sides = []
    for p in (db_path, previous_db):
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            sides.append(_content(con))
        finally:
            con.close()
    new, old = sides
    changed = {k: sum(new[k][i] != old[k][i] for i in new[k].keys() & old[k].keys()) for k in new}
    a, b = new["explanations"].keys(), old["explanations"].keys()
    return {**changed, "added": len(a - b), "removed": len(b - a)}


def collect_stats(db_path: Path) -> dict:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    one = lambda sql: con.execute(sql).fetchone()[0]
    sessions = con.execute("SELECT DISTINCT roc_year, round FROM exams ORDER BY roc_year, round").fetchall()
    n_expl, n_flagged = explanation_counts(con)
    stats = {
        "question_count": one("SELECT COUNT(*) FROM questions"),
        "paper_count": one("SELECT COUNT(*) FROM exams"),
        "sessions": sessions,
        "subjects": con.execute(
            "SELECT s.name, COUNT(q.id) FROM subjects s LEFT JOIN questions q ON q.subject_code = s.code "
            "GROUP BY s.code ORDER BY s.sort_order").fetchall(),
        "corrected": one("SELECT COUNT(*) FROM questions WHERE COALESCE(correction_note, '') <> ''"),
        "voided": one("SELECT COUNT(*) FROM questions WHERE is_voided = 1"),
        "figures": one("SELECT COUNT(*) FROM questions WHERE has_figure = 1"),
        "topics": one("SELECT COUNT(*) FROM topics"),
        "explanations": n_expl,
        "explanations_flagged": n_flagged,
        "explanations_human": one("SELECT COUNT(*) FROM explanation_extras WHERE is_human = 1")
        if one("SELECT COUNT(*) FROM sqlite_master WHERE name = 'explanation_extras'") else 0,
    }
    con.close()
    return stats


def _changes(manifest: dict, previous: dict | None, displayed: tuple[int, int] | None = None,
             diff: dict | None = None) -> list[str]:
    """displayed：(上一版, 這一版) 看得到的詳解題數；沒給就用兩份 manifest 的 explanation_count。
    diff：compare 的結果；沒有上一版的 SQLite 就不知道改了哪些，只寫籠統的一句。"""
    if not previous:
        return ["第一版發布。"]
    old_ids = {e["id"] for e in previous.get("exams", [])}
    new = [e for e in manifest["exams"] if e["id"] not in old_ids]
    lines = []
    if new:
        by_session: dict[tuple, list] = {}
        for e in new:
            by_session.setdefault((e["roc_year"], e["round"]), []).append(e)
        for (y, r), es in sorted(by_session.items()):
            lines.append(f"新增 {_exam_label(y, r)}試題：{len(es)} 科、{sum(e['question_count'] for e in es):,} 題。")
    # 詳解的增減（上一版 manifest 沒有這個欄位就當 0）
    n_old, n_new = displayed or (previous.get("explanation_count", 0) or 0, manifest.get("explanation_count", 0) or 0)
    if n_old == 0 and n_new > 0:
        lines.append(f"新增 AI 詳解：{n_new:,} 題（App 1.1 起可在題目卡片翻面查看）。")
    else:
        d = diff or {"added": max(n_new - n_old, 0), "removed": max(n_old - n_new, 0)}
        moves = [f"{what} {d[k]:,} 題" for k, what in (("added", "增加"), ("removed", "減少")) if d[k]]
        if moves:
            lines.append(f"詳解{'、'.join(moves)}，共 {n_new:,} 題。")
    if diff:
        lines += [f"{what} {diff[k]:,} 題。" for k, what in
                  (("questions", "修正題目或答案"), ("explanations", "更新詳解"), ("topics", "調整主題分類")) if diff[k]]
    if not lines:
        lines.append("內容和上一版相同，只更新題庫格式。" if diff else "收錄的考試不變，修正題目、答案、詳解或主題分類。")
    lines.append(f"上一版：{previous.get('bank_version', '?')}（{previous.get('question_count', 0):,} 題）。")
    return lines


def render(manifest: dict, stats: dict, previous: dict | None = None,
           repo_url: str = "https://github.com/JaroCho1030/ptking-questionbank",
           previous_displayed: int | None = None, diff: dict | None = None) -> str:
    first, last = stats["sessions"][0], stats["sessions"][-1]
    subj_rows = "\n".join(f"| {name} | {n:,} |" for name, n in stats["subjects"])
    n_flagged = stats.get("explanations_flagged") or 0
    n_expl = (stats.get("explanations") or 0) + n_flagged
    displayed = None if previous_displayed is None else (previous_displayed, n_expl)
    changes = "\n".join(f"- {line}" for line in _changes(manifest, previous, displayed, diff))
    n_human = stats.get("explanations_human") or 0
    author = f"其中 {n_human:,} 題是人工詳解，其餘 {n_expl - n_human:,} 題由 AI 產生" if n_human else "由 AI 產生"
    review = (f"有疑義的 {n_flagged:,} 題在 App 內標示「可能有誤」" if n_flagged else "AI 詳解經 AI 審稿通過才收錄")
    explanations = (f"- **詳解**：{n_expl:,} 題附有三段詳解（為什麼是這個答案、其他選項為什麼不對、考點），"
                    f"{author}。{review}；其他詳解仍可能有誤，僅供參考。\n") if n_expl else ""
    voided = f"；其中 {stats['voided']} 題一律給分，練習時不計分" if stats["voided"] else ""
    return f"""這是「我要成為物治王」App 使用的**物理治療師國考題庫**，版本 {manifest['bank_version']}。

**收錄範圍**：民國 {_exam_label(*first)}至 {_exam_label(*last)}，共 {len(stats['sessions'])} 次考試、{stats['paper_count']} 份試卷、**{stats['question_count']:,} 題**選擇題，每題附考選部公布的答案。

### 本版更新
{changes}

### 各科題數
| 科目 | 題數 |
|---|---:|
{subj_rows}

### 題目資料
- **答案更正**：考選部事後更正答案的 {stats['corrected']} 題，已改用更正後的答案{voided}。
- **附圖**：{stats['figures']} 題附有原試卷的圖片。
{explanations}- **主題分類**：每題依考科內容歸到 {stats['topics']} 個主題之一（少數題目另有次要主題），方便按主題練習。分類由 AI 輔助、再經人工抽查修正，僅供參考。

### 怎麼使用
這份題庫是給「我要成為物治王」iOS App 用的，App 已在 App Store 上架，會自動下載最新版題庫，**不需要手動下載下面的檔案**。

### 回報錯誤
發現題目、答案或附圖有誤，歡迎[開 issue]({repo_url}/issues) 並附上題目編號，例如 `108-1-NEURO-027` 代表 108 年第一次考試、神經疾病物理治療學第 27 題。

### 資料來源與聲明
試題與答案取自考選部[考畢試題查詢平臺]({SOURCE_URL})公開資料。本專案為個人製作，與考選部無關；內容如與考選部公告不一致，以考選部公告為準。

<details>
<summary>檔案說明（開發者）</summary>

- `questions.sqlite`：SQLite 題庫（schema 第 {manifest['schema_version']} 版），sha256 `{manifest['sqlite']['sha256']}`
- `manifest.json`：版本號、題數與檔案 sha256，App 用它檢查更新
- 固定網址：`{repo_url}/releases/latest/download/manifest.json`
</details>
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--previous-manifest", type=Path, help="上一版的 manifest.json；沒給就當第一版")
    ap.add_argument("--previous-db", type=Path, help="上一版的 questions.sqlite；比較看得到的詳解題數用")
    ap.add_argument("--out", type=Path, default=C.DIST_DIR / "RELEASE_NOTES.md")
    args = ap.parse_args(argv)
    manifest = json.loads((C.DIST_DIR / "manifest.json").read_text("utf-8"))
    previous = None
    if args.previous_manifest and args.previous_manifest.exists():
        previous = json.loads(args.previous_manifest.read_text("utf-8"))
    repo = os.environ.get("GITHUB_REPOSITORY", "JaroCho1030/ptking-questionbank")
    db, has_old = C.DIST_DIR / "questions.sqlite", bool(args.previous_db and args.previous_db.exists())
    prev_displayed = displayed_explanations(args.previous_db) if has_old else None
    diff = compare(db, args.previous_db) if has_old and previous else None
    text = render(manifest, collect_stats(db), previous, f"https://github.com/{repo}", prev_displayed, diff)
    args.out.write_text(text, "utf-8")
    print(f"release notes → {args.out}")


if __name__ == "__main__":
    main()
