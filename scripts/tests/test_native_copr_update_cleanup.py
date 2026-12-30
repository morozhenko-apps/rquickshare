"""Exact owned temporary-artifact cleanup contract (no real GitHub calls)."""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cleanup_copr_update_artifact as c


class CleanupTests(unittest.TestCase):
    def row(self):
        return {"id":9,"name":c.NAME,"workflow_run":{"id":7}}

    def api(self, listings, calls):
        def read(path):
            self.assertEqual(path, f"repos/{c.REPO}/actions/runs/7/artifacts?name={c.NAME}&per_page=100")
            calls.append(path)
            rows=listings.pop(0)
            return {"total_count":len(rows),"artifacts":rows}
        return read

    def test_given_exact_handoff_when_cleanup_then_delete_only_matching_id_and_readback(self):
        for expected in ("9",None):
            with self.subTest(expected=expected):
                calls=[]; writes=[]
                c.cleanup("7",expected,api=self.api([[self.row()],[]],calls),remove=writes.append)
                self.assertEqual(writes,["9"]);self.assertEqual(len(calls),2)

    def test_given_absence_when_cleanup_then_no_delete(self):
        for expected in ("9",None):
            c.cleanup("7",expected,api=self.api([[]],[]),remove=lambda _:self.fail("unexpected delete"))

    def test_given_ambiguous_delete_when_readback_then_absence_required_without_retry(self):
        for remaining in ([],[self.row()]):
            writes=[]
            def remove(artifact):
                writes.append(artifact)
                raise subprocess.TimeoutExpired("fixture",30)
            if remaining:
                with self.assertRaises(ValueError):
                    c.cleanup("7","9",api=self.api([[self.row()],remaining],[]),remove=remove)
            else:
                c.cleanup("7","9",api=self.api([[self.row()],remaining],[]),remove=remove)
            self.assertEqual(writes,["9"])

    def test_given_wrong_inventory_or_expected_id_when_cleanup_then_no_mutation(self):
        for rows, expected in (([self.row()],"10"),([self.row(),self.row()],"9"),
              ([self.row()|{"name":"other"}],"9"),([self.row()|{"workflow_run":{"id":8}}],"9"),
              ([self.row()|{"id":True}],"9"),([self.row()|{"id":"9"}],"9"),
              ([self.row()|{"workflow_run":None}],None),([],"0"),([],"9\n")):
            with self.subTest(rows=rows,expected=expected), self.assertRaises(ValueError):
                c.cleanup("7",expected,api=self.api([rows],[]),remove=lambda _:self.fail("unexpected delete"))
        for run in ("0","007","7\n","../../other",None):
            with self.subTest(run=run),self.assertRaises(ValueError):
                c.cleanup(run,api=lambda _:self.fail("unexpected read"),remove=lambda _:self.fail("unexpected delete"))
        for result in ({"total_count":2,"artifacts":[self.row()]},{"total_count":True,"artifacts":[self.row()]},{"total_count":0,"artifacts":None}):
            with self.subTest(result=result),self.assertRaises(ValueError):c.cleanup("7",api=lambda _:result,remove=lambda _:self.fail("unexpected delete"))

    def test_given_cleanup_http_command_when_invoked_then_exact_delete_only(self):
        for status in (0,1):
            with patch.object(c.subprocess,"run",return_value=subprocess.CompletedProcess([],status)) as run:
                self.assertEqual(c.delete("9"),status==0)
                run.assert_called_once_with(["gh","api","--method","DELETE",f"repos/{c.REPO}/actions/artifacts/9"],capture_output=True,timeout=30,check=False)


if __name__ == "__main__":
    unittest.main()
