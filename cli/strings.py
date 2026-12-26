"""Validate the quoted .strings format consumed by Telegram's GenerateStrings.py."""

import re

from .manifest import Error, require

ENGLISH = "Telegram/Telegram-iOS/en.lproj/Localizable.strings"
ONBOARDING = {"Tour.StartButton", "Common.OK", "Login.PhoneTitle", "Login.PhonePlaceholder",
              "Login.PhoneAndCountryHelp", "Login.SelectCountry", "Login.Continue",
              "Login.PhoneNumberConfirmation", "Login.CodeSentSms"}
ONBOARDING.update(f"Tour.{part}{i}" for i in range(1, 7) for part in ("Title", "Text"))
TOKEN = re.compile(r'\s+|//[^\n]*|/\*[\s\S]*?\*/|("(?:[^"\\]|\\[nrt"\\%\' ]|\\U[0-9a-fA-F]{4})*")\s*=\s*("(?:[^"\\]|\\[nrt"\\%\' ]|\\U[0-9a-fA-F]{4})*")\s*;')
ARG = re.compile(r"%%|%(?:(\d+)\$)?([@d])|%(?:\d+\$)?[a-zA-Z]|%\d+\$")


def parse(path, upstream=False):
    text = path.read_text(encoding="utf-8-sig")
    pos = 0
    result = {}
    while pos < len(text):
        match = TOKEN.match(text, pos)
        if not match:
            raise Error(f"{path.name}: invalid syntax at line {text.count(chr(10), 0, pos) + 1}")
        pos = match.end()
        if match[1] is None:
            continue
        key, value = match[1][1:-1], match[2][1:-1]
        # The pinned English catalog repeats push keys. Foundation uses the last entry.
        require(key and (upstream or key not in result), f"{path.name}: duplicate or empty key {key}")
        result[key] = value
    return result


def arguments(value):
    found = []
    positional = set()
    for arg in ARG.finditer(value):
        if arg[0] == "%%":
            continue
        if arg[2] is None:
            return None
        positional.add(bool(arg[1]))
        found.append((int(arg[1] or len(found) + 1), arg[2]))
    if len(positional) > 1 or any(i < 1 for i, _ in found):
        return None
    return sorted(found)


def compare(english, persian, previous=None):
    expected, actual = set(english), set(persian)
    plural = re.compile(r"(.+)_(0|1|2|3_10|many|any)$")
    families = {m[1] for key in expected if (m := plural.fullmatch(key))}
    report = {
        "missing": sorted(expected - actual),
        "obsolete": sorted(actual - expected),
        "onboarding": sorted(k for k in ONBOARDING if not persian.get(k, "").strip()),
        "empty": sorted(k for k in actual if not persian[k].strip() and english.get(k, "").strip()),
        "placeholders": sorted(k for k in actual & expected if
                               arguments(persian[k]) is None or arguments(persian[k]) != arguments(english[k])),
        "plural_forms": sorted(f"{key}_{form}" for key in families for form in ("1", "any")
                               if f"{key}_{form}" not in actual and f"{key}_{form}" in expected),
    }
    if previous is not None:
        report["added_since_previous"] = sorted(expected - previous.keys())
        report["removed_since_previous"] = sorted(previous.keys() - expected)
        report["changed_since_previous"] = sorted(k for k in expected & previous.keys()
                                                 if english[k] != previous[k])
    return report


def validate(english, persian):
    report = compare(parse(english, upstream=True), parse(persian))
    errors = [f"{k} ({len(v)}): {', '.join(v[:3])}" for k, v in report.items() if v]
    require(not errors, "Catalog validation failed: " + "; ".join(errors))
