"""Authoritative NSE 2026-2027 calendar, settlement and session boundary tests."""

import unittest
from datetime import date, datetime, time, timedelta

from backend.core.market_time import (
    CalendarUnsupportedYear,
    IST,
    NSE_CALENDAR,
    NSECalendar,
    SESSION_CLOSE,
    SESSION_OPEN,
    UTC,
    current_trading_date,
)


TRADING_HOLIDAYS_2027_WEEKDAYS = {
    date(2027, 1, 26),
    date(2027, 3, 10),
    date(2027, 3, 22),
    date(2027, 3, 26),
    date(2027, 4, 14),
    date(2027, 4, 15),
    date(2027, 4, 19),
    date(2027, 5, 17),
    date(2027, 6, 16),
    date(2027, 10, 29),
}
TRADING_HOLIDAYS_2027_WEEKENDS = {
    date(2027, 3, 6),
    date(2027, 5, 1),
    date(2027, 8, 15),
    date(2027, 9, 4),
    date(2027, 10, 2),
    date(2027, 10, 9),
    date(2027, 10, 30),
    date(2027, 11, 14),
    date(2027, 12, 25),
}
SETTLEMENT_ONLY_2027 = {
    date(2027, 2, 19),
    date(2027, 4, 1),
    date(2027, 4, 7),
    date(2027, 5, 20),
}
TRADING_HOLIDAYS_2026_WEEKDAYS = {
    date(2026, 1, 15),
    date(2026, 1, 26),
    date(2026, 3, 3),
    date(2026, 3, 26),
    date(2026, 3, 31),
    date(2026, 4, 3),
    date(2026, 4, 14),
    date(2026, 5, 1),
    date(2026, 5, 28),
    date(2026, 6, 26),
    date(2026, 9, 14),
    date(2026, 10, 2),
    date(2026, 10, 20),
    date(2026, 11, 10),
    date(2026, 11, 24),
    date(2026, 12, 25),
}
SETTLEMENT_ONLY_2026 = {
    date(2026, 2, 19),
    date(2026, 3, 19),
    date(2026, 4, 1),
    date(2026, 8, 26),
}


def days_in_year(year):
    day = date(year, 1, 1)
    end = date(year, 12, 31)
    while day <= end:
        yield day
        day += timedelta(days=1)


