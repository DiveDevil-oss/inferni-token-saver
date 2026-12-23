"""Sums, dates and counting for Inferni AI."""
from datetime import datetime

import pytest

from inferni_token_saver.sums import between, count, work_out

NOW = datetime(2026, 12, 23, 21, 0)     # a Wednesday


@pytest.mark.parametrize("sum_, answer", [
    ("0.1 + 0.2", "0.3"), ("17 * 23", "391"), ("£1,250 / 4", "312.5"), ("20% of 80", "16"), ("50 - 20% of 50", "40"),
    ("10 % 3", "1"), ("2^10", "1,024"), ("sqrt(144) =", "12"), ("max(1,250)", "250"), ("-(3 + 4)", "-7"),
    ("80 * 15%", "12"), ("round(10 / 3, 2)", "3.33"),
])
def test_sums(sum_, answer):
    assert work_out(sum_).endswith(f" = {answer}")


@pytest.mark.parametrize("bad", ["", "1 / 0", "9**9**9", "__import__('os')", "a + 1", "(1).real", "'a' * 9", "50 - 20%",
                                 "(-8) ** 0.5", "1 +", "round(1, 0.5)", "1" * 400, "sqrt(-1)"])
def test_only_sums(bad):
    with pytest.raises(ValueError):
        work_out(bad)


@pytest.mark.parametrize("end, start, add, answer", [
    ("Christmas", "", "", "Friday 25 December 2026: 2 days."),
    ("2026-12-25", "", "", ": 2 days."),
    ("25th of December", "", "", ": 2 days."),
    ("December 25, 2026", "", "", ": 2 days."),
    ("25/12/2026", "", "", ": 2 days."),
    ("1 January", "", "", "Friday 1 January 2027: 9 days (1 week and 2 days)."),
    ("Easter", "", "", "Sunday 28 March 2027: 95 days (13 weeks and 4 days)."),
    ("friday", "", "", ": 2 days."),
    ("2026-12-20", "", "", ": 3 days, in the past."),
    ("today", "", "", "the same day."),
    ("2024-03-01", "2024-02-28", "", ": 2 days."),
    ("29 February", "", "", "Tuesday 29 February 2028: 433 days (61 weeks and 6 days)."),
    ("", "", "", "Wednesday 23 December 2026."),
    ("", "2026-01-31", "1 month", "is Saturday 28 February 2026."),
    ("", "", "-2 weeks", "is Wednesday 9 December 2026."),
    ("", "", "3 days ago", "is Sunday 20 December 2026."),
    ("06:15", "22:30", "", ": 7 hours, 45 minutes."),
    ("6pm tomorrow", "", "", None),
    ("tomorrow 6pm", "", "", ": 21 hours."),
    ("", "22:30", "90 minutes", "is Thursday 24 December 2026 00:00."),
])
def test_dates(end, start, add, answer):
    if answer is None:
        with pytest.raises(ValueError):
            between(end, start, add, NOW)
    else:
        assert between(end, start, add, NOW).endswith(answer)


@pytest.mark.parametrize("end, start, add", [("soon", "", ""), ("2026-02-30", "", ""), ("25:00", "", ""),
                                             ("", "", "a while"), ("", "", "99999 years"), ("31 June", "", "")])
def test_dates_that_are_not_there(end, start, add):
    with pytest.raises(ValueError):
        between(end, start, add, NOW)


def test_count():
    assert "3 times" in count("Strawberry", "r")
    assert count("two words") == "2 words, 9 characters, 8 letters."
