# Changelog

Notable changes. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
This file starts on 2026-11-21; earlier changes are in the git history and the merged pull requests.

## [Unreleased]

### Fixed
Fixes from an AI review. The theme: the audit log is the product, so it has to record
what really happened.

- **A held call can no longer change after a person has seen it, even with unusual argument
  types.** The gate kept a `copy.deepcopy` of the arguments. A dict or list subclass can make
  that return the same object, so code in the same process could still edit a held call before it
  ran. The gate now keeps a plain JSON copy, taken when the call is checked. JSON arguments from a
  model are unaffected. Python callers get what JSON would give them: tuples become lists and keys
  become strings. A new test covers it.
- **The sample loops tell a refused approval from a failed tool.** `approve()` can refuse on its
  own (the request is unknown, already used or denied). Both loops caught that with the same handler
  as a tool that raised, so the example transcript said "approved by a person, but the call
  failed". They now catch `Rejected` first and say the gate refused; the call is still
  answered. A new test checks the wording and that nothing is sent. `gate.py` is unchanged.
- **The log records outcomes, not only decisions.** An approved call whose tool raised was logged
  as "approved" with nothing after it, as if it had run. It is now logged "approved" then "failed"
  (with the error), or "approved" then "done". A read that raised was logged as "ran"; it is now
  logged as "failed".
- **Calls are checked when requested.** Missing or unknown arguments are refused and logged when
  the agent asks, instead of being held, approved by a person, and failing inside the tool. Tools
  Python can't inspect (builtins such as `dict`) skip the check and run as before.
- **Refused approvals are logged.** Approving a used request, or an id that doesn't exist, is now
  in the log with who clicked, as the README always said.
- **Hardening from an AI review.** A tool that raised `SystemExit` or a cancellation
  (any `BaseException`) left the log ending at "approved"; it is now logged "failed". A
  tool name that isn't text crashed with nothing logged; it is now refused and logged. An
  empty or missing approver (`None`) was accepted as who decided; it is now an error.
  Approve and deny take a lock, so two simultaneous clicks can't both run the call. A new
  request takes its id under the same lock (two requests made at once could share an id and
  one would overwrite the other), and `pending()` reads under it too.
- **`dispatch` answers a call whose output isn't JSON, or whose read tool raised.** A read tool returning a
  `datetime` made `dispatch` raise after a write in the same message was already held,
  so the caller got neither list; a read tool that raised did the same. It now answers that
  call with an error and returns both lists. Found by an AI review.
- **The injection test checks that a person was asked.** It used to share its input with the
  denied-write test and checked only the log order; it now also checks that the person was asked
  about exactly the send the injected text produced.

### Added
- `make` takes `PYTHON=`.
- The README opens with a recording of the demo; the detail is folded below it.
- **A test pins the shape of the agent's handle.** The handle was meant to expose `call` and
  nothing else, but only the names `approve`, `deny` and `register` were checked, so storing the
  whole gate on the handle as a public attribute passed all tests. The new test requires the
  public surface to be exactly `call`, no instance `__dict__`, and no public attribute that is the
  gate. It guards against a later edit widening the handle; it is not a security boundary, and the
  README still says code in the same process can reach the gate.

- **A test covers the audit line for an unknown tool.** Deleting the log entry for a call to a
  tool not on the allow-list left every test passing. A test now checks the exact entry for an
  unknown tool name and for a tool name that isn't text.

- **The sample loops answer a tool that fails after approval.** The loop in the
  `claude_adapter.py` docstring and `example_agent.py` called `gate.approve(...)` with no
  `try`. `approve()` re-raises when the approved tool raises, so in a real Claude loop that
  `tool_use` would have gone unanswered and the next API request would be rejected. Both now
  answer it with an error result (`is_error: true` in the Claude format). `example_agent.run`
  takes an optional `send` argument so a test can make the email tool fail; a new test checks
  the run completes, nothing is sent, and the log ends "approved", "failed". `gate.py` is
  unchanged.

### Changed
- README: the Credits section now says where to reach the author for this kind of work.
- **The model adapter is now Claude's.** `claude_adapter.py` reads Claude Messages API `tool_use` blocks and answers them
  with `tool_result` blocks (`is_error: true` for refused, malformed or failed calls), all
  for one turn in a single user message. Same behaviour as before: every tool call is
  answered now or held for a person, never dropped. Its tests (10) run on response-shaped
  fakes, with no SDK or API key.
- README's opening says what the log really holds (each call, who decided, whether it ran
  or failed) and that only tools labelled as writes are held; Limits adds that the log has
  no arguments, timestamps or outputs, and that arguments are checked by name, not type.
  Found by an AI review.
- README opens with what an unguarded agent could do, and the "why injected instructions fail"
  section points to Limits for where the real process boundary belongs.

### Removed
- **The previous adapter module and its tests.** Code that imported it should import
  `claude_adapter` instead (`tool_calls_from_claude`, `dispatch`, `tool_result_block`).
