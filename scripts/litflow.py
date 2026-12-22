# /// script
# requires-python = ">=3.10"
# dependencies = ["requests", "markdown"]
# ///
"""litflow: search the literature and download full text (Elsevier, Wiley, Springer, open access).

  check                                   which keys are set and what full text you can actually get
  search "query" [-n 20] [--year-from Y] [--sort relevance|cited|date] [--source SOURCE[,SOURCE...]]
         sources: auto, scopus, wos, openalex, s2, crossref, europepmc, arxiv
  related DOI [--mode similar|citations|references] [--source auto|openalex|s2|wos] [-n 20]
  fetch RUN_DIR [--only 1,3,5]            download full text for (some of) a search's results
  fetch --dois DOI [DOI ...]              (add --collection NAME to put papers into Zotero)
  run "query" ...                         search + fetch everything found
  attach KEY FILE [--name NAME]           attach a local file (browser download) to a Zotero item
  ris RUN_DIR                             rebuild library.ris (e.g. after adding PDFs by hand)
  selftest [--keep]                       run the whole workflow on known papers, report PASS/FAIL

Run with:  uv run <this file> <command> ...      Results go to $LITFLOW_HOME (default ~/litflow).

Full text per paper, first hit wins:
  Elsevier  -> full-text XML -> Markdown with figures and tables, plus a PDF printed from it
               (and the accepted-manuscript PDF and supplementary files when Elsevier lists them)
  Wiley     -> TDM API -> publisher PDF
  Springer  -> open-access JATS XML -> Markdown with figures and tables, plus a printed PDF
  any       -> open-access copy: arXiv, PMC PDF, Europe PMC XML, or a repository PDF found by
               OpenAlex, Unpaywall (needs LITFLOW_EMAIL) or Semantic Scholar
  Zotero    -> its own Find Available PDF, with --collection and the bundled plugin
Subscription content (Elsevier, Wiley) needs your institution's network/VPN or, for Elsevier,
an institutional token (ELSEVIER_INSTTOKEN). Everything else works from anywhere.
"""
from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]


# ------------------------------------------------------------------ config
def env(name: str) -> str:
    """Environment variable. On Windows, also the saved user variables (for shells started before
    they were set), unless LITFLOW_NO_REGISTRY=1."""
    v = os.environ.get(name, "")
    if not v and sys.platform == "win32" and not os.environ.get("LITFLOW_NO_REGISTRY"):
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                v = str(winreg.QueryValueEx(k, name)[0])
        except OSError:
            v = ""
    return v


KEYS = {n: env(n) for n in ("ELSEVIER_API_KEY", "ELSEVIER_INSTTOKEN", "WILEY_TDM_TOKEN",
                             "SPRINGER_OA_API_KEY", "OPENALEX_API_KEY", "S2_API_KEY", "WOS_API_KEY")}
EMAIL = env("LITFLOW_EMAIL")  # optional; polite contact for OpenAlex/Crossref, required by Unpaywall
HOME = Path(env("LITFLOW_HOME") or Path.home() / "litflow")
ELSEVIER = ("10.1016/",)
WILEY = ("10.1002/", "10.1111/", "10.1113/", "10.1046/")
SPRINGER = ("10.1007/", "10.1038/", "10.1186/", "10.1140/", "10.1557/")
SCOPUS_FIELD = re.compile(r"\b(TITLE|ABS|KEY|TITLE-ABS-KEY|AUTH|AUTHOR-NAME|SRCTITLE|DOI|PUBYEAR|AFFIL|ALL|"
                          r"AUTHKEY|LANGUAGE|DOCTYPE|SUBJAREA|OPENACCESS|PUBLISHER)\s*\(", re.I)
WOS_URL = "https://api.clarivate.com/api/wos"  # Web of Science Expanded API
WOS_FIELD = re.compile(r"\b(TS|TI|AB|AU|AI|SO|DO|PY|OG|DT|IS|UT|PMID|FPY|VL|PG|CS|TA)\s*=", re.I)
S2_URL = "https://api.semanticscholar.org/graph/v1/paper"
EPMC_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest"
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36"}
PMC_S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"  # NIH PMC open-access dataset (PDF, XML, images)


def log(msg: str = "") -> None:
    print(msg, flush=True)


