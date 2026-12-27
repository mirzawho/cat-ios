"""Run explicitly on a macOS host with a working keychain session. No signing inputs."""

import secrets
import tempfile
from pathlib import Path

from cli.ci_signing import security
from cli.manifest import Error, require


def exercise(directory, fail):
    special = " ' \" \\ $;!#\t é "
    password = secrets.token_hex(16) + special
    keychain = str(directory / ("cat" + special + ".keychain-db"))
    original = security("list-keychains", "-d", "user")
    try:
        security("create-keychain", "-p", password, keychain)
        security("lock-keychain", keychain)
        security("unlock-keychain", "-p", password, keychain)
        # Apple's -w prints hex for an item containing any non-printable byte.
        for account, suffix in (("printable", special.split("\t")[0]), ("binary", special)):
            item = secrets.token_hex(16) + suffix
            args = ("-a", account, "-s", "cat-test")
            security("add-generic-password", *args, "-w", item, keychain)
            stored = security("find-generic-password", *args, "-w", keychain)
            expected = item.encode("utf-8").hex() if account == "binary" else item
            require(stored.removesuffix("\n") == expected, "Synthetic argument round trip failed")
        if fail:
            try:
                security("add-generic-password", *args, "-w", item, keychain)
            except Error:
                return
            raise Error("Expected duplicate item rejection")
    finally:
        if any(directory.iterdir()):
            security("delete-keychain", keychain)
        require(not any(directory.iterdir()), "Temporary keychain files remain")
        require(security("list-keychains", "-d", "user") == original, "User keychain search list changed")


def main():
    for fail in (False, True):
        with tempfile.TemporaryDirectory() as tmp:
            exercise(Path(tmp).resolve(), fail)
        print("Failure cleanup passed" if fail else "Argument round trip and cleanup passed")


if __name__ == "__main__":
    main()
