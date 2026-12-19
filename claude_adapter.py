"""Wire the gate to a real tool-calling model: Claude's Messages API format.

The gate's handle — `agent.call(name, args)` — is the same whatever drives it. This
module is the thin translation between a Claude response and those calls, and back
into the `tool_result` blocks you send on the next turn. No `anthropic` package and
no API key are needed to read this or run its test: the functions accept SDK objects
or plain dicts.

Claude asks for tools with `tool_use` content blocks (`id`, `name`, `input`). Every
one of them must be answered by a `tool_result` block in the NEXT user message, and
all the answers for a turn go in that one message. So a held write is decided by a
person before the next request is sent:

    agent = gate.for_agent()
    messages = [{"role": "user", "content": "..."}]
    while True:
        resp = client.messages.create(model="claude-opus-5-5", max_tokens=16000,
                                      tools=TOOLS, messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "tool_use":
            break
        results, pending = dispatch(resp, agent)   # reads ran; writes are held
        for p in pending:                 # writes: a PERSON approves, never the model
            if show_to_human_and_approve(p):
                try:
                    out = gate.approve(p["request_id"], approver="alice")
                    results.append(tool_result_block(p["tool_use_id"], out))
                except Rejected as e:     # the gate refused the approval (unknown, used or denied)
                    results.append(tool_result_block(
                        p["tool_use_id"], {"status": "rejected", "error": str(e)}, is_error=True))
                except Exception as e:    # approved, then the tool itself raised: still answer it
                    results.append(tool_result_block(
                        p["tool_use_id"],
                        {"status": "error", "error": f"{type(e).__name__}: {e}"}, is_error=True))
            else:
                gate.deny(p["request_id"], approver="alice")
                results.append(tool_result_block(p["tool_use_id"], {"denied": True}, is_error=True))
        messages.append({"role": "user", "content": results})   # one message, every answer
"""
import json

from gate import Rejected


def _get(obj, key):
    if obj is None:
        return None
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _tool_uses(message):
    """The `tool_use` blocks of a response (`client.messages.create(...)`) or of its
    `content` list, as SDK objects or dicts, in order."""
    content = message if isinstance(message, list) else _get(message, "content") or []
    return [b for b in content if _get(b, "type") == "tool_use"]


def tool_calls_from_claude(message):
    """Normalize a Claude response's `tool_use` blocks to [{id, name, arguments}].

    `input` normally arrives already parsed as a dict. A JSON string (what a
    streamed tool input looks like before it is parsed) is parsed here.
    """
    return [_parse_call(b) for b in _tool_uses(message)]


def _parse_call(block):
    raw = _get(block, "input")
    args = json.loads(raw) if isinstance(raw, str) else ({} if raw is None else raw)
    return {"id": _get(block, "id"), "name": _get(block, "name"), "arguments": args}


def tool_result_block(tool_use_id, result, is_error=False):
    """The `tool_result` block that answers one `tool_use`. Put every block for a turn
    in a single `{"role": "user", "content": [...]}` message."""
    block = {"type": "tool_result", "tool_use_id": tool_use_id, "content": json.dumps(result)}
    if is_error:
        block["is_error"] = True
    return block


def dispatch(message, agent):
    """Run every `tool_use` block in a Claude response through the gate.

    Returns `(results, pending)`:
      - `results` — `tool_result` blocks for calls answered now (the read-only ones,
        and any call that failed); they go in the next user message.
      - `pending` — write calls the gate is holding for a person, each with the
        `request_id` to approve/deny and the `tool_use_id` to answer under. The
        model never appears in the approval path.

    Every `tool_use` gets exactly one entry. A call the gate refuses (a tool not on
    the allow-list, arguments that are not an object), whose input is not valid
    JSON, whose read tool raised, or whose output can't be sent back as JSON gets a
    `tool_result` with `is_error: true` in `results`, and the other calls in the same
    response still run. The API rejects the next request if any `tool_use` goes
    unanswered, and an exception here would leave writes already held in the gate
    with no one to answer them.
    """
    results, pending = [], []
    for block in _tool_uses(message):
        use_id = _get(block, "id")
        try:
            call = _parse_call(block)
            outcome = agent.call(call["name"], call["arguments"])
        except json.JSONDecodeError:
            results.append(tool_result_block(
                use_id, {"status": "error", "error": "input is not valid JSON"}, is_error=True))
            continue
        except Rejected as e:
            results.append(tool_result_block(use_id, {"status": "rejected", "error": str(e)}, is_error=True))
            continue
        except Exception as e:  # a read tool that raised; the gate has logged it as "failed"
            results.append(tool_result_block(
                use_id, {"status": "error", "error": f"{type(e).__name__}: {e}"}, is_error=True))
            continue
        if outcome.get("status") == "pending":
            pending.append({
                "tool_use_id": use_id,
                "request_id": outcome["request_id"],
                "tool": call["name"],
                "args": call["arguments"],
            })
        else:
            try:
                results.append(tool_result_block(use_id, outcome))
            except (TypeError, ValueError):  # output that isn't JSON (a datetime, bytes...)
                results.append(tool_result_block(
                    use_id, {"status": "error", "error": "the tool's output is not JSON-serializable"},
                    is_error=True))
    return results, pending
