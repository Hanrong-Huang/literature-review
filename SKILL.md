---
name: literature-review
description: Search the scientific literature (Scopus, Web of Science, OpenAlex, Semantic Scholar, Crossref, Europe PMC/PubMed, arXiv) and get full text from Elsevier, Wiley, Springer Nature and open-access sources, with figures and tables, into the user's Zotero library or a folder plus library.ris. Works without any key, VPN or subscription. Use whenever the user asks to search for, find, collect or download papers or related work, expand from a key paper (similar / citing / references), or build a reading list or literature review — e.g. "find papers on", "related work", "literature review", 搜文献, 查文献, 找相关文献, 找论文, 文献调研, 综述. For questions about papers already in Zotero, use the zotero-cli skill instead, if it is installed.
---

# Literature review

One script does search → pick → download → Zotero:
`uv run "${CLAUDE_SKILL_DIR}/scripts/litflow.py" <command>` (`--help` lists every option;
`${CLAUDE_SKILL_DIR}` is this skill's folder, so use that path if your agent doesn't
fill it in).
First time here, or `check` shows problems? Follow [SETUP.md](SETUP.md) with the user.
If something that used to work fails, run `selftest`: it reports PASS, FAIL or SKIP for
every step, with a hint for each failure.

## Workflow

1. **Check**: run `check`. It shows which keys are set and what full text actually
   works from this network. Missing keys are fine: every step has a source that needs
   none. If Elsevier subscription full text says "no" and the user has institutional
   access, mention their campus network or VPN once. Without either, a browser signed in
   to their institution can still get the PDFs (step 6). If the user works with Zotero
   and it isn't running, ask them to open it.
2. **Search**: `search "<query>" -n 20`, adding `--year-from` or `--sort cited|date`
   when useful. The default uses Scopus when an Elsevier key is set, then OpenAlex, then
   Crossref. See "Choosing sources" for the others. To expand from a key paper:
   `related <DOI> --mode similar|citations|references`.
3. **Pick**: show the numbered results as a compact table (year, journal, citations,
   one-line gist from the abstract) and recommend which to keep. Wait for the user's
   choice unless they already said "all" or gave clear criteria.
4. **Fetch**: `fetch <run_dir> --only 1,4,7`, or `fetch --dois <DOI> ...`. If `check`
   shows Zotero ready, add `--collection "<topic>"` (nested paths like
   `Hydrogen/TiFe` work; `--tag` adds a tag). Each paper then goes into the user's
   Zotero with its best PDF, the Markdown text and any supplementary files. If the Find
   PDF plugin is installed, Zotero's own *Find Available PDF* is tried for papers that
   have no PDF yet. Re-running is safe: nothing is attached twice.
   `run "<query>" ...` does search and fetch in one go, for "just get them all".
5. **Report**: how many papers got full text and in what form, and the missing ones
   with the reason. Without Zotero, give the path of `library.ris` (in Zotero:
   File → Import, which attaches the PDFs). Offer to read or summarise the papers;
   prefer the `.md` files, whose text and tables are cleaner than PDF text.
6. **Browser fallback**, only if the user wants publisher PDFs that the script couldn't
   get, and only if you have a browser tool. Ask once first, listing the papers.
   - Prefer the user's own browser (e.g. Claude in Chrome): it carries their
     institutional sign-in, so it works off campus without a VPN. Ask them to set it to
     download PDFs (Chrome: `chrome://settings/content/pdfDocuments`), since a built-in
     PDF viewer usually can't be driven. If several browsers are connected, use the one
     signed in to their institution. Without an institution, only open-access papers
     can be fetched this way.
   - List the downloads folder. Open `https://doi.org/<DOI>` and decline non-essential
     cookies. If the page offers "Access through <institution>", click it: an existing
     single sign-on passes without a password. Never type a password; if a login page
     appears, ask the user. Then click the page's own PDF / Download button. Use no
     scripted fetches or other tricks.
   - Find the new file by comparing against that listing, and check that it starts with
     `%PDF-` and the page count fits the article.
     With Zotero: `attach <itemKey> <file> --name <doi_with_underscores>.pdf`. It copies
     the file into Zotero and trashes the item's printed PDF, unless that has
     annotations. You may then delete the download.
     Without Zotero: move it to
     `papers/<doi_with_underscores>/<doi_with_underscores>.pdf` in the run folder, then
     run `ris <run_dir>`.
   - **On a CAPTCHA or "are you a robot" page, never solve or bypass it**, even if the
     user says to. Ask them to complete it in the browser, then continue. ScienceDirect
     usually shows one, once per browser.

## Choosing sources

| `--source` | Good for | Needs |
|---|---|---|
| `auto` (default) | first that answers: Scopus (if a key is set), OpenAlex, Crossref | nothing |
| `openalex` | every field, with abstracts | nothing (a free key gives a much larger quota) |
| `europepmc` | medicine and life science: PubMed plus preprints | nothing |
| `arxiv` | physics, maths, computer science preprints; no citation counts | nothing |
| `crossref` | the widest DOI coverage; few abstracts | nothing |
| `s2` | Semantic Scholar relevance ranking | nothing, but often busy without a free key |
| `scopus` | curated journals, `TITLE-ABS-KEY(...)` syntax | free Elsevier key |
| `wos` | Web of Science Core Collection, `TS= TI= AU= SO=` syntax | institutional Expanded API key |

Join sources with commas to merge them without duplicates, e.g.
`--source openalex,europepmc,arxiv` for a thorough search (`-n` counts per source).
Without a Scopus or WoS key, do that for literature reviews, and match the sources to
the field.

`related` uses OpenAlex, then Semantic Scholar if OpenAlex has nothing. `--source s2` or
`--source wos` picks one for citations and references. With a WoS key, listings from
other sources also show `wos=N`, the Web of Science times-cited (`--no-wos` skips it).
There are no journal impact factors, so don't promise any.

## What each full-text source gives

| Source | Needs | You get |
|---|---|---|
| Open access (any publisher) | nothing | arXiv or PMC PDF, Europe PMC text with figures, or a repository PDF |
| Zotero *Find Available PDF* | Zotero + the bundled plugin | PDF, when Zotero finds one |
| Springer Nature | free Open Access API key | open-access articles as Markdown with figures and tables, plus a printed PDF |
| Elsevier | API key + institutional network, or an insttoken | full text as Markdown with figures and tables, a PDF printed from it, plus the accepted-manuscript PDF and supplementary files when Elsevier lists them |
| Wiley | TDM token + institutional subscription | publisher PDF |

Sites that block scripts (MDPI and some others) are reported as `-> browser`. The
printed PDF's pagination is not the journal's, so cite page numbers from the publisher
PDF.

## Zotero details

- Files are linked where they were downloaded by default. With `--zotero-import` (or
  `LITFLOW_ZOTERO_FILES=import`) they are copied into Zotero's own storage, so they sync
  to the user's other computers. A linked file breaks if the run folder is moved.
- `--index` (or `LITFLOW_INDEX=1`) updates zotero-cli's semantic search index after a
  fetch. Don't run two index updates at once, e.g. from two agents.
- To search or read what is already in the library, use the `zotero-cli` skill.

## Output

```
$LITFLOW_HOME/runs/<time>_<query>/     (default ~/litflow)
  results.json, .csv    search results (numbered as shown)
  fetch_report.csv      what each paper got, and why not
  library.ris           import into Zotero / EndNote / Mendeley
  papers/<doi>/         <doi>.pdf | .accepted.pdf | .rendered.pdf, <doi>.md, figs/, supplementary/
```