def safe_name(doi: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", doi)


def els_headers(accept: str = "application/json") -> dict:
    h = {"X-ELS-APIKey": KEYS["ELSEVIER_API_KEY"], "Accept": accept}
    if KEYS["ELSEVIER_INSTTOKEN"]:
        h["X-ELS-Insttoken"] = KEYS["ELSEVIER_INSTTOKEN"]
    return h


def oa_params(**p) -> dict:
    if KEYS["OPENALEX_API_KEY"]:
        p["api_key"] = KEYS["OPENALEX_API_KEY"]
    if EMAIL:
        p["mailto"] = EMAIL
    return p


def download(url: str, dest: Path, headers: dict | None = None, max_mb: int = 80) -> bool:
    try:
        r = requests.get(url, headers=headers or {}, timeout=180)
        if r.status_code != 200 or not r.content or len(r.content) > max_mb * 2 ** 20:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(r.content)
        return True
    except requests.RequestException:
        return False


# ------------------------------------------------------------------ search
def row(doi: str = "", title: str = "", author: str = "", journal: str = "", year: Any = "",
        cited: Any = 0, oa: Any = False, abstract: str = "") -> dict:
    return {"doi": doi, "title": title, "first_author": author, "journal": journal, "year": str(year or ""),
            "cited_by": int(cited or 0), "open_access": bool(oa), "abstract": abstract}


def scopus_search(query: str, n: int, year_from: int | None, sort: str) -> list[dict]:
    q = query if SCOPUS_FIELD.search(query) else f"TITLE-ABS-KEY({query})"
    if year_from:
        q += f" AND PUBYEAR > {year_from - 1}"
    sort_by = {"relevance": "relevancy", "cited": "-citedby-count", "date": "-coverDate"}[sort]
    rows: list[dict] = []
    start, total, view = 0, "?", "COMPLETE"  # COMPLETE has abstracts but needs institutional access
    while len(rows) < n:
        r = requests.get("https://api.elsevier.com/content/search/scopus", headers=els_headers(), timeout=60,
                         params={"query": q, "start": start, "count": min(25, n - len(rows)),
                                 "sort": sort_by, "view": view})
        if r.status_code in (401, 403) and view == "COMPLETE":
            view = "STANDARD"
            continue
        r.raise_for_status()
        res = r.json()["search-results"]
        total = res.get("opensearch:totalResults", "?")
        entries = res.get("entry", [])
        if not entries or "error" in entries[0]:
            break
        rows += [row(e.get("prism:doi", ""), e.get("dc:title", ""), e.get("dc:creator", ""),
                     e.get("prism:publicationName", ""), e.get("prism:coverDate", "")[:4], e.get("citedby-count"),
                     e.get("openaccess") in ("1", 1, True), re.sub(r"\s*©.*$", "", e.get("dc:description") or ""))
                 for e in entries]
        start += len(entries)
        if start >= int(total):
            break
    log(f"Scopus: {q}  ->  {total} hits, showing {len(rows)}")
    return rows


def openalex_rows(results: list[dict]) -> list[dict]:
    out = []
    for w in results:
        inv = w.get("abstract_inverted_index") or {}
        abstract = " ".join(x for _, x in sorted((p, word) for word, ps in inv.items() for p in ps))
        out.append(row((w.get("doi") or "").removeprefix("https://doi.org/"), w.get("title") or "",
                       ((w.get("authorships") or [{}])[0].get("author") or {}).get("display_name", ""),
                       (((w.get("primary_location") or {}).get("source")) or {}).get("display_name", ""),
                       w.get("publication_year"), w.get("cited_by_count"),
                       (w.get("open_access") or {}).get("is_oa"), abstract))
    return out


OA_SELECT = ("doi,title,publication_year,cited_by_count,open_access,authorships,primary_location,"
             "abstract_inverted_index")


def openalex_works(n: int, sort: str | None = None, **params) -> list[dict]:
    p = oa_params(per_page=min(n, 200), select=OA_SELECT, **params)
    if sort:
        p["sort"] = sort
    r = requests.get("https://api.openalex.org/works", params=p, timeout=60)
    r.raise_for_status()
    return openalex_rows(r.json().get("results", []))


def openalex_search(query: str, n: int, year_from: int | None, sort: str) -> list[dict]:
    filt = f"from_publication_date:{year_from}-01-01" if year_from else None
    s = {"relevance": None, "cited": "cited_by_count:desc", "date": "publication_date:desc"}[sort]
    rows = openalex_works(n, s, search=query, **({"filter": filt} if filt else {}))
    log(f"OpenAlex: {query}  ->  showing {len(rows)}")
    return rows


def clean(s: Any) -> str:
    """Plain text from an API field that may hold HTML/JATS tags and entities."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html_lib.unescape(str(s or "")))).strip()


def as_list(x: Any) -> list:
    return x if isinstance(x, list) else [x] if x else []


def s2_get(url: str, params: dict) -> requests.Response:
    """Semantic Scholar GET with exponential backoff on 429 (their terms ask for it). Without a key
    the shared pool is often full, so give up sooner."""
    h = {"x-api-key": KEYS["S2_API_KEY"]} if KEYS["S2_API_KEY"] else {}
    tries = 5 if h else 3
    for i in range(tries):
        r = requests.get(url, params=params, headers=h, timeout=60)
        if r.status_code != 429 or i == tries - 1:
            break
        time.sleep(2 ** i)
    return r


S2_FIELDS = "title,externalIds,venue,year,citationCount,isOpenAccess,authors,abstract"


def s2_row(p: dict) -> dict:
    ids = p.get("externalIds") or {}
    doi = ids.get("DOI") or (f"10.48550/arXiv.{ids['ArXiv']}" if ids.get("ArXiv") else "")
    return row(doi, p.get("title") or "", ((p.get("authors") or [{}])[0] or {}).get("name", ""), p.get("venue") or "",
               p.get("year"), p.get("citationCount"), p.get("isOpenAccess"), p.get("abstract") or "")


def s2_search(query: str, n: int, year_from: int | None, sort: str) -> list[dict]:
    p = {"query": query, "limit": min(n, 100), "fields": S2_FIELDS}
    if year_from:
        p["year"] = f"{year_from}-"
    r = s2_get(f"{S2_URL}/search", p)
    r.raise_for_status()
    rows = [s2_row(x) for x in r.json().get("data") or []]
    log(f"Semantic Scholar: {query}  ->  {r.json().get('total', '?')} hits, showing {len(rows)}")
    return resort(rows, sort)


def s2_related(doi: str, n: int, mode: str) -> list[dict]:
    r = s2_get(f"{S2_URL}/DOI:{doi}/{mode}", {"limit": min(n, 1000), "fields": S2_FIELDS})
    r.raise_for_status()
    k = "citingPaper" if mode == "citations" else "citedPaper"
    return resort([s2_row(x[k]) for x in r.json().get("data") or [] if x.get(k)], "cited")


def crossref_search(query: str, n: int, year_from: int | None, sort: str) -> list[dict]:
    p: dict[str, Any] = {"query.bibliographic": query, "rows": min(n, 200), "filter": "type:journal-article",
                         "sort": {"relevance": "relevance", "cited": "is-referenced-by-count", "date": "published"}[sort],
                         "select": "DOI,title,author,container-title,issued,is-referenced-by-count,abstract"}
    if year_from:
        p["filter"] += f",from-pub-date:{year_from}"
    if EMAIL:
        p["mailto"] = EMAIL
    r = requests.get("https://api.crossref.org/works", params=p, timeout=60)
    r.raise_for_status()
    rows = []
    for x in r.json()["message"].get("items", []):
        a = (x.get("author") or [{}])[0]
        rows.append(row(x.get("DOI", ""), clean((x.get("title") or [""])[0]),
                        " ".join(filter(None, [a.get("given"), a.get("family") or a.get("name")])),
                        clean((x.get("container-title") or [""])[0]),
                        ((x.get("issued") or {}).get("date-parts") or [[""]])[0][0],
                        x.get("is-referenced-by-count"), False, clean(x.get("abstract"))))
    log(f"Crossref: {query}  ->  showing {len(rows)}")
    return rows


def europepmc_search(query: str, n: int, year_from: int | None, sort: str) -> list[dict]:
    """Europe PMC: PubMed plus life-science preprints, with abstracts."""
    q = f"({query})" + (f" AND FIRST_PDATE:[{year_from}-01-01 TO 3000-01-01]" if year_from else "")
    p = {"query": q, "format": "json", "resultType": "core", "pageSize": min(n, 1000),
         "sort": {"relevance": "", "cited": "CITED desc", "date": "P_PDATE_D desc"}[sort]}
    r = requests.get(f"{EPMC_URL}/search", params=p, timeout=60)
    r.raise_for_status()
    rows = [row(x.get("doi", ""), clean(x.get("title")).rstrip("."), (x.get("authorString") or "").split(",")[0].rstrip("."),
                ((x.get("journalInfo") or {}).get("journal") or {}).get("title", "") or (x.get("bookOrReportDetails") or {}).get("publisher", ""),
                x.get("pubYear"), x.get("citedByCount"), x.get("isOpenAccess") == "Y", clean(x.get("abstractText")))
            for x in r.json()["resultList"]["result"]]
    log(f"Europe PMC: {q}  ->  {r.json().get('hitCount', '?')} hits, showing {len(rows)}")
    return rows


def arxiv_search(query: str, n: int, year_from: int | None, sort: str) -> list[dict]:
    """arXiv preprints. It has no citation counts, so 'cited' falls back to relevance."""
    q = query if re.search(r"\b(all|ti|au|abs|cat|jr|id):", query) else " AND ".join(
        f"all:{w}" for w in re.findall(r'"[^"]+"|[^\s"]+', query))
    if year_from:
        q = f"({q}) AND submittedDate:[{year_from}01010000 TO 300001010000]"
    r = requests.get("https://export.arxiv.org/api/query", timeout=60, params={
        "search_query": q, "max_results": min(n, 200), "sortBy": "submittedDate" if sort == "date" else "relevance"})
    r.raise_for_status()
    ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    rows = []
    for e in ET.fromstring(r.content).findall("a:entry", ns):
        t = lambda tag: clean(e.findtext(tag, "", ns))
        aid = re.sub(r"v\d+$", "", t("a:id").split("/abs/")[-1])
        rows.append(row(f"10.48550/arXiv.{aid}", t("a:title"), t("a:author/a:name"), t("x:journal_ref") or "arXiv",
                        t("a:published")[:4], 0, True, t("a:summary")))
    log(f"arXiv: {q}  ->  showing {len(rows)}")
    return rows


# Web of Science (Expanded API, needs an institutional key)
def wos_get(path: str, params: dict) -> requests.Response:
    """Expanded API call; retries the server errors it gives now and then."""
    for attempt in (1, 2, 3):
        r = requests.get(f"{WOS_URL}{path}", headers={"X-ApiKey": KEYS["WOS_API_KEY"]},
                         params={"databaseId": "WOS", **params}, timeout=90)
        if r.status_code < 500 or attempt == 3:
            break
        time.sleep(2 * attempt)
    return r


def wos_recs(r: requests.Response) -> list[dict]:
    recs = ((r.json().get("Data") or {}).get("Records") or {}).get("records") or {}  # "" when nothing matches
    return recs.get("REC") or []


def wos_row(rec: dict) -> dict:
    s, d = rec.get("static_data") or {}, rec.get("dynamic_data") or {}
    summary = s.get("summary") or {}
    titles = {t["type"]: t["content"] for t in as_list((summary.get("titles") or {}).get("title"))}
    ids = {i["type"]: i["value"] for i in as_list(((d.get("cluster_related") or {}).get("identifiers") or {}).get("identifier"))}
    names = as_list((summary.get("names") or {}).get("name"))
    tc = {c["coll_id"]: c["local_count"] for c in as_list(((d.get("citation_related") or {}).get("tc_list") or {}).get("silo_tc"))}
    ab = ((s.get("fullrecord_metadata") or {}).get("abstracts") or {}).get("abstract", {}).get("abstract_text", {}).get("p", "")
    pub = summary.get("pub_info") or {}
    return {**row(ids.get("doi") or ids.get("xref_doi", ""), clean(titles.get("item")),
                  names[0].get("display_name", "") if names else "", titles.get("source", ""), pub.get("pubyear"),
                  tc.get("WOS"), pub.get("journal_oas_gold") == "Y", clean(" ".join(map(str, as_list(ab))))),
            "wos_uid": rec.get("UID", "")}


def wos_search(query: str, n: int, year_from: int | None, sort: str) -> list[dict]:
    q = query if WOS_FIELD.search(query) else f"TS=({query})"
    if year_from:
        q += f" AND PY=({year_from}-{dt.date.today().year + 1})"
    sort_by = {"relevance": "RS+D", "cited": "TC+D", "date": "PY+D"}[sort]
    rows: list[dict] = []
    first, total = 1, 0
    while len(rows) < n:
        r = wos_get("", {"usrQuery": q, "count": min(100, n - len(rows)), "firstRecord": first, "sortField": sort_by})
        r.raise_for_status()
        total = int((r.json().get("QueryResult") or {}).get("RecordsFound") or 0)
        page = [wos_row(x) for x in wos_recs(r)]
        rows += page
        first += len(page)
        if not page or first > total:
            break
    log(f"Web of Science: {q}  ->  {total} hits, showing {len(rows)}")
    return rows


def wos_related(doi: str, n: int, mode: str) -> list[dict]:
    """Citing papers (with abstracts) or the paper's own reference list (without)."""
    r = wos_get("", {"usrQuery": f"DO=({doi})", "count": 1})
    r.raise_for_status()
    recs = wos_recs(r)
    if not recs:
        sys.exit(f"{doi} not found in Web of Science")
    rows: list[dict] = []
    first = 1
    while len(rows) < n:
        r = wos_get("/citing" if mode == "citations" else "/references",
                    {"uniqueId": recs[0]["UID"], "count": min(100, n - len(rows)), "firstRecord": first})
        r.raise_for_status()
        total = int((r.json().get("QueryResult") or {}).get("RecordsFound") or 0)
        page = [wos_row(x) for x in wos_recs(r)] if mode == "citations" else [
            {**row(x.get("DOI", ""), clean(x.get("CitedTitle")), x.get("CitedAuthor", ""), x.get("CitedWork", ""),
                   x.get("Year"), x.get("TimesCited")), "wos_uid": x.get("UID", "")} for x in as_list(r.json().get("Data"))]
        rows += page
        first += len(page)
        if not page or first > total:
            break
    return resort(rows, "cited")


def add_wos_citations(rows: list[dict]) -> None:
    """Add Web of Science times-cited (wos_cited) to rows from other sources, 50 DOIs per call."""
    need = [r for r in rows if r["doi"] and "wos_uid" not in r]
    for i in range(0, len(need), 50):
        chunk = need[i:i + 50]
        try:
            r = wos_get("", {"usrQuery": "DO=(" + " OR ".join(f'"{x["doi"]}"' for x in chunk) + ")", "count": 100})
            r.raise_for_status()
            found = {(w := wos_row(x))["doi"].lower(): w["cited_by"] for x in wos_recs(r)}
            for x in chunk:
                if x["doi"].lower() in found:
                    x["wos_cited"] = found[x["doi"].lower()]
        except (requests.RequestException, KeyError, ValueError, AttributeError) as e:
            log(f"(Web of Science times-cited unavailable: {why(e)})")
            return


def why(e: Exception) -> str:
    """Short reason for a failed request, without the URL (it can hold an API key)."""
    resp = getattr(e, "response", None)
    return f"HTTP {resp.status_code}" if resp is not None else type(e).__name__


def resort(rows: list[dict], sort: str) -> list[dict]:
    if sort == "relevance":
        return rows
    return sorted(rows, key=lambda r: r["cited_by"] if sort == "cited" else int(r["year"] or 0), reverse=True)


def merge(lists: list[list[dict]]) -> list[dict]:
    """Interleave several result lists and drop duplicates (same DOI, or same title)."""
    out: list[dict] = []
    seen: set[str] = set()
    for i in range(max(map(len, lists), default=0)):
        for r in (x[i] for x in lists if i < len(x)):
            ids = {r["doi"].lower(), re.sub(r"\W+", "", r["title"].lower())} - {""}
            if not ids & seen:
                out.append(r)
            seen |= ids
    return out


def add_abstracts(rows: list[dict]) -> None:
    """Fill missing abstracts: OpenAlex in batches, then Scopus one by one (OpenAlex lacks Elsevier's)."""
    need = [r for r in rows if r["doi"] and not r["abstract"]]
    for i in range(0, len(need), 50):
        chunk = need[i:i + 50]
        try:
            got = {r["doi"].lower(): r["abstract"] for r in
                   openalex_works(50, filter="doi:" + "|".join(x["doi"] for x in chunk))}
            for x in chunk:
                x["abstract"] = got.get(x["doi"].lower(), "")
        except requests.RequestException as e:
            log(f"(OpenAlex abstracts unavailable: {why(e)})")
    if not KEYS["ELSEVIER_API_KEY"]:
        return
    for x in (r for r in need if not r["abstract"]):
        try:
            r = requests.get(f"https://api.elsevier.com/content/abstract/doi/{x['doi']}",
                             params={"field": "description"}, headers=els_headers(), timeout=30)
            if r.ok:
                desc = r.json()["abstracts-retrieval-response"]["coredata"].get("dc:description") or ""
                x["abstract"] = re.sub(r"\s*©.*$", "", desc).strip()
        except (requests.RequestException, KeyError, ValueError):
            pass


def openalex_related(doi: str, n: int, mode: str) -> list[dict]:
    """OpenAlex: related works, papers citing this one, or its references."""
    r = requests.get(f"https://api.openalex.org/works/doi:{doi}", params=oa_params(), timeout=30)
    r.raise_for_status()
    w = r.json()
    wid = w["id"].rsplit("/", 1)[-1]
    if mode == "citations":
        return openalex_works(n, "cited_by_count:desc", filter=f"cites:{wid}")
    ids = [u.rsplit("/", 1)[-1] for u in w.get("related_works" if mode == "similar" else "referenced_works", [])]
    rows: list[dict] = []
    for i in range(0, len(ids[:200]), 50):
        rows += openalex_works(50, filter="openalex:" + "|".join(ids[i:i + 50]))
    return resort(rows, "cited")[:n]


def related(doi: str, n: int, mode: str, source: str = "auto") -> list[dict]:
    if source == "wos":
        return wos_related(doi, n, mode)
    if source == "s2":
        return s2_related(doi, n, mode)
    try:
        rows = openalex_related(doi, n, mode)
        reason = "nothing found"
    except requests.RequestException as e:
        if source == "openalex" or mode == "similar":
            raise
        rows, reason = [], why(e)
    if not rows and source == "auto" and mode != "similar":
        log(f"(OpenAlex: {reason}; trying Semantic Scholar)")
        rows = s2_related(doi, n, mode)
    return rows


def save_and_show(rows: list[dict], label: str, args) -> Path:
    if not args.no_abstracts:
        add_abstracts(rows)
    if KEYS["WOS_API_KEY"] and not args.no_wos:
        add_wos_citations(rows)
    run_dir = Path(args.out) if args.out else HOME / "runs" / (
        f"{dt.datetime.now():%Y%m%d-%H%M}_" + (re.sub(r"[^A-Za-z0-9]+", "-", label).strip("-")[:40] or "query"))
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "query.txt").write_text(label, encoding="utf-8")
    (run_dir / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(run_dir / "results.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["n", *row(), "wos_cited", "wos_uid"])
        w.writeheader()
        w.writerows({"n": i, **r} for i, r in enumerate(rows, 1))
    for i, r in enumerate(rows, 1):
        wos = f" wos={r['wos_cited']:<4}" if "wos_cited" in r else ""
        log(f"{i:>3}. [{r['year']}] {'OA' if r['open_access'] else '  '} cit={r['cited_by']:<4}{wos} {r['title']}")
        log(f"      {r['first_author']} | {r['journal']} | {r['doi'] or 'no DOI'}")
        if r["abstract"]:
            a = r["abstract"][:300] + ("…" if len(r["abstract"]) > 300 else "")
            log(textwrap.fill(a, 110, initial_indent="      ", subsequent_indent="      "))
        log()
    log(f"run dir: {run_dir}")
    return run_dir


SOURCES = {"scopus": scopus_search, "wos": wos_search, "openalex": openalex_search, "s2": s2_search,
           "crossref": crossref_search, "europepmc": europepmc_search, "arxiv": arxiv_search}
SOURCE_KEY = {"scopus": "ELSEVIER_API_KEY", "wos": "WOS_API_KEY"}  # the others work without a key


def do_search(args) -> list[dict]:
    """One source, several merged ('openalex,arxiv'), or auto: the first of Scopus (with a key),
    OpenAlex and Crossref that answers."""
    names = [s.strip() for s in args.source.lower().split(",") if s.strip()]
    auto = names == ["auto"]
    if auto:
        names = (["scopus"] if KEYS["ELSEVIER_API_KEY"] else []) + ["openalex", "crossref"]
    for s in names:
        if s not in SOURCES:
            sys.exit(f"unknown source '{s}'; choose from auto, {', '.join(SOURCES)}")
        if s in SOURCE_KEY and not KEYS[SOURCE_KEY[s]]:
            sys.exit(f"{SOURCE_KEY[s]} is not set (see SETUP.md); openalex, s2, crossref, europepmc and arxiv need no key")
    lists = []
    for s in names:
        try:
            lists.append(SOURCES[s](args.query, args.n, args.year_from, args.sort))
            if auto:
                break
        except requests.RequestException as e:
            log(f"({s} unavailable: {why(e)}{'; trying the next source' if auto and s != names[-1] else ''})")
    if not lists:
        sys.exit("no search source answered; try again later or another --source")
    return lists[0] if len(lists) == 1 else resort(merge(lists), args.sort)


def cmd_search(args) -> int:
    save_and_show(do_search(args), args.query, args)
    return 0


def cmd_related(args) -> int:
    if args.source == "wos" and not KEYS["WOS_API_KEY"]:
        sys.exit("WOS_API_KEY is not set (see SETUP.md)")
    if args.source in ("wos", "s2") and args.mode == "similar":
        sys.exit("'similar' comes from OpenAlex only; drop --source, or use --mode citations|references")
    try:
        rows = related(args.doi, args.n, args.mode, args.source)
    except requests.RequestException as e:
        sys.exit(f"related papers unavailable: {why(e)}")
    save_and_show(rows, f"{args.mode} of {args.doi}", args)
    return 0


# ------------------------------------------------------------------ publishers
_last_wiley = 0.0


def wiley_pdf(doi: str, dest: Path) -> str:
    global _last_wiley
    if not KEYS["WILEY_TDM_TOKEN"]:
        return "no Wiley token"
    time.sleep(max(0.0, 10.5 - (time.time() - _last_wiley)))  # Wiley allows 60 requests / 10 min
    _last_wiley = time.time()
    r = requests.get(f"https://api.wiley.com/onlinelibrary/tdm/v1/articles/{urllib.parse.quote(doi, safe='')}",
                     headers={"Wiley-TDM-Client-Token": KEYS["WILEY_TDM_TOKEN"]}, timeout=120)
    if r.status_code == 200 and r.content[:5] == b"%PDF-":
        dest.write_bytes(r.content)
        return "ok"
    return f"wiley http {r.status_code}"


def elsevier_xml(doi: str, dest: Path) -> str:
    if not KEYS["ELSEVIER_API_KEY"]:
        return "no Elsevier key"
    r = requests.get(f"https://api.elsevier.com/content/article/doi/{doi}", params={"view": "FULL"},
                     headers=els_headers("text/xml"), timeout=120)
    if r.status_code != 200:
        return f"elsevier http {r.status_code}"
    dest.write_bytes(r.content)
    return "ok"


def springer_oa_xml(doi: str, dest: Path) -> str:
    if not KEYS["SPRINGER_OA_API_KEY"]:
        return "no Springer key"
    r = requests.get("https://api.springernature.com/openaccess/jats",
                     params={"q": f"doi:{doi}", "api_key": KEYS["SPRINGER_OA_API_KEY"]}, timeout=120)
    if r.status_code != 200 or b"<body" not in r.content:
        return "not open access at Springer" if r.status_code in (200, 404) else f"springer http {r.status_code}"
    dest.write_bytes(r.content)
    return "ok"


_pmc_cache: dict[str, list[str]] = {}


def pmc_s3_files(pmcid: str) -> list[str]:
    """Object keys of the newest version of a PMC article in the open-access bucket ([] if absent)."""
    if pmcid not in _pmc_cache:
        try:
            r = requests.get(PMC_S3, params={"list-type": "2", "prefix": pmcid + ".", "max-keys": "1000"}, timeout=60)
            keys = re.findall(r"<Key>([^<]+)</Key>", r.text) if r.ok else []
        except requests.RequestException:
            keys = []
        ver = max((k.split("/", 1)[0] for k in keys), key=lambda v: int(v.rsplit(".", 1)[-1]), default="")
        _pmc_cache[pmcid] = [k for k in keys if k.startswith(ver + "/")] if ver else []
    return _pmc_cache[pmcid]


def epmc_pmcid(doi: str) -> str:
    try:
        r = requests.get(f"{EPMC_URL}/search", timeout=30, params={"query": f'DOI:"{doi}"', "format": "json"})
        return next((x["pmcid"] for x in r.json()["resultList"]["result"]
                     if x.get("pmcid") and x.get("doi", "").lower() == doi.lower()), "")
    except (requests.RequestException, KeyError, ValueError):
        return ""


def more_pdf_urls(doi: str) -> list[str]:
    """Open-access PDF links from Unpaywall and Semantic Scholar."""
    urls: list[Any] = []
    try:
        if EMAIL:
            r = requests.get(f"https://api.unpaywall.org/v2/{urllib.parse.quote(doi)}", params={"email": EMAIL}, timeout=30)
            if r.ok:
                urls += [x.get("url_for_pdf") for x in r.json().get("oa_locations") or []]
    except (requests.RequestException, ValueError):
        pass
    try:
        r = s2_get(f"{S2_URL}/DOI:{doi}", {"fields": "openAccessPdf,externalIds"})
        if r.ok:
            urls.append((r.json().get("openAccessPdf") or {}).get("url"))
            if arx := (r.json().get("externalIds") or {}).get("ArXiv"):
                urls.append(f"https://arxiv.org/pdf/{arx}")
    except (requests.RequestException, ValueError):
        pass
    return [u for u in urls if u]


def save_pdf(urls: list[str], pdf: Path) -> bool:
    for u in urls:
        try:
            p = requests.get(u, headers=BROWSER_UA, timeout=60)
            if p.status_code == 200 and p.content[:5] == b"%PDF-":
                pdf.write_bytes(p.content)
                return True
        except requests.RequestException:
            pass
    return False


def open_access(doi: str, pdf: Path, xml: Path) -> str:
    """Open-access copy: 'pdf' (arXiv, PMC or a repository), 'xml' (Europe PMC) or why not."""
    if (m := re.match(r"10\.48550/arxiv\.(.+)", doi, re.I)):
        return "pdf" if save_pdf([f"https://arxiv.org/pdf/{m.group(1)}"], pdf) else "arXiv did not return the PDF"
    w: dict = {}
    try:
        r = requests.get(f"https://api.openalex.org/works/doi:{doi}", params=oa_params(), timeout=30)
        w = r.json() if r.ok else {}
    except (requests.RequestException, ValueError):
        pass
    pmcid = ((w.get("ids") or {}).get("pmcid") or "").rsplit("/", 1)[-1] or epmc_pmcid(doi)
    if pmcid:  # PMC's website blocks scripts; its open-access bucket and Europe PMC don't
        pmcid = pmcid if pmcid.upper().startswith("PMC") else "PMC" + pmcid
        key = next((k for k in pmc_s3_files(pmcid) if k.endswith(".pdf")), "")
        if key and download(PMC_S3 + key, pdf):
            if pdf.read_bytes()[:5] == b"%PDF-":
                return "pdf"
            pdf.unlink()
        if download(f"{EPMC_URL}/{pmcid}/fullTextXML", xml):
            if b"<body" in xml.read_bytes():
                return "xml"
            xml.unlink()
    locs = [w.get("best_oa_location") or {}] + (w.get("locations") or [])
    urls = list(dict.fromkeys(str(x["pdf_url"]) for x in locs if x and x.get("pdf_url")))
    if save_pdf(urls, pdf):
        return "pdf"
    more = [u for u in dict.fromkeys(more_pdf_urls(doi)) if u not in urls]
    if save_pdf(more, pdf):
        return "pdf"
    if urls or more or (w.get("open_access") or {}).get("is_oa"):
        return "open access, but the site blocks scripts -> browser"
    return "no open-access copy"


# ------------------------------------------------------------------ XML -> Markdown
XML_TAGS = {"elsevier": ("title", "description", "section", "section-title", "para", "sections"),
            "jats": ("article-title", "abstract", "sec", "title", "p", "body")}
FLOAT_TAGS = {"elsevier": ("figure", "table"), "jats": ("fig", "table-wrap")}
_ln = lambda e: e.tag.rsplit("}", 1)[-1]  # noqa: E731
_text = lambda e: re.sub(r"\s+", " ", "".join(e.itertext())).strip()  # noqa: E731


def _flat(e, skip: tuple[str, ...]) -> str:
    """Text of e without nested figures/tables."""
    def rec(x):
        out = [x.text or ""]
        for c in x:
            if _ln(c) not in skip:
                out.append(rec(c))
            out.append(c.tail or "")
        return "".join(out)
    return re.sub(r"\s+", " ", rec(e)).strip()


def _table(rows: list[list[tuple[str, str, str, str]]]) -> str:
    """rows of (text, colspan, rowspan, tag) -> Markdown, or HTML when cells span."""
    rows = [r for r in rows if r]
    if not rows:
        return ""
    if not any(cs not in ("", "1") or rs not in ("", "1") for r in rows for _, cs, rs, _t in r):
        md = []
        for i, r in enumerate(rows):
            md.append("| " + " | ".join(t.replace("|", "\\|") for t, *_ in r) + " |")
            if i == 0:
                md.append("|" + " --- |" * len(r))
        return "\n".join(md)
    out = ["<table>"]
    for r in rows:
        cells = "".join(f"<{tag}" + (f' colspan="{cs}"' if cs not in ("", "1") else "")
                        + (f' rowspan="{rs}"' if rs not in ("", "1") else "") + f">{html_lib.escape(t)}</{tag}>"
                        for t, cs, rs, tag in r)
        out.append(f"<tr>{cells}</tr>")
    return "\n".join(out + ["</table>"])


def jats_table(tbl) -> str:
    return _table([[(_text(c), c.get("colspan") or "", c.get("rowspan") or "", _ln(c))
                    for c in tr if _ln(c) in ("th", "td")] for tr in tbl.iter() if _ln(tr) == "tr"])


def cals_table(tbl) -> str:
    """Elsevier CALS table."""
    cols = {c.get("colname"): i for i, c in enumerate(e for e in tbl.iter() if _ln(e) == "colspec")}
    rows = []
    for part in ("thead", "tbody"):
        for sec in (e for e in tbl.iter() if _ln(e) == part):
            for r in (e for e in sec if _ln(e) == "row"):
                cells = []
                for c in (x for x in r if _ln(x) == "entry"):
                    a, b = c.get("namest"), c.get("nameend")
                    span = str(cols[b] - cols[a] + 1) if a in cols and b in cols else ""
                    more = int(c.get("morerows", 0) or 0)
                    cells.append((_text(c), span, str(more + 1) if more else "", "th" if part == "thead" else "td"))
                rows.append(cells)
    return _table(rows)


def elsevier_objects(root) -> dict[str, dict[str, str]]:
    """Elsevier <objects>: ref (gr1, mmc1, am, ...) -> {type: url}."""
    out: dict[str, dict[str, str]] = {}
    for o in (e for e in root.iter() if _ln(e) == "object"):
        if o.get("ref") and (o.text or "").strip():
            out.setdefault(o.get("ref"), {})[o.get("type", "")] = o.text.strip()
    return out


def image_source(root, flavor: str, label: str):
    """(locator -> image URL or None, request headers) for the figures of a full-text XML."""
    if flavor == "elsevier":
        objs = elsevier_objects(root)
        return (lambda loc: objs.get(loc, {}).get("IMAGE-HIGH-RES") or objs.get(loc, {}).get("IMAGE-DOWNSAMPLED"),
                els_headers("*/*"))
    ids = {e.get("pub-id-type"): _text(e) for e in root.iter() if _ln(e) == "article-id"}
    if label == "springer" and ids.get("doi"):
        base = f"https://static-content.springer.com/image/art%3A{urllib.parse.quote(ids['doi'], safe='')}/"
        return (lambda href: base + href), {}
    pmcid = ids.get("pmcid") or ("PMC" + ids["pmc"].removeprefix("PMC") if ids.get("pmc") else "")
    if pmcid:
        files = pmc_s3_files(pmcid)

        def pmc(href: str) -> str | None:  # hrefs may lack the extension
            k = next((k for k in files if k.endswith("/" + href) or re.search(re.escape("/" + href) + r"\.\w+$", k)), "")
            return PMC_S3 + k if k else None
        return pmc, {}
    return (lambda _h: None), {}


def xml_to_markdown(xml_path: Path, flavor: str, label: str, folder: Path) -> tuple[str, int, int]:
    """Article XML -> Markdown with figures (downloaded to folder/figs) and tables placed after the
    paragraph that first cites them. Returns (markdown, paragraphs, figures missing)."""
    t_title, t_abs, t_sec, t_sectitle, t_para, t_body = XML_TAGS[flavor]
    t_fig, t_tab = FLOAT_TAGS[flavor]
    root = ET.parse(xml_path).getroot()
    url_of, headers = image_source(root, flavor, label)
    missing = 0

    def image(loc: Any) -> str | None:
        nonlocal missing
        url = url_of(loc)
        name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(loc).stem) + (Path(urllib.parse.urlparse(url or "").path).suffix or ".jpg")
        if url and ((folder / "figs" / name).exists() or download(url, folder / "figs" / name, headers)):
            return f"figs/{name}"
        missing += 1
        return None

    title = next((_text(e) for e in root.iter() if _ln(e) == t_title and _text(e)), "")
    abstract = re.sub(r"^Abstract\s*", "", next((_flat(e, (t_fig,)) for e in root.iter() if _ln(e) == t_abs), ""))
    lines, n = [f"# {title}", "", "## Abstract", "", abstract, ""], 0
    xlink = "{http://www.w3.org/1999/xlink}href"
    floats: dict[str, str] = {}
    for f in (e for e in root.iter() if _ln(e) in (t_fig, t_tab) and e.get("id")):
        lab = next((_text(c) for c in f if _ln(c) == "label"), "").rstrip(".")
        cap = next((_text(c) for c in f if _ln(c) == "caption"), "")
        if not (lab or cap):  # e.g. a graphical abstract
            continue
        block = []
        if _ln(f) == t_fig:
            locs = ([c.get("locator") for c in f if _ln(c) == "link" and c.get("locator")] if flavor == "elsevier"
                    else [g.get(xlink) for g in f.iter() if _ln(g) == "graphic" and g.get(xlink)])
            for loc in locs:
                rel = image(loc)
                block.append(f"![{lab or loc}]({rel})" if rel else f"*[{lab or loc}: image not available]*")
            block.append(f"**{lab}.** {cap}" if lab else cap)
        else:
            block.append(f"**{lab}.** {cap}" if lab else cap)
            tbl = f if flavor == "elsevier" else next((c for c in f if _ln(c) == "table"), None)
            conv = (cals_table(tbl) if flavor == "elsevier" else jats_table(tbl)) if tbl is not None else ""
            block.append(conv or "*[table could not be converted]*")
            block += [f"<sub>{_text(c)}</sub>" for c in f.iter() if _ln(c) in ("table-footnote", "table-wrap-foot")]
        floats[str(f.get("id"))] = "\n\n".join(b for b in block if b)
    placed: set[str] = set()

    def place(ids):
        for rid in ids:
            if rid in floats and rid not in placed:
                placed.add(rid)
                lines.extend([floats[rid], ""])

    def walk(node, depth):
        nonlocal n
        for ch in node:
            t = _ln(ch)
            if t == t_sectitle:
                lines.extend(["#" * min(depth, 6) + " " + _text(ch), ""])
            elif t == t_para:
                lines.extend([_flat(ch, (t_fig, t_tab)), ""])
                n += 1
                if flavor == "elsevier":
                    place(a.get("refid") for a in ch.iter() if _ln(a) == "float-anchor")
                else:
                    place(e.get("id") for e in ch.iter() if _ln(e) in (t_fig, t_tab))
                    place(r for x in ch.iter() if _ln(x) == "xref" and x.get("ref-type") in ("fig", "table")
                          for r in (x.get("rid") or "").split())
            elif t in (t_fig, t_tab):
                place([ch.get("id")])
            elif t == "list":
                lines.extend([f"- {_text(i)}" for i in ch if _ln(i) == "list-item"] + [""])
            elif t == t_sec:
                walk(ch, depth + 1)

    body = next((e for e in root.iter() if _ln(e) == t_body), None)
    if body is not None:
        walk(body, 1)
    rest = [b for k, b in floats.items() if k not in placed]
    if rest:
        lines.extend(["## Figures and tables", ""] + [x for b in rest for x in (b, "")])
    return "\n".join(lines), n, missing


# ------------------------------------------------------------------ Markdown -> PDF
CSS = """@page{margin:18mm 16mm}img,table{break-inside:avoid}body{max-width:52rem;margin:0 auto;
font:16px/1.6 Georgia,serif;color:#222}h1{font-size:1.6rem;line-height:1.3}h2{margin-top:2rem}
img{max-width:100%;display:block;margin:1rem auto}table{border-collapse:collapse;margin:1rem 0;
font:14px/1.4 sans-serif}td,th{border:1px solid #bbb;padding:.3rem .5rem}sub{display:block;font-size:.8rem;color:#555}"""
BROWSERS = ["msedge", "chrome", "google-chrome", "chromium", "chromium-browser",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]


def find_browser() -> str | None:
    return next((p for b in BROWSERS if (p := shutil.which(b) or (b if Path(b).exists() else None))), None)


def markdown_to_pdf(md: str, folder: Path, pdf: Path) -> bool:
    """Print the Markdown (figures embedded) to PDF with headless Chrome/Edge, in a throwaway profile."""
    import markdown
    exe = find_browser()
    if not exe:
        return False

    def embed(m):
        f = folder / html_lib.unescape(m.group(2))
        if not f.exists():
            return m.group(0)
        mime = {".png": "image/png", ".gif": "image/gif"}.get(f.suffix.lower(), "image/jpeg")
        return f'{m.group(1)}data:{mime};base64,{base64.b64encode(f.read_bytes()).decode()}"'
    body = re.sub(r'(<img[^>]*?src=")(figs/[^"]+)"', embed, markdown.markdown(md, extensions=["tables"]))
    title = html_lib.escape(md.splitlines()[0].lstrip("# ") if md else "")
    page = folder / ".print.html"
    page.write_text(f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>'
                    f"<style>{CSS}</style></head><body>{body}</body></html>", encoding="utf-8")
    profile = folder / ".print-profile"
    pdf.unlink(missing_ok=True)
    try:
        subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--no-first-run",
                        "--disable-extensions", f"--user-data-dir={profile}", f"--print-to-pdf={pdf}",
                        page.resolve().as_uri()], capture_output=True, timeout=120)
        for _ in range(120):  # Edge may return at once and print from a child process: wait for the file
            if pdf.exists() and b"%%EOF" in pdf.read_bytes()[-1024:]:
                break
            time.sleep(0.5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    finally:
        for _ in range(10):  # the browser may hold its profile for a moment longer
            shutil.rmtree(profile, ignore_errors=True)
            if not profile.exists():
                break
            time.sleep(0.5)
        page.unlink(missing_ok=True)
    return pdf.exists() and pdf.read_bytes()[:5] == b"%PDF-"


# ------------------------------------------------------------------ fetch
def from_xml(xml: Path, flavor: str, label: str, folder: Path, stem: str) -> tuple[bool, str]:
    """Markdown (+ figures) from a full-text XML. Returns (has body text, note)."""
    md, paras, missing = xml_to_markdown(xml, flavor, label, folder)
    if not paras:
        return False, f"{label}: no body text (no access?)"
    (folder / f"{stem}.md").write_text(md, encoding="utf-8")
    return True, f"{missing} figure(s) missing" if missing else ""


def elsevier_extras(xml: Path, folder: Path, stem: str) -> list[str]:
    """Accepted-manuscript PDF and supplementary files listed in Elsevier's XML."""
    got = []
    for ref, types in elsevier_objects(ET.parse(xml).getroot()).items():
        if "AAM-PDF" in types:
            url, dest = types["AAM-PDF"], folder / f"{stem}.accepted.pdf"
        elif ref.startswith("mmc") and types:
            url = next(iter(types.values()))
            dest = folder / "supplementary" / f"{ref}{Path(urllib.parse.urlparse(url).path).suffix}"
        else:
            continue
        if dest.exists() or download(url, dest, els_headers("*/*")):
            got.append("accepted-manuscript" if "AAM-PDF" in types else ref)
    return got


def fetch_one(doi: str, folder: Path) -> dict:
    """Best full text for one DOI into folder. Returns a report row."""
    folder.mkdir(parents=True, exist_ok=True)
    stem, d = safe_name(doi), doi.lower()
    pdf, xml = folder / f"{stem}.pdf", folder / f"{stem}.xml"
    notes, got = [], []
    if pdf.exists():
        return {"doi": doi, "got": "pdf (already there)", "note": ""}
    if d.startswith(ELSEVIER):
        st = elsevier_xml(doi, xml)
        if st == "ok":
            ok, note = from_xml(xml, "elsevier", "Elsevier", folder, stem)
            if ok:
                got += ["text+figures"] + elsevier_extras(xml, folder, stem)
            notes.append(note)
        else:
            notes.append(st)
    elif d.startswith(WILEY):
        st = wiley_pdf(doi, pdf)
        got += ["pdf"] if st == "ok" else []
        notes.append("" if st == "ok" else st)
    elif d.startswith(SPRINGER):
        st = springer_oa_xml(doi, xml)
        if st == "ok":
            ok, note = from_xml(xml, "jats", "springer", folder, stem)
            got += ["text+figures"] if ok else []
            notes.append(note)
        else:
            notes.append(st)
    if "pdf" not in got:  # open-access copy: a PDF for anyone, or text when we have none yet
        oa_xml = folder / f"{stem}.pmc.xml"
        st = open_access(doi, pdf, oa_xml)
        if st == "pdf":
            got.append("pdf")
        elif st == "xml" and "text+figures" not in got:
            ok, note = from_xml(oa_xml, "jats", "pmc", folder, stem)
            got += ["text+figures"] if ok else []
            notes.append(note)
        elif not got:
            notes.append(st)
    md = folder / f"{stem}.md"
    if "pdf" not in got and md.exists():
        if markdown_to_pdf(md.read_text(encoding="utf-8"), folder, folder / f"{stem}.rendered.pdf"):
            got.append("rendered-pdf")
    for raw in (xml, folder / f"{stem}.pmc.xml"):  # converted already; keep the folder tidy
        raw.unlink(missing_ok=True)
    if not any(folder.iterdir()):
        folder.rmdir()
    return {"doi": doi, "got": "+".join(got), "note": "; ".join(n for n in notes if n)}


def best_pdf(folder: Path, stem: str) -> Path | None:
    """The PDF to read: publisher/OA original, else accepted manuscript, else the printed one."""
    return next((p for s in (".pdf", ".accepted.pdf", ".rendered.pdf") if (p := folder / f"{stem}{s}").exists()), None)


def write_ris(run_dir: Path) -> Path:
    """library.ris for Zotero / EndNote / Mendeley: metadata, abstract and the best PDF (L1)."""
    rows = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    out = []
    for r in rows:
        if not r.get("doi"):
            continue
        stem = safe_name(r["doi"])
        folder = run_dir / "papers" / stem
        if not folder.exists():
            continue
        rec = ["TY  - JOUR", f"TI  - {r['title']}", f"AU  - {r['first_author']}", f"JO  - {r['journal']}",
               f"PY  - {r['year']}", f"DO  - {r['doi']}", f"UR  - https://doi.org/{r['doi']}"]
        if r.get("abstract"):
            rec.append(f"AB  - {r['abstract']}")
        if (pdf := best_pdf(folder, stem)):
            rec.append(f"L1  - {pdf.resolve()}")
        out.append("\n".join(rec + ["ER  - ", ""]))
    path = run_dir / "library.ris"
    path.write_text("\n".join(out), encoding="utf-8")
    return path


# ------------------------------------------------------------------ Zotero (optional, via zotero-cli)
ZOTERO = "http://127.0.0.1:23119"
FIND_PDF = ZOTERO + "/claude/find-pdf"  # endpoint of the bundled zotero-plugin (Find Available PDF)


def http_ok(url: str, headers: dict | None = None) -> bool:
    try:
        return requests.get(url, headers=headers or {}, timeout=5).status_code == 200
    except requests.RequestException:
        return False


def zcli(*a: str, timeout: int = 300) -> dict:
    """zotero-cli (from the zotero-mcp-server package) with JSON output."""
    exe = shutil.which("zotero-cli")
    if not exe:
        return {"ok": False, "error": {"message": "zotero-cli is not installed (see SETUP.md)"}}
    e = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}  # else non-ASCII breaks JSON on Windows
    for n in ("ZOTERO_API_KEY", "ZOTERO_LIBRARY_ID", "ZOTERO_LIBRARY_TYPE", "ZOTERO_LOCAL"):
        if n not in e and env(n):
            e[n] = env(n)
    e.setdefault("ZOTERO_LOCAL", "true" if http_ok(ZOTERO + "/api/") else "false")
    try:
        p = subprocess.run([exe, "--json", *a], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=e)
        return json.loads(p.stdout)
    except (subprocess.TimeoutExpired, json.JSONDecodeError) as err:
        return {"ok": False, "error": {"message": str(err)[:200]}}


