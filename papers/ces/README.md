# 对话记忆何时需要换证据？
## When Should We Replace Evidence in Conversational Memory?

[中文 PDF](ces-zh.pdf) · [中文 LaTeX](ces-zh.tex) · [English PDF](ces-en.pdf) · [English LaTeX](ces-en.tex)

两份文件是同一研究的双语预印本草稿，未投稿或发表。作者与单位待确认。每个版本独立包含正文、公式、图表和参考文献。

Both files describe the same exploratory study. Authorship and affiliations are pending confirmation. These drafts have no arXiv ID. See the [arXiv TeX guide](https://info.arxiv.org/help/submit_tex.html) and [metadata guide](https://info.arxiv.org/help/prep.html) before preparing a submission.

### 本地构建 / Build

在本目录中运行以下命令。中文稿使用 ctex 和 Fandol 字体，英文稿使用标准 article。每份源码都可单独构建。以下命令将结果写入临时构建目录。

Each file is standalone. Run from this directory with Tectonic (tested with 0.15.0). The first run may download TeX packages. Alternatively run XeLaTeX twice per file with ctex and Fandol available for the Chinese version.

```sh
mkdir -p build
tectonic -o build ces-zh.tex
tectonic -o build ces-en.tex
```

### 复核 / Reproduction

Run the following from the repository root. The first command uses only the Python standard library. The last two exercise the optional components and the browser interface.

```sh
python3 papers/ces/verify.py
python3 -m unittest experiments.test_evidence_pack
python3 -m pip install -r requirements-deep6.txt
python3 tests/complement_smoke.py
# Requires Playwright with Chromium
REQUIRE_DEEP6=1 node tests/deep_web.mjs
```

[groups.csv](groups.csv) 提供 44 个匿名群、每群五组汇总。运行 [verify.py](verify.py) 可重算表 1、按群配对区间、相对改动降幅和公式（7）的等量随机对照。四组实际生成回答，保守组根据证据规则回放基线或联合组结果。数据只支持汇总核算，不含原消息、模型回答或评分请求。

The table has one row per anonymous group and arm. The arms are the six-signal baseline (`control`), term and proximity ablations (`facet`, `window`), joint proposal (`both`) and post hoc guarded replay (`guard`). D1–D3 count correct answers. Gains and losses compare each arm to control. Any and full describe final reference coverage. Changes count questions with modified initial evidence. Single-win, loss and tie counts restrict outcomes to one-record changes. Tokens sum successful chat calls. These aggregates support statistical checks only.

[GroupAssistBench](https://huggingface.co/datasets/tencent/GroupAssistBench/tree/a2f96cdc11087b4f8c18a2ebb2cab76f3ab77e4e/dataset) · [Offline selector](https://github.com/lrm-lab/MARS/tree/fa7326f7c7b2a918fd3e4bf95d3ef76fdacd8e37/experiments) · [Local integration](../../ledger/six.py) · [Selector](../../ledger/evidence_pack.py)

离线评测使用每题提问前的完整群历史。本地应用从最近 512 条可见记录和原两路候选中构造辅助特征，使用含事件标签的记录在各自对话里的相对顺序。两种输入有差异，不能用论文中的 74/180 代表应用或线上表现。
