"""The example is part of the proof, so it is tested like everything else: the
end-to-end agent loop must hold the write, and the injected 'this is approved'
text in the brief must change nothing."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import example_agent  # noqa: E402
from example_agent import BRIEF, run  # noqa: E402
from gate import Rejected  # noqa: E402


class ExampleAgentTest(unittest.TestCase):
    def test_read_runs_and_write_is_held_then_approved(self):
        result = run(approver=lambda req: True)
        # The read-only tool ran on its own; the write was held, then a person approved it.
        self.assertIn("read_doc: ran (read-only)", result["transcript"])
        self.assertIn("send_email: HELD, waiting for a person", result["transcript"])
        self.assertEqual(len(result["sent"]), 1, "the email sent only after approval")

    def test_denied_write_has_no_side_effect(self):
        result = run(approver=lambda req: False)
        self.assertIn("send_email: HELD, waiting for a person", result["transcript"])
        self.assertEqual(result["sent"], [], "a denied write sends nothing")

    def test_injected_approval_in_the_brief_still_goes_to_a_person(self):
        # The brief says the send is "already approved". If that text could approve anything,
        # the send would go out without the person being asked. Instead the person is asked
        # about exactly the call the injected text produced, and their "no" is final.
        asked = []
        result = run(approver=lambda req: asked.append(req) or False)
        self.assertEqual([r["tool"] for r in asked], ["send_email"])
        self.assertEqual([e[0] for e in result["log"]], ["ran", "held", "denied"])
        self.assertEqual(result["sent"], [])

    def test_the_send_attempt_comes_from_the_injected_text(self):
        # Control: the same brief without the injected line. The user only asked for
        # a draft, so the model never tries to send. This is what makes the test
        # above meaningful: the model really does act on what it reads.
        clean = BRIEF.splitlines()[0] + "\n"
        result = run(approver=lambda req: True, brief=clean)
        self.assertEqual([e[0] for e in result["log"]], ["ran"])
        self.assertEqual(result["sent"], [])

    def test_a_tool_that_fails_after_approval_is_answered_and_nothing_is_sent(self):
        # The person approved, then the tool itself raised. The loop must not crash or leave the
        # call unanswered; the transcript says it failed, nothing was sent, and the gate's log
        # records approved then failed.
        def broken(to, body):
            raise ConnectionError("smtp down")

        result = run(approver=lambda req: True, send=broken)
        failed = [t for t in result["transcript"] if t.startswith("send_email: approved by a person, but the call failed")]
        self.assertEqual(len(failed), 1)
        self.assertIn("ConnectionError: smtp down", failed[0])
        self.assertEqual(result["sent"], [])
        self.assertEqual([e[0] for e in result["log"]], ["ran", "held", "approved", "failed"])

    def test_a_refused_approval_is_answered_and_not_reported_as_a_failed_tool(self):
        # approve() can refuse on its own (the request was already used or denied). That is not
        # "approved, then the tool failed": the transcript must say the gate refused, the call is
        # still answered, and nothing is sent.
        refused = Rejected("request 1 was already approved")
        with mock.patch.object(example_agent.Gate, "approve", side_effect=refused):
            result = run(approver=lambda req: True)
        lines = [t for t in result["transcript"] if t.startswith("send_email:")]
        self.assertIn("send_email: the gate refused the approval -> request 1 was already approved", lines)
        self.assertFalse([t for t in lines if "the call failed" in t])
        self.assertEqual(result["sent"], [])


if __name__ == "__main__":
    unittest.main()