def zotero_add(doi: str, collection: str | None, tag: str | None = None, if_exists: str = "file") -> str:
    arxiv = re.match(r"10\.48550/arxiv\.(.+)", doi, re.I)  # not in Crossref, which `add doi` uses
    a = ["add", *(["url", f"https://arxiv.org/abs/{arxiv.group(1)}"] if arxiv else ["doi", doi]), "--attach-mode", "none", "--if-exists", if_exists]
    if tag:
        a += ["--tags", tag]
    if collection:
        a += ["-c", collection, "--create-collections"]
    res = zcli(*a)
    m = re.search(r"Item key:\s*`?([A-Z0-9]{8})", json.dumps(res.get("data", {}), ensure_ascii=False))
    if not m:
        log(f"    ! Zotero: could not add {doi}: {str(res.get('error', res))[:150]}")
    return m.group(1) if m else ""


def zotero_find_pdf(key: str) -> bool:
    """Zotero's own 'Find Available PDF' through the bundled plugin, if installed."""
    for attempt in (1, 2):  # publishers often refuse the first attempt
        try:
            # force: look even if the item has a file, which may be only our printed PDF
            r = requests.post(FIND_PDF, headers={"X-Find-PDF": "1"}, json={"keys": [key], "force": True}, timeout=300)
            res = (r.json().get("results") or [{}])[0]
            if res.get("status") == "found":
                return "pdf" in str(res.get("type", "pdf"))
        except (requests.RequestException, ValueError):
            pass
        if attempt == 1:
            time.sleep(3)
    return False


