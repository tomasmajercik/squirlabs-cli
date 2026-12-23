"""Text hygiene: the server rejects control characters (other than \\n \\r \\t), so text that goes
to it is cleaned first: ANSI escape sequences are removed, other control characters dropped."""

import re

_ANSI = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC ... BEL / ST
    r"|\x1b[PX^_][^\x1b]*\x1b\\"  # DCS / SOS / PM / APC ... ST
    r"|\x1b\[[0-?]*[ -/]*[@-~]"  # CSI
    r"|\x1b[@-Z\\-_]"  # two-byte escapes
    r"|\x9b[0-?]*[ -/]*[@-~]"  # 8-bit CSI
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def clean(text: str) -> str:
    """`text` without ANSI escape sequences and control characters; \\n \\r \\t stay."""
    return _CONTROL.sub("", _ANSI.sub("", text))
