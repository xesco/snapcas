"""Redirect the FC9Ah cassette trampoline to T0 while preserving live A8h."""
import re

from .finding import Finding

T0_STUB = "stub's selection of the ROM in page 0"
T0_STUB_CODE = re.compile(rb"\x11\xE1\x00\xD5\x11\xD9\xCD\xD5\x11\xED\x69\xD5\xE5\xD9\x0E\xA8\xED\x60(\xA4\x6F)")

# The workspace-save loop leaves B=0 and HL in page FCh. With that prefix,
# LD C,E1h / PUSH BC and LD D,CDh / PUSH DE save a byte each. This makes
# room for OR n between AND H and LD L,A, preserving the live upper six A8h
# bits and adding DOS's mapper in page 0. The emitted trampoline is unchanged.
PREFIX = bytes.fromhex("21 A6 FC 06 0C 2B 56 2B 5E D5 10 F9 7C 60 68 39 31 A4 FC 11 61 C9 D5")
BUILDER = bytes.fromhex("11 D9 ED D5 11 E1 00 D5 11 D9 CD D5 11 ED 69 D5 E5 D9 0E A8 ED 60 A4 6F")
LIVE = bytes.fromhex("11 D9 ED D5 0E E1 C5 16 CD D5 11 ED 69 D5 E5 D9 0E A8 ED 60 A4 F6 00 6F")


def find(data, context):
    """The stubs in data, in the mode without a part in page 3: patched in a
    RAM page, where the restorer fills in the value, and otherwise only
    listed."""
    if not context.tape or context.entry_page is not None:
        return []
    findings = []
    for match in T0_STUB_CODE.finditer(data):
        at = match.start() - 4
        prefix = at - len(PREFIX)
        if context.ram and prefix >= 0 and data[prefix:match.end()] == PREFIX + BUILDER:
            findings.append(Finding(T0_STUB, at, BUILDER, LIVE, place=len(LIVE) - 2))
        else:
            findings.append(Finding(T0_STUB, match.start(1), match.group(1), None))
    return findings


def tcl(*sides):
    """Nothing: the capture runs without T0, so the stub reaches the ROM as
    it must."""
    return ""
