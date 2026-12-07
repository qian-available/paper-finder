"""Run with: uv run tests/test_sci_hub.py"""

# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "etils",
#   "google-cloud-storage",
#   "polite-http>=0.1.4",
#   "python-dotenv",
# ]
# ///

import asyncio
import contextlib
import io
import http.server
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import get_papers
import paper
import sci_hub


PDF = b"%PDF-1.7\n" + b"0" * 1100
BASE = "https://sci-hub.vg"
DOI = "10.1234/example"
PAGE = f"{BASE}/{DOI}"


def response(url, data):
  return SimpleNamespace(url=url, data=data, text=data.decode("utf-8", "replace"))


def target(**kwargs):
  return paper.TargetPaper(
      doi=DOI, name_by="doi", content_needed=["fulltext_pdf"], **kwargs
  )


class LinkTests(unittest.TestCase):

  def test_embeds_save_links_and_entities(self):
    parser = sci_hub._PDFLinkParser(PAGE)
    parser.feed('''
      <iframe id="pdf" src="//cdn.example/p.pdf#view=FitH"></iframe>
      <embed src="/p.pdf?x=1&amp;y=2">
      <object data="../object.pdf"></object>
      <a download href="/download/123">save</a>
      <meta name="citation_pdf_url" content="/meta.pdf">
      <button onclick="location.href='/saved.pdf?download=true'">save</button>
      <a href="https://advert.example/">ad</a>
      <iframe src="javascript:alert(1)"></iframe>
      <embed src="data:application/pdf;base64,AA==">
      <a href="/saved.pdf?download=true">duplicate</a>
    ''')
    self.assertEqual(parser.links, [
        "https://cdn.example/p.pdf", BASE + "/p.pdf?x=1&y=2",
        BASE + "/object.pdf", BASE + "/download/123",
        BASE + "/meta.pdf", BASE + "/saved.pdf?download=true",
    ])

  def test_pdfjs_file_is_tried_before_viewer(self):
    parser = sci_hub._PDFLinkParser(PAGE)
    parser.feed('<iframe src="/viewer.html?file=%2Fpaper.pdf%3Fx%3D1%26y%3D2"></iframe>')
    self.assertEqual(parser.links[0], BASE + "/paper.pdf?x=1&y=2")

  def test_base_url_validation(self):
    self.assertEqual(sci_hub.normalize_base_url(" https://sci-hub.vg/ "), BASE)
    for value in ["file:///tmp", "https://", "https://a/?q=1", "https://u:p@a", "https://a:bad"]:
      with self.subTest(value=value), self.assertRaises(ValueError):
        sci_hub.normalize_base_url(value)

  def test_configured_mirror_list_order_and_deduplication(self):
    self.assertEqual(sci_hub.parse_mirror_urls(
        " https://sci-hub.vg/, https://sci-hub.al ; https://sci-hub.vg\nhttps://sci-hub.ru "
    ), [BASE, "https://sci-hub.al", "https://sci-hub.ru"])


