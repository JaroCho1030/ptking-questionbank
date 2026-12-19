"""由 taxonomy/taxonomy.yaml 產生給人看的分類表 docs/TAXONOMY.md。

用法：
    python -m pipeline.taxonomy_doc            重新產生 docs/TAXONOMY.md
    python -m pipeline.taxonomy_doc --check    只檢查檔案是否與 yaml 同步（不同步 exit 1）

改分類一律改 taxonomy.yaml（name / definition / excludes / keywords），再跑這支；不要手改 TAXONOMY.md。
"""
from __future__ import annotations

import argparse
import re
import sys

from . import config as C

DOC_PATH = C.TAXONOMY_DOC_PATH

CODE_RE = re.compile(r"\b((?:" + "|".join(s["code"] for s in C.SUBJECTS) + r")-[A-Z0-9-]*[A-Z0-9])\b")


def load() -> dict:
    return C.load_taxonomy()


def _link(text: str, codes: set[str]) -> str:
    return CODE_RE.sub(lambda m: f"[{m.group(1)}](#{m.group(1).lower()})" if m.group(1) in codes else m.group(1), text)


def topic_lines(t: dict) -> list[str]:
    """給 tag.py 的提示詞用：定義、不含、關鍵字各一行。"""
    lines = [f"  包含：{t['definition']}"] if t.get("definition") else []
    if t.get("excludes"):
        lines.append("  不含：" + "；".join(t["excludes"]))
    if t.get("keywords"):
        lines.append("  關鍵字：" + "、".join(t["keywords"]))
    return lines


def _source_note() -> str:
    """md 開頭的來源說明；其他類科（QB_CLASS_DIR）寫自己的 yaml 與指令。"""
    if C.CLASS_DIR == C.ROOT.resolve():
        return ("> 本檔由 `questionbank/taxonomy/taxonomy.yaml` 自動產生，請勿手改。"
                "要改分類請改 yaml，再執行 `python -m pipeline.taxonomy_doc`。")
    return ("> 本檔由同一類科資料夾的 `taxonomy/taxonomy.yaml` 自動產生，請勿手改。"
            f"要改分類請改 yaml，再在 questionbank/ 執行 `QB_CLASS_DIR=../banks/{C.CLASS_DIR.name} python -m pipeline.taxonomy_doc`。")


def render(tax: dict) -> str:
    subjects = tax["subjects"]
    codes = {t["code"] for s in subjects for t in s["topics"]}
    out = [
        "# 主題分類表",
        "",
        _source_note(),
        "",
        f"分類表版本 {tax.get('version', 1)}，更新於 {tax.get('updated', '')}，共 {len(codes)} 個主題。",
        "",
        tax["doc_rules"].rstrip() + "\n",
        "## 目錄",
        "",
        "| 科目 | 主題數 |",
        "|---|---|",
    ]
    for s in subjects:
        out.append(f"| [{s['full_name']}](#subject-{s['code'].lower()}) | {len(s['topics'])} |")
    for s in subjects:
        out += ["", f'<a id="subject-{s["code"].lower()}"></a>', "",
                f"## {s['name']}（{s['code']}，{len(s['topics'])} 個主題）", ""]
        groups: list[str | None] = []
        for t in s["topics"]:
            if t.get("group") not in groups:
                groups.append(t.get("group"))
        for g in groups:
            level = "####" if g else "###"
            if g:
                out += [f"### {g}", ""]
            for t in (t for t in s["topics"] if t.get("group") == g):
                out += [f'<a id="{t["code"].lower()}"></a>', "", f"{level} {t['code']}　{t['name']}", ""]
                out.append(f"- **包含**：{_link(t['definition'], codes)}")
                exc = t.get("excludes") or []
                if len(exc) == 1:
                    out.append(f"- **不含**：{_link(exc[0], codes)}")
                elif exc:
                    out.append("- **不含**：")
                    out += [f"  - {_link(e, codes)}" for e in exc]
                out.append(f"- **關鍵字**：{'、'.join(t.get('keywords', []))}")
                out.append("")
    return "\n".join(out).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="只檢查是否同步")
    args = ap.parse_args()
    text = render(load())
    if args.check:
        same = DOC_PATH.exists() and DOC_PATH.read_text("utf-8") == text
        print("TAXONOMY.md 與 taxonomy.yaml 同步" if same else "TAXONOMY.md 過期，請執行 python -m pipeline.taxonomy_doc")
        return 0 if same else 1
    DOC_PATH.write_text(text, "utf-8")
    print(f"已寫入 {DOC_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
