from __future__ import annotations

import math
import unittest

from graph.adapters.local_memory_embedding import (
    EMBEDDING_DIM,
    EMBEDDING_PROVIDER,
    cosine_dense,
    encode_query,
)


class LocalMemoryEmbeddingTest(unittest.TestCase):
    def test_encode_query_returns_expected_dense_dimension(self) -> None:
        vector = encode_query("投资风险决策")

        self.assertEqual(EMBEDDING_PROVIDER, "local_hash_char_ngram_v1")
        self.assertEqual(EMBEDDING_DIM, 256)
        self.assertEqual(len(vector), EMBEDDING_DIM)
        self.assertTrue(all(isinstance(value, float) for value in vector))
        self.assertAlmostEqual(math.sqrt(sum(value * value for value in vector)), 1.0)

    def test_encode_query_is_deterministic(self) -> None:
        self.assertEqual(encode_query("庄子怎么看死亡"), encode_query("庄子怎么看死亡"))

    def test_empty_query_returns_zero_vector(self) -> None:
        empty_vector = encode_query("")
        whitespace_vector = encode_query("   \t\n")

        self.assertEqual(len(empty_vector), EMBEDDING_DIM)
        self.assertTrue(all(value == 0.0 for value in empty_vector))
        self.assertEqual(empty_vector, whitespace_vector)

    def test_similar_text_cosine_exceeds_unrelated_text(self) -> None:
        query_vector = encode_query("投资风险决策")
        similar_vector = encode_query("投资决策风险控制")
        unrelated_vector = encode_query("庄子逍遥游齐物论")

        self.assertGreater(cosine_dense(query_vector, similar_vector), cosine_dense(query_vector, unrelated_vector))


if __name__ == "__main__":
    unittest.main()
