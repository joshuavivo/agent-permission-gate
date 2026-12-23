# Standard-library Python; no install step.
PYTHON ?= python3
.PHONY: test demo

test:   ## run the gate, example, and adapter tests (leaks fail the build)
	$(PYTHON) -W error::ResourceWarning -m unittest discover -s tests -v

demo:   ## run the end-to-end example (injected "approved" text is still held)
	$(PYTHON) example_agent.py
