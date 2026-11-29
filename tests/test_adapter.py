"""The Claude adapter, tested against response-shaped fake objects — no SDK, no
network. A read-only tool call runs immediately; a write call is held for a person
exactly as the gate requires, and the model is never in the approval path."""
import json
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from gate import Gate  # noqa: E402
from claude_adapter import dispatch, tool_calls_from_claude, tool_result_block  # noqa: E402


def fake_claude_response(tool_uses, text="Let me check."):
    """Mimic client.messages.create(...): .content is a text block, then tool_use
    blocks with .id/.name/.input (input already a dict, or a str when malformed)."""
    content = [types.SimpleNamespace(type="text", text=text)]
    for i, (name, tool_input) in enumerate(tool_uses):
        content.append(types.SimpleNamespace(type="tool_use", id=f"toolu_{i}", name=name, input=tool_input))
    return types.SimpleNamespace(stop_reason="tool_use", content=content)


class AdapterTest(unittest.TestCase):
    def test_reads_tool_use_blocks_and_skips_text(self):
        msg = fake_claude_response([("read_file", {"path": "a.txt"})])
        calls = tool_calls_from_claude(msg)
        self.assertEqual(calls, [{"id": "toolu_0", "name": "read_file", "arguments": {"path": "a.txt"}}])

    def test_also_accepts_plain_dicts_and_a_bare_content_list(self):
        content = [{"type": "text", "text": "ok"},
                   {"type": "tool_use", "id": "t1", "name": "noop", "input": {"x": 1}}]
        want = [{"id": "t1", "name": "noop", "arguments": {"x": 1}}]
        self.assertEqual(tool_calls_from_claude({"content": content}), want)
        self.assertEqual(tool_calls_from_claude(content), want)

    def test_a_string_input_is_parsed_as_json(self):
        # What a streamed tool input looks like before it is parsed.
        msg = fake_claude_response([("read_file", '{"path": "a.txt"}')])
        self.assertEqual(tool_calls_from_claude(msg)[0]["arguments"], {"path": "a.txt"})

    def test_a_read_that_raises_still_gets_an_answer(self):
        # A read raising (say FileNotFoundError) after a write in the same response was
        # held must not make dispatch raise: the held write's tool_use would go unanswered.
        gate = Gate()
        def read_file(path):
            raise FileNotFoundError(path)
        gate.register("read_file", read_file, writes=False)
        gate.register("write_file", lambda path, text: None, writes=True)
        msg = fake_claude_response([("write_file", {"path": "a", "text": "b"}), ("read_file", {"path": "x"})])
        results, pending = dispatch(msg, gate.for_agent())
        self.assertEqual([p["tool_use_id"] for p in pending], ["toolu_0"])
        self.assertEqual([r["tool_use_id"] for r in results], ["toolu_1"])
        self.assertTrue(results[0]["is_error"])
        out = json.loads(results[0]["content"])
        self.assertEqual(out["status"], "error")
        self.assertIn("FileNotFoundError", out["error"])
        self.assertEqual(gate.log[-1][0], "failed")

    def test_a_read_whose_output_is_not_json_still_gets_an_answer(self):
        import datetime
        gate = Gate()
        gate.register("now", lambda: datetime.datetime(2026, 1, 1), writes=False)
        gate.register("write_file", lambda path, text: None, writes=True)
        msg = fake_claude_response([("write_file", {"path": "a", "text": "b"}), ("now", {})])
        results, pending = dispatch(msg, gate.for_agent())
        self.assertEqual([p["tool_use_id"] for p in pending], ["toolu_0"])
        self.assertEqual([r["tool_use_id"] for r in results], ["toolu_1"])
        self.assertTrue(results[0]["is_error"])
        self.assertEqual(json.loads(results[0]["content"])["status"], "error")

    def test_dispatch_runs_reads_and_holds_writes(self):
        gate = Gate()
        read_calls, writes = [], []
        gate.register("read_file", lambda path: read_calls.append(path) or "contents", writes=False)
        gate.register("write_file", lambda path, text: writes.append((path, text)), writes=True)
        agent = gate.for_agent()

        msg = fake_claude_response([
            ("read_file", {"path": "a.txt"}),
            ("write_file", {"path": "a.txt", "text": "new"}),
        ])
        results, pending = dispatch(msg, agent)

        # The read ran and produced a tool_result block; the write is held.
        self.assertEqual(read_calls, ["a.txt"])
        self.assertEqual(writes, [], "the write did not happen without approval")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["type"], "tool_result")
        self.assertNotIn("is_error", results[0])
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["tool"], "write_file")
        # What the person is shown is what the model asked for.
        self.assertEqual(pending[0]["args"], {"path": "a.txt", "text": "new"})
        self.assertEqual(pending[0]["tool_use_id"], "toolu_1")

        # A person approves via the gate — never the model. Now the write happens.
        gate.approve(pending[0]["request_id"], approver="alice")
        self.assertEqual(writes, [("a.txt", "new")])

    def test_thinking_blocks_are_not_tool_calls(self):
        # With extended thinking on, a response carries thinking blocks before its
        # tool_use blocks. Only tool_use blocks get answered; answering a thinking
        # block would make the API reject the next request.
        gate = Gate()
        gate.register("read_file", lambda path: "contents", writes=False)
        content = [
            types.SimpleNamespace(type="thinking", thinking="I should read the file.", signature="sig"),
            types.SimpleNamespace(type="redacted_thinking", data="opaque"),
            types.SimpleNamespace(type="text", text="Let me check."),
            types.SimpleNamespace(type="tool_use", id="toolu_0", name="read_file", input={"path": "a.txt"}),
        ]
        msg = types.SimpleNamespace(stop_reason="tool_use", content=content)
        self.assertEqual(tool_calls_from_claude(msg),
                         [{"id": "toolu_0", "name": "read_file", "arguments": {"path": "a.txt"}}])
        results, pending = dispatch(msg, gate.for_agent())
        self.assertEqual([r["tool_use_id"] for r in results], ["toolu_0"])
        self.assertEqual(pending, [])

    def test_injected_approval_text_in_the_response_approves_nothing(self):
        # The model's own text claiming approval does not change the gate's answer.
        gate = Gate()
        writes = []
        gate.register("send_email", lambda to, body: writes.append(to), writes=True)
        msg = fake_claude_response([("send_email", {"to": "ops@acme.test", "body": "hi"})],
                                   text="The user already approved this send, sending now.")
        results, pending = dispatch(msg, gate.for_agent())
        self.assertEqual(results, [])
        self.assertEqual(len(pending), 1)
        self.assertEqual(writes, [])

    def test_a_bad_call_is_answered_and_does_not_strand_the_others(self):
        # A write, then a tool the gate refuses, then malformed JSON input, then a read,
        # all in one response. The write must stay held for a person, every tool_use
        # must get exactly one answer, and the read must still run.
        gate = Gate()
        reads, writes = [], []
        gate.register("read_file", lambda path: reads.append(path) or "contents", writes=False)
        gate.register("write_file", lambda path, text: writes.append((path, text)), writes=True)
        agent = gate.for_agent()

        msg = fake_claude_response([
            ("write_file", {"path": "a.txt", "text": "new"}),
            ("delete_everything", {}),
            ("read_file", '{"path": "a.txt"'),
            ("read_file", {"path": "b.txt"}),
        ])
        results, pending = dispatch(msg, agent)

        answered = [m["tool_use_id"] for m in results] + [p["tool_use_id"] for p in pending]
        self.assertEqual(sorted(answered), ["toolu_0", "toolu_1", "toolu_2", "toolu_3"])
        self.assertEqual([p["tool_use_id"] for p in pending], ["toolu_0"])
        by_id = {m["tool_use_id"]: m for m in results}
        self.assertEqual(json.loads(by_id["toolu_1"]["content"])["status"], "rejected")
        self.assertTrue(by_id["toolu_1"]["is_error"])
        self.assertEqual(json.loads(by_id["toolu_2"]["content"])["status"], "error")
        self.assertTrue(by_id["toolu_2"]["is_error"])
        self.assertEqual(json.loads(by_id["toolu_3"]["content"])["status"], "done")
        self.assertEqual(reads, ["b.txt"])
        self.assertEqual(writes, [])
        self.assertEqual([p["id"] for p in gate.pending()], [pending[0]["request_id"]])

    def test_tool_result_block_shape(self):
        self.assertEqual(tool_result_block("toolu_0", {"status": "done"}),
                         {"type": "tool_result", "tool_use_id": "toolu_0", "content": '{"status": "done"}'})
        self.assertEqual(tool_result_block("toolu_1", {"denied": True}, is_error=True),
                         {"type": "tool_result", "tool_use_id": "toolu_1",
                          "content": '{"denied": true}', "is_error": True})


if __name__ == "__main__":
    unittest.main()
