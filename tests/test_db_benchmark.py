"""Offline check of the MongoDB backend (mongomock) against the pandas ground truth."""
import unittest

from db_benchmark import dataset


class MongoBackendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import mongomock
        from db_benchmark.backends import MongoBackend
        cls.data = dataset.build()
        cls.truth = dataset.ground_truth(cls.data)
        cls.b = MongoBackend(client=mongomock.MongoClient())
        cls.b.load(cls.data)

    def test_all_queries_match_ground_truth(self):
        p = self.data.params
        for q in dataset.QUERIES:
            ans = self.b.q1(p["lookup_ids"][0]) if q == "Q1" else getattr(self.b, q.lower())(p)
            self.assertTrue(dataset.same(ans, self.truth[q]), f"{q}: {str(ans)[:200]} != {str(self.truth[q])[:200]}")


if __name__ == "__main__":
    unittest.main()
