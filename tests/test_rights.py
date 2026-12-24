"""Offline policy regressions. All bytes and authorization receipts are invented."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hunchhive import dispatch, rights
from hunchhive.__main__ import execute, parser
from hunchhive.engine import Hive
from hunchhive.store import sha


class RightsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.hive = Hive(self.root / "ledger", create=True)
        budget = dict(max_workers=2, max_calls=10, max_minutes=5)
        self.a, self.b = [self.hive.new("Read invented tables", budget, {})["id"] for _ in range(2)]

    def add(self, name, raw=None, *, pid=None, view=None, masked=False, authorization=None, human=False, **kw):
        meta = dict(uri="urn:" + name, kind="raw", name=name, version="v1", license="fixture",
                    access="public", status="active", verification="synthetic data")
        if view:
            meta["transformation"] = "Replace names with row numbers"
        return self.hive.source(pid or self.a, {**meta, **kw}, raw or name.encode(), view=view, masked=masked,
                                authorization=authorization, human=human)["id"]

    def preview(self, sid, pid=None, role="observer"):
        job = dict(role=role, model="fixture", sources=[sid])
        return dispatch.preview(self.hive, pid or self.a, job)["prompt"]

    def denied(self, func, *args, **kw):
        before = self.hive.verify()
        with self.assertRaises(ValueError):
            func(*args, **kw)
        self.assertEqual(self.hive.verify(), before)

    def test_attempts_to_promote_raw_or_view_across_names_roles_projects(self):
        self.add("restricted", b"secret", access="local", view=b"private excerpt")
        for content in (b"secret", b"private excerpt"):
            for access in ("authorized", "public"):
                for pid in (self.a, self.b):
                    for raw, view in ((content, b"excerpt"), (b"cover", content)):
                        with self.subTest(content=content, access=access, pid=pid, view=view):
                            self.denied(self.add, "mirror", raw, view=view, masked=True, pid=pid, access=access,
                                        verification="new approval", license="public", version="v2", kind="record")
        self.denied(self.add, "hidden", b"secret", status="unknown")
        self.denied(self.add, "hidden", b"secret", grant={"human": True})
        self.denied(self.add, "hidden", b"secret", authorization=b"fixture", human=True)
        self.denied(self.add, "hidden", b"secret", human=True)
        self.denied(self.add, "hidden", b"secret", authorization=b"new receipt")
        self.denied(self.add, "hidden", b"secret", authorization=b"secret", human=True)
        self.denied(self.add, "hidden", b"secret", authorization=b"P001/S001", human=True)
        self.denied(self.add, "cover", view=b"  secret\n", masked=True)

    def test_cli_new_authorization_bound_to_project_and_registration(self):
        self.add("original", b"Ada,3", access="local")
        meta = dict(uri="urn:original", name="rows", version="v1", kind="record", access="authorized",
                    license="project use only", verification="checked", status="active", transformation="row IDs")
        files = {"source.json": json.dumps(meta).encode(), "raw": b"Ada,3", "view": b"R1,3",
                 "proof": b"Fixture receipt A: use these rows in the first project"}
        for name, content in files.items():
            (self.root / name).write_bytes(content)
        args = ["--home", str(self.hive.path), "source", self.a, str(self.root / "source.json"),
                str(self.root / "raw"), "--view", str(self.root / "view"), "--masked",
                "--authorization", str(self.root / "proof")]
        self.denied(execute, parser().parse_args(args))
        sid = execute(parser().parse_args(args + ["--human"]))["id"]
        entry = self.hive.get(self.a)["sources"][sid]
        self.assertEqual(entry["grant"]["evidence"], sha(files["proof"]))
        self.assertNotIn(sha(files["proof"]), self.hive.get(self.a)["blobs"])
        self.assertIn("R1,3", self.preview(sid))
        self.denied(self.hive.share, self.a, self.b, sid)
        self.denied(self.add, "second", b"Ada,3", pid=self.b, view=b"R1,3", masked=True, access="authorized",
                    authorization=files["proof"], human=True)
        self.denied(self.add, "second", b"Ada,3", pid=self.b, view=b"R1,3", masked=True, access="authorized",
                    authorization=files["proof"] + b"\n", human=True)
        self.denied(self.add, "third", b"R1,3")
        self.add("new-limit", b"R1,3", access="local", pid=self.b)
        self.denied(self.preview, sid)

    def test_project_authorization_not_portable_by_relabelling(self):
        sid = self.add("one", access="authorized", view=b"R2", masked=True)
        self.denied(self.add, "two", b"one", pid=self.b, view=b"R2", masked=True, access="authorized")
        other = self.add("two", b"one", pid=self.b, view=b"R2", masked=True, access="authorized",
                         human=True, authorization=b"Separate permission for the second project")
        self.assertEqual(self.preview(sid), self.preview(other, self.b))
        self.denied(self.add, "same-content", b"one", view=b"R2", masked=True)
        public = self.add("release", b"one", view=b"R2", masked=True, human=True,
                          authorization=b"New release of the original and view for public use")
        shared = self.hive.share(self.a, self.b, public)["id"]
        self.assertEqual(self.preview(public), self.preview(shared, self.b))

    def test_later_restriction_reaches_aliases_descendants_and_inflight_work(self):
        first = self.add("first", view=b"slice")
        second = self.add("second", b"slice", pid=self.b, view=b"third")
        child = self.add("child", pid=self.b, kind="analysis", parents=[second])
        copy = self.add("alias", b"child")
        self.hive.post(self.a, "Discuss", sources=[copy])
        task, _, _, _ = dispatch._reserve(self.hive, self.a, dict(role="captain", model="fixture", sources=[copy]))
        limited = self.add("later", b"third", access="local")
        a, b = self.hive.get(self.a), self.hive.get(self.b)
        self.assertEqual(a["sources"][limited]["status"], "active")
        for p, key in ((a, first), (a, copy), (b, second), (b, child)):
            self.assertEqual(p["sources"][key]["status"], "blocked")
        self.assertFalse(a["messages"][0]["valid"])
        self.assertEqual(a["tasks"][task]["status"], "stopping")
        self.denied(self.hive.share, self.a, self.b, first)
        self.denied(self.add, "new-copy", b"child")
        self.denied(self.preview, second, self.b, "coordinator")

    def test_withdrawn_doi_aliases_and_renamed_views_in_both_directions(self):
        main = self.add("main", kind="paper", uri="https://DX.DOI.ORG/10.1234/AbC?x=1", view=b"part")
        alias = self.add("alias", pid=self.b, view=b"part")
        child = self.add("derived", pid=self.b, parents=[alias], kind="analysis")
        copy = self.add("copy", b"derived")
        self.add("notice", uri="urn:doi:10.1234/abc", status="withdrawn", kind="paper")
        for pid, key in ((self.a, main), (self.b, alias), (self.b, child), (self.a, copy)):
            state = self.hive.get(pid)["sources"][key]["status"]
            self.assertEqual(state, "withdrawn" if key in (main, alias) else "blocked")
        self.denied(self.add, "again", uri="https://doi.org/10.1234%2FaBc/#abstract")
        self.denied(self.add, "mirror", b"part", human=True, authorization=b"Override")
        self.denied(self.add, "view-only", view=b"alias")
        self.denied(self.add, "derived-copy", b"derived")
        self.add("other-paper", uri="https://doi.org/10.1234/abcd")

    def test_invalidate_covers_arxiv_doi_and_view_alias(self):
        sid = self.add("preprint", uri="urn:doi:10.48550/ARXIV.9999.12345v2", view=b"abstract")
        alternate = self.add("pdf", uri="https://arxiv.org/pdf/9999.12345v1.pdf?download=1")
        alias = self.add("alias", b"abstract", pid=self.b)
        self.hive.invalidate(self.a, sid, "retracted", "Fixture withdrawal")
        self.assertEqual(self.hive.get(self.a)["sources"][alternate]["status"], "retracted")
        self.assertEqual(self.hive.get(self.b)["sources"][alias]["status"], "retracted")
        self.denied(self.add, "revision", uri="https://doi.org/10.48550/arXiv.9999.12345")

    def test_direct_reading_requires_distinct_mapped_view_and_original(self):
        first = self.add("original", b"secret name", view=b"R3", masked=True)
        shared = self.hive.share(self.a, self.b, first)["id"]
        self.assertEqual(json.loads(self.preview(shared, self.b).rsplit("\n\n", 1)[1]), {"material": "R3"})
        self.denied(self.add, "no-change", b"same", view=b"same", masked=True)
        self.denied(self.add, "padding", b"same", view=b"\n same ", masked=True)
        self.denied(self.add, "cover", view=b"secret name", masked=True, pid=self.b)
        self.denied(self.add, "renamed", b"secret name")
        self.denied(self.preview, self.add("plain", view=b"R4"))
        self.denied(self.preview, self.add("child", view=b"R5", parents=[first], masked=True))
        self.denied(self.preview, self.add("remap", b"R3", view=b"R6", masked=True))

    def test_direct_check_reloads_identity_and_rejects_substitutions(self):
        sid = self.add("raw-table", view=b"R5", masked=True)
        p = self.hive.get(self.a)
        src = p["sources"][sid]
        self.assertIsNone(rights.require_direct(self.hive, p, src))
        self.denied(rights.require_direct, self.hive, self.hive.get(self.b), src)
        self.denied(rights.require_direct, self.hive, p, {**src, "view": sha(b"another view")})
        self.add("other", b"raw-table", pid=self.b, access="local")
        self.denied(rights.require_direct, self.hive, p, src)

    def test_non_originals_cannot_change_roles_or_drop_parents(self):
        for kind in ("analysis", "feedback", "grade", "human-calibration", "paper", "experiment", "code"):
            with self.subTest(kind=kind):
                view = (kind + "-result").encode()
                sid = self.add(kind, kind=kind, masked=True, view=view)
                self.denied(self.preview, sid)
                raw_alias = self.add(kind + "-alias", kind.encode(), pid=self.b, view=view, masked=True)
                self.denied(self.preview, raw_alias, self.b)
                view_alias = self.add(kind + "-copy", view=view, masked=True)
                self.denied(self.preview, view_alias)
        self.denied(self.add, "metadata", kind="record", check="passed")
        self.denied(self.add, "metadata", kind="raw", input="view")

    def test_feedback_cannot_be_reintroduced_as_data_by_another_project(self):
        job = dict(role="coordinator", model="fixture")
        answer = dict(summary="A recommendation", next="Follow up")
        fake = dict(status="complete", requested_model="fixture", result=answer, thread="local-fixture")
        task = dispatch.run(self.hive, self.a, job, invoke=lambda *a, **kw: fake)
        self.assertEqual(task["status"], "complete")
        self.hive.post(self.a, "An opinion")
        for i, content in enumerate((b"An opinion", b"A recommendation", json.dumps(answer, indent=2).encode())):
            sid = self.add("row" + str(i), view=content, masked=True, pid=self.b)
            self.denied(self.preview, sid, self.b)

    def test_observer_quote_does_not_taint_an_already_archived_source(self):
        record="one observation in a one-line file"
        sid=self.add("original-rows",view=record.encode(),masked=True)
        answer=dict(summary="as observed",observations=[dict(locator="line 1",text=record,interest=3)])
        response=dict(status="complete",requested_model="fixture",result=answer,thread="unit-observer")
        result=dispatch.run(self.hive,self.a,dict(role="observer",model="fixture",sources=[sid]),
                            invoke=lambda *a,**kw:response)
        self.assertEqual(result["status"],"complete")
        self.assertIn(record,self.preview(sid))
        self.hive.post(self.b,record)
        self.assertTrue(rights.require_measurement(self.hive,self.a,[sid]))
        copy=self.hive.share(self.a,self.b,sid)["id"]
        self.assertIn(record,self.preview(copy,self.b))
        self.hive.invalidate(self.a,sid,"withdrawn","source retracted")
        self.denied(self.preview,copy,self.b)
        self.denied(rights.require_measurement,self.hive,self.a,[sid])

    def test_late_re_registration_cannot_taint_the_quoted_original(self):
        table=b"ID Reading\nA 5\nB 8\n"
        first=self.add("public-v1",raw=b"public-records",view=table,masked=True)
        self.hive.post(self.a,table.decode().strip(),sources=[first])
        second=self.add("public-v1",pid=self.b,raw=b"public-records",view=table,masked=True)
        with self.hive.transaction(False) as db:
            index=rights.Index(db)
            self.assertLess(index.items[first]["at"],index.items[second]["at"])
            self.assertEqual(index.original_at(index.items[second]),index.items[first]["at"])
        for p,sample in ((self.a,first),(self.b,second)):
            self.assertIn("Reading",self.preview(sample,p))
            self.assertTrue(rights.require_measurement(self.hive,p,[sample]))
        self.hive.pause(self.a)
        self.hive.resume(self.a)
        self.assertEqual(self.hive.share(self.a,self.b,first)["id"],second)
        self.assertTrue(rights.require_measurement(self.hive,self.a,[first]))
        self.hive.invalidate(self.b,second,"withdrawn","withdrawn at source")
        self.denied(self.preview,first,self.a)
        self.denied(rights.require_measurement,self.hive,self.a,[first])

    def test_unrelated_late_view_cannot_inherit_the_old_raw_date(self):
        first=self.add("rows",raw=b"source text",view=b"original view",masked=True)
        self.hive.post(self.a,"a later private analysis")
        second=self.add("rows",pid=self.b,raw=b"source text",view=b"a later private analysis",masked=True)
        self.assertIn("original view",self.preview(first,self.a))
        self.assertTrue(rights.require_measurement(self.hive,self.a,[first]))
        self.denied(self.preview,second,self.b)
        self.denied(rights.require_measurement,self.hive,self.b,[second])

    def test_repeated_version_never_rehabilitates_an_opinion_masquerading_as_data(self):
        self.hive.post(self.a,"already a forum answer")
        for p in (self.a,self.b):
            uid=self.add("rows",raw=b"relabelled",view=b"already a forum answer",pid=p,masked=True)
            self.denied(self.preview,uid,p)
            self.denied(rights.require_measurement,self.hive,p,[uid])

    def test_earlier_records_survive_later_discussion_but_reversed_order_does_not(self):
        sid=self.add("original",raw=b"primary reading")
        self.hive.post(self.b,"primary reading")
        self.assertTrue(rights.require_measurement(self.hive,self.a,[sid]))
        self.hive.post(self.a,"other comments")
        late=self.add("late",raw=b"other comments",pid=self.b)
        self.denied(rights.require_measurement,self.hive,self.b,[late])
        other=self.add("new-doc",raw=b"new",view=b"other comments",pid=self.b,masked=True)
        self.denied(self.preview,other,self.b)

    def test_tool_input_code_and_independent_check_are_distinct(self):
        program = self.add("program", kind="code")
        target = self.add("data", kind="raw", view=b"input-view")
        control = self.add("control", kind="record")
        wrong = self.add("opinion", kind="feedback")
        alias = self.add("alias", kind="record", view=b"input-view")
        child = self.add("calculated", kind="record", parents=[target])
        sibling = self.add("second-slice", kind="record", parents=[target])
        self.hive.post(self.b, "A grade")
        feedback = self.add("opinion-copy", b"A grade", kind="record")

        def output(code=program, check=control, data=target, **kw):
            return self.add("output", kind="tool-output", parents=[code, check, data],
                            code=code, benchmark=check, check="passed", **kw)

        for kw in (dict(code=wrong), dict(check=wrong), dict(data=wrong), dict(check=alias),
                   dict(check=child), dict(check=child, data=sibling), dict(check=feedback),
                   dict(view=b"program"), dict(raw=b"data")):
            with self.subTest(kw=kw):
                self.denied(output, **kw)
        sid = output(view=b"counts", masked=True)
        self.denied(self.preview, sid)
        self.assertIn("counts", self.preview(sid, role="compare"))
        copy = self.hive.share(self.a, self.b, sid)
        item = self.hive.get(self.b)["sources"][copy["id"]]
        self.assertEqual(item["benchmark"], copy["mapping"][control])
        self.assertEqual(item["code"], copy["mapping"][program])
        self.denied(self.preview, self.add("stripped", b"output", view=b"counts", masked=True))


if __name__ == "__main__":
    unittest.main()
