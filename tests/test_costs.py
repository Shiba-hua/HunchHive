"""Resource controls use the same exact clock conversion before and after settlement."""
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hunchhive.engine import Hive, usage
from hunchhive import controls, resources


class InvestigationCosts(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.hive = Hive(root/"ledger", create=True)

    def project(self, max_hours=.3):
        pid = self.hive.new("Test",dict(max_gpus=2,max_gpu_hours=max_hours,
                                      max_calls=1,max_workers=1,max_minutes=90),{})["id"]
        sid = self.hive.source(pid,dict(name="input",uri="urn:fixture:input",access="public",
            kind="record",version="1",license="Test",verification="Test",status="active"),b"inert")["id"]
        return pid,sid

    def book(self,pid,sid,minutes,gpus=1):
        return controls.reserve(self.hive,pid,dict(purpose="dry",sources=[sid],gpus=gpus,
                                                   minutes=minutes,permission="fixture"))

    def test_two_reservations_and_recovery(self):
        for early in (True,False):
            pid,sid=self.project()
            first=self.book(pid,sid,6)
            if early:
                controls.release(self.hive,pid,first["id"],.1,"test")
            second=self.book(pid,sid,12)
            self.assertEqual(resources.charged(self.hive.get(pid),count_pending=True),Fraction(3,10))
            if not early:
                controls.release(self.hive,pid,first["id"],.1,"test")
            controls.release(self.hive,pid,second["id"],.2,"test")
            self.hive.pause(pid)
            reopened=Hive(self.hive.path)
            self.assertEqual(reopened.resume(pid)["status"],"running")
            self.assertEqual(usage(reopened.get(pid))["gpu_hours"],.3)
            with self.assertRaisesRegex(ValueError,"卡时"):
                self.book(pid,sid,1e-12)

    def test_one_step_above_limit_still_fails(self):
        pid,sid=self.project()
        self.book(pid,sid,6)
        with self.assertRaisesRegex(ValueError,"卡时"):
            self.book(pid,sid,12.000000000000002)
        self.assertEqual(self.book(pid,sid,11)["status"],"reserved")

    def test_recurring_fraction_and_multiple_settlements(self):
        pid,sid=self.project()
        for minutes in (1,1,2,3,2,3,1,2,3):
            entry=self.book(pid,sid,minutes)
            result = controls.release(self.hive,pid,entry["id"],resources.reserved_hours(entry),"test")
            self.assertTrue(result["actual_as_reserved"])
        self.assertEqual(resources.charged(self.hive.get(pid)), Fraction(3,10))
        self.assertEqual(self.hive.get(pid)["status"],"running")

    def test_real_overrun_must_be_recorded_and_not_hidden(self):
        pid,sid=self.project()
        entry=self.book(pid,sid,9,2)
        result=controls.release(self.hive,pid,entry["id"],.300001,"test overrun")
        self.assertTrue(result["overrun"])
        with self.assertRaisesRegex(ValueError,"超支"):
            self.hive.resume(pid)


    def test_job_exceeds_its_own_quote_but_total_is_exact(self):
        pid,sid=self.project()
        a=self.book(pid,sid,6)
        b=self.book(pid,sid,11)
        controls.release(self.hive,pid,a["id"],.1,"done")
        result=controls.release(self.hive,pid,b["id"],.2,"extra minute")
        self.assertTrue(result["overrun"])
        self.assertEqual(self.hive.get(pid)["status"],"paused")
        self.assertEqual(self.hive.resume(pid)["status"],"running")
        self.assertEqual(self.hive.get(pid)["gpu_hours"],.3)

    def test_decimal_and_rounded_display_do_not_silently_replace_the_receipt(self):
        pid,sid=self.project(1)
        entry=self.book(pid,sid,4)
        amount = entry["reserved_hours"]
        self.assertEqual(amount, 0.06666666666666667)
        report=controls.release(self.hive,pid,entry["id"], amount, "rounded up")
        self.assertTrue(report["overrun"])
        self.assertEqual(resources.charged(self.hive.get(pid)), Fraction(str(amount)))
        self.assertGreater(resources.charged(self.hive.get(pid)), Fraction(1,15))

    def test_zero_budget_allows_only_zero_charge(self):
        pid,sid=self.project(0)
        with self.assertRaisesRegex(ValueError,"卡时"):
            self.book(pid,sid,0.0001)
        entry=self.book(pid,sid,1,gpus=0)
        controls.release(self.hive,pid,entry["id"],0,"CPU only")
        self.assertEqual(resources.charged(self.hive.get(pid)),0)
