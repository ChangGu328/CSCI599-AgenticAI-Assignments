"""The pinned embedder, its test double, the weight fetch and the weights in the desk image's context.

Offline: no test opens a network connection. The weight fetch runs with a fake downloader, the
staging in a temporary tree with synthetic weight files, and the refusal of altered weights with
files that differ from their pins. One test loads the real pinned weights from the build cache when
deploy/fetch_weights.py has filled it and is skipped otherwise; with A4_REQUIRE_EMBEDDING_WEIGHTS=1
a missing cache is a failure. Check T-GATE-14 runs the measurement of spike A-6 on Compose; these
tests implement its offline parts: the weights load only after their SHA-256 matches the pin of
plan Section 8, they are staged into the desk image's context and nowhere else, and the database's
dimension check matches the embedder (ADR 0040, item 5).

Checks: T-GATE-14
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest import mock

import app_path

from desk import embedding
from desk.embedding import pins
from desk.embedding.testing import TEST_LABEL, HashingTestEmbedder

ASSIGNMENT_ROOT = Path(app_path.SRC).parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import build_context, fetch_weights  # noqa: E402

REQUIRE_WEIGHTS = "A4_REQUIRE_EMBEDDING_WEIGHTS"
HASH = "0" * 64
REQUIREMENTS = f"numpy==1.0.0 --hash=sha256:{HASH}\n"


def pinned(name: str, data: bytes) -> pins.PinnedFile:
    """A synthetic pin whose digest and size are those of data."""
    return pins.PinnedFile(f"files/{name}", name, hashlib.sha256(data).hexdigest(), len(data))


def cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


class PinsTests(unittest.TestCase):
    def test_the_pins_name_a_commit_and_two_files_with_sha256_digests(self) -> None:
        self.assertRegex(pins.REVISION, r"^[0-9a-f]{40}$")
        self.assertEqual([item.name for item in pins.FILES], ["model.onnx", "tokenizer.json"])
        for item in pins.FILES:
            self.assertRegex(item.sha256, r"^[0-9a-f]{64}$")
            self.assertGreater(item.size, 0)
            url = pins.download_url(item)
            self.assertTrue(url.startswith(f"https://huggingface.co/{pins.REPOSITORY}/resolve/{pins.REVISION}/"))
            self.assertNotIn("/main/", url)
        self.assertEqual(pins.MODEL_LABEL, f"{pins.REPOSITORY}@{pins.REVISION}")
        self.assertEqual((pins.DIMENSION, pins.MAX_TOKENS), (384, 256))

    def test_a_file_of_another_size_or_digest_is_refused(self) -> None:
        item = pinned("model.onnx", b"weights")
        pins.check_bytes(item, b"weights")
        with self.assertRaisesRegex(pins.WeightsError, "has 8 bytes"):
            pins.check_bytes(item, b"weights!")
        with self.assertRaisesRegex(pins.WeightsError, "SHA-256"):
            pins.check_bytes(item, b"WEIGHTS")

    def test_read_verified_returns_the_checked_bytes_and_names_a_missing_file(self) -> None:
        item = pinned("tokenizer.json", b"{}")
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            with self.assertRaisesRegex(pins.WeightsError, "tokenizer.json is missing"):
                pins.read_verified(directory, (item,))
            (directory / "tokenizer.json").write_bytes(b"{}")
            self.assertEqual(pins.read_verified(directory, (item,)), {"tokenizer.json": b"{}"})

    def test_the_image_directory_comes_before_the_cache_unless_a_directory_is_named(self) -> None:
        root = Path("/app")
        self.assertEqual(
            pins.candidate_dirs(root),
            (root / "models" / pins.WEIGHTS_NAME, root / "build" / "embedding-weights" / pins.REVISION),
        )
        self.assertEqual(pins.candidate_dirs(root, "/elsewhere"), (Path("/elsewhere"),))

    def test_the_schema_holds_every_vector_to_the_pinned_dimension(self) -> None:
        schema = (ASSIGNMENT_ROOT / "db" / "kb.sql").read_text(encoding="ascii")
        found = re.findall(r"vector_dims\(embedding\) = (\d+)", schema)
        self.assertEqual(found, [str(pins.DIMENSION)])
        self.assertIn("    embedding vector,\n", schema)


class TestDoubleTests(unittest.TestCase):
    def test_the_double_is_labelled_deterministic_and_unit_length(self) -> None:
        double = HashingTestEmbedder()
        self.assertEqual(double.label, TEST_LABEL)
        self.assertTrue(double.label.startswith("TEST DOUBLE"))
        self.assertEqual(double.dimension, pins.DIMENSION)
        first, empty = double.embed(["Replacement of Schedule C, line C-3", ""])
        self.assertEqual(first, HashingTestEmbedder().embed(["Replacement of Schedule C, line C-3"])[0])
        self.assertEqual(len(first), pins.DIMENSION)
        self.assertAlmostEqual(math.sqrt(cosine(first, first)), 1.0, places=9)
        self.assertEqual(empty, [1.0] + [0.0] * (pins.DIMENSION - 1))
        with self.assertRaises(ValueError):
            HashingTestEmbedder(1)

    def test_shared_words_point_closer_than_unrelated_words(self) -> None:
        query, near, far = HashingTestEmbedder().embed(
            ["freight terms of Schedule C", "Schedule C freight terms replaced", "unit price of a hex bolt"]
        )
        self.assertGreater(cosine(query, near), cosine(query, far))

    def test_the_double_gives_the_same_vector_in_another_process(self) -> None:
        code = (
            "import json, sys; sys.path.insert(0, sys.argv[1]);"
            "from desk.embedding.testing import HashingTestEmbedder;"
            "print(json.dumps(HashingTestEmbedder(16).vector('Schedule D line D-1')))"
        )
        environment = {**os.environ, "PYTHONHASHSEED": "12345"}
        output = subprocess.run(
            [sys.executable, "-c", code, str(ASSIGNMENT_ROOT / "src")],
            capture_output=True,
            text=True,
            check=True,
            env=environment,
        ).stdout
        self.assertEqual(json.loads(output), HashingTestEmbedder(16).vector("Schedule D line D-1"))


class PinnedEmbedderTests(unittest.TestCase):
    def test_mean_pooling_leaves_padding_out_and_scales_to_unit_length(self) -> None:
        import numpy as np

        from desk.embedding.onnx_embedder import mean_pool_normalize

        hidden = np.array([[[3.0, 0.0], [1.0, 0.0], [100.0, 100.0]]], dtype=np.float32)
        mask = np.array([[1, 1, 0]], dtype=np.int64)
        pooled = mean_pool_normalize(hidden, mask)
        self.assertEqual(pooled.shape, (1, 2))
        self.assertAlmostEqual(float(pooled[0][0]), 1.0, places=6)
        self.assertAlmostEqual(float(pooled[0][1]), 0.0, places=6)

    def test_altered_weights_are_refused_before_anything_is_loaded(self) -> None:
        from desk.embedding import onnx_embedder

        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            for item in pins.FILES:
                (directory / item.name).write_bytes(b"not the pinned file")
            with (
                mock.patch("desk.embedding.onnx_embedder.onnxruntime") as runtime,
                mock.patch("desk.embedding.onnx_embedder.Tokenizer") as tokenizer,
            ):
                with self.assertRaisesRegex(pins.WeightsError, "model.onnx"):
                    onnx_embedder.OnnxEmbedder.from_directory(directory)
                with self.assertRaisesRegex(embedding.EmbeddingUnavailableError, "model.onnx"):
                    embedding.load_pinned_embedder(directory)
            runtime.InferenceSession.assert_not_called()
            tokenizer.from_str.assert_not_called()

    def test_missing_weights_raise_the_error_a_caller_degrades_on(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            missing = Path(scratch) / "absent"
            with (
                mock.patch.dict(os.environ, {pins.WEIGHTS_DIR_VARIABLE: str(missing)}),
                self.assertRaisesRegex(embedding.EmbeddingUnavailableError, "no directory holds"),
            ):
                embedding.weights_dir()
            with self.assertRaisesRegex(embedding.EmbeddingUnavailableError, "missing"):
                embedding.load_pinned_embedder(Path(scratch))

    def test_the_pinned_weights_embed_as_the_model_card_specifies(self) -> None:
        cache = ASSIGNMENT_ROOT / pins.CACHE_DIR
        if not cache.is_dir():
            if os.environ.get(REQUIRE_WEIGHTS) == "1":
                self.fail(
                    f"{pins.CACHE_DIR} is missing and {REQUIRE_WEIGHTS} is 1; run python3 -m deploy.fetch_weights"
                )
            self.skipTest(f"{pins.CACHE_DIR} is missing; python3 -m deploy.fetch_weights fills it")
        embedder = embedding.load_pinned_embedder(cache)
        self.assertEqual((embedder.label, embedder.dimension), (pins.MODEL_LABEL, pins.DIMENSION))
        texts = ["Freight charges are governed by Schedule C as amended.", "Freight is billable as a separate line."]
        first = embedder.embed([*texts, "Unit codes: EA means one unit."])
        self.assertEqual(embedder.embed(texts), first[:2])
        for vector in first:
            self.assertEqual(len(vector), pins.DIMENSION)
            self.assertAlmostEqual(math.sqrt(cosine(vector, vector)), 1.0, places=5)
        self.assertGreater(cosine(first[0], first[1]), cosine(first[0], first[2]))
        long_text = " ".join(["word"] * 2000)
        self.assertEqual(len(embedder.embed([long_text])[0]), pins.DIMENSION)


class FetchWeightsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.cache = Path(self.scratch.name) / "cache"
        self.files = {"model.onnx": b"synthetic model", "tokenizer.json": b"{}"}
        self.pins = tuple(pinned(name, data) for name, data in self.files.items())
        self.urls: list[str] = []

    def downloader(self, url: str) -> bytes:
        self.urls.append(url)
        return self.files[url.rsplit("/", 1)[1]]

    def test_missing_files_are_downloaded_once_at_the_pinned_revision_and_kept(self) -> None:
        report = fetch_weights.fetch(self.cache, downloader=self.downloader, files=self.pins)
        self.assertEqual([entry["action"] for entry in report], ["downloaded", "downloaded"])
        self.assertEqual(self.urls, [pins.download_url(item) for item in self.pins])
        for name, data in self.files.items():
            self.assertEqual((self.cache / name).read_bytes(), data)
            self.assertEqual(stat.S_IMODE((self.cache / name).stat().st_mode), 0o644)
        again = fetch_weights.fetch(self.cache, downloader=self.downloader, files=self.pins)
        self.assertEqual([entry["action"] for entry in again], ["present", "present"])
        self.assertEqual(len(self.urls), 2)

    def test_a_download_that_differs_from_its_pin_leaves_nothing_behind(self) -> None:
        self.files["model.onnx"] = b"tampered model!"
        with self.assertRaisesRegex(pins.WeightsError, "model.onnx"):
            fetch_weights.fetch(self.cache, downloader=self.downloader, files=self.pins)
        self.assertEqual(sorted(path.name for path in self.cache.iterdir()), [])

    def test_a_present_file_that_differs_is_refused_and_a_source_directory_is_copied(self) -> None:
        source = Path(self.scratch.name) / "source"
        source.mkdir()
        for name, data in self.files.items():
            (source / name).write_bytes(data)
        report = fetch_weights.fetch(self.cache, source=source, downloader=self.downloader, files=self.pins)
        self.assertEqual([entry["action"] for entry in report], ["copied", "copied"])
        self.assertEqual(self.urls, [])
        (self.cache / "tokenizer.json").write_bytes(b"[]")
        with self.assertRaisesRegex(pins.WeightsError, "tokenizer.json"):
            fetch_weights.fetch(self.cache, downloader=self.downloader, files=self.pins)

    def test_the_downloader_refuses_any_host_but_hugging_face(self) -> None:
        with self.assertRaisesRegex(pins.WeightsError, "huggingface.co"):
            fetch_weights.urllib_downloader("https://example.com/model.onnx")


class ImageStagingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name) / "assignment"
        for name in ("Dockerfile", "launch.sh"):
            self.write(f"deploy/{name}", (ASSIGNMENT_ROOT / "deploy" / name).read_text(encoding="ascii"))
        for package in ("servicekit", "desk", "gate"):
            self.write(f"src/{package}/__init__.py", '"""Synthetic."""\n')
        self.data = {"model.onnx": b"synthetic model", "tokenizer.json": b"{}"}
        for name, data in self.data.items():
            path = self.root / "build" / "weights" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o600)
        self.weights = build_context.WeightsSource(
            cache=PurePosixPath("build/weights"),
            name="model-name",
            repository="synthetic/model",
            revision="1" * 40,
            files=tuple((name, hashlib.sha256(data).hexdigest(), len(data)) for name, data in self.data.items()),
        )

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")

    def exporter(self, argv: tuple[str, ...]) -> None:
        self.write(argv[-1], REQUIREMENTS)

    def stage(self, *images: str) -> build_context.StagedSet:
        return build_context.stage_images(self.root, images, self.exporter, weights=self.weights)

    def manifest(self, image: str) -> dict[str, object]:
        path = self.root / "build" / "deploy-images" / image / "models" / "manifest.json"
        loaded: dict[str, object] = json.loads(path.read_text(encoding="ascii"))
        return loaded

    def test_only_the_desk_context_carries_the_checked_weights(self) -> None:
        desk, gate = self.stage("desk", "gate").images
        self.assertIn("models/model-name/model.onnx", desk.files)
        self.assertIn("models/model-name/tokenizer.json", desk.files)
        self.assertEqual([name for name in gate.files if name.startswith("models/")], ["models/manifest.json"])
        staged = self.root / desk.directory / "models" / "model-name"
        for name, data in self.data.items():
            self.assertEqual((staged / name).read_bytes(), data)
            self.assertEqual(stat.S_IMODE((staged / name).stat().st_mode), 0o644)
        listed = self.manifest("desk")
        self.assertEqual(listed["revision"], "1" * 40)
        self.assertEqual(
            listed["files"],
            [
                {"path": f"model-name/{name}", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
                for name, data in self.data.items()
            ],
        )
        self.assertEqual(self.manifest("gate")["files"], [])

    def test_the_desk_staging_stops_without_the_weights_or_with_altered_ones(self) -> None:
        (self.root / "build" / "weights" / "tokenizer.json").write_bytes(b"[]")
        with self.assertRaisesRegex(build_context.StagingError, "differs from its pin"):
            self.stage("desk")
        (self.root / "build" / "weights" / "tokenizer.json").unlink()
        with self.assertRaisesRegex(build_context.StagingError, "deploy.fetch_weights"):
            self.stage("desk")
        self.stage("gate")

    def test_the_default_source_is_the_pins_of_the_embedder(self) -> None:
        source = build_context.pinned_weights()
        self.assertEqual(source.cache, pins.CACHE_DIR)
        self.assertEqual(source.name, pins.WEIGHTS_NAME)
        self.assertEqual(source.files, tuple((item.name, item.sha256, item.size) for item in pins.FILES))

    def test_the_dockerfile_copies_the_weights_before_the_code_and_the_user_switch(self) -> None:
        lines = [
            line.strip()
            for line in (ASSIGNMENT_ROOT / "deploy" / "Dockerfile").read_text(encoding="ascii").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        self.assertIn("COPY models ./models", lines)
        self.assertLess(lines.index("COPY models ./models"), lines.index("COPY src ./src"))
        self.assertLess(lines.index("COPY models ./models"), lines.index("USER 10001"))
        self.assertIn("WORKDIR /app", lines)
        self.assertEqual(pins.IMAGE_MODELS_DIR, PurePosixPath(build_context.MODELS_DIR))


if __name__ == "__main__":
    unittest.main()
