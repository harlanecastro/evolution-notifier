"""Intervalo de horário em que um dono aceita receber avisos (com fuso horário).

Sem início e fim definidos, o dono recebe a qualquer hora. Intervalos que passam da meia-noite
(ex.: 22:00–07:00) funcionam. Fora do intervalo, o aviso é descartado (fica só no log).
"""
import re
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo, available_timezones
except ImportError:  # pragma: no cover
    ZoneInfo = None
    available_timezones = lambda: set()  # noqa: E731

TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
OFFSET_RE = re.compile(r"^UTC([+-])(\d{2}):(\d{2})$")
PREFERRED_DEFAULT = "America/Sao_Paulo"
FALLBACK_DEFAULT = "UTC-03:00"


def _offset_choices() -> list:
    out = []
    for minutes in range(-12 * 60, 14 * 60 + 1, 30):
        sign = "+" if minutes >= 0 else "-"
        h, m = divmod(abs(minutes), 60)
        out.append(f"UTC{sign}{h:02d}:{m:02d}")
    return out


def _iana_available() -> list:
    """Fusos IANA que realmente carregam (no Windows dependem do pacote tzdata)."""
    if ZoneInfo is None:
        return []
    try:
        names = sorted(n for n in available_timezones() if "/" in n and not n.startswith(("Etc/", "SystemV/", "posix/", "right/")))
        if names:
            ZoneInfo(names[0])
        return names
    except Exception:
        return []


def timezone_choices() -> list:
    names = _iana_available()
    return names if names else _offset_choices()


def default_timezone() -> str:
    names = _iana_available()
    return PREFERRED_DEFAULT if PREFERRED_DEFAULT in names else FALLBACK_DEFAULT


def tzinfo_for(name: str):
    match = OFFSET_RE.match(str(name or ""))
    if match:
        sign, h, m = match.groups()
        delta = timedelta(hours=int(h), minutes=int(m))
        return timezone(delta if sign == "+" else -delta)
    if ZoneInfo is not None and name:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return tzinfo_for(FALLBACK_DEFAULT) if name != FALLBACK_DEFAULT else timezone(timedelta(hours=-3))


def parse_time(value: str):
    value = str(value or "").strip()
    if not value:
        return None
    match = TIME_RE.match(value)
    if not match:
        raise ValueError(f"Horário inválido: '{value}'. Use HH:MM, ex.: 08:00.")
    return int(match.group(1)) * 60 + int(match.group(2))


def normalize_window(window: dict | None) -> dict:
    window = dict(window or {})
    start, end = str(window.get("start") or "").strip(), str(window.get("end") or "").strip()
    if bool(start) != bool(end):
        raise ValueError("Preencha o início e o fim do intervalo, ou deixe os dois vazios.")
    for value in (start, end):
        parse_time(value)
    if start and start == end:
        raise ValueError("O início e o fim do intervalo não podem ser iguais.")
    tz = str(window.get("timezone") or "").strip() or default_timezone()
    return {"start": start, "end": end, "timezone": tz}


def is_open(window: dict | None, now: datetime | None = None) -> bool:
    """True se o dono aceita avisos agora."""
    window = window or {}
    start, end = parse_time(window.get("start")), parse_time(window.get("end"))
    if start is None or end is None:
        return True
    local = (now or datetime.now(timezone.utc)).astimezone(tzinfo_for(window.get("timezone")))
    minute = local.hour * 60 + local.minute
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end  # passa da meia-noite


def describe(window: dict | None) -> str:
    window = window or {}
    if not window.get("start"):
        return "a qualquer hora"
    return f"das {window['start']} às {window['end']} ({window.get('timezone') or default_timezone()})"