def attachments(key: str) -> list[dict]:
    kids = zcli("get", "children", key).get("data", {}).get("items", [])
    return [k for k in kids if k.get("itemType") == "attachment" and not k.get("deleted")]


def has_original(key: str) -> bool:
    """The item already has a PDF of the paper itself: not our printed one, not a supplementary file."""
    for a in attachments(key):
        name = (a.get("filename") or a.get("title") or "").lower()
        if (name.endswith(".pdf") or a.get("contentType") == "application/pdf") and not (
                name.endswith(".rendered.pdf") or re.match(r"mmc\d+\.", name)):
            return True
    return False


def zotero_attach(key: str, f: Path, link: bool, name: str = "") -> bool:
    """Attach a file: linked where it is, or copied into Zotero's storage (then a Markdown text takes
    its figs/ folder along, so its images keep working). A file of that name already there is fine."""
    name = name or f.name
    if any(name in (k.get("filename"), k.get("title")) for k in attachments(key)):
        return True
    res = zcli("attach", key, "--file", str(f.resolve()), "--filename", name, *(["--link"] if link else []))
    if not res.get("ok"):
        log(f"    ! Zotero: attach failed for {name}: {str(res.get('error', res))[:150]}")
        return False
    figs = f.parent / "figs"
    if not link and f.suffix == ".md" and figs.is_dir():
        m = re.search(r"key `([A-Z0-9]{8})`", json.dumps(res.get("data", {}), ensure_ascii=False))
        loc = re.search(r"Local path: `([^`]+)`", str(zcli("path", m.group(1)).get("data", {}).get("text", ""))) if m else None
        if loc:
            shutil.copytree(figs, Path(loc.group(1)).parent / "figs", dirs_exist_ok=True)
        else:
            log(f"    ! Zotero: could not find the storage folder of {name}; its figures stay in {figs}")
    return True


