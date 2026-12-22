# literature-review

An agent skill for Claude Code, Codex and other coding agents. It searches the scientific
literature and downloads full text, with figures and tables, straight into your local
Zotero, or into a folder plus a `library.ris` for Zotero, EndNote or Mendeley.

**It works with no API key, no VPN and no subscription.** Keys and institutional access
add more.

```
you:   find recent papers on TiFe hydrogen storage activation
agent: searches, shows a table with abstracts, recommends picks
you:   take 1, 3 and 7
agent: downloads them: text + figures + tables, PDFs, supplementary files → Zotero
```

[中文说明](#中文)

## Install: copy a prompt into your agent

**Full setup, with Zotero.** Works in Claude Code, Codex, or any agent with a shell:

```text
Install the literature-review skill from https://github.com/Hanrong-Huang/literature-review and set it up with me.
1. Clone it into my skills folder (Claude Code: ~/.claude/skills/literature-review; Codex: ~/.agents/skills/literature-review; other agents: wherever you keep skills or instructions).
2. Read its SETUP.md and follow it step by step: run the check, then ask me the setup questions one at a time. I may have no VPN or subscription; then set up the free sources and skip the rest.
3. Walk me through the API keys worth getting for me. Open the sign-up pages, save keys as permanent environment variables, and never write them into files.
4. If I use Zotero, connect my local Zotero: install zotero-cli and its skill, authorize it, and help me add the Find PDF plugin. Offer semantic search of my library.
5. Do everything you can yourself, and tell me exactly what to click when you can't.
6. Finish by running its selftest, fix anything that fails, then do a small search on my research topic and show me the result.
```

**Quick start, no keys and no Zotero:**

```text
Install the literature-review skill from https://github.com/Hanrong-Huang/literature-review into my skills folder (Claude Code: ~/.claude/skills/literature-review; Codex: ~/.agents/skills/literature-review). Install uv if I don't have it. Skip all API keys and Zotero for now: just run its check and selftest, then ask me for a topic, search it in the free sources that fit my field, and let me pick papers to download.
```

**Update:**

```text
Update my literature-review skill: run git pull in its folder, tell me what changed, then read its SETUP.md and run check and selftest. If there are new options I haven't set up, ask me about them one at a time.
```

### Or as a Claude Code plugin

```
/plugin install literature-review --marketplace Hanrong-Huang/literature-review
```

Then paste:

```text
Set up the literature-review skill with me: follow its SETUP.md step by step, run the check, and ask me the setup questions one at a time.
```

On older Claude Code versions, run
`/plugin marketplace add Hanrong-Huang/literature-review` and then
`/plugin install literature-review@literature-review-tools`. Plugin updates are
manual unless you turn on auto-update for this marketplace in `/plugin`.

## Then just ask

```text
Find the 20 most relevant papers on <topic> since 2020, show me a table with one line each, and recommend which to download.
```

```text
Start from this paper: <DOI>. Find what cites it, what it cites and what is similar, and tell me which ones matter for <my question>.
```

```text
Do a literature review on <topic>: search several sources, let me pick, download the full text into my Zotero collection "<name>", read the papers, and write a summary with citations.
```

```text
Which papers in my Zotero library discuss <question>? Quote the relevant passages with page numbers.
```

## What works with what

| | Nothing set up | + free keys | + institution |
|---|---|---|---|
| Search | OpenAlex, Crossref, Europe PMC (PubMed), arXiv, Semantic Scholar | larger quotas (OpenAlex, Semantic Scholar); Scopus (Elsevier key) | Scopus with abstracts; Web of Science (Expanded API key) |
| Similar, citing and cited papers | yes | | also from Web of Science |
| Open-access papers | arXiv, PMC, Europe PMC, repository PDFs | + Springer Nature OA with figures (Springer key) | |
| Elsevier subscription papers | | | full text + figures + tables + supplementary files (campus network/VPN, or insttoken) |
| Wiley subscription papers | | | publisher PDF (campus network/VPN + Wiley TDM token) |
| Any publisher you can open in your browser | | | PDF through your own signed-in browser, no VPN needed |

**Zotero (optional).** With Zotero 10+ running and
[zotero-cli](https://github.com/54yyyu/zotero-mcp) installed, papers are added to a
collection you name, with PDF, text and supplementary files. Files are linked (no Zotero
storage used) or copied into Zotero, so they sync to your other computers. The bundled
`zotero-plugin/` also lets Zotero's own *Find Available PDF* run for each new paper. No
Zotero account key is needed; a web API key is an optional alternative for older Zotero
versions. The companion zotero-cli skill lets the agent search your library (also by
meaning), read and annotate it.

Elsevier and Springer full text arrive as XML. The skill turns it into Markdown, which
is ideal for the agent to read, and prints a PDF from it with headless Chrome/Edge for
you to read. Publisher-typeset PDFs that the APIs don't serve can be fetched in a
browser by the agent (with your OK), and you solve any CAPTCHA yourself.

## Manual install

Needs [uv](https://docs.astral.sh/uv/) and git; Chrome or Edge is optional (for the
printed PDFs). Windows, macOS and Linux.

```bash
git clone https://github.com/Hanrong-Huang/literature-review ~/.claude/skills/literature-review
uv run ~/.claude/skills/literature-review/scripts/litflow.py check      # keys and access
uv run ~/.claude/skills/literature-review/scripts/litflow.py selftest   # whole workflow, PASS/FAIL per step
```

Everything is set with environment variables, all optional. [SETUP.md](SETUP.md) says
where to get each key.

| | |
|---|---|
| Free keys | `OPENALEX_API_KEY`, `S2_API_KEY`, `ELSEVIER_API_KEY`, `SPRINGER_OA_API_KEY` |
| Institutional | `ELSEVIER_INSTTOKEN`, `WILEY_TDM_TOKEN`, `WOS_API_KEY` |
| Settings | `LITFLOW_EMAIL` (turns on Unpaywall), `LITFLOW_HOME` (download folder), `LITFLOW_ZOTERO_FILES=import` (copy files into Zotero), `LITFLOW_INDEX=1` (update the semantic index after each fetch) |

## Using the script directly

```bash
litflow="uv run ~/.claude/skills/literature-review/scripts/litflow.py"
$litflow search "solid-state hydrogen storage" -n 20 --year-from 2020 --sort cited
$litflow search "protein folding" --source openalex,europepmc,arxiv             # merged, no duplicates
$litflow related 10.1016/j.ijhydene.2018.12.212 --mode citations
$litflow fetch ~/litflow/runs/<run> --only 1,4,7 --collection "Hydrogen/TiFe"   # into Zotero
$litflow fetch --dois 10.1002/er.1284 10.1007/s40820-023-01041-5
$litflow run "TiFe activation" -n 10 --collection "TiFe"                        # search + fetch all
$litflow attach <ZoteroKey> ~/Downloads/paper.pdf                               # add a PDF you downloaded
```

## Layout

```
SKILL.md                 what the agent does (workflow, sources, output)
SETUP.md                 guided first-time setup, run by the agent
scripts/litflow.py       the whole tool, one file (uv installs its two dependencies)
zotero-plugin/           optional Zotero plugin: Find Available PDF over a local endpoint
.claude-plugin/          marketplace entry for /plugin install
```

## Fair use

Bring your own keys and follow each publisher's text-and-data-mining terms. The skill
uses official APIs, open-access sources and your own browser access only. It never
bypasses CAPTCHAs or paywalls; when a site needs a human, it asks you.

## 中文

给 Claude Code、Codex 等 agent 用的文献调研 skill：搜文献、挑选、下载全文（含图表），直接存进本机
Zotero，或存成文件夹加 `library.ris`。**没有 API key、没有 VPN、没有学校订阅也能用**；有的话能拿到更多。

把下面的 prompt 复制给你的 agent 就行。

**完整安装（含 Zotero）：**

```text
请从 https://github.com/Hanrong-Huang/literature-review 安装 literature-review skill，并带我完成设置：
1. 克隆到我的 skills 文件夹（Claude Code 是 ~/.claude/skills/literature-review；Codex 是 ~/.agents/skills/literature-review；其他 agent 放到你存放 skill 或指令的位置）。
2. 阅读其中的 SETUP.md，按步骤进行：先运行 check，再一次问我一个设置问题。我可能没有 VPN 或学校订阅，那就只配置免费来源，其余跳过。
3. 带我获取值得申请的 API key。注册页面由你打开，key 存成永久环境变量，不要写进任何文件。
4. 如果我用 Zotero，帮我连好本机 Zotero：安装 zotero-cli 和它的 skill，完成授权，并教我装上 Find PDF 插件；再问我要不要开启文献库的语义搜索。
5. 你能做的都自己做，做不了的告诉我具体点哪里。
6. 最后运行 selftest 测试整个流程，有失败的就修好，再用我的研究方向做一次小检索，给我看结果。
```

**快速开始（不要 key，不要 Zotero）：**

```text
请把 https://github.com/Hanrong-Huang/literature-review 这个 skill 安装到我的 skills 文件夹（Claude Code 是 ~/.claude/skills/literature-review；Codex 是 ~/.agents/skills/literature-review）。没有 uv 就先装上。API key 和 Zotero 先全部跳过，只运行 check 和 selftest，然后问我研究主题，用适合我领域的免费来源检索，让我挑选要下载的论文。
```

**更新：**

```text
请更新我的 literature-review skill：在它的文件夹里 git pull，告诉我有什么变化，再阅读 SETUP.md，运行 check 和 selftest。如果有我还没设置的新选项，一次问我一个。
```

**日常使用：**

```text
帮我找 2020 年以来关于 <主题> 最相关的 20 篇论文，列成表格，每篇一句话概括，并推荐哪些值得下载。
```

```text
从这篇论文出发：<DOI>。找出引用它的、它引用的和相似的论文，告诉我哪些对 <我的问题> 最重要。
```

```text
帮我做一个关于 <主题> 的文献综述：用多个来源检索，让我挑选，把全文下载到 Zotero 的「<分类名>」里，读完后写一份带引用的总结。
```

```text
我的 Zotero 文献库里哪些论文讨论了 <问题>？引用原文并注明页码。
```

## License

MIT
