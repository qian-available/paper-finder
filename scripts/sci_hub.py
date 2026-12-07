"""DOI-based PDF fallback for Sci-Hub, without LLM or browser dependencies."""

import asyncio
from collections.abc import Sequence
import functools
import html
import html.parser
import re
import urllib.parse

import common
from etils import epath
import paper
import polite_http


DEFAULT_BASE_URL = "https://sci-hub.vg"
DEFAULT_MIRRORS = (
    "https://sci-hub.al",
    "https://sci-hub.ru",
    "https://sci-hub.st",
    "https://sci-hub.se",
)
_MAX_LINKS = 5
_MAX_DEPTH = 2


def normalize_base_url(value: str) -> str:
  """Validate a configured mirror before making requests."""
  value = value.strip().rstrip("/")
  parsed = urllib.parse.urlsplit(value)
  if (
      parsed.scheme not in ("http", "https")
      or not parsed.hostname
      or parsed.username is not None
      or parsed.password is not None
      or parsed.query
      or parsed.fragment
  ):
    raise ValueError("Sci-Hub URL must be an HTTP(S) base URL without credentials, query or fragment")
  # Accessing port also validates malformed port numbers.
  _ = parsed.port
  return value


def parse_mirror_urls(value: str) -> list[str]:
  """Read an ordered mirror list from SCI_HUB_MIRRORS."""
  return list(dict.fromkeys(
      normalize_base_url(url)
      for url in re.split(r"[,;\s]+", value.strip()) if url
  ))


@functools.cache
def _get_client(origin: str) -> polite_http.HttpClient:
  return polite_http.HttpClient(
      origin,
      qps=0.5,
      # The PDF CDN rejects the previous custom PaperFinder User-Agent with
      # HTTP 403, even when the mirror landing page itself accepts it.
      user_agent="Mozilla/5.0",
      max_retries=0,
      timeout=30,
  )


def _fetch(url: str, referer: str):
  parsed = urllib.parse.urlsplit(url)
  return _get_client(f"{parsed.scheme}://{parsed.netloc}").fetch(
      url, headers={"Referer": referer}
  )


class _PDFLinkParser(html.parser.HTMLParser):
  """Extract embedded PDFs and literal save links; never execute JavaScript."""

  def __init__(self, page_url: str):
    super().__init__()
    self.page_url = page_url
    self.links: list[str] = []

  def _add(self, value: str | None) -> None:
    if not value:
      return
    # Save buttons use JavaScript string literals containing escaped slashes.
    value = value.replace(r"\/", "/")
    url = urllib.parse.urljoin(self.page_url, html.unescape(value).strip())
    url, _ = urllib.parse.urldefrag(url)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
      return
    if parsed.username is not None or parsed.password is not None:
      return
    # PDF.js viewers commonly carry the actual PDF in a URL parameter.
    for key, values in urllib.parse.parse_qs(parsed.query).items():
      if key.lower() == "file":
        for file_url in values:
          # Add directly rather than recursively parsing untrusted parameters.
          resolved = urllib.parse.urljoin(url, file_url)
          dest = urllib.parse.urlsplit(resolved)
          if (
              dest.scheme in ("http", "https") and dest.hostname
              and dest.username is None and dest.password is None
          ):
            resolved, _ = urllib.parse.urldefrag(resolved)
            if resolved not in self.links:
              self.links.append(resolved)
    if url not in self.links:
      self.links.append(url)

  def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
    attrs = dict(attrs)
    if tag in ("iframe", "embed"):
      self._add(attrs.get("src"))
    elif tag == "object":
      self._add(attrs.get("data"))
    elif tag == "a":
      href = attrs.get("href") or ""
      if ".pdf" in href.lower() or "download" in attrs:
        self._add(href)
    elif tag == "meta":
      name = (attrs.get("name") or attrs.get("property") or "").lower()
      if name == "citation_pdf_url":
        self._add(attrs.get("content"))
    # Older Sci-Hub pages use a save button with a literal location assignment.
    onclick = attrs.get("onclick") or ""
    for match in re.finditer(
        r"(?:window\.|document\.)?location(?:\.href)?\s*=\s*(['\"])(.*?)\1",
        onclick,
        flags=re.IGNORECASE,
    ):
      self._add(match.group(2))


def _get_pdf_sync(
    p: paper.TargetPaper, output_dir: epath.PathLike, base_url: str
) -> None:
  page_url = f"{base_url}/{urllib.parse.quote(p.doi, safe='/')}"
  if page_url in p.logs:
    return
  log = p.logs[page_url]
  pending = [(page_url, base_url + "/", 0)]
  seen = set()
  while pending and len(seen) < _MAX_LINKS + 1:
    url, referer, depth = pending.pop(0)
    if url in seen:
      continue
    seen.add(url)
    try:
      resp = _fetch(url, referer)
      if resp.data.startswith(b"%PDF-"):
        p.add_fulltext_pdf(
            data=resp.data,
            output_dir=output_dir,
            source=resp.url,
            license_str="unknown",
        )
        if len(resp.data) >= 1024:
          log.append(f"Completed: Sci-Hub PDF from {resp.url}")
          return
        log.append(f"Invalid or truncated PDF: {url}")
        continue
      text = resp.text
      if re.search(
          r"<title[^>]*>\s*Just a moment|verify you are human|"
          r"id\s*=\s*['\"]captcha|name\s*=\s*['\"]captcha",
          text, re.IGNORECASE,
      ):
        log.append(f"Access challenge or CAPTCHA; skipped: {url}")
        continue
      if depth >= _MAX_DEPTH:
        log.append(f"Non-PDF response: {url}")
        continue
      parser = _PDFLinkParser(resp.url)
      parser.feed(text)
      pending.extend(
          (link, resp.url, depth + 1)
          for link in parser.links[:_MAX_LINKS] if link not in seen
      )
      if not parser.links:
        log.append(f"No PDF link found (unavailable or page changed): {url}")
    except Exception as e:
      log.append(f"Error fetching Sci-Hub resource {url}: {str(e)[:200]}")
  log.append("Sci-Hub fallback exhausted without a valid PDF")


async def try_sci_hub(
    papers: Sequence[paper.TargetPaper],
    output_dir: epath.PathLike,
    base_url: str = DEFAULT_BASE_URL,
    *,
    mirror_urls: Sequence[str] | None = None,
) -> None:
  """Try a bounded DOI lookup only for papers still needing PDF content."""
  base_url = normalize_base_url(base_url)
  if mirror_urls is None:
    # Respect an explicitly selected alternative base URL.
    mirror_urls = DEFAULT_MIRRORS if base_url == DEFAULT_BASE_URL else ()
  sources = list(dict.fromkeys([
      base_url, *(normalize_base_url(url) for url in mirror_urls)
  ]))
  valid_targets = [
      p for p in papers
      if p.doi and p.need(paper.Content.FULLTEXT_PDF)
      and not any(
          found["filenames"] == ["main.pdf"]
          for found in p.found.values() if found["source"] is not None
      )
  ]
  if not valid_targets:
    return
  print(f"Trying Sci-Hub PDF fallback for {len(valid_targets)} papers...")
  # A sequential batch avoids concurrent bursts against a mirror.
  for p in valid_targets:
    for source in sources:
      if not p.need(paper.Content.FULLTEXT_PDF):
        break
      await asyncio.to_thread(_get_pdf_sync, p, output_dir, source)
