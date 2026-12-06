"""Deterministic owner-reported remaining-effort fixtures (RC1-706).

The RC1-705 program fixture deliberately carries no remaining effort for
in-flight stories, and the scheduling convention forbids inferring it from
elapsed time. This supplemental fixture simulates the honest alternative:
the story owners reporting their own remaining effort. Values are
hand-chosen constants (like the STORIES catalog), in integer minutes, never
computed from elapsed time or percent-complete formulas.

The program fixture and its golden digest are untouched: this is a separate
deterministic artifact with its own digest, stored in the DO's
remaining_reports table and merged by schedule_adapter as explicit
remaining-effort overrides (provenance: owner_report).

Deliberately unreported, so uncertainty handling and C9 risk surfacing stay
demonstrable on stock data:
  - PC-32 (unestimated in-progress story): unknown effort is its identity.
    It is March Launch's deliberate data gap.

PC-16 (the stale in-progress story) was reported once, when it started, and
never again: its forecast exists (so Telemetry GA reads on track) while its
history still shows weeks without activity.

With these reports, Marcus carries no unknown-remaining work, so the PRD's
flagship what-if ("if PC-23 slips a week, what moves?") forecasts cleanly
through PC-23 -> PC-24 (co-blocker PC-21 reported, Priya also unknown-free).
"""

from __future__ import annotations

import argparse
from datetime import date, timedelta

import program_fixtures

DEFAULT_REFERENCE_DATE = program_fixtures.DEFAULT_REFERENCE_DATE

# story_key -> (remaining_minutes, business_days_ago the owner reported it).
# Minutes are plausible for each story's state: in-review stories are nearly
# done, the overdue tuning story has a tail, the blocked routing story
# retains its full estimate (per convention, blocked work keeps remaining).
REPORT_CATALOG = [
    {"story_key": "PC-15", "remaining_minutes": 240, "business_days_ago": 1},
    {"story_key": "PC-16", "remaining_minutes": 2400, "business_days_ago": 17},
    {"story_key": "PC-21", "remaining_minutes": 240, "business_days_ago": 1},
    {"story_key": "PC-22", "remaining_minutes": 720, "business_days_ago": 2},
    {"story_key": "PC-23", "remaining_minutes": 1440, "business_days_ago": 1},
    {"story_key": "PC-26", "remaining_minutes": 1680, "business_days_ago": 2},
    {"story_key": "PC-27", "remaining_minutes": 480, "business_days_ago": 3},
    {"story_key": "PC-28", "remaining_minutes": 2400, "business_days_ago": 4},
]

UNREPORTED_KEYS = ["PC-32"]


def _business_days_before(reference, n):
    day = reference
    for _ in range(n):
        day = day - timedelta(days=1)
        while day.weekday() >= 5:
            day = day - timedelta(days=1)
    return day


def _assignee_of(story_key):
    index = int(story_key.split("-")[1]) - program_fixtures.STORY_KEY_START
    return program_fixtures.STORIES[index]["assignee"]


def generate_remaining_report(reference_date=DEFAULT_REFERENCE_DATE):
    """Build the owner-report fixture as a plain dict. Pure and deterministic:
    the same reference_date always yields byte-identical canonical JSON."""
    reference = date.fromisoformat(reference_date)
    reports = [
        {
            "story_key": spec["story_key"],
            "remaining_minutes": spec["remaining_minutes"],
            "reported_by": _assignee_of(spec["story_key"]),
            "reported_on": _business_days_before(
                reference, spec["business_days_ago"]
            ).isoformat(),
        }
        for spec in REPORT_CATALOG
    ]
    return {
        "meta": {
            "reference_date": reference_date,
            "schema_version": 1,
            "source": "owner_report",
        },
        "reports": reports,
    }


def report_digest(report):
    return program_fixtures.fixture_digest(report)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Emit owner-reported remaining effort as canonical JSON"
    )
    parser.add_argument("--reference-date", default=DEFAULT_REFERENCE_DATE)
    parser.add_argument(
        "--digest", action="store_true", help="print the SHA-256 digest instead"
    )
    args = parser.parse_args(argv)
    report = generate_remaining_report(reference_date=args.reference_date)
    print(
        report_digest(report)
        if args.digest
        else program_fixtures.canonical_json(report)
    )


if __name__ == "__main__":
    main()