class FetchTests(unittest.TestCase):

  def setUp(self):
    self.temp = tempfile.TemporaryDirectory()
    self.addCleanup(self.temp.cleanup)
    self.output = pathlib.Path(self.temp.name)
    # Single-site behavior is exercised here; MirrorTests covers failover.
    patcher = mock.patch.object(sci_hub, "DEFAULT_MIRRORS", ())
    patcher.start()
    self.addCleanup(patcher.stop)

  def test_embedded_pdf_saved_with_provenance_and_no_repeat(self):
    p = target()
    landing = response(PAGE, b'<iframe src="//cdn.example/p.pdf#zoom=100"></iframe>')
    pdf = response("https://cdn.example/final.pdf", PDF)
    with mock.patch.object(sci_hub, "_fetch", side_effect=[landing, pdf]) as fetch:
      asyncio.run(sci_hub.try_sci_hub([p], self.output))
      asyncio.run(sci_hub.try_sci_hub([p], self.output))
      self.assertEqual(fetch.call_count, 2)
      fetch.assert_any_call("https://cdn.example/p.pdf", PAGE)
    self.assertEqual((self.output / p.dirname / "main.pdf").read_bytes(), PDF)
    self.assertEqual(p.found["fulltext_pdf"], {
        "source": pdf.url, "license": "unknown", "filenames": ["main.pdf"],
    })

  def test_direct_pdf_and_url_encoded_doi(self):
    p = paper.TargetPaper(doi="10.1234/a?b#c", name_by="doi")
    with mock.patch.object(sci_hub, "_fetch", return_value=response(PAGE, PDF)) as fetch:
      asyncio.run(sci_hub.try_sci_hub([p], self.output))
    fetch.assert_called_once_with(BASE + "/10.1234/a%3Fb%23c", BASE + "/")
    self.assertFalse(p.work_remaining())

  def test_non_pdf_challenge_truncated_and_http_error_are_failures(self):
    cases = [
        b"<html>No article found</html>",
        b'<form><input name="captcha"></form>',
        b"<title>Just a moment...</title>",
        b"%PDF-1.7\ntruncated", RuntimeError("HTTP 403 Forbidden"),
    ]
    for value in cases:
      with self.subTest(value=value):
        p = target()
        options = {"side_effect": value} if isinstance(value, Exception) else {
            "return_value": response(PAGE, value)
        }
        with mock.patch.object(sci_hub, "_fetch", **options) as fetch:
          asyncio.run(sci_hub.try_sci_hub([p], self.output))
          asyncio.run(sci_hub.try_sci_hub([p], self.output))
          self.assertEqual(fetch.call_count, 1)
        self.assertIsNone(p.found["fulltext_pdf"]["source"])
        self.assertFalse((self.output / p.dirname / "main.pdf").exists())
        self.assertTrue(p.logs[PAGE])

  def test_nested_viewer_is_bounded_and_cycle_is_not_retried(self):
    p = target()
    def nested(url, referer):
      return response(url, b'<iframe src="/a"></iframe><iframe src="/b"></iframe><iframe src="/c"></iframe><iframe src="/d"></iframe><iframe src="/e"></iframe><iframe src="/f"></iframe>')
    with mock.patch.object(sci_hub, "_fetch", side_effect=nested) as fetch:
      asyncio.run(sci_hub.try_sci_hub([p], self.output))
      self.assertLessEqual(fetch.call_count, 6)
      urls = [call.args[0] for call in fetch.call_args_list]
      self.assertEqual(len(urls), len(set(urls)))
    self.assertTrue(p.work_remaining())

  def test_irrelevant_or_completed_targets_are_skipped(self):
    no_doi = paper.TargetPaper(title="Example", name_by="title")
    xml = paper.TargetPaper(doi=DOI, name_by="doi", content_needed=["fulltext_xml"])
    done = target()
    done.add_fulltext_pdf(data=PDF, output_dir=self.output, source="pmc", license_str="CC BY")
    with mock.patch.object(sci_hub, "_fetch") as fetch:
      asyncio.run(sci_hub.try_sci_hub([no_doi, xml, done], self.output))
      fetch.assert_not_called()


