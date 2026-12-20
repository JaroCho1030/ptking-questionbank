# 開發說明

題庫怎麼從考選部的 PDF 整理成 App 用的 SQLite：指令、發布流程、目錄結構。資料格式、主題標記規則與考選部網站／PDF 的坑看 [PIPELINE.md](PIPELINE.md)。

## 環境

```
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

常用指令也包在 `Makefile`（`make fetch`、`make test`…）。

## 管線

```
考選部 PDF ──fetch──▶ data/raw/{年}-{次}/{科}.{Q|S|M}.pdf
            ──parse──▶ data/json/{年}-{次}/{科}.json  (+ data/figures/*.webp)
            ──validate▶ data/review/review_queue.csv   （人工看）
            ──tag────▶ 回寫 topic / secondary_topics / tags / alt_topic 到 JSON（子代理分批或 API）
            ──explain▶ data/explanations/{年}-{次}/{科}.json（Claude API：寫手＋審稿者，審稿沒過的不出，只有盲解不符／答案有疑義的另存 explanations_flagged 並標示）
            ──build──▶ dist/questions.sqlite + dist/manifest.json
```

| 指令 | 做什麼 |
|---|---|
| `python -m pipeline.fetch --years 105-115` | 抓缺的試題；**最近 4 回合的答案與更正答案一律重抓比對**，有變動寫進 `data/raw/changes.log`；想全部重抓用 `--refresh all` |
| `python -m pipeline.parse` | 解析 `needs_parse` 的科目成 JSON，附圖裁成 WebP。`--dump some.pdf` 看抽出的文字 |
| `python -m pipeline.validate` | 結構檢查，產出審核清單 |
| `python -m pipeline.tag --export-batches data/tagging/full/batches [--only 105-1/NEURO --limit 40 --force]` | 產生子代理批次檔（一份試卷一檔＋manifest.json）；子代理把結果寫到同層的 `results/` |
| `python -m pipeline.tag --import-results data/tagging/full/results --batches-dir data/tagging/full/batches` | 檢查並匯入子代理結果（`--batches-dir` 預設 `data/tagging/batches`） |
| `python -m pipeline.tag --subject NEURO --limit 40` | 用 Claude API 直接標（需 `ANTHROPIC_API_KEY`，備用） |
| `python -m pipeline.tag --apply-overrides` | 把 `data/review/topic_overrides.csv` 的人工修正寫回 |
| `python -m pipeline.explain [--only 114-2/NEURO] [--years 113-115] [--limit N] [--force] [--dry-run]` | 生成並審稿 AI 詳解（需 `ANTHROPIC_API_KEY`，Batch API，中斷後再執行會續跑；`--dry-run` 只印題數與提示詞；規則見 PIPELINE「詳解生成」） |
| `python -m pipeline.explain_batches --export DIR --years 105-109` → 子代理跑 → `--export-check DIR` → 子代理跑 → `--import DIR` | 子代理分批生成詳解（不需 API key；批次檔與結果都在 DIR，建議放 `data/explanations/.batches/`，不進 git；流程見 PIPELINE「子代理分批」） |
| `python -m pipeline.explain_batches --export-retry DIR` → 同上三步 | 改寫輪：只重做格式或推理有錯而不通過的題，寫手批次附上一版與審稿意見（PIPELINE「改寫輪」） |
| `python -m pipeline.explain_batches --export DIR --ids 108-2-NEURO-080,… --batch-name fix` → 同上三步 | 零星重做幾題（跨試卷合成一批 `fix_1`） |
| `python -m pipeline.taxonomy_doc` | 由 `taxonomy/taxonomy.yaml` 產生 `docs/TAXONOMY.md` |
| `python -m pipeline.build --version 2026.10.16-1` | 打包 SQLite 與 manifest |
| `python -m pytest -q` | 離線測試（用 108-1 神經科真實文字當 fixture） |

push 到任何分支，GitHub Actions 都會跑 pytest 與 `validate --strict`。

## 發布

```
git tag v2026.10.16-1 && git push --tags
```

GitHub Actions 會跑測試、`validate --strict`、build，然後把 `questions.sqlite` 與 `manifest.json` 掛到 Release；tag 以 `-test` 結尾時發成 pre-release。
Release 說明由 `python -m pipeline.release_notes` 從題庫自動產生（對外、給考生看；會和上一版 manifest 比對列出新增試卷），不用手寫。
App 固定讀 `https://github.com/JaroCho1030/ptking-questionbank/releases/latest/download/manifest.json`。

## 目錄

```
pipeline/   config / textnorm / fetch / answers / parse / validate / tag / explain / explain_batches / build / release_notes / taxonomy_doc
class.yaml  類科設定檔：科目、每卷題數與時間、及格方式、缺字對照（其他類科用 QB_CLASS_DIR 指到 banks/{類科}/，見 PIPELINE.md）
taxonomy/   taxonomy.yaml  主題分類表（依考選部命題大綱；給人看的版本是 docs/TAXONOMY.md）
docs/       DEVELOPMENT.md（本檔）、PIPELINE.md（資料格式與規則）、TAXONOMY.md（分類表）
data/       raw（gitignore）json figures review explanations（.batches/ gitignore）
site/       App 的隱私政策與支援頁（GitHub Pages，見下方「網站」）
tests/      fixtures 是真實 PDF 抽出的文字
```

## 網站

`site/` 是 App 的隱私政策與支援頁，push 到 main 時由 `.github/workflows/pages.yml` 發布到 GitHub Pages：

- 隱私政策：https://jarocho1030.github.io/ptking-questionbank/privacy/
- 支援：https://jarocho1030.github.io/ptking-questionbank/support/

App Store Connect 與 App 內的連結都指向這兩個網址，路徑不要改。中英文各一段，改內容兩段都要改；隱私政策改了要更新生效日期。
