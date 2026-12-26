"""Scope direction to phone entry and the composer placeholder."""


def apply(edits, config, assets):
    phone = "submodules/AuthorizationUI/Sources/AuthorizationSequencePhoneEntryControllerNode.swift"
    anchor = "        self.phoneInputNode.countryCodeField.textField.accessibilityLabel = strings.Login_VoiceOver_PhoneCountryCode"
    edits.replace(phone, anchor, '''        if strings.primaryComponent.languageCode == "fa" {
            self.phoneInputNode.countryCodeField.textField.semanticContentAttribute = .forceLeftToRight
            self.phoneInputNode.numberField.textField.semanticContentAttribute = .forceLeftToRight
            self.countryButton.view.semanticContentAttribute = .forceRightToLeft
        }
''' + anchor)
    chat = "submodules/TelegramUI/Components/Chat/ChatTextInputPanelNode/Sources/ChatTextInputPanelNode.swift"
    anchor = "            self.textPlaceholderNode.attributedText = attributedPlaceholder"
    edits.replace(chat, anchor, '''            if interfaceState.strings.primaryComponent.languageCode == "fa" {
                let paragraph = NSMutableParagraphStyle()
                paragraph.baseWritingDirection = .rightToLeft
                paragraph.alignment = .natural
                attributedPlaceholder.addAttribute(.paragraphStyle, value: paragraph, range: NSRange(location: 0, length: attributedPlaceholder.length))
            }
''' + anchor)
