import hashlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tenacity import wait_none
from tokenizers import Tokenizer
from tokenizers.models import WordLevel

from refresh_citations import refresh
from src import citations, embed


class CitationTests(unittest.TestCase):
    @patch("refresh_citations.fetch_citation_counts")
    def test_id_fallback_zero_and_missing(self, lookup):
        papers = [
            {"source": "JF", "id": "10.1111/ABC", "cited_by_count": 6},
            {"source": "RFS", "doi": "https://doi.org/10.1093/rfs/a"},
            {"source": "JFE", "id": "10.1016/j.test", "cited_by_count": 9},
            {"source": "MS", "id": "10.9999/non-target"},
        ]
        lookup.return_value = {"10.1111/abc": 0, "10.1093/rfs/a": 4}
        self.assertEqual(refresh(papers), 2)
        lookup.assert_called_once_with(["10.1111/abc", "10.1093/rfs/a", "10.1016/j.test"])
        self.assertEqual([p.get("cited_by_count") for p in papers], [0, 4, 9, None])

    @patch("refresh_citations.fetch_citation_counts", return_value={})
    def test_empty_selection_or_response_fails(self, lookup):
        with self.assertRaises(RuntimeError):
            refresh([{"source": "JF"}])
        lookup.assert_not_called()
        with self.assertRaises(RuntimeError):
            refresh([{"source": "JF", "id": "10.1111/test"}])

    @patch("src.citations.time.sleep")
    @patch("src.citations.requests.Session")
    def test_match_by_doi_and_retry_only_omissions(self, session, sleep):
        client = session.return_value.__enter__.return_value
        client.get.return_value.json.side_effect = [{"results": [
            {"doi": "https://doi.org/10.1111/B", "cited_by_count": 10},
            {"doi": "https://doi.org/10.1111/x", "cited_by_count": 22},
        ]}, {"doi": "https://doi.org/10.1111/a", "cited_by_count": 3}]
        counts = citations.fetch_citation_counts(["10.1111/a", "10.1111/b", "10.1111/A"])
        self.assertEqual(counts, {"10.1111/a": 3, "10.1111/b": 10})
        self.assertEqual(client.get.call_count, 2)
        self.assertTrue(client.get.call_args.args[0].endswith("10.1111/a"))


class ModelTests(unittest.TestCase):
    def test_tokenizer_api_even_on_days_without_new_papers(self):
        tokenizer = Tokenizer(WordLevel({"test": 0}))
        tokenizer.enable_truncation(max_length=512)
        tokenizer.enable_padding()
        self.assertEqual(tokenizer.encode_batch(["test"])[0].ids, [0])

    @patch("src.embed.urllib.request.urlopen")
    def test_retry_interrupted_and_truncated_downloads(self, get):
        data = b"valid model"
        get.side_effect = [TimeoutError(), io.BytesIO(b"partial"), io.BytesIO(data)]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "model"
            embed._download.retry_with(wait=wait_none())(
                path, "model", hashlib.sha256(data).hexdigest())
            self.assertEqual(path.read_bytes(), data)
            self.assertEqual(list(path.parent.iterdir()), [path])

    @patch("src.embed.urllib.request.urlopen", side_effect=TimeoutError())
    def test_exhausted_retries_leave_existing_file_untouched(self, get):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "model"
            path.write_bytes(b"previous")
            with self.assertRaises(TimeoutError):
                embed._download.retry_with(wait=wait_none())(path, "model", "digest")
            self.assertEqual(get.call_count, 4)
            self.assertEqual(path.read_bytes(), b"previous")
            self.assertEqual(list(path.parent.iterdir()), [path])
