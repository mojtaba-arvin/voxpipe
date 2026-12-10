#!/usr/bin/env python3
"""Exercise the optional retrieval runtime with a generated local-only model."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sentence_transformers import SentenceTransformer, models
from transformers import BertConfig, BertModel, BertTokenizerFast

from voxpipe.retrieval import LocalSentenceTransformerEmbeddingAdapter


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="voxpipe-retrieval-ci-") as temporary:
        root = Path(temporary)
        transformer_path = root / "transformer"
        transformer_path.mkdir()
        vocabulary = [
            "[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]",
            "voxpipe", "retrieval", "local", "query", "document", "audio", "transcript",
        ]
        vocab_path = root / "vocab.txt"
        vocab_path.write_text("\n".join(vocabulary) + "\n", encoding="utf-8")
        tokenizer = BertTokenizerFast(vocab_file=str(vocab_path), do_lower_case=True)
        tokenizer.save_pretrained(transformer_path)
        config = BertConfig(
            vocab_size=len(vocabulary),
            hidden_size=384,
            num_hidden_layers=1,
            num_attention_heads=6,
            intermediate_size=512,
            max_position_embeddings=32,
            hidden_dropout_prob=0.0,
            attention_probs_dropout_prob=0.0,
        )
        BertModel(config).save_pretrained(transformer_path)

        transformer = models.Transformer(str(transformer_path), max_seq_length=16)
        pooling = models.Pooling(
            transformer.get_word_embedding_dimension(),
            pooling_mode_mean_tokens=True,
        )
        sentence_model = SentenceTransformer(
            modules=[transformer, pooling],
            device="cpu",
        )
        model_path = root / "local-sentence-transformer"
        sentence_model.save_pretrained(str(model_path))

        adapter = LocalSentenceTransformerEmbeddingAdapter(
            model_path,
            model="voxpipe-ci/tiny-local-bert",
            model_version="sha256:" + ("a" * 64),
            dimensions=384,
            device="cpu",
        )
        query = adapter.embed_query("voxpipe retrieval query")
        documents = adapter.embed_documents(
            ["local transcript audio", "voxpipe retrieval document"]
        )
        assert len(query.values) == 384
        assert len(documents) == 2
        assert all(len(item.values) == 384 for item in documents)
        assert all(abs(sum(value * value for value in item.values) - 1.0) < 1e-3
                   for item in (query, *documents))
        assert query.model == "voxpipe-ci/tiny-local-bert"
        assert query.model_version == "sha256:" + ("a" * 64)
        print("local-only SentenceTransformer runtime and VoxPipe adapter passed")


if __name__ == "__main__":
    main()
