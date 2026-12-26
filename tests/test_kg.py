import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import kg
from agent.kg import _match_node, canonicalize_concept, concept_quality, observations_from_specs


class CanonicalizationTests(unittest.TestCase):
    def test_cross_teacher_attention_titles_collapse(self):
        first = canonicalize_concept("Self-Attention: Query-Key Interaction")
        second = canonicalize_concept("Self-Attention Mechanism in Transformers")
        self.assertEqual(first[0], "self-attention")
        self.assertEqual(first, second)

    def test_multi_head_stays_distinct_from_self_attention(self):
        name, _label = canonicalize_concept("Multi-head attention splits the input into four heads")
        self.assertEqual(name, "multi-head-attention")

    def test_structured_widget_scores_as_good_exemplar(self):
        quality = concept_quality({
            "title": "Softmax",
            "explanation": "Turns logits into probabilities.",
            "widget": "softmax",
            "params": {"logits": [1, 2, 3]},
        })
        self.assertGreaterEqual(quality, 0.7)


class MatchingTests(unittest.TestCase):
    def test_exact_canonical_name_is_perfect_match(self):
        node, score = _match_node("self-attention", [{"name": "self-attention"}])
        assert node is not None
        self.assertEqual(node["name"], "self-attention")
        self.assertEqual(score, 1.0)

    def test_unrelated_concept_is_not_forced_into_graph(self):
        node, _score = _match_node("mortgage-payment", [{"name": "self-attention"}])
        self.assertIsNone(node)


class SourceMetadataTests(unittest.TestCase):
    def test_cached_ai_video_keeps_real_teacher_identity(self):
        observations = observations_from_specs("kCc8FmEb1nY", "ai_stem", [{
            "time": 120,
            "title": "Attention Mechanism in RNNs",
            "explanation": "Attention focuses on relevant words.",
            "widget": "attention",
            "params": {"q": [[1, 0]], "k": [[1, 0]]},
        }])

        self.assertEqual(observations[0]["channel"], "Andrej Karpathy")
        self.assertEqual(observations[0]["video_title"], "Let's build GPT: from scratch, in code, spelled out")

    def test_video_without_metadata_gets_no_teacher(self):
        spec = [{
            "time": 180,
            "title": "Query-Key-Value attention mechanism",
            "explanation": "Queries and keys produce attention weights.",
            "widget": "attention",
            "params": {"q": [[1, 0]], "k": [[1, 0]]},
        }]
        unknown = observations_from_specs("unknown-video", "ai_stem", spec)[0]

        self.assertEqual(unknown["name"], "self-attention")
        self.assertEqual(unknown["channel"], "Unknown teacher")


class DataPathTests(unittest.TestCase):
    def test_load_observations_refuses_ids_that_escape_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            data.mkdir()
            secret = root / "secret"
            secret.mkdir()
            (secret / "concepts.json").write_text(json.dumps([{
                "time": 1,
                "title": "Softmax",
                "explanation": "x",
                "widget": "softmax",
                "params": {"logits": [1, 2]},
            }]))
            with patch.object(kg, "DATA", data), self.assertRaises(ValueError):
                kg.load_observations("../secret", "ai_stem")

    def test_benchmark_manifests_refuse_ids_that_escape_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            with patch.object(kg, "DATA", data), self.assertRaises(ValueError):
                kg._data_file("../secret", "frames.json")


if __name__ == "__main__":
    unittest.main()