def drop_rendered(key: str) -> None:
    """The original PDF is attached: trash the printed one, unless the user annotated it."""
    for a in attachments(key):
        name = a.get("filename") or a.get("title") or ""
        if not name.endswith(".rendered.pdf"):
            continue
        res = zcli("annotations", "list", "--item-key", a["key"])
        if not res.get("ok") or res.get("data"):  # annotated, or we can't tell: keep it
            log(f"    kept {name}: it may have annotations; delete it in Zotero when done")
        elif zcli("delete", "item", a["key"]).get("ok"):
            log(f"    trashed {name} (original PDF attached)")


def update_index() -> None:
    """Refresh zotero-cli's semantic search index (needs the local Zotero database)."""
    exe = shutil.which("zotero-cli")
    if not exe:
        return
    log("updating the Zotero semantic search index")
    try:
        p = subprocess.run([exe, "db", "update", "--fulltext"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=1800, env={**os.environ, "PYTHONUTF8": "1", "ZOTERO_LOCAL": "true"})
        err = p.stderr[-200:] if p.returncode else ""
    except subprocess.TimeoutExpired:
        err = "timed out"
    if err:
        log(f"  ! index update failed (semantic search may miss the new papers): {err}")


def to_zotero(x: dict, folder: Path, collection: str | None, link: bool, find_pdf: bool,
              tag: str | None = None, if_exists: str = "file") -> None:
    """Add the paper to Zotero and attach its best PDF, the Markdown text and supplementary files."""
    key = x["zotero"] = zotero_add(x["doi"], collection, tag, if_exists)
    if not key:
        return
    stem = safe_name(x["doi"])
    real = next((p for s in (".pdf", ".accepted.pdf") if (p := folder / f"{stem}{s}").exists()), None)
    if real:
        found = zotero_attach(key, real, link)
    else:
        found = has_original(key) or (find_pdf and not x["doi"].lower().startswith(ELSEVIER) and zotero_find_pdf(key))
        if found:
            x["got"] = "+".join(filter(None, [x["got"], "zotero-pdf"]))
    if found:
        drop_rendered(key)
    files = [*([] if found else [folder / f"{stem}.rendered.pdf"]), folder / f"{stem}.md",
             *sorted((folder / "supplementary").glob("*"))]
    for f in (f for f in files if f.exists()):
        zotero_attach(key, f, link)


def cmd_fetch(args) -> int:
    if args.dois:
        run_dir = Path(args.out) if args.out else HOME / "runs" / f"{dt.datetime.now():%Y%m%d-%H%M}_dois"
        run_dir.mkdir(parents=True, exist_ok=True)
        rows = [row(d) for d in args.dois]
        add_abstracts(rows)
        (run_dir / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        run_dir = Path(args.run_dir)
        rows = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    if args.only:
        picks = {int(x) for x in re.split(r"[,\s]+", args.only.strip()) if x}
        rows = [r for i, r in enumerate(rows, 1) if i in picks]
    return fetch_rows(rows, run_dir, args)


def cmd_run(args) -> int:
    rows = do_search(args)
    return fetch_rows(rows, save_and_show(rows, args.query, args), args)


def link_files(args) -> bool:
    """Linked files (default) or copies in Zotero's storage: the flag wins, then LITFLOW_ZOTERO_FILES."""
    return not args.zotero_import and env("LITFLOW_ZOTERO_FILES").lower() != "import"


def fetch_rows(rows: list[dict], run_dir: Path, args) -> int:
    rows = [r for r in rows if r.get("doi")]
    zotero = args.zotero or args.collection or env("LITFLOW_ZOTERO") == "1"
    if zotero and not shutil.which("zotero-cli"):
        sys.exit("--zotero needs zotero-cli (see SETUP.md, 'Zotero'), or drop it and import library.ris")
    find_pdf = zotero and http_ok(FIND_PDF, {"X-Find-PDF": "1"})
    log(f"fetching {len(rows)} paper(s) into {run_dir / 'papers'}" + (" and Zotero" if zotero else ""))
    report = []
    for r in rows:
        folder = run_dir / "papers" / safe_name(r["doi"])
        try:
            x = fetch_one(r["doi"], folder)
        except requests.RequestException as e:  # one bad connection shouldn't stop the batch
            x = {"doi": r["doi"], "got": "", "note": f"network error ({why(e)}); run fetch again"}
        x.update(title=r.get("title", ""), zotero="")
        if zotero:
            to_zotero(x, folder, args.collection, link_files(args), find_pdf, args.tag)
        report.append(x)
        log(f"  {r['doi']}: {x['got'] or 'nothing'}" + (f"  ({x['note']})" if x["note"] else ""))
    with open(run_dir / "fetch_report.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["doi", "title", "got", "note", "zotero"])
        w.writeheader()
        w.writerows(report)
    ris = write_ris(run_dir)
    ok = sum(bool(x["got"]) for x in report)
    log(f"\nfull text for {ok}/{len(report)}.  Report: {run_dir / 'fetch_report.csv'}\nImport into a reference manager: {ris}")
    no_pdf = [x for x in report if not re.search(r"(^|\+)(zotero-)?pdf", x["got"])]
    if no_pdf:
        log("\nno publisher PDF yet (save one as papers/<doi_with_underscores>/<doi_with_underscores>.pdf, then `ris RUN_DIR`):")
        for x in no_pdf:
            log(f"  https://doi.org/{x['doi']}  [{'have text' if x['got'] else 'nothing'}]"
                + (f"  Zotero {x['zotero']}: `attach {x['zotero']} FILE`" if x["zotero"] else ""))
    if zotero and (args.index or env("LITFLOW_INDEX") == "1"):
        update_index()
    return 0


def cmd_attach(args) -> int:
    src = Path(args.file)
    if not src.is_file():
        sys.exit(f"no such file: {src}")
    is_pdf = src.read_bytes()[:5] == b"%PDF-"
    name = args.name or src.name
    if name.lower().endswith(".pdf") and not is_pdf:
        sys.exit(f"{src} is not a PDF (probably a saved web page); download it again")
    ok = zotero_attach(args.key, src, args.link, name)
    log(f"{'attached' if ok else 'FAILED'}: {name} -> {args.key}")
    if ok and is_pdf and not name.endswith(".rendered.pdf"):
        drop_rendered(args.key)
    if ok and (args.index or env("LITFLOW_INDEX") == "1"):
        update_index()
    return 0 if ok else 1


def cmd_ris(args) -> int:
    log(f"written: {write_ris(Path(args.run_dir))}")
    return 0


# ------------------------------------------------------------------ check
def cmd_check(_args) -> int:
    for n, v in KEYS.items():
        log(f"{n:<20}: {'set' if v else '-'}")
    log(f"{'output folder':<20}: {HOME}")
    log(f"{'PDF printing':<20}: {find_browser() or 'no Chrome/Edge found (Markdown only)'}")
    log("")
    try:
        requests.get("https://api.openalex.org/works", params=oa_params(per_page=1), timeout=20).raise_for_status()
        log("OpenAlex search + open-access copies  : OK" + ("" if KEYS["OPENALEX_API_KEY"] else
            " (no key: small daily quota shared by your network; a free key fixes that)"))
    except requests.RequestException as e:
        log(f"OpenAlex                              : FAILED ({why(e)}; search falls back to Crossref)")
    log(f"Semantic Scholar                      : {'key set' if KEYS['S2_API_KEY'] else 'no key (works, but often busy)'}")
    log(f"Unpaywall open-access links           : {'OK' if EMAIL else 'off (set LITFLOW_EMAIL)'}")
    log("Crossref, Europe PMC, arXiv           : no key needed")
    if KEYS["ELSEVIER_API_KEY"]:
        r = requests.get("https://api.elsevier.com/content/search/scopus", headers=els_headers(), timeout=30,
                         params={"query": "TITLE(catalysis) AND OPENACCESS(0) AND PUBYEAR > 2019", "count": 1})
        if r.status_code != 200:
            log(f"Scopus search                         : FAILED (http {r.status_code}, check the key)")
        else:
            log("Scopus search                         : OK")
            doi = r.json()["search-results"]["entry"][0].get("prism:doi", "")
            full = requests.get("https://api.elsevier.com/content/search/scopus", headers=els_headers(), timeout=30,
                                params={"query": "TITLE(catalysis)", "count": 1, "view": "COMPLETE"}).status_code == 200
            log(f"Scopus abstracts in results           : {'OK' if full else 'no (needs institutional access)'}")
            ent = requests.get(f"https://api.elsevier.com/content/article/doi/{doi}", params={"view": "FULL"},
                               headers=els_headers("text/xml"), timeout=60)
            sub = ent.status_code == 200 and b"<ce:sections" in ent.content
            log(f"Elsevier subscription full text       : {'OK' if sub else 'no (connect to your institution network/VPN, or set ELSEVIER_INSTTOKEN)'}"
                f"   [tested {doi}]")
    else:
        log("Elsevier / Scopus                     : no key (search uses OpenAlex)")
    if KEYS["WOS_API_KEY"]:
        try:
            code = wos_get("", {"usrQuery": "DO=(10.1002/er.1284)", "count": 1}).status_code
        except requests.RequestException as e:
            code = why(e)
        log(f"Web of Science Expanded API           : {'OK' if code == 200 else f'FAILED ({code})'}")
    else:
        log("Web of Science                        : no key (optional, institutional)")
    if KEYS["SPRINGER_OA_API_KEY"]:
        r = requests.get("https://api.springernature.com/openaccess/json",
                         params={"q": "keyword:catalysis", "p": 1, "api_key": KEYS["SPRINGER_OA_API_KEY"]}, timeout=30)
        log(f"Springer open access                  : {'OK' if r.status_code == 200 else f'FAILED (http {r.status_code})'}")
    log(f"Wiley TDM                             : {'token set (access is checked per paper)' if KEYS['WILEY_TDM_TOKEN'] else 'no token'}")
    if shutil.which("zotero-cli"):
        running = http_ok(ZOTERO + "/connector/ping")
        cfg = zcli("config").get("data", {}).get("settings", {})
        writes = "web API key" if (env("ZOTERO_API_KEY") or cfg.get("ZOTERO_API_KEY")) else "local only (Zotero 10+: zotero-mcp authorize-local)"
        log(f"Zotero (optional)                     : zotero-cli OK; Zotero {'running' if running else 'NOT running'};"
            f" writes via {writes}; Find PDF plugin {'OK' if http_ok(FIND_PDF, {'X-Find-PDF': '1'}) else 'not installed'};"
            f" files {'copied into Zotero storage' if env('LITFLOW_ZOTERO_FILES').lower() == 'import' else 'linked'};"
            f" semantic index update after fetch {'on' if env('LITFLOW_INDEX') == '1' else 'off'}")
    else:
        log("Zotero (optional)                     : zotero-cli not installed (library.ris works without it)")
    return 0


# ------------------------------------------------------------------ selftest
# One known paper per source: (what it tests, DOI, key it needs, what fetch must return)
SELFTEST = [
    ("Open access (no key)", "10.1016/j.isci.2018.04.008", None, "pdf"),
    ("arXiv preprint (no key)", "10.48550/arXiv.1303.5112", None, "pdf"),
    ("Elsevier subscription", "10.1016/j.ijhydene.2009.08.088", "ELSEVIER_API_KEY", "text+figures"),
    ("Wiley TDM", "10.1002/er.1284", "WILEY_TDM_TOKEN", "pdf"),
    ("Springer open access", "10.1007/s10853-020-05509-2", "SPRINGER_OA_API_KEY", "text+figures"),
]
HINTS = {"Elsevier subscription": "needs your institution's network/VPN or ELSEVIER_INSTTOKEN",
         "Wiley TDM": "needs your institution's network/VPN; on it, check the token (Wiley Online Library → TDM)",
         "Springer open access": "check the key at dev.springernature.com"}


def cmd_selftest(args) -> int:
    """Run the whole workflow on known papers and report PASS / FAIL / SKIP per step."""
    results: list[tuple[str, str, str]] = []

    def step(name: str, fn) -> None:
        try:
            ok, detail = fn()
            results.append((name, "PASS" if ok else "FAIL", detail))
        except Exception as e:  # report, don't crash: the point is to see every step
            results.append((name, "FAIL", why(e) if isinstance(e, requests.RequestException)
                            else f"{type(e).__name__}: {str(e)[:120]}"))
        log(f"  {results[-1][1]:<4}  {name}")

    tmp = HOME / "runs" / f"selftest-{dt.datetime.now():%Y%m%d-%H%M%S}"
    log(f"selftest in {tmp}")

    def search():  # as `search` does it, including the fall-back when a source is down
        rows = do_search(argparse.Namespace(query="hydrogen storage", n=3, year_from=None, sort="relevance", source="auto"))
        return bool(rows), f"{len(rows)} results"
    step("Search", search)
    step("Related papers", lambda: (lambda r: (bool(r), f"{len(r)} citing papers"))(related(SELFTEST[0][1], 3, "citations")))
    for s in ("openalex", "crossref", "europepmc", "arxiv", "wos"):
        if s == "wos" and not KEYS["WOS_API_KEY"]:
            results.append(("Search: wos", "SKIP", "WOS_API_KEY not set (optional)"))
            continue
        step(f"Search: {s}", lambda s=s: (lambda r: (bool(r), f"{len(r)} results"))(
            SOURCES[s]("hydrogen storage", 3, None, "relevance")))

    for name, doi, key, want in SELFTEST:
        if key and not KEYS[key]:
            results.append((f"Full text: {name}", "SKIP", f"{key} not set"))
            log(f"  SKIP  Full text: {name}")
            continue
        folder = tmp / "papers" / safe_name(doi)

        def fetch(doi=doi, want=want, folder=folder, name=name):
            x = fetch_one(doi, folder)
            figs = len(list((folder / "figs").glob("*"))) if (folder / "figs").exists() else 0
            ok = want in x["got"]
            detail = x["got"] or x["note"] or "nothing"
            if figs:
                detail += f", {figs} figures"
            if not ok and name in HINTS:
                detail += f" -> {HINTS[name]}"
            return ok, detail
        step(f"Full text: {name}", fetch)

    rendered = list(tmp.glob("papers/*/*.rendered.pdf"))
    has_text = list(tmp.glob("papers/*/*.md"))
    if has_text:
        results.append(("PDF printed from text", "PASS" if rendered else "FAIL",
                        f"{len(rendered)} file(s)" if rendered else "no Chrome/Edge found, Markdown only"))
        log(f"  {results[-1][1]:<4}  PDF printed from text")

    if shutil.which("zotero-cli") and (args.zotero or http_ok(ZOTERO + "/connector/ping")):
        def zotero():
            doi = SELFTEST[0][1]
            x = {"doi": doi, "got": "pdf", "zotero": ""}
            # "duplicate": always a new item, so the clean-up below can't touch one the user already has
            to_zotero(x, tmp / "papers" / safe_name(doi), "litflow-selftest", link_files(args), False,
                      if_exists="duplicate")
            if not x["zotero"]:
                return False, "could not add the item (see the message above; SETUP.md section 4)"
            kids = attachments(x["zotero"])
            zcli("delete", "item", x["zotero"])  # clean up: item to Zotero's trash, collection removed
            cols = zcli("get", "collections").get("data", [])
            cols = cols if isinstance(cols, list) else cols.get("collections", cols.get("items", []))
            for c in (c for c in cols if isinstance(c, dict) and c.get("name") == "litflow-selftest"):
                zcli("delete", "collection", c["key"])
            return bool(kids), f"item added with {len(kids)} attachment(s), then removed again"
        step("Zotero: add paper + attach PDF", zotero)
        results.append(("Zotero: Find PDF plugin", "PASS" if http_ok(FIND_PDF, {"X-Find-PDF": "1"}) else "SKIP",
                        "installed" if http_ok(FIND_PDF, {"X-Find-PDF": "1"}) else "optional plugin not installed"))
    else:
        results.append(("Zotero", "SKIP", "zotero-cli not installed or Zotero not running (library.ris still works)"))

    if not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    log("\n" + "\n".join(f"{s:<4}  {n:<34} {d}" for n, s, d in results))
    fails = sum(s == "FAIL" for _, s, _ in results)
    log(f"\n{'all good' if not fails else f'{fails} step(s) failed'}"
        f" ({sum(s == 'PASS' for _, s, _ in results)} passed, {sum(s == 'SKIP' for _, s, _ in results)} skipped)")
    return 1 if fails else 0


# ------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="keys and access").set_defaults(fn=cmd_check)

    def listing(p):
        p.add_argument("-n", type=int, default=20)
        p.add_argument("--out", help="run folder (default: $LITFLOW_HOME/runs/<time>_<query>)")
        p.add_argument("--no-abstracts", action="store_true")
        p.add_argument("--no-wos", action="store_true", help="skip the Web of Science times-cited lookup")

    def search_opts(p):
        p.add_argument("query", help="plain words, or the full syntax of Scopus / Web of Science / arXiv")
        listing(p)
        p.add_argument("--year-from", type=int)
        p.add_argument("--sort", choices=["relevance", "cited", "date"], default="relevance")
        p.add_argument("--source", default="auto",
                       help=f"auto (default), one of {', '.join(SOURCES)}, or several joined by commas")

    def index_opt(p):
        p.add_argument("--index", action="store_true",
                       help="update zotero-cli's semantic search index afterwards (always, with LITFLOW_INDEX=1)")

    def fetch_opts(p):
        p.add_argument("--zotero", action="store_true", help="also add to Zotero (needs zotero-cli)")
        p.add_argument("--collection", help="Zotero collection, e.g. 'Hydrogen/TiFe' (implies --zotero)")
        p.add_argument("--tag", help="Zotero tag for the added papers")
        p.add_argument("--zotero-import", action="store_true",
                       help="copy files into Zotero storage instead of linking them (always, with LITFLOW_ZOTERO_FILES=import)")
        index_opt(p)
    p = sub.add_parser("search", help="search one or more sources")
    search_opts(p)
    p.set_defaults(fn=cmd_search)
    p = sub.add_parser("run", help="search, then fetch every result")
    search_opts(p)
    fetch_opts(p)
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("related", help="similar (OpenAlex), citing or referenced papers")
    p.add_argument("doi")
    listing(p)
    p.add_argument("--mode", choices=["similar", "citations", "references"], default="similar")
    p.add_argument("--source", choices=["auto", "openalex", "s2", "wos"], default="auto")
    p.set_defaults(fn=cmd_related)
    p = sub.add_parser("fetch", help="download full text")
    p.add_argument("run_dir", nargs="?")
    p.add_argument("--only", help="result numbers, e.g. 1,4,7")
    p.add_argument("--dois", nargs="+")
    p.add_argument("--out")
    fetch_opts(p)
    p.set_defaults(fn=cmd_fetch)
    p = sub.add_parser("attach", help="attach a local file (e.g. a browser-downloaded PDF) to a Zotero item")
    p.add_argument("key", help="Zotero item key")
    p.add_argument("file")
    p.add_argument("--name", help="file name in Zotero (default: the source name)")
    p.add_argument("--link", action="store_true", help="link the file where it is instead of copying it into Zotero")
    index_opt(p)
    p.set_defaults(fn=cmd_attach)
    p = sub.add_parser("selftest", help="run the whole workflow on known papers and report what works")
    p.add_argument("--zotero", action="store_true", help="test Zotero even if it doesn't answer a ping")
    p.add_argument("--keep", action="store_true", help="keep the downloaded test files")
    p.add_argument("--zotero-import", action="store_true", help="test copying files into Zotero storage")
    p.set_defaults(fn=cmd_selftest)
    p = sub.add_parser("ris", help="rebuild library.ris for a run")
    p.add_argument("run_dir")
    p.set_defaults(fn=cmd_ris)
    args = ap.parse_args()
    if args.cmd == "fetch" and not (args.run_dir or args.dois):
        ap.error("fetch needs RUN_DIR or --dois")
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
