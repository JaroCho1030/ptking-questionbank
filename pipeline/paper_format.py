"""卷面格式判斷與紙筆格式的切題（純函式，不碰 PDF）。

考選部的試題 PDF 有兩種卷面（docs/PIPELINE.md「兩種卷面格式」）：
- 電腦格式：題號「N.」、選項「A.」～「D.」各自起一行，由 parse.parse_pages 切題。
- 紙筆格式：選項代號是私用區字元、題號沒有句點而且印在內文左邊的獨立欄，由這裡切題。
兩種都可能是申論與選擇混合，只收選擇題（skip_essay）。
"""
from __future__ import annotations

import re
from collections import Counter

OPTION_MARKS = {"\ue18c": "A", "\ue18d": "B", "\ue18e": "C", "\ue18f": "D"}

# 判斷「在哪一欄」的容差（pt）：題號欄比內文左緣至少再左 4pt；選項折行比內文左緣至少再右 4pt
COLUMN_TOLERANCE = 4.0

_MARK_RE = re.compile(f"[{''.join(OPTION_MARKS)}]")
_ESSAY_HEAD = re.compile(r"^\s*[甲一]\s*、\s*申論題")
_MC_HEAD = re.compile(r"^\s*[乙二]\s*、\s*測驗題")
_NUMBER = re.compile(r"^\s*(\d{1,3})(?!\d)\s*(.*)$", re.S)
_INTRO_RANGE = re.compile(r"第\s*\d+\s*題\s*至\s*第?\s*\d+\s*題")


class Line(str):
    """帶位置的文字行；一般 str 的用法都不變。x0、top 是這行左上角在頁面上的位置（pt），不知道就是 None。"""
    x0: float | None
    top: float | None

    def __new__(cls, text: str, x0: float | None = None, top: float | None = None) -> "Line":
        self = super().__new__(cls, text)
        self.x0, self.top = x0, top
        return self

    def __getnewargs__(self):
        return str(self), self.x0, self.top


def is_paper_format(pages: list[list[str]]) -> bool:
    return any(_MARK_RE.search(line) for lines in pages for line in lines)


def is_mc_heading(text: str) -> bool:
    """混合卷的選擇題段標題：「乙、測驗題部分：」（紙筆）、「二、測驗題」（電腦）。"""
    return bool(_MC_HEAD.match(text))


def has_essay(pages: list[list[str]]) -> bool:
    return any(_ESSAY_HEAD.match(line) for lines in pages for line in lines)


def skip_essay(pages: list[list[str]]) -> tuple[list[str], list[list[str]], list[str]]:
    """混合卷去掉申論段。回傳 (選擇題段之前的行, 選擇題段的 pages, warnings)。

    頁數不變（題目的頁碼要對得上 PDF），跳過的頁留空 list。沒有申論題的卷原樣回傳。
    有申論卻找不到選擇題段標題 → 全部跳過並警告（為什麼：申論也編 1、2，會被當成選擇題）。
    """
    if not has_essay(pages):
        return [], pages, []
    before: list[str] = []
    for i, lines in enumerate(pages):
        for j, line in enumerate(lines):
            before.append(line)
            if is_mc_heading(line):
                return before, [[] for _ in range(i)] + [lines[j + 1:]] + pages[i + 1:], []
    return before, [[] for _ in pages], ["有申論題但找不到選擇題段的標題，整卷未解析（看原卷確認）"]


def body_left(pages: list[list[str]]) -> float | None:
    """內文左緣：以 A 代號開頭的行最常見的 x0。每卷不同（58、69、72…），所以逐卷算。"""
    xs = Counter(round(line.x0) for lines in pages for line in lines
                 if OPTION_MARKS.get(line.lstrip()[:1]) == "A" and getattr(line, "x0", None) is not None)
    return float(xs.most_common(1)[0][0]) if xs else None


def split_questions(pages: list[list[Line]]) -> tuple[list[dict], list[str]]:
    """切紙筆格式的選擇題。回傳 (questions, warnings)。

    每題 {"number", "page", "intro", "stem", "options"}；intro 是印在這題之前的共用題幹（沒有就是 ""），
    intro_page、intro_top 是它開始的頁碼與 y（裁圖用）。
    文字未清理（折行、部首字由 parse 處理）。
    """
    warnings: list[str] = []
    body = body_left(pages)
    if body is None:
        return [], ["找不到選項 A 的位置，無法判斷題號欄"]

    raw: list[dict] = []          # {"number", "page", "intro": [行], "lines": [行]}
    cur: dict | None = None
    seen: set[str] = set()        # 目前這題出現過的選項代號
    intro: list[str] = []         # 下一題的共用題幹
    intro_at: tuple[int | None, float | None] = (None, None)
    for page, lines in enumerate(pages, start=1):
        for line in lines:
            x0 = getattr(line, "x0", None)
            x0 = body if x0 is None else x0
            complete = cur is None or len(seen) == len(OPTION_MARKS)
            m = _NUMBER.match(line)
            if m and int(m[1]) == 1 and len(raw) == 1 and not seen and x0 < body - COLUMN_TOLERANCE:
                raw, cur, complete = [], None, True   # 前一個「1」是表頭標題（字距大的「1 1 2 年…」），從這裡重新開始
            if m and complete and x0 < body - COLUMN_TOLERANCE and int(m[1]) == len(raw) + 1:
                cur = {"number": int(m[1]), "page": page, "intro": intro, "intro_at": intro_at, "lines": [m[2]]}
                raw.append(cur)
                seen, intro, intro_at = set(_MARK_RE.findall(m[2])), [], (None, None)
                continue
            if cur is None:
                # 第一題之前是表頭與作答須知，不是題目內容；真的是共用題幹就要人看
                if _INTRO_RANGE.search(line):
                    warnings.append(f"第 1 題之前有共用題幹，沒有收進題目：{line[:20]}")
                continue
            starts_mark = line.lstrip()[:1] in OPTION_MARKS
            if intro or (complete and not starts_mark and x0 < body + COLUMN_TOLERANCE):
                if not intro:
                    intro_at = (page, getattr(line, "top", None))
                intro.append(str(line))
                continue
            cur["lines"].append(str(line))
            seen.update(_MARK_RE.findall(line))
    if intro:
        warnings.append(f"最後一題之後還有文字：{intro[0][:20]}")

    questions = []
    for q in raw:
        text = "\n".join(q["lines"])
        marks = "".join(OPTION_MARKS[c] for c in _MARK_RE.findall(text))
        parts = _MARK_RE.split(text)
        if marks != "ABCD":
            warnings.append(f"第 {q['number']} 題的選項代號是 {marks or '（沒有）'}，不是 ABCD")
        options = {k: "" for k in "ABCD"}
        for k, part in zip(marks, parts[1:]):
            options[k] += part
        questions.append({"number": q["number"], "page": q["page"], "intro": "\n".join(q["intro"]),
                          "intro_page": q["intro_at"][0], "intro_top": q["intro_at"][1],
                          "stem": parts[0].rstrip("\n"), "options": options})
    return questions, warnings
