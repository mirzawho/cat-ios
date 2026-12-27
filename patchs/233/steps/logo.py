"""Replace the active Icon Composer layers and remove alternate icon registration."""

import json
import subprocess

from cli.config import child_env
from cli.manifest import require


def apply(edits, config, assets):
    logo = assets["logo_file"]
    info = subprocess.run(["sips", "-g", "format", "-g", "pixelWidth", "-g", "pixelHeight",
                           "-g", "hasAlpha", str(logo)], capture_output=True, text=True, env=child_env())
    require(info.returncode == 0 and all(x in info.stdout for x in
            ("format: png", "pixelWidth: 1024", "pixelHeight: 1024", "hasAlpha: no")),
            "Expected an opaque 1024 x 1024 PNG")
    path = "Telegram/Telegram-iOS/Telegram.icon/"
    icon = json.loads(edits.read(path + "icon.json"))
    group, = icon["groups"]
    require([layer["image-name"] for layer in group["layers"]] == ["Plane.svg", "Oval.svg"],
            "Icon Composer layers changed")
    group["layers"] = [{"image-name": "Cat.png", "name": "Cat", "glass": False, "blend-mode": "normal"}]
    edits.write(path + "Assets/Cat.png", logo.read_bytes(), new=True)
    edits.write(path + "icon.json", (json.dumps(icon, indent=2) + "\n").encode())
    edits.replace("Telegram/BUILD", '''    alternate_icons = [
        ":{}".format(name) for name in alternate_icon_folders
    ],''', "    alternate_icons = [],")
    edits.replace("Telegram/BUILD", "                <string>BlueIcon@3x.png</string>\n", "")
