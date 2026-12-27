import unittest

from sklearn.model_selection import train_test_split

from train_models import SEED, create_traffic_data, evaluate_holdout


class HeldOutEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = create_traffic_data(n=300, seed=SEED)

    def test_split_is_reproducible_and_disjoint(self):
        train_a, test_a = train_test_split(self.data, test_size=0.2, random_state=SEED)
        train_b, test_b = train_test_split(self.data, test_size=0.2, random_state=SEED)
        self.assertEqual(list(train_a.index), list(train_b.index))
        self.assertEqual(list(test_a.index), list(test_b.index))
        self.assertTrue(set(train_a.index).isdisjoint(set(test_a.index)))
        self.assertEqual(len(train_a) + len(test_a), len(self.data))

    def test_evaluation_reports_only_held_out_metrics_and_disclosures(self):
        train, test = train_test_split(self.data, test_size=0.2, random_state=SEED)
        result = evaluate_holdout(train, test)
        self.assertEqual(result["split"]["train_rows"], len(train))
        self.assertEqual(result["split"]["test_rows"], len(test))
        self.assertIn("mae", result["regression_delay_minutes"])
        self.assertIn("rmse", result["regression_delay_minutes"])
        self.assertIn("r2", result["regression_delay_minutes"])
        self.assertGreaterEqual(result["decision_tree_cluster_agreement"]["accuracy"], 0)
        self.assertLessEqual(result["decision_tree_cluster_agreement"]["accuracy"], 1)
        self.assertIn("not accuracy", result["decision_tree_cluster_agreement"]["meaning"])
        self.assertIn("not a predictive accuracy", result["knn_retrieval"]["meaning"])
        self.assertTrue(result["limitations"])


if __name__ == "__main__":
    unittest.main()
