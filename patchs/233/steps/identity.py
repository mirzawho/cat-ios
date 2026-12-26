"""Use upstream build variables and register only the configured URL scheme."""


def apply(edits, config, assets):
    scheme = config["app"]["url_scheme"]
    path = "Telegram/BUILD"
    # Only Share has an explicit App Group entitlement upstream.
    for target in ("NotificationContentExtension", "WidgetExtension", "IntentsExtension",
                   "BroadcastUploadExtension", "NotificationServiceExtension"):
        anchor = f'    name = "{target}"'
        if target == "NotificationServiceExtension":
            anchor += " + notificationServiceExtensionVersion"
        edits.replace(path, anchor + ",", anchor + ',\n    entitlements = ":ShareExtensionEntitlements.entitlements",')
    edits.section(path, "                <string>telegram</string>\n            </array>\n        </dict>\n        <dict>",
                  "official_apple_pay_merchants = [",
                  f'''                <string>{scheme}</string>
            </array>
        </dict>
    </array>
    """.format(
        telegram_bundle_id = telegram_bundle_id,
    )
)

''')
