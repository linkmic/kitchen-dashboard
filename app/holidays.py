"""Norwegian public holidays (helligdager) and official flag days (offisielle flaggdager).

Worked out from the date alone, Easter included, so there is nothing to fetch. The flag days are the
official ones (Regjeringen); the Storting election day, also a flag day, is left out because its
date is set separately every four years.
"""
from datetime import date, timedelta


WEEKDAYS = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]


def easter(year: int) -> date:
    """Easter Sunday (Gregorian), the anonymous algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def days(year: int) -> dict[date, dict]:
    """date -> {"name", "holiday": public holiday (fri), "flag": official flag day}."""
    e = easter(year)
    out: dict[date, dict] = {}

    def add(d, name, holiday=False, flag=False):
        cur = out.get(d)
        if cur:  # e.g. 17. mai is both: keep one name, merge the kinds
            cur["holiday"] |= holiday
            cur["flag"] |= flag
        else:
            out[d] = {"name": name, "holiday": holiday, "flag": flag}

    # public holidays
    add(date(year, 1, 1), "Nyttårsdag", holiday=True, flag=True)
    add(e - timedelta(days=3), "Skjærtorsdag", holiday=True)
    add(e - timedelta(days=2), "Langfredag", holiday=True)
    add(e, "1. påskedag", holiday=True, flag=True)
    add(e + timedelta(days=1), "2. påskedag", holiday=True)
    add(date(year, 5, 1), "Arbeidernes dag", holiday=True, flag=True)
    add(date(year, 5, 17), "Grunnlovsdagen", holiday=True, flag=True)
    add(e + timedelta(days=39), "Kristi himmelfartsdag", holiday=True)
    add(e + timedelta(days=49), "1. pinsedag", holiday=True, flag=True)
    add(e + timedelta(days=50), "2. pinsedag", holiday=True)
    add(date(year, 12, 25), "1. juledag", holiday=True, flag=True)
    add(date(year, 12, 26), "2. juledag", holiday=True)
    # flag days that are ordinary working days
    add(date(year, 1, 21), "Prinsesse Ingrid Alexandras fødselsdag", flag=True)
    add(date(year, 2, 6), "Samefolkets dag", flag=True)
    add(date(year, 2, 21), "Kong Haralds fødselsdag", flag=True)
    add(date(year, 5, 8), "Frigjøringsdagen", flag=True)
    add(date(year, 6, 7), "Unionsoppløsningen", flag=True)
    add(date(year, 7, 4), "Dronning Sonjas fødselsdag", flag=True)
    add(date(year, 7, 20), "Kronprins Haakons fødselsdag", flag=True)
    add(date(year, 7, 29), "Olsokdagen", flag=True)
    add(date(year, 8, 19), "Kronprinsesse Mette-Marits fødselsdag", flag=True)
    # not holidays, but days everyone asks about
    add(date(year, 12, 24), "Julaften")
    add(date(year, 12, 31), "Nyttårsaften")
    return out


def today_and_next(today: date) -> dict:
    """What today is (if anything), and the next holiday or flag day in the coming six days
    (julaften and nyttårsaften only when they are at most two days away)."""
    cal = {**days(today.year), **days(today.year + 1)}
    now = cal.get(today)
    upcoming = None
    for n in range(1, 7):   # within the coming week (a weekday name is still unambiguous)
        d = today + timedelta(days=n)
        if d in cal and (cal[d]["holiday"] or cal[d]["flag"] or n <= 2):
            upcoming = {**cal[d], "date": d, "in_days": n, "weekday": WEEKDAYS[d.weekday()]}
            break
    return {"today": now, "next": upcoming}
