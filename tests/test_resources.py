import unittest

from hunchhive.resources import assess, validate_limits


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.limits = dict(gpus=2, gpu_hours=4, hours=2, assets=["data"])
        self.option = dict(name="完整实验", gpus=2, gpu_hours=4, hours=2,
                           assets=["data"], sufficient=True)

    def status(self, *options):
        return assess(self.limits, list(options))["status"]

    def test_inclusive_and_single_constraint(self):
        self.assertEqual(self.status(self.option), "feasible")
        for key, value in [("gpus", 1), ("gpu_hours", 3), ("hours", 1),
                           ("assets", [])]:
            with self.subTest(key=key):
                self.limits = dict(gpus=2, gpu_hours=4, hours=2, assets=["data"])
                self.limits[key] = value
                self.assertEqual(self.status(self.option), "infeasible")

    def test_alternatives_and_partial_claim(self):
        small = dict(self.option, gpus=1, gpu_hours=1, hours=1, sufficient=False)
        expensive = dict(self.option, assets=["unavailable"])
        self.assertEqual(self.status(small, expensive), "infeasible")
        self.assertEqual(self.status(small, expensive, self.option), "feasible")
        self.assertEqual(self.status(expensive, dict(self.option, hours=None)), "unknown")

    def test_unknown_and_known_failure(self):
        self.assertEqual(assess({}, None)["status"], "unknown")
        self.assertEqual(assess({}, [])["status"], "infeasible")
        self.assertEqual(assess({}, [self.option])["status"], "unknown")
        unknown = dict(self.option, gpu_hours=None, assets=None)
        result = assess(self.limits, [unknown])
        self.assertEqual(result["status"], "unknown")
        self.assertIn("卡时", result["reasons"][0])
        self.assertEqual(self.status(dict(unknown, gpus=3)), "infeasible")
        self.assertEqual(self.status(dict(unknown, sufficient=False)), "infeasible")
        self.assertEqual(self.status(dict(self.option, gpu_hours=5, hours=None)),
                         "infeasible")

    def test_zero_upper_bound_annuls_unknown_factor(self):
        need = {"gpu_hours": 1, "assets": [], "sufficient": True}
        for key in ("hours", "gpus"):
            limits = {key: 0, "gpu_hours": 1, "assets": []}
            with self.subTest(key=key):
                self.assertEqual(assess(limits, [need])["status"], "infeasible")
                self.assertEqual(assess(limits, [dict(need, gpu_hours=0)])["status"], "unknown")
                cpu = dict(need, gpus=0, hours=0, gpu_hours=0)
                self.assertEqual(assess(limits, [need, cpu])["status"], "feasible")
                self.assertEqual(assess(dict(limits, **{key: 1}), [need])["status"], "unknown")

    def test_no_asset_permission_inferred(self):
        option = dict(self.option, gpus=0, gpu_hours=0, assets=[])
        self.assertEqual(assess({"gpus": 0, "gpu_hours": 0, "hours": 2},
                                [option])["status"], "feasible")
        self.assertEqual(assess({"gpus": 0, "gpu_hours": 0, "hours": 2},
                                [dict(option, assets=["data"])])["status"], "unknown")

    def test_partial_limits_validation(self):
        validate_limits({})
        validate_limits({"gpus": 0, "hours": None})
        for limits in [{"extra": 1}, {"gpus": True}, {"gpus": 1.0},
                       {"hours": -1}, {"gpu_hours": float("nan")},
                       {"hours": float("inf")}, {"assets": "data"},
                       {"assets": [""]}, None]:
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                validate_limits(limits)

    def test_invalid_options(self):
        for changes in [dict(gpu_hours=5), dict(gpus=0), dict(hours=0),
                        dict(sufficient=1), dict(hours=-1), dict(name=""),
                        dict(assets=[1]), dict(gpus=False), dict(extra=1)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.status(dict(self.option, **changes))

    def test_float_boundaries(self):
        limits = dict(gpus=1, gpu_hours=0.3, hours=0.3, assets=[])
        option = dict(gpus=1, gpu_hours=0.1 + 0.2, hours=0.3,
                      assets=[], sufficient=True)
        self.assertEqual(assess(limits, [option])["status"], "feasible")
        option.update(gpu_hours=0.30001, hours=0.4)
        self.assertEqual(assess(limits, [option])["status"], "infeasible")
        option.update(gpu_hours=1e-20, hours=1e-20)
        self.assertEqual(assess(dict(limits, gpu_hours=0), [option])["status"],
                         "infeasible")


if __name__ == "__main__":
    unittest.main()
