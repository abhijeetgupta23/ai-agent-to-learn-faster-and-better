"""Blank out fixed-shape personal data and secrets before text leaves the server.

Pure standard library plus Pydantic; no model calls. Only things with a fixed shape are
found here (brief §14); fuzzy things such as names are left for a Jev question.
The result holds the redacted text and a count per kind, never an original value.
"""

import ipaddress
import re

from pydantic import BaseModel, Field

_NOT_WORD = r"(?<![A-Za-z0-9_])"

_KEY_PATTERNS = [
    re.compile(_NOT_WORD + r"sk-ant-[A-Za-z0-9_-]{20,}"),
    re.compile(_NOT_WORD + r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(_NOT_WORD + r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(_NOT_WORD + r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(_NOT_WORD + r"(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"),
    re.compile(_NOT_WORD + r"xox[abeprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?<=Bearer )[A-Za-z0-9._~+/=-]{8,}"),
]
_EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# The whole separated digit run; cards_in() looks for a valid 13-19 digit card inside it.
_CARD = re.compile(r"(?<![\d])\d(?:[ -]?\d){12,}(?!\d)")
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\d)(?!\.\d)")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")
_HEX_LETTER_OR_FULL_GROUP = re.compile(r"[A-Fa-f]|[0-9]{4}")
_VERSION_BEFORE = re.compile(r"version\w*\s*[=:]\s*[\"']?$", re.I)
_PHONES = [
    re.compile(r"(?<![\w+])\+\d{1,3}[\s.-]?(?:\(?\d{1,5}\)?[\s.-]?){1,5}\d(?!\d)"),
    re.compile(r"(?<![\d.])(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)"),
    # North American domestic form; separators are required so plain 10-digit numbers in
    # code are left alone: 415-555-2671, (415) 555-2671, 415.555.2671.
    re.compile(r"(?<![\w.(-])(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![\w.-]*\d)"),
]


def _inside_subscript(text: str, pos: int) -> bool:
    """True if `pos` is inside an open `name[` / `x)[` / `y][` subscript on its line.

    That is where slices (items[::1000], items[a::b], m[1, ::abcd]) live. A bracketed URL
    host such as http://[fe80::abcd] has "/" before its "[", so it is not a subscript.
    """
    line_start = text.rfind("\n", 0, pos) + 1
    depth = 0
    for i in range(pos - 1, line_start - 1, -1):
        ch = text[i]
        if ch == "]":
            depth += 1
        elif ch == "[":
            if depth:
                depth -= 1
                continue
            prev = text[i - 1] if i > line_start else ""
            return bool(prev) and (prev.isalnum() or prev in "_])")
    return False


class Redaction(BaseModel):
    text: str
    counts: dict[str, int] = Field(default_factory=dict)


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def redact(text: str) -> Redaction:
    """Replace emails, phones, cards, keys and IPs with fixed placeholders."""
    counts: dict[str, int] = {}

    def bump(kind: str) -> None:
        counts[kind] = counts.get(kind, 0) + 1

    def sub(pattern: re.Pattern, kind: str, placeholder: str, keep=None) -> None:
        nonlocal text

        def repl(m: re.Match) -> str:
            if keep is not None and keep(m):
                return m.group(0)
            bump(kind)
            return placeholder

        text = pattern.sub(repl, text)

    for p in _KEY_PATTERNS:
        sub(p, "api_key", "[API_KEY]")
    sub(_EMAIL, "email", "[EMAIL]")

    def cards_in(run: str) -> str:
        # The run is greedy, so a card next to a CVV or another number fails Luhn as a
        # whole. Try each group start with 19 down to 13 digits ending on a group end:
        # at most 7 checks per start, so a long run stays linear.
        pos = [i for i, ch in enumerate(run) if ch.isdigit()]
        digits = "".join(run[i] for i in pos)
        starts = {k for k, i in enumerate(pos) if i == 0 or not run[i - 1].isdigit()}
        ends = {k for k, i in enumerate(pos) if i == len(run) - 1 or not run[i + 1].isdigit()}
        out, last, k = [], 0, 0
        while k < len(pos):
            hit = None
            if k in starts:
                for n in range(19, 12, -1):
                    e = k + n - 1
                    if e in ends and _luhn(digits[k:e + 1]):
                        hit = e
                        break
            if hit is None:
                k += 1
                continue
            bump("card")
            out.append(run[last:pos[k]] + "[CARD]")
            last = pos[hit] + 1
            k = hit + 1
        return "".join(out) + run[last:]

    text = _CARD.sub(lambda m: cards_in(m.group(0)), text)

    def keep_v4(m: re.Match) -> bool:
        parts = m.group(0).split(".")
        if any(int(x) > 255 for x in parts):
            return True
        # Leading zeros (192.168.001.1) are not valid for ipaddress but still read as an
        # address, so they are blanked rather than allowed to raise.
        octets = [int(x) for x in parts]
        if octets[0] == 127 or octets == [0, 0, 0, 0]:
            return True
        return bool(_VERSION_BEFORE.search(m.string[max(0, m.start() - 24):m.start()]))

    sub(_IPV4, "ip", "[IP]", keep_v4)

    def keep_v6(m: re.Match) -> bool:
        # Two colons alone also match code such as a[1::2]; only treat it as an address
        # when a group has a hex letter or four digits (fe80::abcd, ::1234).
        if m.group(0).count(":") < 3:
            if not _HEX_LETTER_OR_FULL_GROUP.search(m.group(0)):
                return True
            if _inside_subscript(m.string, m.start()):
                return True
        try:
            ip = ipaddress.IPv6Address(m.group(0))
        except ValueError:
            return True
        return ip.is_loopback or ip.is_unspecified

    sub(_IPV6, "ip", "[IP]", keep_v6)
    def too_short(m: re.Match) -> bool:
        # A real number with a country code has at least 8 digits; "+123" in code is not one.
        return len(re.sub(r"\D", "", m.group(0))) < 8

    for p in _PHONES:
        sub(p, "phone", "[PHONE]", too_short)
    return Redaction(text=text, counts=counts)
