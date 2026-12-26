"""檢查 data/json 的完整性，產出人工審核清單 data/review/review_queue.csv。

用法：
    python -m pipeline.validate            # 檢查全部
    python -m pipeline.validate --strict   # 有任何錯誤就以非 0 結束（CI 用）

檢查項目：
    - 每科 80 題、題號連續、四個選項都有文字、題幹不空
    - 應有的試卷都在、沒有多的回合（class.yaml 有寫 moex.rounds 才查）
    - 申論題（混合卷才有 essays）：至少一題、題號連續、每題都有配分而且合計等於 class.yaml 的 essay_points（預設 50）
    - 申論題參考要點 data/key_points/*.md：題目存在、放對考期、格式合格（沒有要點的題不算錯）
    - 答案：非送分題沒有 accepted_answers 是結構錯誤；字母只在 A-D
    - 試卷的 exam.warnings：一則一列進審核清單，id 是試卷 id
    - 同一科內重複題（題幹與選項都相同，通常代表解析把兩題黏在一起）
    - 題目的 review_flags（缺選項、答案需確認、附圖問題）
    - 主題：topic 必須在 taxonomy 內（可跨科）；topic_confidence 低於門檻列入審核；未標記的統計
      次要主題 secondary_topics：最多 2 個、必須在 taxonomy 內（可跨科）、不可與主要主題相同或重複
    - 題幹／選項殘留部首區段的字（textnorm 沒對照到的 ⻑ 之類）
    - AI 詳解（data/explanations）：status 合法、題目存在；status = pass 的欄位齊、字數上限、why_others 只含存在且非正解的選項
      （錯了算結構錯誤）；通過的 answers_hash 與現況不符（答案被更正）→ 審核清單，原因 explanation_stale
    - 會顯示的詳解（含帶標示）：label、show_references 的值，開了顯示的參考資料要完整

已審紀錄 data/review/reviewed.csv（id,reasons,reviewed_at,note）：同一題、同樣原因審過就不再列入；
原因變了（例如重新 parse 後多了新問題）會再出現。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path


from . import config as C
from .explain import answers_hash, display_flags, extras_problems, format_problems, iter_explanation_files, STATUSES
from .key_points import essay_ids, load_key_points
from .textnorm import _is_radical

def load_reviewed(path: Path | None = None) -> set[tuple[str, str]]:
    path = path or C.REVIEW_DIR / "reviewed.csv"
    if not path.exists():
        return set()
    with path.open(encoding="utf-8-sig") as f:
        return {(r["id"].strip(), r["reasons"].strip()) for r in csv.DictReader(f) if r.get("id")}


def drop_reviewed(rows: list[dict], reviewed: set[tuple[str, str]]) -> tuple[list[dict], int]:
    """拿掉同 id、同原因已審過的列（純函式，測試用）。"""
    kept = [r for r in rows if (r["id"], r["reasons"].strip()) not in reviewed]
    return kept, len(rows) - len(kept)


def load_taxonomy() -> dict:
    tax = C.load_taxonomy()
    topics = {}
    for s in tax["subjects"]:
        for t in s["topics"]:
            topics[t["code"]] = {"subject": s["code"], "name": t["name"], "group": t.get("group")}
    return {"raw": tax, "topics": topics}


def iter_json_files():
    for p in sorted(C.JSON_DIR.glob("*/*.json")):
        yield p, json.loads(p.read_text("utf-8"))


def check_explanation(q: dict, e: dict) -> tuple[list[str], list[str]]:
    """一則詳解 → (審核原因, 結構錯誤)。"""
    reasons, errors = [], []
    if e.get("status") not in STATUSES:
        errors.append(f"{q['id']}: 詳解 status 不合法 {e.get('status')!r}")
    if e.get("status") == "pass" or display_flags(e):   # 會顯示的才檢查
        errors += [f"{q['id']}: 詳解{p}" for p in extras_problems(e)]
    if e.get("status") == "pass":
        errors += [f"{q['id']}: 詳解{p}" for p in format_problems(q, e) if f"{q['id']}: 詳解{p}" not in errors]
        # 通過的詳解答案被更正：build 不收錄，explain 下次會重寫（人工寫的要人工改）
        if e.get("answers_hash") != answers_hash(q):
            reasons.append("explanation_stale")
    return reasons, errors


def missing_papers(papers: set[tuple[str, str]]) -> list[str]:
    """papers：現有的 (回合, 科目)。和 moex.rounds × 科目比，回傳缺卷與多出來的回合；沒寫 rounds 就不查。"""
    if C.EXPECTED_ROUNDS is None:
        return []
    errors = [f"{key}-{s['code']}: 缺這份試卷" for key in C.EXPECTED_ROUNDS
              for s in C.subjects_in(*map(int, key.split("-"))) if (key, s["code"]) not in papers]
    errors += [f"{key}-{code}: 這科只考到 {C.SUBJECT_BY_CODE[code]['until']}（class.yaml 的 until）" for key, code in sorted(papers)
               if code in C.SUBJECT_BY_CODE and C.SUBJECT_BY_CODE[code] not in C.subjects_in(*map(int, key.split("-")))]
    return errors + [f"{key}: 不在 class.yaml 的 moex.rounds" for key in sorted({k for k, _ in papers} - set(C.EXPECTED_ROUNDS))]


def topic_reasons(q: dict, topics: dict) -> list[str]:
    """主題標記要人看的原因；選擇題與申論題共用。"""
    reasons = []
    if q.get("topic"):
        if q["topic"] not in topics:
            reasons.append(f"topic 不在分類表：{q['topic']}")
        elif (q.get("topic_confidence") or 0) < C.TAG_LOW_CONFIDENCE and q.get("topic_source") == "llm":
            reasons.append(f"主題信心低 {q['topic_confidence']:.2f}")
    sec = q.get("secondary_topics") or []
    if sec and not q.get("topic"):
        reasons.append("有次要主題但沒有主要主題")
    if len(sec) > 2:
        reasons.append(f"次要主題超過 2 個：{sec}")
    if len(set(sec)) != len(sec):
        reasons.append(f"次要主題重複：{sec}")
    for c in sec:
        if c not in topics:
            reasons.append(f"次要主題不在分類表：{c}")
        elif c == q.get("topic"):
            reasons.append(f"次要主題與主要主題相同：{c}")
    return reasons


def check_essays(exam: dict, essays: list[dict], topics: dict) -> tuple[list[dict], list[str]]:
    """混合卷的申論題 → (審核列, 結構錯誤)。題號或配分不對通常是切錯題。"""
    label, errors = exam["id"], []
    if not essays:
        return [], [f"{label}: 有申論段但沒有解析到申論題"]
    if [e["number"] for e in essays] != list(range(1, len(essays) + 1)):
        errors.append(f"{label}: 申論題的題號不連續")
    points = [e["points"] for e in essays]
    want = C.paper_rule(exam["roc_year"], exam["round"], exam["subject_code"])["essay_points"]
    if sum(points) != want or not all(points):
        errors.append(f"{label}: 申論題配分 {points}，合計要 {want} 而且每題都有")
    rows = []
    for e in essays:
        reasons = list(e["review_flags"])
        if not e["stem"].strip():
            reasons.append("題目空白")
        if leftovers := sorted({ch for ch in e["stem"] if _is_radical(ch)}):
            reasons.append(f"部首字殘留 {''.join(leftovers)}")
        reasons += topic_reasons(e, topics)
        if reasons:
            rows.append({"id": e["id"], "reasons": "；".join(dict.fromkeys(reasons)), "stem": e["stem"][:60], "answer": "",
                         "topic": e.get("topic") or "", "alt_topic": e.get("alt_topic") or "", "note": "", "source_q": exam.get("source_q") or ""})
    return rows, errors


def validate_file(data: dict, topics: dict,
                  explanations: dict[str, dict] | None = None) -> tuple[list[dict], list[str]]:
    """回傳 (review_rows, errors)。review_rows 是要人看的；errors 是結構性錯誤。
    explanations：這份試卷的詳解 {id: entry}（data/explanations 同名檔）。"""
    rows, errors = [], []
    explanations = explanations or {}
    exam = data["exam"]
    qs = data["questions"]
    label = exam["id"]
    for w in exam.get("warnings") or []:
        rows.append({"id": label, "reasons": w, "stem": "", "answer": "", "topic": "", "alt_topic": "", "note": "",
                     "source_q": exam.get("source_q") or ""})

    expected = C.paper_rule(exam["roc_year"], exam["round"], exam["subject_code"])["questions"]
    if len(qs) != expected:
        errors.append(f"{label}: 題數 {len(qs)} != {expected}")
    nums = [q["number"] for q in qs]
    if nums != list(range(1, len(qs) + 1)):
        errors.append(f"{label}: 題號不連續")
    # 題幹相同但選項不同是不同的題（例：「如圖所示，下列敘述何者錯誤？」），題幹與選項都相同才算重複
    stems = Counter((q["stem"], tuple(sorted(q["options"].items()))) for q in qs)
    for (stem, _), n in stems.items():
        if n > 1:
            errors.append(f"{label}: 重複題幹 x{n}: {stem[:30]}…")

    if "essays" in data:
        r, e = check_essays(exam, data["essays"], topics)
        rows += r
        errors += e

    groups: dict[str, list[dict]] = {}
    for q in qs:
        if q.get("group_id"):
            groups.setdefault(q["group_id"], []).append(q)
    for gid, members in groups.items():
        nums = [m["number"] for m in members]
        if (len(members) < 2 or members[0]["id"] != gid or [m["group_pos"] for m in members] != list(range(1, len(members) + 1))
                or nums != list(range(nums[0], nums[0] + len(nums)))):
            errors.append(f"{label}: 題組 {gid} 結構不對（題號 {nums}）")

    for q in qs:
        reasons = list(q.get("review_flags") or [])
        if not q["stem"].strip():
            reasons.append("題幹空白")
        for k in C.OPTION_LETTERS:
            if not (q["options"].get(k) or "").strip():
                reasons.append(f"選項 {k} 空白")
        if not q["is_voided"] and not q["accepted_answers"]:
            errors.append(f"{q['id']}: 沒有答案")
        bad = [a for a in q["accepted_answers"] if a not in C.OPTION_LETTERS]
        if bad:
            reasons.append(f"答案字母異常 {bad}")
        text = q["stem"] + "".join(q["options"].values())
        leftovers = sorted({ch for ch in text if _is_radical(ch)})
        if leftovers:
            reasons.append(f"部首字殘留 {''.join(leftovers)}")
        if q["has_figure"] and not q.get("figure"):
            reasons.append("疑似附圖但沒有裁到圖")
        reasons += topic_reasons(q, topics)
        if q["id"] in explanations:
            r, e = check_explanation(q, explanations[q["id"]])
            reasons += r
            errors += e
        if reasons:
            rows.append({
                "id": q["id"], "reasons": "；".join(dict.fromkeys(reasons)),
                "stem": q["stem"][:60], "answer": "/".join(q["accepted_answers"]) or ("送分" if q["is_voided"] else ""),
                "topic": q.get("topic") or "", "alt_topic": q.get("alt_topic") or "", "note": q.get("correction_note") or "",
                "source_q": exam.get("source_q") or "",
            })
    return rows, errors


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args(argv)

    tax = load_taxonomy()
    all_rows, all_errors = [], []
    total, tagged, voided, figures, grouped, group_ids, n_essays, n_essay_topics = 0, 0, 0, 0, 0, set(), 0, 0
    expl = {(d, s): entries for d, s, entries in iter_explanation_files()}
    seen_papers = set()
    for path, data in iter_json_files():
        key = (path.parent.name, path.stem)
        seen_papers.add(key)
        entries = expl.get(key, {})
        known = {q["id"] for q in data["questions"]}
        all_errors += [f"{qid}: 詳解對應的題目不存在" for qid in sorted(set(entries) - known)]
        rows, errors = validate_file(data, tax["topics"], entries)
        all_rows += rows
        all_errors += errors
        n_essays += len(data.get("essays") or [])
        n_essay_topics += sum(bool(e.get("topic")) for e in data.get("essays") or [])
        for q in data["questions"]:
            total += 1
            tagged += bool(q.get("topic"))
            voided += bool(q["is_voided"])
            figures += bool(q.get("figure"))
            if q.get("group_id"):
                grouped += 1
                group_ids.add(q["group_id"])

    all_errors += missing_papers(seen_papers)
    key_points, errors = load_key_points(essay_ids())
    all_errors += errors
    for d, s in sorted(set(expl) - seen_papers):
        all_errors.append(f"data/explanations/{d}/{s}.json: 沒有對應的試卷")
    n_pass = sum(e.get("status") == "pass" for entries in expl.values() for e in entries.values())
    n_expl = sum(len(entries) for entries in expl.values())

    all_rows, n_reviewed = drop_reviewed(all_rows, load_reviewed())
    C.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    out = C.REVIEW_DIR / "review_queue.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["id", "reasons", "stem", "answer", "topic", "alt_topic", "note", "source_q"])
        w.writeheader()
        w.writerows(all_rows)

    print(f"題目總數 {total}，已標主題 {tagged}，送分 {voided}，附圖 {figures}，題組 {len(group_ids)} 組 {grouped} 題，詳解 {n_expl} 則（通過 {n_pass}）"
          + (f"，申論 {n_essays} 題（有要點 {len(key_points)} 題、有主題 {n_essay_topics} 題）" if n_essays else ""))
    print(f"待審核 {len(all_rows)} 題 → {out}（已審略過 {n_reviewed} 題）")
    for e in all_errors:
        print("[error]", e)
    if args.strict and all_errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
