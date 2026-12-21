import importlib
import unittest
from unittest.mock import patch
g = importlib.import_module("oracle-a1-server-gate")

def run(n=1, attempt=1):
    return {"id": n, "run_number": n, "run_attempt": attempt, "status": "completed"}

def job(submit="success", safe="success", verify="skipped"):
    steps = [{"name": "Submit or reconcile exact-size request", "conclusion": submit,
              "started_at": "2026-12-21T02:44:50Z"},
             {"name": "Safe to attempt again", "conclusion": safe,
              "completed_at": "2026-12-21T02:44:54Z"},
             {"name": "Verify the acquired instance", "conclusion": verify},
             {"name": "Stop further launch runs", "conclusion": "skipped"}]
    return {"name": "acquire", "status": "completed", "conclusion": "success", "steps": steps}

class Gate(unittest.TestCase):
    def response(self, *jobs):
        return {"total_count": len(jobs), "jobs": list(jobs)}
    def test_safe(self):
        with patch.object(g, "api", return_value=self.response(job())):
            self.assertEqual(g.settled([run()]).isoformat(), "2026-12-21T02:44:54+00:00")
    def test_dedup_not_launch(self):
        with patch.object(g, "api", side_effect=[self.response(job("skipped")), self.response(job())]):
            self.assertIsNotNone(g.settled([run(1), run(2)]))
    def test_accepted_or_uncertain_blocks(self):
        for j in [job(safe="skipped", verify="success"), job(submit="failure"), job(safe="skipped")]:
            with patch.object(g, "api", return_value=self.response(j)):
                with self.assertRaises(RuntimeError):
                    g.settled([run()])
    def test_rerun_blocks(self):
        with patch.object(g, "api", return_value=self.response(job())):
            with self.assertRaises(RuntimeError):
                g.settled([run(attempt=2)])
    def test_missing_jobs_steps_blocks(self):
        j = job()
        j["steps"] = []
        with patch.object(g, "api", return_value=self.response(j)):
            with self.assertRaises(RuntimeError):
                g.settled([run()])
    def test_active_blocks(self):
        r = run()
        r["status"] = "queued"
        with self.assertRaises(RuntimeError):
            g.settled([r])

if __name__ == "__main__":
    unittest.main()
