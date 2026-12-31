import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ingest
from agent.video_meta import VideoMeta
from ingest import fetch_metadata, write_metadata


class MetadataTests(unittest.TestCase):
    def test_write_metadata_persists_rounded_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            write_metadata(out, 331.000454)

            self.assertEqual(json.loads((out / "metadata.json").read_text()), {"duration": 331.0})

    def test_fetch_metadata_parses_yt_dlp_fields_into_video_meta(self):
        stdout = json.dumps({
            "title": "Attention Is All You Need",
            "channel": "3Blue1Brown",
            "description": "A lecture about transformers.",
            "tags": ["transformers", "attention"],
            "categories": ["Education"],
            "language": "en",
        })
        completed = subprocess.CompletedProcess(["yt-dlp"], 0, stdout=stdout, stderr="")
        with patch.object(ingest.subprocess, "run", return_value=completed) as run:
            meta = fetch_metadata("https://www.youtube.com/watch?v=kCc8FmEb1nY")

        cmd = run.call_args.args[0]
        self.assertIn("--skip-download", cmd)
        self.assertIn("--print", cmd)
        self.assertIsInstance(meta, VideoMeta)
        self.assertEqual(meta.title, "Attention Is All You Need")
        self.assertEqual(meta.channel, "3Blue1Brown")
        self.assertEqual(meta.description, "A lecture about transformers.")
        self.assertEqual(meta.tags, ["transformers", "attention"])
        self.assertEqual(meta.categories, ["Education"])
        self.assertEqual(meta.language, "en")

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            with patch.object(ingest, "write_video_meta") as write:
                write_metadata(out, 331.000454, meta)
            written = write.call_args.args[1]
            self.assertIsInstance(written, VideoMeta)
            self.assertEqual(written.duration, 331.0)
            self.assertEqual(written.title, "Attention Is All You Need")
            self.assertEqual(written.channel, "3Blue1Brown")
            self.assertEqual(written.tags, ["transformers", "attention"])
            self.assertEqual(written.categories, ["Education"])
            self.assertEqual(written.language, "en")

    def test_metadata_fetch_failure_still_persists_duration(self):
        cases = [
            subprocess.CompletedProcess(["yt-dlp"], 1, stdout="", stderr="ERROR"),
            subprocess.CompletedProcess(["yt-dlp"], 0, stdout="not json", stderr=""),
        ]
        for completed in cases:
            with self.subTest(returncode=completed.returncode, stdout=completed.stdout):
                with patch.object(ingest.subprocess, "run", return_value=completed):
                    meta = fetch_metadata("https://www.youtube.com/watch?v=kCc8FmEb1nY")
                with tempfile.TemporaryDirectory() as directory:
                    out = Path(directory)
                    write_metadata(out, 42.12345, meta)
                    self.assertEqual(json.loads((out / "metadata.json").read_text()),
                                     {"duration": 42.123})

    def test_invalid_metadata_types_fall_back_to_empty_fields(self):
        stdout = json.dumps({
            "title": 7,
            "channel": None,
            "description": ["not", "a", "string"],
            "tags": "not a list",
            "categories": ["Education", 3, None],
            "language": False,
        })
        completed = subprocess.CompletedProcess(["yt-dlp"], 0, stdout=stdout, stderr="")
        with patch.object(ingest.subprocess, "run", return_value=completed):
            meta = fetch_metadata("https://www.youtube.com/watch?v=kCc8FmEb1nY")

        self.assertEqual(meta.title, "")
        self.assertEqual(meta.channel, "")
        self.assertEqual(meta.description, "")
        self.assertEqual(meta.tags, [])
        self.assertEqual(meta.categories, ["Education"])
        self.assertEqual(meta.language, "")


class FileIngestMetadataTests(unittest.TestCase):
    def test_file_ingest_metadata_has_no_youtube_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            src = root / "talk.mp4"
            src.write_bytes(b"video")
            out = root / "up-0123456789ab"
            with patch.object(ingest, "duration_sec", return_value=30.0), \
                    patch.object(ingest, "extract_frames", return_value=[]), \
                    patch.object(ingest, "publish_frames", return_value=0), \
                    patch.object(ingest.subprocess, "run",
                                 side_effect=AssertionError("no subprocess")):
                ingest.ingest_file(src, "up-0123456789ab", out)

            self.assertEqual(json.loads((out / "metadata.json").read_text()),
                             {"duration": 30.0, "source": "upload", "filename": "talk.mp4"})


if __name__ == "__main__":
    unittest.main()