class MirrorTests(unittest.TestCase):

  def test_default_403_then_mirror_escaped_save_link(self):
    mirror_page = "https://sci-hub.al/" + DOI
    landing = rb'''<a onclick="location.href='https:\/\/cdn.example\/p.pdf?download=true'">save</a>
    <iframe src="https://cdn.example/p.pdf#view=FitH"></iframe>'''
    pdf_url = "https://cdn.example/p.pdf?download=true"
    p = target()
    with tempfile.TemporaryDirectory() as output, mock.patch.object(
        sci_hub, "_fetch", side_effect=[
            RuntimeError("HTTP 403 Forbidden"),
            response(mirror_page, landing), response(pdf_url, PDF),
        ]
    ) as fetch:
      asyncio.run(sci_hub.try_sci_hub([p], output))
      self.assertEqual(fetch.call_args_list, [
          mock.call(PAGE, BASE + "/"),
          mock.call(mirror_page, "https://sci-hub.al/"),
          mock.call(pdf_url, mirror_page),
      ])
      self.assertEqual(p.found["fulltext_pdf"]["source"], pdf_url)
      self.assertEqual((pathlib.Path(output) / p.dirname / "main.pdf").read_bytes(), PDF)
      self.assertIn("403", p.logs[PAGE][0])
      self.assertIn("Completed", p.logs[mirror_page][-1])

  def test_exhausted_mirrors_are_not_retried(self):
    p = target()
    with tempfile.TemporaryDirectory() as output, mock.patch.object(
        sci_hub, "_fetch", side_effect=RuntimeError("HTTP 403 Forbidden")
    ) as fetch:
      asyncio.run(sci_hub.try_sci_hub([p], output))
      asyncio.run(sci_hub.try_sci_hub([p], output))
      self.assertEqual(fetch.call_count, 1 + len(sci_hub.DEFAULT_MIRRORS))
      self.assertTrue(p.work_remaining())

  def test_primary_success_stops_before_mirror(self):
    p = target()
    with tempfile.TemporaryDirectory() as output, mock.patch.object(
        sci_hub, "_fetch", return_value=response(PAGE, PDF)
    ) as fetch:
      asyncio.run(sci_hub.try_sci_hub([p], output))
      fetch.assert_called_once_with(PAGE, BASE + "/")

  def test_later_mirror_succeeds_after_first_two_fail(self):
    p = target()
    third = "https://sci-hub.ru/" + DOI
    with tempfile.TemporaryDirectory() as output, mock.patch.object(
        sci_hub, "_fetch", side_effect=[
            RuntimeError("403"), RuntimeError("timeout"), response(third, PDF),
        ]
    ) as fetch:
      asyncio.run(sci_hub.try_sci_hub([p], output))
      self.assertEqual([call.args[0] for call in fetch.call_args_list], [
          PAGE, "https://sci-hub.al/" + DOI, third,
      ])
      self.assertEqual(p.found["fulltext_pdf"]["source"], third)

  def test_explicit_base_does_not_add_default_mirror(self):
    p = target()
    with tempfile.TemporaryDirectory() as output, mock.patch.object(
        sci_hub, "_fetch", side_effect=RuntimeError("HTTP 403 Forbidden")
    ) as fetch:
      asyncio.run(sci_hub.try_sci_hub([p], output, "https://custom.example"))
      fetch.assert_called_once_with("https://custom.example/" + DOI, "https://custom.example/")


class PipelineTests(unittest.TestCase):

  def test_default_override_and_disable_with_existing_sources_preserved(self):
    for flags, env_url, env_mirrors, expected in [
        ([], "", "", [BASE, *sci_hub.DEFAULT_MIRRORS]),
        ([], "https://mirror.example", "", ["https://mirror.example"]),
        ([], "https://ignored.example", "https://one.example, https://two.example,https://one.example/", ["https://one.example", "https://two.example"]),
        (["--sci-hub-url", "https://cli.example/"], "https://env.example", "https://ignored.example", ["https://cli.example"]),
        (["--sci-hub-mirrors", "https://a.example", "https://b.example", "https://a.example/"], "https://env.example", "https://ignored.example", ["https://a.example", "https://b.example"]),
        (["--sci-hub-mirrors", "https://a.example", "https://b.example", "https://c.example", "https://d.example"], "", "", ["https://a.example", "https://b.example", "https://c.example", "https://d.example"]),
        (["--skip-sci-hub"], "invalid", "invalid", None),
    ]:
      with self.subTest(flags=flags), tempfile.TemporaryDirectory() as output:
        calls = []
        def provider(name):
          async def run(*args, **kwargs):
            calls.append(name)
          return run
        async def metadata(papers, *args):
          calls.append("metadata")
          papers[0].doi = DOI  # DOI learned from metadata must reach fallback.
        patches = [
            mock.patch.object(get_papers.pmc, "try_pmc", side_effect=provider("pmc")),
            mock.patch.object(get_papers.arxiv, "try_arxiv", side_effect=provider("arxiv")),
            mock.patch.object(get_papers.openalex, "OpenAlexClient", return_value=SimpleNamespace(quota_exhausted=False)),
            mock.patch.object(get_papers.openalex, "try_openalex_metadata", side_effect=metadata),
            mock.patch.object(get_papers.openalex, "try_openalex_content", side_effect=provider("oa_content")),
            mock.patch.object(get_papers.publisher, "try_publisher_pdf_links", side_effect=provider("pdf")),
            mock.patch.object(get_papers.publisher, "try_publisher_landing_pages", side_effect=provider("landing")),
            mock.patch.object(get_papers.dotenv, "load_dotenv"),
        ]
        with contextlib.ExitStack() as stack:
          for patch in patches:
            stack.enter_context(patch)
          stack.enter_context(mock.patch.dict(os.environ, {
              "SCI_HUB_URL": env_url, "SCI_HUB_MIRRORS": env_mirrors,
          }))
          fallback = stack.enter_context(mock.patch.object(get_papers.sci_hub, "try_sci_hub", side_effect=provider("sci_hub")))
          asyncio.run(get_papers.main([
              "--input-json", json.dumps({"title": "Example", "name_by": "title"}),
              "--download-dir", output, *flags,
          ]))
          expected_calls = ["pmc", "arxiv", "metadata", "pmc", "arxiv"]
          if expected:
            expected_calls.append("sci_hub")
          expected_calls.extend(["oa_content", "pdf", "landing"])
          if expected and len(expected) > 2:
            expected_calls.append("sci_hub")
          self.assertEqual(calls, expected_calls)
          if expected:
            groups = [expected[:2]]
            if len(expected) > 2:
              groups.append(expected[2:])
            self.assertEqual(fallback.call_count, len(groups))
            for call, group in zip(fallback.call_args_list, groups):
              self.assertEqual(call.args[2], group[0])
              self.assertEqual(call.kwargs["mirror_urls"], group[1:])
              self.assertEqual(call.args[0][0].doi, DOI)
          else:
            fallback.assert_not_called()
          self.assertEqual(len(json.loads((pathlib.Path(output) / "logs.json").read_text())), 1)


