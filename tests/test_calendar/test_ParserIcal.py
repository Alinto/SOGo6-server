"""Unit tests for ParserIcal - the iCalendar texts received. The rules refused are only parsed, never computed."""

import logging
from datetime import timedelta

import pytest

from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from app.module.calendar.serializer.EnvelopeIcal import EnvelopeIcal
from app.module.calendar.serializer.ParserIcal import ParserIcal
from app.utils import errors as err
from app.utils.exceptions import RequestException

NAME = "My Zone"
LAST_SUNDAY = "FREQ=YEARLY;BYDAY=-1SU;BYMONTH="


def _component(name, content):
    return f"BEGIN:{name}\r\n{content}END:{name}\r\n"


def _rules(october=LAST_SUNDAY + "10", march=LAST_SUNDAY + "3", year="2000", winter="+0100", summer="+0200"):
    standard = f"DTSTART:{year}1029T030000\r\nRRULE:{october}\r\nTZOFFSETFROM:{summer}\r\nTZOFFSETTO:{winter}\r\n"
    daylight = f"DTSTART:{year}0326T020000\r\nRRULE:{march}\r\nTZOFFSETFROM:{winter}\r\nTZOFFSETTO:{summer}\r\n"
    return _component("STANDARD", standard) + _component("DAYLIGHT", daylight)


def _zone(rules, name=NAME):
    return _component("VTIMEZONE", f"TZID:{name}\r\n{rules}")


def _event(name=NAME, day="20260701"):
    return _component("VEVENT", f"UID:1\r\nDTSTART;TZID={name}:{day}T080000\r\n")


def _offset(text):
    return ParserIcal.parse(text).walk("VEVENT")[0]["DTSTART"].dt.utcoffset()


def _refused(content):
    with pytest.raises(ValueError):
        ParserIcal.parse(_component("VCALENDAR", content))


# ========== Tests for the time zones accepted ==========


@pytest.mark.parametrize(
    "rules",
    [
        _rules(),
        _rules(LAST_SUNDAY + "10;INTERVAL=1", LAST_SUNDAY + "3;INTERVAL=1", year="1601"),  # Outlook, Exchange
        _rules(LAST_SUNDAY + "10;BYMINUTE=0;BYHOUR=2", LAST_SUNDAY + "3;BYMINUTE=0;BYHOUR=2"),  # Lotus
        _rules(LAST_SUNDAY + "10;UNTIL=20371025T010000Z", LAST_SUNDAY + "3;WKST=MO"),
        _rules("FREQ=YEARLY;BYMONTH=10;BYDAY=SU;BYMONTHDAY=25,26,27,28,29,30,31", "freq=yearly"),
        _rules("FREQ=YEARLY;BYMONTH=10;BYMONTHDAY=-1", "FREQ=YEARLY;BYMONTH=3;BYDAY=5SU"),
    ],
)
def test_rules_of_the_software(rules):
    assert _offset(_component("VCALENDAR", _zone(rules) + _event())) == timedelta(hours=2)
    assert _offset(_component("VCALENDAR", _zone(rules) + _event(day="20261215"))) == timedelta(hours=1)


def test_rule_on_leap_day():
    zone = _zone(_rules(march="FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29"))
    assert _offset(_component("VCALENDAR", zone + _event(day="20280701"))) == timedelta(hours=2)


def test_rules_without_recurrence():
    years = "".join(_rules(year=str(year)) for year in range(1940, 2000)).split("\r\n")
    history = "\r\n".join(line for line in years if not line.startswith("RRULE"))
    assert _offset(_component("VCALENDAR", _zone(history + _rules()) + _event())) == timedelta(hours=2)


def test_zone_after_the_event():
    assert _offset(_component("VCALENDAR", _event() + _zone(_rules()))) == timedelta(hours=2)


def test_blank_line_and_folded_name():
    zone = _zone(_rules()).replace("TZID", "\r\n\r\nTZ\r\n ID", 1)
    assert _offset(_component("VCALENDAR", zone + _event())) == timedelta(hours=2)


