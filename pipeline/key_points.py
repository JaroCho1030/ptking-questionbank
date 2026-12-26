"""申論題的參考要點：data/key_points/{年-次}.md → essay_questions.key_points。

一期一個純文字檔，審核者可以直接改：
    ## 113-2-ORTHO-E01      這一題開始
    # （一）定義             分組標題（小題或面向），可以沒有
    一行一點
    > 來源：…               給審核者看的出處與備註，不進題庫
第一個 ## 之前的字與空行都略過。App 照行切，所以要點本身不能折行。
"""
from __future__ import annotations

import json
import re

from . import config as C

# 項目符號與少打空格的標題會原樣出現在 App，擋下來；負數（-3）不算項目符號
_BAD_START = re.compile(r"[#•‧·]|[-*]\s")


def parse_key_points(text: str, label: str) -> tuple[dict[str, str], list[str]]:
    """一個檔 → ({題目 ID: 要點文字}, 錯誤)。"""
    lines: dict[str, list[str]] = {}
    errors: list[str] = []
    current: list[str] = []         # 第一個 ## 之前的字丟進這裡，不會用到
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            qid = line[3:].strip()
            if qid in lines:
                errors.append(f"{label}: {qid} 重複")
            current = lines[qid] = []
        elif line and not line.startswith(">"):
            current.append(line)
    for qid, body in lines.items():
        points = [x for x in body if not x.startswith("# ")]
        empty_group = any(x.startswith("# ") and (i + 1 == len(body) or body[i + 1].startswith("# ")) for i, x in enumerate(body))
        if not points or empty_group:
            errors.append(f"{label}: {qid} 有標題底下沒有要點，或整題沒有要點")
        elif bad := [x for x in points if _BAD_START.match(x)]:
            errors.append(f"{label}: {qid} 的要點開頭不能是項目符號或 #：{bad[0][:20]}")
        elif len(set(points)) != len(points):
            errors.append(f"{label}: {qid} 有兩點完全相同")
    return {qid: "\n".join(body) for qid, body in lines.items()}, errors


def essay_ids() -> set[str]:
    """data/json 裡所有申論題的 ID（含不進題庫的早年試卷）。"""
    return {e["id"] for p in C.JSON_DIR.glob("*/*.json") for e in json.loads(p.read_text("utf-8")).get("essays") or []}


def load_key_points(known: set[str]) -> tuple[dict[str, str], list[str]]:
    """全部要點 → ({題目 ID: 要點文字}, 錯誤)。known 是存在的申論題 ID。"""
    out: dict[str, str] = {}
    errors: list[str] = []
    for path in sorted(C.KEY_POINTS_DIR.glob("*.md")):
        label = f"data/key_points/{path.name}"
        points, bad = parse_key_points(path.read_text("utf-8"), label)
        errors += bad
        for qid in points:
            if qid not in known:
                errors.append(f"{label}: {qid} 不存在")
            elif not qid.startswith(path.stem + "-"):
                errors.append(f"{label}: {qid} 放錯檔")
        out.update(points)
    return out, errors
