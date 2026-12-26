"""Change display and bundle names without renaming targets or modules."""

import re

from cli.manifest import require


def apply(edits, config, assets):
    name = config["app"]["name"]
    path = "Telegram/BUILD"
    for field, count in (("CFBundleDisplayName", 2), ("CFBundleName", 7)):
        anchor = f"    <key>{field}</key>\n    <string>Telegram</string>"
        edits.replace(path, anchor, anchor.replace(">Telegram<", f">{name}<"), count)
    resources = sorted(edits.root.glob("Telegram/Telegram-iOS/*.lproj/InfoPlist.strings"))
    require(resources, "Missing localized InfoPlist resources")
    for resource in resources:
        path = resource.relative_to(edits.root).as_posix()
        text = edits.read(path)
        updated = re.sub(r'(?m)^"CFBundle(Display)?Name"\s*=\s*"[^"\n]*";',
                         lambda match: match[0].split("=")[0] + f'= "{name}";', text)
        require(all(name in line for line in updated.splitlines() if "CFBundle" in line),
                f"{path}: unexpected localized name override")
        updated = re.sub(r'(?m)^("(?:NSContacts|NSLocation\w+|NSFaceID)UsageDescription"\s*=\s*"[^"\n]*)(?:Telegram|تيليجرام|텔레그램)',
                         lambda match: match[1] + name, updated)
        if updated != text:
            edits.write(path, updated.encode())
