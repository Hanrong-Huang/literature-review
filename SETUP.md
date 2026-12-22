# Setup guide (for the agent)

The user starts this by pasting the setup prompt from the README (English or Chinese).
Reply in the user's language.

You are setting up this skill for the user. Do every step you can yourself and tell
the user exactly what to click for the rest. Keep it short: ask one question at a time,
and skip anything they don't need.

## 1. Install

1. Clone the repo into your skills folder, if it isn't there already:
   - Claude Code: `git clone https://github.com/Hanrong-Huang/literature-review ~/.claude/skills/literature-review`
   - Codex and other agents that read `~/.agents/skills`: clone to
     `~/.agents/skills/literature-review`.
   - Any other agent: clone to wherever you keep skills, or anywhere, and use `SKILL.md`
     as your instructions.
2. Make sure `uv` is installed (`uv --version`). If it isn't:
   - macOS / Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
   - Windows: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`
3. Run `uv run <skill folder>/scripts/litflow.py check`. It already works with no
   keys, VPN or subscription: search in OpenAlex, Crossref, Europe PMC (PubMed) and
   arXiv, plus open-access full text.

## 2. Ask the user

1. **"Does your university or company subscribe to Elsevier (ScienceDirect) or Wiley
   journals, and can you use its network or VPN?"**
   - Yes → offer the Elsevier key, and the Wiley token if they read Wiley journals.
   - Off campus with no VPN → Elsevier full text still works if their library gets
     them an *institutional token* (`ELSEVIER_INSTTOKEN`). Offer to draft the email
     to the library, saying the token is for text and data mining via the Elsevier API.
   - No VPN but a library login that works in the browser → skip the Elsevier full-text
     and Wiley setup. Their PDFs can come from the user's signed-in browser (SKILL.md,
     step 6).
   - No subscription → open access only, which needs no key. The free OpenAlex and
     Springer keys are still worth getting.
2. **"Which publishers matter most for your field?"** Only set up those.
3. **"Do you use Zotero?"** If yes, do section 4. Otherwise papers go to a folder plus
   a `library.ris` that any reference manager can import.
4. **"Where should downloads go?"** The default is `~/litflow`. To change it, set
   `LITFLOW_HOME`.
5. **Zotero users: "Do you want the PDFs on your other computers too?"**
   - Yes → set `LITFLOW_ZOTERO_FILES=import`. Files are copied into Zotero's storage and
     sync like any other attachment. They count towards the Zotero storage quota
     (300 MB free) unless the user syncs files by WebDAV.
   - No → keep the default. Files stay in the download folder as linked files and use no
     quota, so pick a folder that won't move.

## 3. Getting keys (the user does the sign-up)

Open each page in a browser if you can. Otherwise give the link. The user registers;
you take it from there.

| Variable | Where | Notes |
|---|---|---|
| `OPENALEX_API_KEY` | https://openalex.org/settings/api (sign in) | Free, get this one first. Without it, everyone on the same network shares a small daily quota |
| `LITFLOW_EMAIL` | the user's email | Optional. Turns on Unpaywall, which finds more open-access PDFs. Sent to Unpaywall, OpenAlex and Crossref as contact, so ask before setting it |
| `S2_API_KEY` | https://www.semanticscholar.org/product/api#api-key-form | Free, optional; needs approval. Makes Semantic Scholar reliable |
| `ELSEVIER_API_KEY` | https://dev.elsevier.com → *I want an API key* → *Create API Key* | Free. Any website URL is fine. Gives Scopus search; full text needs institutional access |
| `ELSEVIER_INSTTOKEN` | the user's library asks Elsevier | Optional. Lets Elsevier full text work off campus |
| `WILEY_TDM_TOKEN` | https://onlinelibrary.wiley.com/library-info/resources/text-and-datamining | Sign in to Wiley Online Library and accept the TDM terms to see the token. Works for journals the institution subscribes to |
| `SPRINGER_OA_API_KEY` | https://dev.springernature.com → sign up → create an application → copy the *Open Access* key | Free |
| `WOS_API_KEY` | https://developer.clarivate.com → *Web of Science API Expanded* | Optional; only if the institution subscribes to it. The free Starter API does not work here |

When the user gives you a key, save it as a **permanent** environment variable.
Never write keys into the repo or any other file.
- Windows (PowerShell): `[Environment]::SetEnvironmentVariable("NAME", "value", "User")`.
  The script also reads these from the registry, so a restart isn't needed.
- macOS / Linux: append `export NAME="value"` to `~/.zshrc` or `~/.bashrc`, then
  `source` it.

If the user would rather not paste keys into chat, give them the command to run
themselves.

## 4. Zotero (optional)

This puts papers straight into the user's Zotero library and lets you search and read
that library, using [zotero-cli](https://github.com/54yyyu/zotero-mcp) from the
`zotero-mcp-server` package (0.18 or newer). It works with the local Zotero app; no
Zotero account key is needed.

1. Check that Zotero is version 10 or newer (Help → About Zotero). If it's older,
   ask the user to update, or use the optional web API route in step 6.
2. Ask the user to open Zotero → Settings → Advanced and tick **"Allow other
   applications on this computer to communicate with Zotero"**. Check it with
   `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:23119/api/`, which
   should print `200`.
3. Install the CLI: `uv tool install "zotero-mcp-server[pdf]"`, or with
   `[pdf,semantic]` if the user wants step 8. If that fails on a new Python, add
   `--python 3.12`. Check with `zotero-cli --help`.
4. Allow it to write. First save `ZOTERO_LOCAL=true` as a permanent environment
   variable (as in section 3); without it, `authorize-local` refuses to run. Then
   run `zotero-mcp authorize-local` in a shell where `ZOTERO_LOCAL=true` is set.
   Zotero shows a dialog, which may open behind other windows. Ask the user to bring
   Zotero to the front and click **Always Allow** within two minutes.
   `zotero-mcp authorize-local --status` should then say writes go to the local API.
5. Optional but recommended: the *Find PDF* plugin bundled here lets Zotero's own
   *Find Available PDF* run for each new paper. Ask the user to open Zotero →
   Tools → Plugins → gear icon → **Install Plugin From File…** and choose
   `zotero-plugin/find-pdf-endpoint.xpi` from this skill's folder. Show them the full
   path. Then make sure the plugin is enabled in that list.
6. Optional: the web API route works with any Zotero version and while Zotero is
   closed. The user creates a key with write access at
   https://www.zotero.org/settings/keys (their numeric user ID is shown on that
   page). Save the key as `ZOTERO_API_KEY` and the ID as `ZOTERO_LIBRARY_ID`.
   Mention it; don't push it.
7. Install the companion **zotero-cli skill**, so you know how to search, read and
   annotate the library: `zotero-mcp install-skill --target claude-user` puts it in
   `~/.claude/skills/zotero-cli`. For Codex and others, copy that folder to
   `~/.agents/skills/` or your own skills folder. (`zotero-mcp install-skill
   --list-targets` shows the project-level options.)
8. Optional: **search the library by meaning** ("which of my papers discuss ...").
   Offer it, and say that the first run reads every PDF and can take a while.
   - The default embedding model runs locally, is free and works best in English. For Chinese
     or mixed libraries, or a computer with a good GPU, `zotero-mcp setup
     --semantic-config-only` lets the user choose another. OpenAI and Gemini models
     cost money and send the text to them, so the user must decide that.
   - Build it with `zotero-cli db update --fulltext` (with `ZOTERO_LOCAL=true` set), and
     check with `zotero-cli db status`.
   - Test: `zotero-cli search --mode semantic "<their topic>"`.
   - Set `LITFLOW_INDEX=1` so each fetch adds its new papers to the index.

Run `check`. The Zotero line should say "running", show how writes go, and say whether
the plugin is OK. Then papers are added with `fetch ... --collection "<name>"`.

## 5. Test the whole workflow

1. Run `selftest`. Without network problems it takes a minute or two. It runs every
   step on known papers:
   - every search source, and related papers;
   - one full-text download per configured source (open access, arXiv, Elsevier,
     Wiley, Springer);
   - the PDF printed from text;
   - adding to Zotero and attaching the PDF, and the Find PDF plugin.

   Each step prints PASS, FAIL or SKIP. Downloaded test files are deleted, and the
   Zotero test item goes to Zotero's trash.
2. Show the user the table in plain words: what works now, and what is skipped
   because they chose not to set it up.
3. Fix each FAIL with the hint on its line, then run `selftest` again:
   - Elsevier subscription or Wiley FAIL with http 403 usually means they are off campus.
     Connect the VPN, or, for Elsevier,
     get `ELSEVIER_INSTTOKEN`.
     Without either, that is expected: tell the user and move on.
   - Springer FAIL, or Wiley FAIL on campus: re-check the key (section 3).
   - One search source FAIL with HTTP 429 or 5xx: it is busy; try again later. The
     others still work.
   - Zotero FAIL: go back to section 4. Is Zotero running? Is the local API setting
     ticked? Did they choose Always Allow?
4. When everything they set up passes, do one real run on their topic:
   `search "<their topic>" -n 5`, let them pick, and `fetch` with
   `--collection "<topic>"` (or show how to import `library.ris` without Zotero).
5. Tell them how to update later: `git -C <skill folder> pull`, or the plugin update
   if they installed it from the marketplace. If something stops working later,
   `selftest` is the first thing to run.