class PriorityBehaviorTests(unittest.TestCase):

  def run_pipeline(self, output, content_needed, sci_fetch, oa_pdf=None):
    """Exercise real source filtering while replacing external I/O only."""
    client = SimpleNamespace(quota_exhausted=False, env_params={"api_key": "test"})
    async def metadata(papers, *args):
      p = papers[0]
      p.doi = DOI
      p.has_openalex_pdf = True
      p.has_openalex_xml = True
      p.pdf_sources = [("https://publisher.example/p.pdf", "unknown")]
      p.landing_page_sources = [("https://publisher.example/article", "unknown")]

    def xml(p, output_dir, client):
      p.add_fulltext_xml(
          data="<article>Example</article>", output_dir=output_dir,
          source="openalex_xml", license_str="unknown",
      )

    def pdf(p, output_dir, client):
      p.add_fulltext_pdf(
          data=PDF, output_dir=output_dir, source="openalex_pdf",
          license_str="unknown",
      )

    with contextlib.ExitStack() as stack:
      for module, name in [(get_papers.pmc, "try_pmc"), (get_papers.arxiv, "try_arxiv")]:
        stack.enter_context(mock.patch.object(module, name, new=mock.AsyncMock()))
      stack.enter_context(mock.patch.object(get_papers.openalex, "OpenAlexClient", return_value=client))
      stack.enter_context(mock.patch.object(get_papers.openalex, "try_openalex_metadata", side_effect=metadata))
      stack.enter_context(mock.patch.object(get_papers.dotenv, "load_dotenv"))
      stack.enter_context(mock.patch.dict(os.environ, {"SCI_HUB_URL": "", "SCI_HUB_MIRRORS": ""}))
      fetch = stack.enter_context(mock.patch.object(sci_hub, "_fetch", side_effect=sci_fetch))
      oa_pdf_fetch = stack.enter_context(mock.patch.object(get_papers.openalex, "_fetch_pdf_content", side_effect=oa_pdf or pdf))
      oa_xml_fetch = stack.enter_context(mock.patch.object(get_papers.openalex, "_fetch_xml_content", side_effect=xml))
      pub_pdf = stack.enter_context(mock.patch.object(get_papers.publisher, "_get_pdf_from_publisher_sync"))
      pub_landing = stack.enter_context(mock.patch.object(get_papers.publisher, "_get_content_from_landing_page_sync"))
      stack.enter_context(mock.patch.object(get_papers.publisher.common, "llm_available", return_value=True))
      asyncio.run(get_papers.main([
          "--input-json", json.dumps({
              "title": "Example", "name_by": "title", "content_needed": content_needed,
          }), "--download-dir", output,
      ]))
      logs = json.loads((pathlib.Path(output) / "logs.json").read_text())[0]
      return logs, fetch, oa_pdf_fetch, oa_xml_fetch, pub_pdf, pub_landing

  def test_early_pdf_skips_later_pdf_downloads_but_still_fetches_xml(self):
    for needed in [["fulltext_pdf"], ["fulltext_pdf", "fulltext_xml"]]:
      with self.subTest(needed=needed), tempfile.TemporaryDirectory() as output:
        logs, fetch, oa_pdf, oa_xml, pub_pdf, pub_landing = self.run_pipeline(
            output, needed, lambda url, referer: response(url, PDF)
        )
        fetch.assert_called_once_with(PAGE, BASE + "/")
        oa_pdf.assert_not_called()
        pub_pdf.assert_not_called()
        pub_landing.assert_not_called()
        self.assertEqual(logs["found"]["fulltext_pdf"]["source"], PAGE)
        if "fulltext_xml" in needed:
          oa_xml.assert_called_once()
          self.assertEqual(logs["found"]["fulltext_xml"]["source"], "openalex_xml")
        else:
          oa_xml.assert_not_called()

  def test_openalex_pdf_success_skips_remaining_mirrors(self):
    with tempfile.TemporaryDirectory() as output:
      logs, fetch, oa_pdf, _, pub_pdf, pub_landing = self.run_pipeline(
          output, ["fulltext_pdf"], RuntimeError("HTTP 403 Forbidden")
      )
      self.assertEqual([call.args[0] for call in fetch.call_args_list], [
          PAGE, "https://sci-hub.al/" + DOI,
      ])
      oa_pdf.assert_called_once()
      pub_pdf.assert_not_called()
      pub_landing.assert_not_called()
      self.assertEqual(logs["found"]["fulltext_pdf"]["source"], "openalex_pdf")

  def test_last_mirrors_run_only_after_other_sources_fail(self):
    events = []
    def fetch(url, referer):
      events.append(url)
      if url.startswith("https://sci-hub.ru/"):
        return response(url, PDF)
      raise RuntimeError("HTTP 403 Forbidden")
    def oa_pdf(*args):
      events.append("openalex_pdf_failed")
    with tempfile.TemporaryDirectory() as output:
      logs, _, oa, _, pub_pdf, pub_landing = self.run_pipeline(
          output, ["fulltext_pdf"], fetch, oa_pdf=oa_pdf
      )
      self.assertEqual(events, [
          PAGE, "https://sci-hub.al/" + DOI,
          "openalex_pdf_failed", "https://sci-hub.ru/" + DOI,
      ])
      oa.assert_called_once()
      pub_pdf.assert_called_once()
      pub_landing.assert_called_once()
      self.assertEqual(logs["found"]["fulltext_pdf"]["source"], "https://sci-hub.ru/" + DOI)


