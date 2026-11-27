"""Approval Inbox (blueprint §16.4): gates of every run, answered in a local web page at http://127.0.0.1:7870.

InboxGates (a GateService) writes each request to runs/<id>/inbox/ and waits for the decision the page writes next to it.
Start the page with `python -m platform_core.inbox`, then run a phase with `--gates inbox`.
"""

from .gates import InboxGates, decide, pending

__all__ = ["InboxGates", "decide", "pending"]
