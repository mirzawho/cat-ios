"""Bundle fa, use it on first launch and keep it authoritative during synchronization."""

from cli.manifest import require
from cli.strings import ENGLISH, parse, validate

CORE = "submodules/TelegramCore/Sources/"
AUTH = "submodules/AuthorizationUI/Sources/"


def apply(edits, config, assets):
    catalog = assets["strings_file"]
    validate(edits.root / ENGLISH, catalog)
    require(parse(catalog)["Tour.Title1"] == config["app"]["name"], "Tour.Title1 must use the Cat name")
    edits.write("Telegram/Telegram-iOS/fa.lproj/Localizable.strings", catalog.read_bytes(), new=True)
    edits.replace("Telegram/BUILD", '    "fa",\n', "")
    edits.replace("Telegram/BUILD", '        "Telegram-iOS/en.lproj/Localizable.strings",\n    ] + [',
                  '        "Telegram-iOS/en.lproj/Localizable.strings",\n        "Telegram-iOS/fa.lproj/Localizable.strings",\n    ] + [')
    defaults = "submodules/TelegramPresentationData/Sources/DefaultPresentationStrings.swift"
    edits.replace(defaults, 'languageCode: "en", localizedName: "English"',
                  'languageCode: "fa", localizedName: "فارسی"')
    edits.replace(defaults, 'forLocalization: "en"', 'forLocalization: "fa"')
    edits.replace(CORE + "Network/Network.swift", 'withUpdatedLangPackCode(languageCode ?? "en")',
                  'withUpdatedLangPackCode(languageCode ?? "fa")')
    intro = "submodules/RMIntro/Sources/platform/ios/RMIntroViewController.m"
    edits.replace(intro, 'pathForResource:@"en" ofType:@"lproj"', 'pathForResource:@"fa" ofType:@"lproj"')
    splash = AUTH + "AuthorizationSequenceSplashController.swift"
    edits.replace(splash, 'SolidRoundedButtonNode(title: "Start Messaging",',
                  'SolidRoundedButtonNode(title: defaultPresentationStrings.Tour_StartButton,')
    edits.section(splash, "        self.suggestedLocalization.set(.single(nil)",
                  "        let suggestedLocalization = self.suggestedLocalization",
                  "        self.suggestedLocalization.set(.single(nil))\n")
    edits.replace(splash, 'self?.activateLocalization("en")', 'self?.activateLocalization("fa")', 2)
    edits.replace(splash, '                return "en"', '                return "fa"')
    edits.replace(splash, "            if currentCode == code {",
                  '            if code == "fa" || currentCode == code {')
    edits.replace(splash, "The tour is shown in English (it reads the en bundle)",
                  "The tour uses the bundled Persian catalog")
    sync = CORE + "State/ManagedLocalizationUpdatesOperations.swift"
    edits.replace(sync, 'return (primary: ("en", 0, []), secondary: nil)',
                  'return (primary: ("fa", 0, []), secondary: nil)')
    edits.replace(sync, "        var differences: [Signal<Api.LangPackDifference, MTRpcError>] = []",
                  '''        if primary.code == "fa" {
            return .fail(.done)
        }
        var differences: [Signal<Api.LangPackDifference, MTRpcError>] = []''')
    edits.replace(sync, "    let (primary, secondary) = getLocalization(transaction)\n    switch difference {",
                  '''    let (primary, secondary) = getLocalization(transaction)
    if primary.code == "fa" {
        return true
    }
    switch difference {''')
    edits.replace(sync, "                var currentSettings = transaction.getSharedData",
                  '''                if primary.code == "fa" {
                    return .fail(.done)
                }
                var currentSettings = transaction.getSharedData''')
    localizations = CORE + "TelegramEngine/Localization/Localizations.swift"
    edits.replace(localizations, "    return _internal_requestLocalizationPreview(network: network, identifier: languageCode)",
                  '''    if languageCode == "fa" {
        return accountManager.transaction { transaction in
            transaction.updateSharedData(SharedDataKeys.localizationSettings, { _ in nil })
        }
        |> castError(DownloadAndApplyLocalizationError.self)
        |> mapToSignal { _ in
            network.context.updateApiEnvironment { $0?.withUpdatedLangPackCode("fa") }
            return .complete()
        }
    }
    return _internal_requestLocalizationPreview(network: network, identifier: languageCode)''')