def test_names_in_lower_case_or_with_spaces():
    zone = _zone(_rules())
    for name in ("BEGIN:VTIMEZONE", "END:VTIMEZONE", "BEGIN:STANDARD", "END:STANDARD", "TZID", "RRULE"):
        zone = zone.replace(name, name.lower())
    assert _offset(_component("VCALENDAR", zone + _event())) == timedelta(hours=2)
    zone = _zone(_rules()).replace("BEGIN:VTIMEZONE", "B EGIN :VTIMEZONE").replace("TZID:", "TZID :")
    assert _offset(_component("VCALENDAR", zone + _event())) == timedelta(hours=2)


@pytest.mark.parametrize("name", ["Europe/Paris", "/Europe/Paris"])
def test_rules_of_known_name_not_read(name):
    zone = _zone(_rules("FREQ=SECONDLY", "FREQ=SECONDLY"), name)
    assert _offset(_component("VCALENDAR", zone + _event(name))) == timedelta(hours=2)


# ========== Tests for the time zones refused ==========


@pytest.mark.parametrize(
    "rule",
    [
        "FREQ=SECONDLY",
        "FREQ=DAILY",
        "BYMONTH=10",
        "FREQ=YEARLY;INTERVAL=0",
        "FREQ=YEARLY;BYMONTH=1,2;BYDAY=1SU",
        "FREQ=YEARLY;BYDAY=1SU",
        "FREQ=YEARLY;BYMONTHDAY=1",
        "FREQ=YEARLY;BYMONTH=10;BYDAY=1SU,1MO",
        "FREQ=YEARLY;BYMONTH=10;BYMONTHDAY=1,2",
        "FREQ=YEARLY;BYMONTH=10;BYDAY=SU;BYMONTHDAY=1,2,3,4,5,6,7,8",
        "FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU;BYHOUR=1,2",
        "FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU;BYMINUTE=1,2",
        "FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU;BYSECOND=1,2",
        "FREQ=YEARLY;BYMONTH=10",
        "FREQ=YEARLY;BYMONTH=10;BYDAY=SU",
        "FREQ=YEARLY;BYMONTH=10;BYDAY=1SU;BYMONTHDAY=7",
        "FREQ=YEARLY;BYMONTH=10;BYDAY=-6SU",
        "FREQ=YEARLY;BYMONTH=0;BYDAY=1SU",
        "FREQ=YEARLY;BYMONTH=13;BYDAY=1SU",
        "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30",
        "FREQ=YEARLY;BYMONTH=2;BYDAY=SU;BYMONTHDAY=29,30",
        "FREQ=YEARLY;BYMONTH=10;BYMONTHDAY=0",
        "FREQ=YEARLY;BYMONTH=10;BYDAY=SU;BYMONTHDAY=0,1",
        "FREQ=YEARLY;BYYEARDAY=1",
        "FREQ=YEARLY;BYWEEKNO=1",
    ],
)
def test_rule_refused(rule):
    _refused(_zone(_rules(october=rule)))


@pytest.mark.parametrize(
    "rules",
    [
        _rules().replace("RRULE", "EXRULE", 1),
        _rules().replace("RRULE:", "RRULE:FREQ=SECONDLY\r\nrrule;X=1:", 1),
        _rules(year="1600"),
        _rules() * 7,
        _rules()
        + _component("STANDARD", "DTSTART:19700101T000000\r\nTZOFFSETFROM:+0200\r\nTZOFFSETTO:+0100\r\n") * 200,
        _rules().replace("RRULE", "RDATE:" + ",".join(["20200101T000000"] * 501) + "\r\nRRULE", 1),
        _rules().replace("RRULE", "EXDATE:20200101T000000\r\n" * 501 + "RRULE", 1),
        *(
            _rules().replace("RRULE", f'COMMENT;X="a:{char}RRULE:FREQ=SECONDLY{char}COMMENT:b":c\r\nRRULE', 1)
            for char in "\x0b\x1c\x85\u2028"
        ),
        *(_rules().replace("RRULE", f"TZNAME:x{char}RRULE:FREQ=SECONDLY\r\nRRULE", 1) for char in "\x0b\x1c\x85\u2028"),
    ],
)
def test_zone_refused(rules):
    _refused(_zone(rules))


def test_zone_too_long():
    comment = "COMMENT:" + "x" * 90 + "\r\n"
    assert _offset(_component("VCALENDAR", _zone(_rules() + comment * 900, "Europe/Paris") + _event("Europe/Paris")))
    _refused(_zone(_rules() + comment * 1100))
    _refused(_zone(_rules() + "COMMENT:" + "x" * 100_000 + "\r\n"))


