from decimal import Decimal
import math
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
        with self.assertRaisesRegex(ValueError, "卡数与时长"):
            assess(limits, [option])
        option.update(gpu_hours=Decimal("0.1") + Decimal("0.2"))
        self.assertEqual(assess(limits, [option])["status"], "feasible")
        option.update(gpu_hours=0.30001, hours=0.4)
        self.assertEqual(assess(limits, [option])["status"], "infeasible")
        option.update(gpu_hours=1e-20, hours=1e-20)
        self.assertEqual(assess(dict(limits, gpu_hours=0), [option])["status"],
                         "infeasible")



class ExactBoundaries(unittest.TestCase):
    def test_one_float_step_cannot_be_free(self):
        for small in (.3, .7, 1.0, 562949953421312.375, 1e-12, 1e-301, 0.0, 1e24):
            bigger = math.nextafter(small, math.inf)
            for key in ("hours", "gpu_hours"):
                with self.subTest(lower=small, higher=bigger, key=key):
                    base = dict(gpus=0, hours=small, gpu_hours=0, assets=[])
                    if key == "gpu_hours":
                        base.update(gpus=1, hours=bigger, gpu_hours=small)
                    for num in (float, lambda f: Decimal(repr(f))):
                        cap = dict(base, **{key:num(small)})
                        exact = dict(cap, sufficient=True)
                        self.assertEqual(assess(cap,[exact])["status"], "feasible")
                        over = dict(exact, **{key:num(bigger)})
                        self.assertEqual(assess(cap,[over])["status"], "infeasible")
                        self.assertEqual(assess(cap,[over,exact])["status"], "feasible")
                        self.assertEqual(assess(cap,[{key:num(bigger)}])["status"],"infeasible")
        self.assertEqual(math.nextafter(562949953421312.375, math.inf),562949953421312.5)

    def test_capacity_multiplication_has_no_hidden_tolerance(self):
        for t in (.125, .375, 562949953421312.375):
            limit = t * 2
            cap = dict(gpus=2, hours=t, gpu_hours=limit * 2, assets=[])
            self.assertEqual(assess(cap,[{"gpu_hours":limit}])["status"], "unknown")
            over = math.nextafter(limit, math.inf)
            self.assertEqual(assess(cap,[{"gpu_hours":over}])["status"], "infeasible")
            with self.assertRaisesRegex(ValueError,"乘积"):
                assess(cap,[dict(gpus=2, hours=t, gpu_hours=over)])

    def test_rejects_excess_of_one_on_large_integral_limit(self):
        for upper, need in ((10**12,10**12+1),(10**18,10**18+1),(1,1.0000000000005)):
            for k in ("hours", "gpu_hours"):
                req=dict(gpus=1,hours=need,gpu_hours=need if k=="gpu_hours" else 0,assets=[])
                with self.subTest(upper=upper,key=k):
                    self.assertEqual(assess(req | {k: upper},[dict(req,sufficient=True)])["status"],"infeasible")
                    self.assertEqual(assess(req,[dict(req,sufficient=True)])["status"],"feasible")


    def test_small_integer_and_unknown_capacity_grid(self):
        """An independent bounded enumeration, not a sample of scientist judgements."""
        from itertools import product
        tested = 0
        values = (None, 0, 1, 2, 3)
        unlimited = (0, 1, 2, 3, 4)
        for cards, wall, charge in product(values, repeat=3):
            need = cards, wall, charge
            choices = [unlimited if n is None else (n,) for n in need]
            candidates = [(g,t,h) for g,t,h in product(*choices) if h <= g*t]
            if not candidates:
                continue  # Internally inconsistent requirements are tested separately.
            for limit in product(values, repeat=3):
                def fits(candidate):
                    return all(cap is None or n <= cap for n,cap in zip(candidate,limit))
                expected = "unknown"
                if not any(fits(c) for c in candidates):
                    expected = "infeasible"
                elif all(n == 0 or (n is not None and cap is not None) for n, cap in zip(need,limit)):
                    expected = "feasible"
                req = dict(gpus=cards,hours=wall,gpu_hours=charge,assets=[],sufficient=True)
                limits = dict(gpus=limit[0],hours=limit[1],gpu_hours=limit[2],assets=[])
                self.assertEqual(assess(limits,[req])["status"],expected, (need,limit))
                tested += 1
        self.assertEqual(tested,11750)


if __name__ == "__main__":
    unittest.main()
