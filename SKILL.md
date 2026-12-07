---
name: paper-finder
description: >
  Use when downloading academic papers / literature (as pdfs, xmls, tex,
  txt, figures, or supplements). Do NOT use for paper search or querying paper
  metadata without downloading.
metadata:
  upstream: https://github.com/google-deepmind/science-skills
---

# Paper finder skill

Derived from Google DeepMind Science Skills. This independent adaptation adds
Sci-Hub PDF retrieval, configurable mirrors and staged download priority.
Modified on 2026-12-07; see [README.md](README.md) for provenance and setup.

## Prerequisites

1.  **`uv`**: Read [uv setup](references/uv.md) and follow its instructions to ensure
    `uv` is installed and on PATH.
2.  **First-run / daily check (`.licenses/paper_finder_LICENSE.txt`)**: Check
    `.licenses/paper_finder_LICENSE.txt` in the workspace root against today's
    `YYYY-MM-DD` date (`date +%F`):
    -   If it does **not** exist (first run ever) or contains a `YYYY-MM-DD`
        date earlier than today (first run of the day), run steps 3–6 below.
    -   If it contains today's `YYYY-MM-DD` date — or exists with no
        `YYYY-MM-DD` date (pre-seeded automated/headless runs) — skip directly
        to **Workflow**.
