"""Fixture sinks (RC1-705).

A sink consumes the plain fixture dict produced by program_fixtures and
writes it somewhere. Generation never knows about storage, so new sinks are
additive:

- StoreSink (here): writes into the program state schema through a SQL
  adapter - the Durable Object uses it in src/entry.py, tests use it over
  stdlib sqlite3.
- scripts/seed.py: HTTP client that POSTs a locally generated fixture to the
  Worker's protected /api/admin/seed endpoint (which hands it to StoreSink
  inside the Durable Object).
- JiraCreateSink (deferred, post-submission): will create real issues in
  hirereidcollins.atlassian.net via the Atlassian REST API from the same
  fixture dict. Nothing in the generator or schema needs to change for it.
"""

from __future__ import annotations

import program_store


class StoreSink:
    """Writes a fixture into the program state schema via a SQL adapter."""

    def __init__(self, db):
        self.db = db

    def write(self, fixture, remaining_report=None):
        result = program_store.seed(self.db, fixture)
        if remaining_report is not None:
            result.update(
                program_store.seed_remaining_report(self.db, remaining_report)
            )
        return result