class HTTPIntegrationTests(unittest.TestCase):

  def test_real_http_embed_redirect_and_pdf_write(self):
    requests = []
    class Handler(http.server.BaseHTTPRequestHandler):
      def do_GET(self):
        requests.append((self.path, self.headers.get("Referer")))
        # Reproduce the CDN rejection observed with the old custom agent.
        if "PaperFinder" in self.headers.get("User-Agent", ""):
          self.send_error(403)
          return
        if self.path == "/" + DOI:
          data = b'<iframe src="/download"></iframe>'
        elif self.path == "/download":
          self.send_response(302)
          self.send_header("Location", "/final.pdf")
          self.end_headers()
          return
        else:
          data = PDF
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

      def log_message(self, *args):
        pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
      with tempfile.TemporaryDirectory() as output:
        p = target()
        asyncio.run(sci_hub.try_sci_hub([p], output, base))
        self.assertEqual((pathlib.Path(output) / p.dirname / "main.pdf").read_bytes(), PDF)
        self.assertEqual(p.found["fulltext_pdf"]["source"], base + "/final.pdf")
        self.assertEqual(requests[:2], [
            ("/" + DOI, base + "/"), ("/download", base + "/" + DOI),
        ])
    finally:
      server.shutdown()
      server.server_close()
      thread.join(timeout=2)


if __name__ == "__main__":
  # Keep progress output from obscuring unittest results.
  with contextlib.redirect_stdout(io.StringIO()):
    unittest.main()