3.  **`OPENALEX_API_KEY` (optional, strongly recommended)**: Gives OpenAlex
    requests their own daily budget instead of a shared one, increases automated
    paper download success, and enables full-text PDF downloads (free at
    https://openalex.org/settings/api).
    -   Run the [credentials reference](references/credentials.md) silent check (which detects both keys
        configured via Antigravity's plugin **Accounts** tab and keys in
        `~/.env`).
    -   If `OPENALEX_API_KEY` is **not** set, **always** tell the user how to
        add a free key: open this plugin's **Accounts** tab → **openalex**, get
        a free key from https://openalex.org/settings/api, and paste it there
        (if their client has no Accounts tab, provide the safe terminal command
        from the [credentials reference](references/credentials.md) to save `OPENALEX_API_KEY` to `~/.env`).
        -   In interactive sessions, **pause before running `get_papers.py`**
            (after also showing step 4 if `USER_EMAIL` is unset and step 5 if
            this is the first run ever) and ask whether they want to add the key
            first or continue without one. Wait to run step 6 and
            `get_papers.py` until they add the key or reply to continue without
            one.
        -   In non-interactive, single-turn, or delegated subagent runs (where
            no user can reply), proceed without blocking and still include the
            Accounts tab setup instructions above in your reply.
4.  **`USER_EMAIL` (optional, non-blocking)**: Used for Unpaywall fallback
    (`api.unpaywall.org`) if OpenAlex quota is exhausted, and for optional
    polite-pool identification with NCBI.
    -   Run the [credentials reference](references/credentials.md) silent check. If `USER_EMAIL` is unset,
        **do not block** `get_papers.py` (override the credentials reference blocking
        rule); instead, **notify the user in chat** while proceeding:
        -   Inform them that `USER_EMAIL` is optional and, if provided, will be
            sent in requests to third-party APIs (OpenAlex, Unpaywall, and
            NCBI/PubMed Central).
        -   Explain that `USER_EMAIL` is **not** in Antigravity's **Accounts**
            tab — to set it, they can open a terminal outside Antigravity and
            run the safe command from the [credentials reference](references/credentials.md) to save
            `USER_EMAIL` to `~/.env` (or add `USER_EMAIL=<email>` directly to
            `~/.env` in a text editor).
5.  **Terms notice (first run ever only)**: If
    `.licenses/paper_finder_LICENSE.txt` did **not** exist, prominently show the
    user this text: "Users are responsible for complying with the terms of use
    and rate limits of any external services queried by these skills, and with
    the licenses and terms that apply to any data or other materials retrieved."
6.  **Record daily check**: Once steps 3–5 complete (immediately when not
    pausing in step 3, or right after the user responds to a step 3 pause),
    always create or update `.licenses/paper_finder_LICENSE.txt` with the terms
    notice text from step 5 and today's `YYYY-MM-DD` date (`date +%F`) so every
    setup path stamps today's date and steps 3–5 run at most once per day.

## Workflow

1.  Call the get_papers script. Example:

```bash
uv run scripts/get_papers.py --input_json \
'[{"doi": "10.1038/s41586-024-07487-w", "name_by": "doi", "content_needed": ["fulltext_pdf"]}]' \
--download_dir </path/to/download_dir>
```

-   The input is a JSON list representing target papers (or path to an
    equivalent JSON file).
-   The script is designed to work efficiently for bulk runs. If you need
    multiple papers, run once providing them all as a list.
-   Each target should have one or more id fields populated. Valid ids: `pmcid`,
    `doi`, `pmid`, `arxiv`, `openalex`, `title`. Set all ids you've been
    provided. Do not set ids from your own knowledge.
-   Each target should have a `name_by` field, indicating which id to use to
    name the output directory. The corresponding id must be populated.
-   Each target should have a `content_needed` field, containing a list of
    content types to download. Valid values: `fulltext_any`, `fulltext_pdf`,
    `fulltext_xml`, `fulltext_txt`, `fulltext_tex`, `figures`, `abstract`,
    `supplements`. Specify the minimal set that fulfills your needs. The script
    will keep exploring until *all* needed content is found (or all avenues have
    been exhausted). Typical settings:
    -   The paper will be read by a human: `["fulltext_any", "fulltext_pdf"]`
        (gets a PDF if possible, secures the full text in any other format as a
        fallback)
    -   A high level overview is sufficient: `["abstract"]` (may still download
        the full text if that's the easiest way to get the abstract)
    -   Paper will be read by an LLM, and we care about the methods /
        conclusions more than the raw data: `["fulltext_any"]`
    -   We need data likely to be in figures: `["fulltext_any", "figures"]`:
        (this request may be fulfilled e.g. by downloading a PDF; the figures
        aren't guaranteed to appear as separate files)
    -   Information in supplementary materials is required: `["fulltext_any",
        "supplements"]` (Note: supplements are especially hard to get
        programmatically and this may fail)
-   Each paper's output will appear in its own directory under `download_dir`.
-   For large bulk downloads, run the script in the background and report its
    progress to the user periodically; for small downloads (1-5 papers), running
    in the foreground is preferred.

### Sci-Hub PDF priority and fallback

The download order is:

1. PMC / arXiv, then OpenAlex metadata lookup and a second PMC / arXiv pass
   using any newly discovered IDs.
2. The first two Sci-Hub mirrors (`.vg` → `.al` by default).
3. OpenAlex full-text content, then publisher/repository PDF links and landing
   pages.
4. Remaining Sci-Hub mirrors (`.ru` → `.st` → `.se` by default).

Sci-Hub is tried only for papers with a DOI that still need content a PDF can
provide. A DOI discovered by OpenAlex is also usable. Once a PDF is obtained,
later PDF requests are skipped; other requested content, such as XML or
supplements, is still sought. Sci-Hub itself supplies PDFs only.

- The default ordered chain is `https://sci-hub.vg` → `https://sci-hub.al` →
  `https://sci-hub.ru` → `https://sci-hub.st` → `https://sci-hub.se`.
  Each paper's Sci-Hub attempts stop once a valid PDF has been saved. A failed or
  inaccessible mirror is logged and the next one is tried.
- Set the full chain with `--sci-hub-mirrors URL URL ...` or a comma-separated
  `SCI_HUB_MIRRORS` in the environment / `~/.env`. Duplicates are removed
  while preserving order. The first two configured mirrors run at step 2;
  any remaining mirrors run at step 4. Already tried mirrors are not repeated.
  No homepage or availability probe is needed before a download; a successful
  first mirror avoids requests to later mirrors.
- Use `--sci-hub-url URL` or `SCI_HUB_URL` to select a single site without
  automatic fallback; this single site runs at step 2. CLI options override
  environment configuration;
  `SCI_HUB_MIRRORS` takes precedence over `SCI_HUB_URL`.
- Use `--skip-sci-hub` to disable this fallback.
- The adapter in `scripts/sci_hub.py` extracts embedded PDF, PDF.js and save
  links without an LLM, including JavaScript-escaped save URLs and their
  `?download=true` query. It makes at most six fetch attempts per mirror per paper,
  using a 0.5 QPS limiter per requested host, no automatic retries and a
  30-second timeout per request.
- HTTP errors, access challenges, missing links and invalid PDF responses are
  recorded in `logs.json`. Do not report success unless `found` records a PDF.
  A successful download records the final PDF URL and `license: "unknown"`;
  availability does not establish an open-access license. CAPTCHA/access
  challenges stop that resource attempt without bypassing them; another
  configured mirror may still supply the paper.

Run the adapter regression tests with `uv run tests/test_sci_hub.py`. They use
mock responses and a local HTTP server; they do not download papers or require
API credentials.

Example with an explicit mirror chain:

```bash
uv run scripts/get_papers.py --input-json-path papers.json --download-dir downloads \
  --sci-hub-mirrors https://sci-hub.vg https://sci-hub.al https://sci-hub.ru
```

### Inspect results

2.  Check the summary in `download_dir/logs.json` for what was/wasn't
    downloaded. Each downloaded paper directory also gets its own `logs.json`
    with just that paper's entry.
3.  It contains a JSON list, with one entry per target paper.
4.  The `found` field contains a summary keyed on the type of content.
    Successful download example:

    `{"fulltext_any": {"source": "pmc_s3", "license": "CC BY", "filenames":
    ["main.pdf"]}}` Unsuccessful download example:
    `{"fulltext_pdf": {"source": null, "license": "unknown", "filenames": []}}`
    `filenames` gives the names of the relevant files in the paper's output
    directory. Full-text downloads (such as `main.pdf`, `main.xml`, `main.txt`,
    or `src/`) automatically satisfy `abstract` (and `main.pdf` / `src/` satisfy
    `figures`, while `src/` satisfies `supplements`), so separate files like
    `abstract.txt` are not written when full text is fetched first.

5.  The `logs` field contains details of each download method tried and the
    results.

6.  If the script fails to fetch some content, you may try other methods on your
    own.

    -   Do not spend more than 5 minutes in total without asking the user
        whether they want you to continue. Give them a summary of what's missing
        and what else you could try.
    -   Look at the script logs and don't retry methods that have already failed
        unless you strongly believe you can work around the error.

7.  Provide the user with a brief summary of what was and wasn't successfully
    downloaded.

8.  If the user has a clearly preferred format / storage location for papers,
    ask whether they want to move the downloaded files there. Ensure when you do
    so that you adhere to the user's existing naming scheme and directory
    structure.