def test_length_of_each_zone():
    long = "COMMENT:" + "x" * 60_000 + "\r\n"
    content = _zone(long + _rules(), "Europe/Paris") + _zone(long + _rules(), "UTC") + _event("Europe/Paris")
    assert _offset(_component("VCALENDAR", content)) == timedelta(hours=2)


def test_number_of_zones():
    zones = [_zone(_rules(), f"Zone {number}") for number in range(101)]
    assert _offset(_component("VCALENDAR", "".join(zones[:100]) + _event("Zone 1"))) == timedelta(hours=2)
    fixed = _component("STANDARD", "DTSTART:19700101T000000\r\nTZOFFSETFROM:+0200\r\nTZOFFSETTO:+0100\r\n")
    _refused("".join(_zone(fixed, f"Zone {number}") for number in range(101)))
    known = _zone(_rules(), "Europe/Paris")
    assert _offset(_component("VCALENDAR", known * 101 + _zone(_rules()) + _event())) == timedelta(hours=2)


def test_number_of_rules():
    zones = [_zone(_rules() * 5, f"Zone {number}") for number in range(21)]
    assert _offset(_component("VCALENDAR", "".join(zones[:20]) + _event("Zone 1"))) == timedelta(hours=2)
    _refused("".join(zones))


def _dates(number, name=NAME):
    values = ",".join(["20260701T080000"] * 1000)
    return _component("VEVENT", "UID:2\r\n" + f"EXDATE;TZID={name}:{values}\r\n" * (number // 1000))


@pytest.mark.filterwarnings("ignore:Timezone")
@pytest.mark.parametrize("name", [NAME, '"My Zone"', "/x/My Zone", "Other"])
def test_number_of_dates_to_compute(name):
    _refused(_zone(_rules()) + _dates(20_000, name) + _event())
    _refused(_zone(_rules()) + _dates(20_000, name).replace("TZID", "tzid") + _event())
    assert _offset(_component("VCALENDAR", _zone(_rules()) + _event() + _dates(19_000, name))) == timedelta(hours=2)


@pytest.mark.parametrize(
    "line",
    [
        "DTEND;TZID=My Zone:22010101T000000",
        "RDATE;TZID=Other:20260101T000000,99981231T000000",
        "RDATE;VALUE=PERIOD;TZID=My Zone:20260101T000000/22010101T000000",
    ],
)
def test_year_of_dates_to_compute(line):
    _refused(_zone(_rules()) + _event().replace("UID:1", "UID:1\r\n" + line))


def test_year_of_dates_not_computed():
    lines = "DTEND;TZID=My Zone:22001231T000000\r\nRDATE;TZID=Europe/Paris:99981231T000000\r\nEXDATE:99981231T000000Z"
    lines += "\r\nRDATE;VALUE=PERIOD;TZID=My Zone:20260702T080000/PT1H,20260703T080000/20260703T090000"
    content = _zone(_rules()) + _event().replace("UID:1", "UID:1\r\n" + lines)
    assert _offset(_component("VCALENDAR", content)) == timedelta(hours=2)


def test_number_of_dates_not_computed():
    content = _dates(21_000, "Europe/Paris") + _dates(21_000, "/Europe/Paris")
    content += _component("VEVENT", "DESCRIPTION:TZID" + "," * 21_000 + "\r\n")
    assert _offset(_component("VCALENDAR", _zone(_rules()) + _event() + content)) == timedelta(hours=2)
    assert _offset(_component("VCALENDAR", _event("Europe/Paris") + _dates(21_000))) == timedelta(hours=2)


def test_malformed_date_of_an_event_skipped():
    event = _event().replace("UID:1", "UID:1\r\nRDATE;TZID")
    assert _offset(_component("VCALENDAR", _zone(_rules()) + event)) == timedelta(hours=2)


def test_zone_refused_wherever_it_is():
    hostile = _zone(_rules("FREQ=SECONDLY"))
    _refused(_component("VEVENT", "UID:1\r\n" + hostile))
    _refused(_zone(_rules()) + hostile)
    _refused(_zone(_rules(), "Other").replace("END:VTIMEZONE", hostile + "END:VTIMEZONE"))
    _refused(_zone(_rules(), "Europe/Paris").replace("END:VTIMEZONE", _zone("", "UTC") + "END:VTIMEZONE"))
    _refused(hostile.replace("BEGIN:VTIMEZONE", "begin;X=1:vtimezone"))
    _refused(hostile.replace("BEGIN:VTIMEZONE", "\x1e B E\tGIN :VTIMEZONE"))
    _refused(hostile.replace("RRULE:", "\x1e R R\tULE :"))


@pytest.mark.parametrize("name", ["posixrules", "posix/Europe/Paris", "europe/paris", "Europe/Paris\r\nTZID:Other"])
def test_rules_of_unknown_name_read(name):
    _refused(_zone(_rules("FREQ=SECONDLY"), name))


def test_zone_with_several_names():
    _refused(_zone(_rules(), f"{NAME}\r\nTZID:Other"))


def test_zone_not_closed():
    _refused(_zone(_rules()).replace("END:VTIMEZONE\r\n", ""))
    _refused(_zone(_rules()).replace("END:STANDARD", "END:DAYLIGHT", 1))
    with pytest.raises(ValueError):
        ParserIcal.parse("BEGIN:VCALENDAR\r\nBEGIN:VTIMEZONE\r\nTZID:x\r\n")


# ========== Tests for the texts ==========


def test_zone_not_kept_for_next_text():
    other = _component("VCALENDAR", _zone(_rules(winter="+1000", summer="+1100")) + _event())
    assert _offset(other) == timedelta(hours=11)
    assert _offset(_component("VCALENDAR", _zone(_rules()) + _event())) == timedelta(hours=2)
    assert _offset(_component("VCALENDAR", _event())) is None


def test_zone_not_kept_after_malformed_text():
    _refused(_zone(_rules(winter="+1000", summer="+1100")) + "BEGIN:VEVENT\r\n")
    assert _offset(_component("VCALENDAR", _event())) is None


def test_malformed_line_of_an_event_skipped():
    event = _event("Europe/Paris").replace("UID:1", "UID:1\r\nBEGINNING tomorrow\r\nbegin the meeting; at: 8")
    assert _offset(_component("VCALENDAR", event)) == timedelta(hours=2)


def test_zone_not_recognized(monkeypatch):
    text = _component("VCALENDAR", _zone(_rules()) + _event())
    monkeypatch.setattr(ParserIcal, "_timezones", staticmethod(lambda lines: []))
    with pytest.raises(ValueError):
        ParserIcal.parse(text)


def test_path_of_a_file_not_read(tmp_path):
    path = tmp_path / "calendar.ics"
    path.write_text(_component("VCALENDAR", _event()))
    with pytest.raises(ValueError):
        ParserIcal.parse(str(path))


def test_refused_by_the_deserializers():
    text = _component("VCALENDAR", _zone(_rules("FREQ=SECONDLY")) + _event())
    with pytest.raises(RequestException) as ex:
        CalEventsDeserializerIcal(CalEventDeserializerIcal()).deserialize(text)
    assert ex.value.error is err.ERROR_CALENDAR_ICS_PARSE_FAILED


def test_refusal_logged_by_read_method(caplog):
    text = _component("VCALENDAR", "METHOD:REQUEST\r\n" + _zone(_rules("FREQ=SECONDLY")) + _event())
    with caplog.at_level(logging.WARNING):
        assert EnvelopeIcal.read_method(text) is None
        assert "Rule of a time zone not supported" in caplog.text
        caplog.clear()
        assert EnvelopeIcal.read_method("x" * 5000) is None
        assert 0 < len(caplog.text) < 400


# ========== Tests for the characters of a text ==========


@pytest.mark.parametrize("char", ["\x00", "\x01", "\x0b", "\x1f", "\x7f"])
def test_control_character_refused(char):
    # Forbidden by RFC 5545 section 3.1, a NUL cannot even be stored
    _refused(_component("VEVENT", f"UID:1\r\nSUMMARY:a{char}b\r\n"))


def test_tab_and_line_breaks_accepted():
    text = _component("VCALENDAR", _component("VEVENT", "UID:1\r\nSUMMARY:a\tb\r\n")).replace("\r\n", "\n", 2)
    assert str(ParserIcal.parse(text).walk("VEVENT")[0]["SUMMARY"]) == "a\tb"