class NSECalendarTests(unittest.TestCase):
    def test_dec_31_2026_and_jan_1_2027_are_trading_days(self):
        self.assertEqual(date(2026, 12, 31).weekday(), 3)
        self.assertEqual(date(2027, 1, 1).weekday(), 4)
        self.assertTrue(NSE_CALENDAR.is_trading_day(date(2026, 12, 31)))
        self.assertTrue(NSE_CALENDAR.is_trading_day(date(2027, 1, 1)))
        self.assertTrue(NSE_CALENDAR.is_trading_day("2027-01-01"))
        self.assertEqual(NSE_CALENDAR.previous_trading_day(date(2027, 1, 1)), date(2027, 1, 1))
        self.assertEqual(NSE_CALENDAR.previous_trading_day(date(2027, 1, 3)), date(2027, 1, 1))
        self.assertEqual(NSE_CALENDAR.next_trading_day(date(2026, 12, 31)), date(2027, 1, 1))
        self.assertEqual(NSE_CALENDAR.next_trading_day(date(2027, 1, 1)), date(2027, 1, 4))

    def test_2027_authoritative_weekday_holidays(self):
        for day in sorted(TRADING_HOLIDAYS_2027_WEEKDAYS):
            with self.subTest(day=day):
                self.assertLess(day.weekday(), 5)
                self.assertFalse(NSE_CALENDAR.is_trading_day(day))
                self.assertIsNotNone(NSE_CALENDAR.holiday_name(day))
                self.assertTrue(NSE_CALENDAR.is_settlement_holiday(day))
                self.assertFalse(NSE_CALENDAR.is_settlement_day(day))
        self.assertFalse(NSE_CALENDAR.is_trading_day(date(2027, 10, 29)))
        self.assertIn("Diwali", NSE_CALENDAR.holiday_name(date(2027, 10, 29)))

    def test_2027_listed_weekend_holidays_have_names(self):
        for day in sorted(TRADING_HOLIDAYS_2027_WEEKENDS):
            with self.subTest(day=day):
                self.assertGreaterEqual(day.weekday(), 5)
                self.assertFalse(NSE_CALENDAR.is_trading_day(day))
                self.assertIsNotNone(NSE_CALENDAR.holiday_name(day))
        self.assertEqual(
            NSE_CALENDAR.holidays(2027),
            frozenset(TRADING_HOLIDAYS_2027_WEEKDAYS | TRADING_HOLIDAYS_2027_WEEKENDS),
        )
        self.assertEqual(len(NSE_CALENDAR.holidays(2027)), 19)

    def test_2027_weekdays_not_listed_are_trading_days(self):
        for day in days_in_year(2027):
            if day.weekday() >= 5:
                continue
            expected = day not in TRADING_HOLIDAYS_2027_WEEKDAYS
            self.assertEqual(NSE_CALENDAR.is_trading_day(day), expected, day)
        for day in (date(2027, 1, 4), date(2027, 2, 19), date(2027, 4, 1),
                    date(2027, 4, 7), date(2027, 5, 20), date(2027, 12, 31)):
            self.assertTrue(NSE_CALENDAR.is_trading_day(day), day)

    def test_2027_settlement_holidays_keep_settlement_only_days_trading(self):
        expected = TRADING_HOLIDAYS_2027_WEEKDAYS | SETTLEMENT_ONLY_2027
        self.assertEqual(NSE_CALENDAR.settlement_holidays(2027), frozenset(expected))
        self.assertEqual(len(NSE_CALENDAR.settlement_holidays(2027)), 14)
        for day in sorted(SETTLEMENT_ONLY_2027):
            with self.subTest(day=day):
                self.assertTrue(NSE_CALENDAR.is_trading_day(day))
                self.assertTrue(NSE_CALENDAR.is_settlement_holiday(day))
                self.assertFalse(NSE_CALENDAR.is_settlement_day(day))
                self.assertIsNotNone(NSE_CALENDAR.settlement_holiday_name(day))
                self.assertIsNone(NSE_CALENDAR.holiday_name(day))
        self.assertTrue(NSE_CALENDAR.is_settlement_day(date(2027, 1, 4)))
        self.assertFalse(NSE_CALENDAR.is_settlement_holiday(date(2027, 1, 4)))

    def test_2026_verified_calendar_includes_jan_15_addendum(self):
        self.assertFalse(NSE_CALENDAR.is_trading_day(date(2026, 1, 15)))
        self.assertEqual(
            NSE_CALENDAR.holiday_name(date(2026, 1, 15)),
            "Municipal Corporation Election in Maharashtra",
        )
        self.assertTrue(NSE_CALENDAR.is_trading_day(date(2026, 12, 31)))
        self.assertEqual(
            {day for day in NSE_CALENDAR.holidays(2026) if day.weekday() < 5},
            TRADING_HOLIDAYS_2026_WEEKDAYS,
        )
        self.assertEqual(
            NSE_CALENDAR.holidays(2026),
            frozenset(TRADING_HOLIDAYS_2026_WEEKDAYS | {
                date(2026, 2, 15), date(2026, 3, 21),
                date(2026, 8, 15), date(2026, 11, 8),
            }),
        )
        self.assertEqual(
            NSE_CALENDAR.settlement_holidays(2026),
            frozenset(TRADING_HOLIDAYS_2026_WEEKDAYS | SETTLEMENT_ONLY_2026),
        )
        for day in sorted(SETTLEMENT_ONLY_2026):
            self.assertTrue(NSE_CALENDAR.is_trading_day(day))
            self.assertTrue(NSE_CALENDAR.is_settlement_holiday(day))
            self.assertIsNotNone(NSE_CALENDAR.settlement_holiday_name(day))
        self.assertTrue(NSE_CALENDAR.is_settlement_holiday(date(2026, 1, 15)))

    def test_all_2026_weekdays_follow_authoritative_trading_and_settlement_lists(self):
        for day in days_in_year(2026):
            if day.weekday() >= 5:
                self.assertFalse(NSE_CALENDAR.is_trading_day(day))
                self.assertTrue(NSE_CALENDAR.is_settlement_holiday(day))
                continue
            self.assertEqual(
                NSE_CALENDAR.is_trading_day(day),
                day not in TRADING_HOLIDAYS_2026_WEEKDAYS,
                day,
            )
            self.assertEqual(
                NSE_CALENDAR.is_settlement_holiday(day),
                day in (TRADING_HOLIDAYS_2026_WEEKDAYS | SETTLEMENT_ONLY_2026),
                day,
            )

    def test_weekends_are_not_trading_days(self):
        for year in (2026, 2027):
            for day in days_in_year(year):
                if day.weekday() >= 5:
                    self.assertFalse(NSE_CALENDAR.is_trading_day(day), day)
                    self.assertTrue(NSE_CALENDAR.is_settlement_holiday(day), day)

    def test_unsupported_future_years_fail_closed(self):
        for value in (date(2028, 1, 3), date(2030, 6, 1), "2028-01-03",
                      datetime(2028, 1, 3, 10, tzinfo=IST)):
            with self.subTest(value=value):
                with self.assertRaises(CalendarUnsupportedYear) as caught:
                    NSE_CALENDAR.is_trading_day(value)
                self.assertEqual(caught.exception.year, 2028 if "2028" in str(value) else 2030)
                self.assertEqual(caught.exception.supported_years, (2026, 2027))
                with self.assertRaises(CalendarUnsupportedYear):
                    NSE_CALENDAR.is_settlement_holiday(value)
                with self.assertRaises(CalendarUnsupportedYear):
                    NSE_CALENDAR.holiday_name(value)
                with self.assertRaises(CalendarUnsupportedYear):
                    NSE_CALENDAR.special_sessions(value)
                with self.assertRaises(CalendarUnsupportedYear):
                    NSE_CALENDAR.session_bounds(value)
        with self.assertRaises(CalendarUnsupportedYear):
            NSE_CALENDAR.source_for(2028)
        with self.assertRaises(CalendarUnsupportedYear):
            NSE_CALENDAR.settlement_source_for(2028)
        with self.assertRaises(CalendarUnsupportedYear):
            NSE_CALENDAR.metadata(2028)
        with self.assertRaises(CalendarUnsupportedYear):
            current_trading_date(datetime(2028, 1, 3, 10, tzinfo=IST))
        with self.assertRaises(CalendarUnsupportedYear):
            NSE_CALENDAR.next_trading_day(date(2027, 12, 31))

    def test_past_years_use_explicit_historical_helper(self):
        with self.assertRaises(CalendarUnsupportedYear):
            NSE_CALENDAR.is_trading_day(date(2025, 12, 31))
        self.assertTrue(NSE_CALENDAR.is_historical_trading_day(date(2025, 12, 31)))
        self.assertFalse(NSE_CALENDAR.is_historical_trading_day(date(2025, 12, 27)))
        self.assertFalse(NSE_CALENDAR.is_historical_trading_day(date(2026, 1, 15)))
        with self.assertRaises(CalendarUnsupportedYear):
            NSE_CALENDAR.is_historical_trading_day(date(2028, 1, 3))

    def test_session_bounds_and_boundary_checks(self):
        opening, closing = NSE_CALENDAR.session_bounds(date(2027, 1, 1))
        self.assertEqual(opening, datetime(2027, 1, 1, 9, 15, tzinfo=IST))
        self.assertEqual(closing, datetime(2027, 1, 1, 15, 30, tzinfo=IST))
        self.assertEqual(opening.astimezone(UTC).time(), time(3, 45))
        self.assertEqual(closing.astimezone(UTC).time(), time(10, 0))
        self.assertEqual(SESSION_OPEN, time(9, 15))
        self.assertEqual(SESSION_CLOSE, time(15, 30))
        day = date(2027, 1, 1)
        self.assertFalse(NSE_CALENDAR.is_regular_session_open(
            day, datetime(2027, 1, 1, 9, 14, 59, tzinfo=IST)))
        self.assertTrue(NSE_CALENDAR.is_regular_session_open(
            day, datetime(2027, 1, 1, 9, 15, tzinfo=IST)))
        self.assertTrue(NSE_CALENDAR.is_regular_session_open(
            day, datetime(2027, 1, 1, 15, 29, 59, tzinfo=IST)))
        self.assertFalse(NSE_CALENDAR.is_regular_session_open(
            day, datetime(2027, 1, 1, 15, 30, tzinfo=IST)))
        self.assertFalse(NSE_CALENDAR.is_regular_session_open(
            day, datetime(2027, 1, 2, 10, 0, tzinfo=IST)))
        self.assertFalse(NSE_CALENDAR.is_regular_session_open(
            date(2027, 1, 26), datetime(2027, 1, 26, 10, 0, tzinfo=IST)))
        self.assertFalse(NSE_CALENDAR.is_regular_session_open(
            date(2027, 10, 29), datetime(2027, 10, 29, 10, 0, tzinfo=IST)))
        with self.assertRaises(ValueError):
            NSE_CALENDAR.is_regular_session_open(day, datetime(2027, 1, 1, 10, 0))

    def test_special_sessions_are_metadata_only(self):
        sessions = NSE_CALENDAR.special_sessions(date(2027, 10, 29))
        self.assertEqual(len(sessions), 1)
        session = sessions[0]
        self.assertEqual(session["kind"], "muhurat_trading")
        self.assertFalse(session["regular_session_open"])
        self.assertIsNone(session["timings"])
        self.assertEqual(session["timings_status"], "to_be_notified_separately")
        self.assertEqual(session["source_reference"], "NSE/CMTR/78111")
        session["kind"] = "mutated"
        self.assertEqual(
            NSE_CALENDAR.special_sessions(date(2027, 10, 29))[0]["kind"],
            "muhurat_trading",
        )
        self.assertFalse(NSE_CALENDAR.is_trading_day(date(2027, 10, 29)))
        sessions_2026 = NSE_CALENDAR.special_sessions(date(2026, 11, 8))
        self.assertEqual(len(sessions_2026), 1)
        self.assertEqual(sessions_2026[0]["source_reference"], "NSE/CMTR/71775")
        self.assertFalse(NSE_CALENDAR.is_trading_day(date(2026, 11, 8)))
        self.assertEqual(NSE_CALENDAR.special_sessions(date(2027, 1, 4)), ())

    def test_versioned_source_metadata(self):
        self.assertEqual(NSE_CALENDAR.supported_years, (2026, 2027))
        self.assertIn("2026-2027", NSE_CALENDAR.version)
        metadata = NSE_CALENDAR.metadata()
        self.assertEqual(metadata["supported_years"], [2026, 2027])
        self.assertEqual(metadata["verified_on"], "2026-12-30")
        self.assertEqual(metadata["regular_session"]["open"], "09:15:00")
        self.assertEqual(metadata["regular_session"]["close"], "15:30:00")
        for year in ("2026", "2027"):
            entry = metadata["years"][year]
            self.assertIn("NSE/CMTR/", entry["trading_source"]["reference"])
            self.assertTrue(entry["trading_source"]["url"].startswith("https://"))
            self.assertEqual(entry["trading_source"]["verified_on"], "2026-12-30")
            self.assertTrue(entry["settlement_source"]["url"].startswith("https://"))
            self.assertTrue(entry["trading_source"]["version"])
            self.assertTrue(entry["settlement_source"]["version"])
        trading_2027 = NSE_CALENDAR.source_for(2027)
        self.assertEqual(trading_2027.reference, "NSE/CMTR/78111 (Circular 173/2026)")
        self.assertEqual(trading_2027.published_on, date(2026, 12, 22))
        self.assertEqual(trading_2027.url,
                         "https://nsearchives.nseindia.com/content/circulars/CMTR78111.pdf")
        settlement_2027 = NSE_CALENDAR.settlement_source_for(date(2027, 1, 1))
        self.assertIn("NCL/CMPT/78129", settlement_2027.reference)
        self.assertEqual(settlement_2027.url,
                         "https://nsearchives.nseindia.in/content/circulars/CMPT78129.pdf")
        trading_2026 = NSE_CALENDAR.source_for(2026)
        self.assertIn("NSE/CMTR/71775", trading_2026.reference)
        self.assertIn("NSE/CMTR/72260", trading_2026.reference)
        self.assertTrue(any("CMTR72260" in url for url in trading_2026.additional_urls))
        settlement_2026 = NSE_CALENDAR.settlement_source_for(2026)
        self.assertIn("NCL/CMPT/71904", settlement_2026.reference)
        year_2027 = metadata["years"]["2027"]
        self.assertEqual(len(year_2027["trading_holidays"]), 10)
        self.assertEqual(len(year_2027["weekend_holidays"]), 9)
        self.assertEqual(
            {item["date"] for item in year_2027["settlement_only_holidays"]},
            {day.isoformat() for day in SETTLEMENT_ONLY_2027},
        )
        self.assertEqual(len(year_2027["special_sessions"]), 1)
        year_2026 = metadata["years"]["2026"]
        self.assertEqual(
            {item["date"] for item in year_2026["settlement_only_holidays"]},
            {day.isoformat() for day in SETTLEMENT_ONLY_2026},
        )

    def test_custom_and_operator_calendar_behavior(self):
        calendar = NSECalendar(holidays=[date(2030, 1, 10)])
        self.assertFalse(calendar.is_trading_day(date(2030, 1, 10)))
        self.assertTrue(calendar.is_trading_day(date(2030, 1, 11)))
        self.assertFalse(calendar.is_trading_day(date(2030, 1, 12)))
        self.assertIsNone(calendar.supported_years)
        self.assertIsNone(calendar.holiday_name(date(2030, 1, 10)))
        self.assertTrue(calendar.is_settlement_holiday(date(2030, 1, 10)))

        mutable = NSECalendar()
        self.assertTrue(mutable.is_trading_day(date(2027, 1, 4)))
        mutable.add_holiday(date(2027, 1, 4), "Verified special closure")
        self.assertFalse(mutable.is_trading_day(date(2027, 1, 4)))
        self.assertEqual(mutable.holiday_name(date(2027, 1, 4)), "Verified special closure")
        self.assertEqual(mutable.holiday_name(date(2027, 1, 26)), "Republic Day")
        self.assertTrue(NSE_CALENDAR.is_trading_day(date(2027, 1, 4)))
        with self.assertRaises(CalendarUnsupportedYear):
            mutable.add_holiday(date(2028, 1, 3), "Unsupported")


if __name__ == "__main__":
    unittest.main()
