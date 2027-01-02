"""Exchange dates, time zones, verified NSE calendar and MIS session policy times."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
UTC = timezone.utc


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("A timestamp must be an ISO-8601 string with a UTC offset")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Timestamps require a UTC offset, e.g. +05:30")
    return result.astimezone(UTC)


def stamp(now):
    return now.astimezone(UTC).isoformat()


def utc_now():
    return datetime.now(UTC)


MIS_ENTRY_END = time(14, 30)
MIS_EXIT_WARNING = time(14, 45)
MIS_ESCALATE = time(15)
MIS_BROKER_CUTOFF = time(15, 5)

SESSION_OPEN = time(9, 15)
SESSION_CLOSE = time(15, 30)


class CalendarError(ValueError):
    """Base exception for an unverified or unsupported NSE calendar date."""


class CalendarUnsupportedYear(CalendarError):
    """Raised when a date falls outside the verified NSE calendar coverage."""

    def __init__(self, year, supported_years):
        self.year = int(year)
        self.supported_years = tuple(supported_years)
        supported = ", ".join(str(item) for item in self.supported_years)
        super().__init__(
            f"NSE calendar year {self.year} is not verified. "
            f"Verified authoritative years: {supported}. "
            "Update the calendar from official NSE circulars before trading this date."
        )


@dataclass(frozen=True)
class CalendarSource:
    """Provenance for one verified year of NSE holidays."""

    year: int
    kind: str
    reference: str
    url: str
    published_on: date
    verified_on: date
    version: str
    additional_urls: tuple[str, ...] = ()
    notes: str = ""


class NSECalendar:
    """Year-aware NSE cash-market trading and settlement calendar.

    Only years backed by retrieved official circulars are accepted. Dates in
    any other year fail closed with :class:`CalendarUnsupportedYear` instead of
    being silently treated as ordinary weekdays. Weekends are never trading
    days. Special sessions are exposed as metadata only; the regular session
    remains closed on those dates unless the calendar explicitly marks it open.
    """

    VERSION = "nse-cash-2026-2027-2026-12-30"
    VERIFIED_ON = date(2026, 12, 30)
    SUPPORTED_YEARS = (2026, 2027)

    # NSE Capital Market circular NSE/CMTR/71775 (12 Dec 2025), amended by
    # NSE/CMTR/72260 (12 Jan 2026) adding 15 Jan 2026.
    HOLIDAYS_2026 = frozenset({
        date(2026, 1, 15),   # Municipal Corporation Election in Maharashtra
        date(2026, 1, 26),   # Republic Day
        date(2026, 3, 3),    # Holi
        date(2026, 3, 26),   # Shri Ram Navami
        date(2026, 3, 31),   # Shri Mahavir Jayanti
        date(2026, 4, 3),    # Good Friday
        date(2026, 4, 14),   # Dr. Baba Saheb Ambedkar Jayanti
        date(2026, 5, 1),    # Maharashtra Day
        date(2026, 5, 28),   # Bakri Id
        date(2026, 6, 26),   # Muharram
        date(2026, 9, 14),   # Ganesh Chaturthi
        date(2026, 10, 2),   # Mahatma Gandhi Jayanti
        date(2026, 10, 20),  # Dussehra
        date(2026, 11, 10),  # Diwali-Balipratipada
        date(2026, 11, 24),  # Prakash Gurpurb Sri Guru Nanak Dev
        date(2026, 12, 25),  # Christmas
        # Four listed holidays falling on weekends.
        date(2026, 2, 15),   # Mahashivratri (Sunday)
        date(2026, 3, 21),   # Id-Ul-Fitr (Saturday)
        date(2026, 8, 15),   # Independence Day (Saturday)
        date(2026, 11, 8),   # Diwali Laxmi Pujan (Sunday; Muhurat Trading)
    })

    # NSE Capital Market circular NSE/CMTR/78111 (Circular 173/2026, 22 Dec 2026).
    HOLIDAYS_2027 = frozenset({
        # Ten weekday trading holidays.
        date(2027, 1, 26),   # Republic Day
        date(2027, 3, 10),   # Id-Ul-Fitr (Ramadan Eid)
        date(2027, 3, 22),   # Holi
        date(2027, 3, 26),   # Good Friday
        date(2027, 4, 14),   # Dr. Baba Saheb Ambedkar Jayanti
        date(2027, 4, 15),   # Shri Ram Navami
        date(2027, 4, 19),   # Shri Mahavir Jayanti
        date(2027, 5, 17),   # Bakri Id
        date(2027, 6, 16),   # Muharram
        date(2027, 10, 29),  # Diwali Laxmi Pujan (Muhurat Trading only)
        # Nine listed holidays falling on weekends.
        date(2027, 3, 6),    # Mahashivratri
        date(2027, 5, 1),    # Maharashtra Day
        date(2027, 8, 15),   # Independence Day
        date(2027, 9, 4),    # Ganesh Chaturthi
        date(2027, 10, 2),   # Mahatma Gandhi Jayanti
        date(2027, 10, 9),   # Dussehra
        date(2027, 10, 30),  # Diwali-Balipratipada
        date(2027, 11, 14),  # Prakash Gurpurb Sri Guru Nanak Dev
        date(2027, 12, 25),  # Christmas
    })

    HOLIDAY_NAMES_2026 = {
        date(2026, 1, 15): "Municipal Corporation Election in Maharashtra",
        date(2026, 1, 26): "Republic Day",
        date(2026, 3, 3): "Holi",
        date(2026, 3, 26): "Shri Ram Navami",
        date(2026, 3, 31): "Shri Mahavir Jayanti",
        date(2026, 4, 3): "Good Friday",
        date(2026, 4, 14): "Dr. Baba Saheb Ambedkar Jayanti",
        date(2026, 5, 1): "Maharashtra Day",
        date(2026, 5, 28): "Bakri Id",
        date(2026, 6, 26): "Muharram",
        date(2026, 9, 14): "Ganesh Chaturthi",
        date(2026, 10, 2): "Mahatma Gandhi Jayanti",
        date(2026, 10, 20): "Dussehra",
        date(2026, 11, 10): "Diwali-Balipratipada",
        date(2026, 11, 24): "Prakash Gurpurb Sri Guru Nanak Dev",
        date(2026, 12, 25): "Christmas",
        date(2026, 2, 15): "Mahashivratri",
        date(2026, 3, 21): "Id-Ul-Fitr (Ramadan Eid)",
        date(2026, 8, 15): "Independence Day",
        date(2026, 11, 8): "Diwali Laxmi Pujan",
    }

    HOLIDAY_NAMES_2027 = {
        date(2027, 1, 26): "Republic Day",
        date(2027, 3, 6): "Mahashivratri",
        date(2027, 3, 10): "Id-Ul-Fitr (Ramadan Eid)",
        date(2027, 3, 22): "Holi",
        date(2027, 3, 26): "Good Friday",
        date(2027, 4, 14): "Dr. Baba Saheb Ambedkar Jayanti",
        date(2027, 4, 15): "Shri Ram Navami",
        date(2027, 4, 19): "Shri Mahavir Jayanti",
        date(2027, 5, 1): "Maharashtra Day",
        date(2027, 5, 17): "Bakri Id",
        date(2027, 6, 16): "Muharram",
        date(2027, 8, 15): "Independence Day",
        date(2027, 9, 4): "Ganesh Chaturthi",
        date(2027, 10, 2): "Mahatma Gandhi Jayanti",
        date(2027, 10, 9): "Dussehra",
        date(2027, 10, 29): "Diwali Laxmi Pujan",
        date(2027, 10, 30): "Diwali-Balipratipada",
        date(2027, 11, 14): "Prakash Gurpurb Sri Guru Nanak Dev",
        date(2027, 12, 25): "Christmas",
    }

    # NSE Clearing circular NCL/CMPT/78129 (Circular 447/2026, 22 Dec 2026).
    # The 14 weekday settlement holidays are ten trading holidays plus four
    # settlement-only closures on trading-open days.
    SETTLEMENT_HOLIDAYS_2027 = frozenset({
        *[day for day in HOLIDAYS_2027 if day.weekday() < 5],
        date(2027, 2, 19),   # Chhatrapati Shivaji Maharaj Jayanti
        date(2027, 4, 1),    # Annual Bank Closing
        date(2027, 4, 7),    # Gudhi Padwa
        date(2027, 5, 20),   # Buddha Pournima
    })
    SETTLEMENT_ONLY_HOLIDAYS_2027 = {
        date(2027, 2, 19): "Chhatrapati Shivaji Maharaj Jayanti",
        date(2027, 4, 1): "Annual Bank Closing",
        date(2027, 4, 7): "Gudhi Padwa",
        date(2027, 5, 20): "Buddha Pournima",
    }
    # NCL/CMPT/71904 (Circular 394/2025, 22 Dec 2025) plus NCL/CMPT/72278
    # (12 Jan 2026), which recorded 15 Jan 2026 as a trading and settlement
    # holiday and confirmed the 71904 list otherwise. Twenty weekday
    # settlement holidays: sixteen trading holidays and four settlement-only
    # closures (19 Feb, 19 Mar, 1 Apr, 26 Aug).
    SETTLEMENT_ONLY_HOLIDAYS_2026 = {
        date(2026, 2, 19): "Chhatrapati Shivaji Maharaj Jayanti",
        date(2026, 3, 19): "Gudhi Padwa",
        date(2026, 4, 1): "Annual Bank Closing",
        date(2026, 8, 26): "Id-E-Milad",
    }
    SETTLEMENT_HOLIDAYS_2026 = frozenset(
        {day for day in HOLIDAYS_2026 if day.weekday() < 5}
        | set(SETTLEMENT_ONLY_HOLIDAYS_2026)
    )

    SPECIAL_SESSIONS = {
        date(2026, 11, 8): (
            {
                "date": "2026-11-08",
                "kind": "muhurat_trading",
                "description": "Diwali Muhurat Trading",
                "regular_session_open": False,
                "timings": None,
                "timings_status": "not_encoded",
                "source_reference": "NSE/CMTR/71775",
            },
        ),
        date(2027, 10, 29): (
            {
                "date": "2027-10-29",
                "kind": "muhurat_trading",
                "description": "Muhurat Trading",
                "regular_session_open": False,
                "timings": None,
                "timings_status": "to_be_notified_separately",
                "source_reference": "NSE/CMTR/78111",
            },
        ),
    }

    SOURCES = {
        (2026, "trading"): CalendarSource(
            year=2026,
            kind="trading",
            reference="NSE/CMTR/71775 + NSE/CMTR/72260",
            url="https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf",
            published_on=date(2025, 12, 12),
            verified_on=VERIFIED_ON,
            version="NSE-CM-2026-v1",
            additional_urls=(
                "https://nsearchives.nseindia.com/content/circulars/CMTR72260.pdf",
            ),
            notes=(
                "NSE/CMTR/72260 (12 Jan 2026) added 15 Jan 2026 for the "
                "Maharashtra Municipal Corporation Election."
            ),
        ),
        (2026, "settlement"): CalendarSource(
            year=2026,
            kind="settlement",
            reference="NCL/CMPT/71904 (Circular 394/2025) + NCL/CMPT/72278",
            url="https://nsearchives.nseindia.com/content/circulars/CMPT71904.pdf",
            published_on=date(2025, 12, 22),
            verified_on=VERIFIED_ON,
            version="NSE-CLEARING-2026-v1",
            additional_urls=(
                "https://archives.nseindia.com/content/circulars/CMPT72278.pdf",
            ),
            notes=(
                "Twenty weekday settlement holidays: sixteen trading holidays "
                "plus settlement-only closures on 19 Feb, 19 Mar, 1 Apr and 26 Aug. "
                "NCL/CMPT/72278 (12 Jan 2026) recorded 15 Jan 2026 as a trading and "
                "settlement holiday and withdrew the earlier 9 Jan 2026 circular."
            ),
        ),
        (2027, "trading"): CalendarSource(
            year=2027,
            kind="trading",
            reference="NSE/CMTR/78111 (Circular 173/2026)",
            url="https://nsearchives.nseindia.com/content/circulars/CMTR78111.pdf",
            published_on=date(2026, 12, 22),
            verified_on=VERIFIED_ON,
            version="NSE-CM-2027-v1",
            notes=(
                "Ten weekday holidays and nine listed weekend holidays. "
                "Muhurat Trading is on 2027-10-29; timings are to be notified separately."
            ),
        ),
        (2027, "settlement"): CalendarSource(
            year=2027,
            kind="settlement",
            reference="NCL/CMPT/78129 (Circular 447/2026)",
            url="https://nsearchives.nseindia.in/content/circulars/CMPT78129.pdf",
            published_on=date(2026, 12, 22),
            verified_on=VERIFIED_ON,
            version="NSE-CLEARING-2027-v1",
            notes=(
                "Fourteen weekday settlement holidays: the ten trading holidays "
                "plus Feb 19, Apr 1, Apr 7 and May 20. The four additional dates "
                "remain regular NSE trading sessions."
            ),
        ),
    }

    def __init__(self, holidays=None):
        # Explicit holidays preserve the legacy constructor for tests and
        # operators. The default authoritative calendar is year-checked.
        self._custom_holidays = None
        if holidays is not None:
            self._custom_holidays = {self._coerce_date(item) for item in holidays}
        self._extra_holidays = set()
        self._extra_holiday_names = {}

    @property
    def supported_years(self):
        return self.SUPPORTED_YEARS if self._custom_holidays is None else None

    @property
    def version(self):
        return self.VERSION

    @staticmethod
    def _coerce_date(value):
        if isinstance(value, datetime):
            return value.astimezone(IST).date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            return date.fromisoformat(value)
        raise TypeError("NSE calendar dates must be date, datetime or ISO date strings")

    def _require_supported(self, value):
        day = self._coerce_date(value)
        if self._custom_holidays is None and day.year not in self.SUPPORTED_YEARS:
            raise CalendarUnsupportedYear(day.year, self.SUPPORTED_YEARS)
        return day

    def _holidays_for_year(self, year):
        if year not in self.SUPPORTED_YEARS and self._custom_holidays is None:
            raise CalendarUnsupportedYear(year, self.SUPPORTED_YEARS)
        if self._custom_holidays is not None:
            return frozenset(day for day in self._custom_holidays if day.year == year)
        if year == 2026:
            base = self.HOLIDAYS_2026
        elif year == 2027:
            base = self.HOLIDAYS_2027
        else:  # pragma: no cover - guarded above
            raise CalendarUnsupportedYear(year, self.SUPPORTED_YEARS)
        return frozenset(base | {day for day in self._extra_holidays if day.year == year})

    def _holiday_names_for_year(self, year):
        if year == 2026:
            names = dict(self.HOLIDAY_NAMES_2026)
        elif year == 2027:
            names = dict(self.HOLIDAY_NAMES_2027)
        else:
            names = {}
        names.update({k: v for k, v in self._extra_holiday_names.items() if k.year == year})
        return names

    def holidays(self, year):
        """Return the verified holiday set for an authoritative year."""
        return self._holidays_for_year(int(year))

    def holiday_name(self, value):
        """Return the verified holiday description, or ``None`` if none applies."""
        day = self._require_supported(value) if self._custom_holidays is None else self._coerce_date(value)
        return self._holiday_names_for_year(day.year).get(day)

    def settlement_holidays(self, year):
        """Return verified weekday settlement holidays for a year."""
        year = int(year)
        if self._custom_holidays is not None:
            return frozenset(day for day in self._custom_holidays
                             if day.year == year and day.weekday() < 5)
        if year not in self.SUPPORTED_YEARS:
            raise CalendarUnsupportedYear(year, self.SUPPORTED_YEARS)
        if year == 2026:
            return self.SETTLEMENT_HOLIDAYS_2026
        return self.SETTLEMENT_HOLIDAYS_2027

    def settlement_holiday_name(self, value):
        """Return the verified settlement-holiday description, or ``None``."""
        day = self._require_supported(value) if self._custom_holidays is None else self._coerce_date(value)
        if day.weekday() >= 5:
            return None
        only = self._settlement_only_names()
        if day in only:
            return only[day]
        if day in self._holidays_for_year(day.year):
            return self.holiday_name(day)
        return None

    def _settlement_only_names(self):
        if self._custom_holidays is not None:
            return {}
        return {**self.SETTLEMENT_ONLY_HOLIDAYS_2026, **self.SETTLEMENT_ONLY_HOLIDAYS_2027}

    def add_holiday(self, d, name=None):
        """Add an operator-verified holiday for a supported year."""
        day = self._require_supported(d)
        self._extra_holidays.add(day)
        if isinstance(name, str) and name.strip():
            self._extra_holiday_names[day] = name.strip()

    def is_trading_day(self, d):
        """Return True if d is an NSE cash regular-session trading day.

        Raises :class:`CalendarUnsupportedYear` outside verified coverage.
        Callers processing historical market data before the verified coverage
        window may use :meth:`is_historical_trading_day` instead.
        """
        day = self._require_supported(d)
        if day.weekday() >= 5:
            return False
        return day not in self._holidays_for_year(day.year)

    def is_historical_trading_day(self, d):
        """Historical-data helper that fails closed only for future coverage.

        For dates before the earliest verified year this preserves the legacy
        weekday-only historical convention so data ingestion and backtests over
        older dates remain compatible. Verified years use exact holidays. Future
        years outside verified coverage still raise
        :class:`CalendarUnsupportedYear`.
        """
        day = self._coerce_date(d)
        if self._custom_holidays is None and day.year < min(self.SUPPORTED_YEARS):
            return day.weekday() < 5
        return self.is_trading_day(day)

    def is_daily_equity_session(self, d):
        """Cash-market EOD research includes the verified 2026 Muhurat session.

        This calendar is used by the bounded data pilot only. Regular-session
        trading and execution retain their existing calendar rules.
        """
        day = self._require_supported(d)
        return day == date(2026, 11, 8) or self.is_trading_day(day)

    def completed_equity_session(self, now):
        """Latest completed verified cash-market session at an aware instant."""
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Session instant must be timezone-aware")
        moment = now.astimezone(IST)
        day = self._require_supported(moment.date())
        # NSE publishes the final bhavcopy after the 16:15 modification cutoff.
        # NSE/CMTR/76941 also sets 16:15 for the 2026 special session.
        close = time(16, 15)
        if moment.time() >= close and self.is_daily_equity_session(day):
            return day
        day -= timedelta(days=1)
        while not self.is_daily_equity_session(day):
            day -= timedelta(days=1)
        return day

    def is_settlement_holiday(self, d):
        """Return True when clearing settlement does not occur on d.

        Weekends are settlement holidays. Dates listed as settlement-only
        closures return True while remaining regular trading days.
        """
        day = self._require_supported(d)
        if day.weekday() >= 5:
            return True
        return day in self.settlement_holidays(day.year)

    def is_settlement_day(self, d):
        """Return True when d is a scheduled weekday clearing settlement day."""
        return not self.is_settlement_holiday(d)

    def previous_trading_day(self, d):
        """Return the most recent trading day on or before d."""
        day = self._require_supported(d)
        while not self.is_trading_day(day):
            day = date.fromordinal(day.toordinal() - 1)
        return day

    def next_trading_day(self, d):
        """Return the next trading day after d."""
        day = self._require_supported(d)
        day = date.fromordinal(day.toordinal() + 1)
        while not self.is_trading_day(day):
            day = date.fromordinal(day.toordinal() + 1)
        return day

    def special_sessions(self, d):
        """Return special-session metadata for d as a tuple of copies.

        Regular-session open/closed status is not changed by a special session.
        Session timings are ``None`` when not present in the verified source.
        """
        day = self._require_supported(d)
        return tuple(dict(item) for item in self.SPECIAL_SESSIONS.get(day, ()))

    def session_bounds(self, d):
        """Return aware IST regular-session ``(open, close)`` datetimes."""
        day = self._require_supported(d)
        return (
            datetime.combine(day, SESSION_OPEN, IST),
            datetime.combine(day, SESSION_CLOSE, IST),
        )

    def is_regular_session_open(self, d, at=None):
        """Return True inside the regular 09:15-15:30 IST session on a trading day."""
        day = self._require_supported(d)
        if not self.is_trading_day(day):
            return False
        moment = at if at is not None else datetime.now(IST)
        if moment.tzinfo is None:
            raise ValueError("Session instant must be timezone-aware")
        local = moment.astimezone(IST)
        return local.date() == day and SESSION_OPEN <= local.time() < SESSION_CLOSE

    def source_for(self, year_or_date):
        """Return the verified trading-holiday source metadata for a year."""
        year = year_or_date.year if isinstance(year_or_date, (date, datetime)) else int(year_or_date)
        if year not in self.SUPPORTED_YEARS:
            raise CalendarUnsupportedYear(year, self.SUPPORTED_YEARS)
        return self.SOURCES[(year, "trading")]

    def settlement_source_for(self, year_or_date):
        """Return the settlement-holiday source metadata for a year."""
        year = year_or_date.year if isinstance(year_or_date, (date, datetime)) else int(year_or_date)
        if year not in self.SUPPORTED_YEARS:
            raise CalendarUnsupportedYear(year, self.SUPPORTED_YEARS)
        return self.SOURCES[(year, "settlement")]

    def metadata(self, year=None):
        """Return versioned calendar metadata for all years or one year."""
        years = self.SUPPORTED_YEARS if year is None else (
            int(year.year) if isinstance(year, (date, datetime)) else int(year),
        )
        for item in years:
            if item not in self.SUPPORTED_YEARS:
                raise CalendarUnsupportedYear(item, self.SUPPORTED_YEARS)
        entries = {}
        for item in years:
            trading = self.source_for(item)
            settlement = self.settlement_source_for(item)
            entries[str(item)] = {
                "trading_source": {
                    "reference": trading.reference,
                    "url": trading.url,
                    "additional_urls": list(trading.additional_urls),
                    "published_on": trading.published_on.isoformat(),
                    "verified_on": trading.verified_on.isoformat(),
                    "version": trading.version,
                    "notes": trading.notes,
                },
                "settlement_source": {
                    "reference": settlement.reference,
                    "url": settlement.url,
                    "additional_urls": list(settlement.additional_urls),
                    "published_on": settlement.published_on.isoformat(),
                    "verified_on": settlement.verified_on.isoformat(),
                    "version": settlement.version,
                    "notes": settlement.notes,
                },
                "trading_holidays": [
                    {"date": day.isoformat(), "name": self.holiday_name(day)}
                    for day in sorted(self.holidays(item))
                    if day.weekday() < 5
                ],
                "weekend_holidays": [
                    {"date": day.isoformat(), "name": self.holiday_name(day)}
                    for day in sorted(self.holidays(item))
                    if day.weekday() >= 5
                ],
                "settlement_only_holidays": [
                    {"date": day.isoformat(), "name": self.settlement_holiday_name(day)}
                    for day in sorted(self.settlement_holidays(item))
                    if day.weekday() < 5 and day not in self.holidays(item)
                ],
                "special_sessions": [
                    dict(session)
                    for day in sorted(self.SPECIAL_SESSIONS)
                    if day.year == item
                    for session in self.SPECIAL_SESSIONS[day]
                ],
            }
        return {
            "calendar_version": self.VERSION,
            "verified_on": self.VERIFIED_ON.isoformat(),
            "timezone": "Asia/Kolkata (IST, UTC+05:30)",
            "supported_years": list(self.SUPPORTED_YEARS),
            "regular_session": {
                "open": SESSION_OPEN.isoformat(),
                "close": SESSION_CLOSE.isoformat(),
                "timezone": "IST",
            },
            "years": entries,
        }


NSE_CALENDAR = NSECalendar()


def current_trading_date(now=None):
    """Return the current NSE trading date in IST.

    If the current IST date is a trading day, return it. Otherwise return the
    previous trading day. The caller must still confirm the session date against
    the reviewed policy before trading. Unsupported years fail closed.
    """
    if now is None:
        now = utc_now()
    elif callable(now):
        now = now()
    today = now.astimezone(IST).date()
    if NSE_CALENDAR.is_trading_day(today):
        return today
    return NSE_CALENDAR.previous_trading_day(today)


def ist_now():
    """Return the current time in India Standard Time."""
    return datetime.now(IST)
