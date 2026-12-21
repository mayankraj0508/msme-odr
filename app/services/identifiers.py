"""Offline structural checks only. No network or government registry access."""

import re

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# Ordinary state/UT codes (including historical 25 and 28) and Other Territory.
GST_STATES = {f"{i:02}" for i in range(1, 39)} | {"97"}
UDYAM_STATES = {
    "AN",
    "AP",
    "AR",
    "AS",
    "BR",
    "CH",
    "CG",
    "CT",
    "DD",
    "DN",
    "DH",
    "DL",
    "GA",
    "GJ",
    "HR",
    "HP",
    "JK",
    "JH",
    "KA",
    "KL",
    "LA",
    "LD",
    "MP",
    "MH",
    "MN",
    "ML",
    "MZ",
    "NL",
    "OD",
    "OR",
    "PY",
    "PB",
    "RJ",
    "SK",
    "TN",
    "TS",
    "TG",
    "TR",
    "UK",
    "UT",
    "UP",
    "WB",
}
GST_PATTERN = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]")


def gstin_status(value: str | None) -> str:
    if not value:
        return "missing"
    if not GST_PATTERN.fullmatch(value):
        return "invalid_format"
    if value[:2] not in GST_STATES:
        return "invalid_state"
    total = 0
    for i, char in enumerate(value[:-1]):
        product = ALPHABET.index(char) * (1 + i % 2)
        total += sum(divmod(product, 36))
    return "checksum_pass" if ALPHABET[-total % 36] == value[-1] else "invalid_checksum"


def udyam_status(value: str | None) -> str:
    if not value:
        return "missing"
    if not re.fullmatch(r"UDYAM-[A-Z]{2}-[0-9]{2}-[0-9]{7}", value):
        return "invalid_format"
    return "format_pass" if value[6:8] in UDYAM_STATES else "invalid_state"
