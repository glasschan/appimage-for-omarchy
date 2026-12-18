import QtQuick
import qs.Commons
import qs.Ui

// Settings card (update-check cadence). Pure view: the working-copy state, the
// --set-setting save chain and the store re-read stay in Panel.qml.
//
// The cadence fields stay Loader-gated on the card's visibility, and every
// input is a SafeTextField (permanently readOnly native TextInput, so the
// Qt 6.12 clipboard hook never arms): direct typing, plus step buttons large
// enough to move 360 -> 15 or 5 -> 1440 in a couple of dozen clicks. Values
// are committed as they become valid, and on Enter/blur/Save the field clamps
// to its range and re-asserts the canonical display.
BorderSurface {
  id: settingsCard

  // Rendered state (owned by Panel.qml).
  property bool settingsOpen: false
  property bool settingsBusy: false
  property bool dirty: false
  property bool editEnabled: true
  // Cadence working copies (bound from Panel's editInterval/editDelay).
  property int editInterval: 360
  property int editDelay: 5
  property var strings
  property color foreground
  property color dim
  property string fontFamily
  property real controlHeight

  // The enable toggle flipped (the panel flips its working copy).
  signal enableToggled()
  // A cadence field changed (valid, in-range value).
  signal intervalModified(int value)
  signal delayModified(int value)
  // Save pressed.
  signal saveRequested()
  // Esc while a cadence field owns the keyboard.
  signal cancelRequested()

  // Whether either cadence field's editor holds focus (Panel's key-catcher
  // guard reads this).
  readonly property bool anyFieldFocused:
    (settingsNumbersLoader.item
     ? settingsNumbersLoader.item.anyFieldFocused : false)

  width: parent.width
  visible: settingsOpen
  implicitHeight: visible ? settingsCol.implicitHeight + Style.spacing.xl * 2 : 0
  color: Util.alpha(Color.accent, 0.06)
  borderSpec: Border.flat(Util.alpha(Color.accent, 0.35), Math.max(1, Style.normalBorderWidth))
  radius: Style.cornerRadius

  Column {
    id: settingsCol
    width: parent.width - Style.spacing.xl * 2
    anchors.centerIn: parent
    spacing: Style.spacing.xs

    Text {
      text: settingsCard.strings.settingsTitle
      textFormat: Text.PlainText
      color: settingsCard.foreground
      font.family: settingsCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: true
    }

    // ---- update-check cadence ---------------------------------------
    PanelSectionHeader {
      text: settingsCard.strings.settingsUpdateChecks
      foreground: settingsCard.foreground
      width: parent.width
    }

    Row {
      width: parent.width
      spacing: Style.spacing.sm

      Text {
        text: settingsCard.strings.settingsAutoCheck
        textFormat: Text.PlainText
        color: settingsCard.foreground
        font.family: settingsCard.fontFamily
        font.pixelSize: Style.font.bodySmall
        elide: Text.ElideRight
        width: parent.width - settingsToggle.width - Style.spacing.sm
        anchors.verticalCenter: parent.verticalCenter
      }

      // Caller-owned value: `checked` binds to the working copy and toggled()
      // flips it.
      ToggleSwitch {
        id: settingsToggle
        checked: settingsCard.editEnabled
        foreground: settingsCard.foreground
        accent: Color.accent
        enabled: !settingsCard.settingsBusy
        anchors.verticalCenter: parent.verticalCenter
        Accessible.name: settingsCard.strings.settingsAutoCheck
        onToggled: settingsCard.enableToggled()
      }
    }

    Loader {
      id: settingsNumbersLoader
      active: settingsCard.settingsOpen
      width: parent.width
      sourceComponent: settingsNumbersComp
    }

    Text {
      text: settingsCard.strings.settingsRangesHint
      textFormat: Text.PlainText
      color: settingsCard.dim
      font.family: settingsCard.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
      width: parent.width
    }

    Text {
      text: settingsCard.strings.notificationsOnNewUpdates
      textFormat: Text.PlainText
      color: settingsCard.dim
      font.family: settingsCard.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
      width: parent.width
    }

    Text {
      visible: settingsCard.dirty
      text: settingsCard.strings.settingsDirtyLabel
      textFormat: Text.PlainText
      color: Color.accent
      font.family: settingsCard.fontFamily
      font.pixelSize: Style.font.caption
    }

    Row {
      spacing: Style.spacing.xs

      Button {
        id: settingsSaveButton
        text: settingsCard.strings.settingsSave
        enabled: !settingsCard.settingsBusy && settingsCard.dirty
        focusable: true
        foreground: settingsCard.foreground
        accent: Color.accent
        fontFamily: settingsCard.fontFamily
        fontSize: Style.font.caption
        implicitHeight: settingsCard.controlHeight
        Accessible.name: settingsCard.strings.settingsSave
        onClicked: {
          if (settingsNumbersLoader.item) settingsNumbersLoader.item.commitAll()
          settingsCard.saveRequested()
        }
      }

      Button {
        id: settingsCancelButton
        text: settingsCard.strings.pickerCancel
        enabled: !settingsCard.settingsBusy
        focusable: true
        foreground: settingsCard.foreground
        accent: Color.accent
        fontFamily: settingsCard.fontFamily
        fontSize: Style.font.caption
        implicitHeight: settingsCard.controlHeight
        Accessible.name: settingsCard.strings.pickerCancel
        onClicked: settingsCard.cancelRequested()
      }
    }
  }

  // The cadence fields: Loader-created so no text input exists while the card
  // is hidden. SafeTextField keeps the native TextInput readOnly; digits-only
  // filtering and clamping live in this component.
  Component {
    id: settingsNumbersComp

    Column {
      id: numbersRoot
      width: parent ? parent.width : 0
      spacing: Style.spacing.sm

      readonly property bool anyFieldFocused:
        intervalInput.activeFocus || delayInput.activeFocus

      function clampValue(text, minValue, maxValue, fallback) {
        var digits = String(text === undefined || text === null ? "" : text)
          .replace(/[^0-9]/g, "")
        if (digits === "") return fallback
        var n = parseInt(digits, 10)
        if (!isFinite(n)) return fallback
        return Math.max(minValue, Math.min(maxValue, n))
      }

      function commitInterval() {
        var n = clampValue(intervalInput.text, 15, 10080, settingsCard.editInterval)
        if (n !== settingsCard.editInterval) settingsCard.intervalModified(n)
        intervalInput.resetToValue(String(n))
      }

      function commitDelay() {
        var n = clampValue(delayInput.text, 0, 1440, settingsCard.editDelay)
        if (n !== settingsCard.editDelay) settingsCard.delayModified(n)
        delayInput.resetToValue(String(n))
      }

      function commitAll() {
        commitInterval()
        commitDelay()
      }

      function stepInterval(delta) {
        var base = clampValue(intervalInput.text, 15, 10080, settingsCard.editInterval)
        var n = Math.max(15, Math.min(10080, base + delta))
        if (n !== settingsCard.editInterval) settingsCard.intervalModified(n)
        intervalInput.resetToValue(String(n))
      }

      function stepDelay(delta) {
        var base = clampValue(delayInput.text, 0, 1440, settingsCard.editDelay)
        var n = Math.max(0, Math.min(1440, base + delta))
        if (n !== settingsCard.editDelay) settingsCard.delayModified(n)
        delayInput.resetToValue(String(n))
      }

      Row {
        width: parent.width
        spacing: Style.spacing.xs

        Text {
          text: settingsCard.strings.checkIntervalMinutes
          textFormat: Text.PlainText
          color: settingsCard.foreground
          font.family: settingsCard.fontFamily
          font.pixelSize: Style.font.bodySmall
          elide: Text.ElideRight
          width: parent.width - intervalControls.width - Style.spacing.xs
          anchors.verticalCenter: parent.verticalCenter
        }

        Row {
          id: intervalControls
          spacing: Style.spacing.xxs
          anchors.verticalCenter: parent.verticalCenter

          SafeTextField {
            id: intervalInput
            width: Style.space(68)
            value: String(settingsCard.editInterval)
            digitsOnly: true
            maximumLength: 5
            inputMethodHints: Qt.ImhDigitsOnly
            enabled: !settingsCard.settingsBusy
            foreground: settingsCard.foreground
            accent: Color.accent
            font.family: settingsCard.fontFamily
            font.pixelSize: Style.font.bodySmall
            implicitHeight: settingsCard.controlHeight
            Accessible.name: settingsCard.strings.checkIntervalMinutes
            onEdited: function(v) {
              var n = parseInt(String(v), 10)
              if (!isFinite(n) || n < 15 || n > 10080) return
              if (n !== settingsCard.editInterval) settingsCard.intervalModified(n)
            }
            onAccepted: numbersRoot.commitInterval()
            onActiveFocusChanged: if (!activeFocus) numbersRoot.commitInterval()
            onCanceled: settingsCard.cancelRequested()
          }

          Button {
            text: "−"
            width: settingsCard.controlHeight
            horizontalPadding: Style.spacing.xs
            enabled: !settingsCard.settingsBusy
            focusable: true
            foreground: settingsCard.foreground
            accent: Color.accent
            fontFamily: settingsCard.fontFamily
            fontSize: Style.font.bodySmall
            implicitHeight: settingsCard.controlHeight
            Accessible.name: settingsCard.strings.checkIntervalMinutes + " −"
            onClicked: numbersRoot.stepInterval(-15)
          }

          Button {
            text: "+"
            width: settingsCard.controlHeight
            horizontalPadding: Style.spacing.xs
            enabled: !settingsCard.settingsBusy
            focusable: true
            foreground: settingsCard.foreground
            accent: Color.accent
            fontFamily: settingsCard.fontFamily
            fontSize: Style.font.bodySmall
            implicitHeight: settingsCard.controlHeight
            Accessible.name: settingsCard.strings.checkIntervalMinutes + " +"
            onClicked: numbersRoot.stepInterval(15)
          }
        }
      }

      Row {
        width: parent.width
        spacing: Style.spacing.xs

        Text {
          text: settingsCard.strings.firstCheckDelayMinutes
          textFormat: Text.PlainText
          color: settingsCard.foreground
          font.family: settingsCard.fontFamily
          font.pixelSize: Style.font.bodySmall
          elide: Text.ElideRight
          width: parent.width - delayControls.width - Style.spacing.xs
          anchors.verticalCenter: parent.verticalCenter
        }

        Row {
          id: delayControls
          spacing: Style.spacing.xxs
          anchors.verticalCenter: parent.verticalCenter

          SafeTextField {
            id: delayInput
            width: Style.space(68)
            value: String(settingsCard.editDelay)
            digitsOnly: true
            maximumLength: 4
            inputMethodHints: Qt.ImhDigitsOnly
            enabled: !settingsCard.settingsBusy
            foreground: settingsCard.foreground
            accent: Color.accent
            font.family: settingsCard.fontFamily
            font.pixelSize: Style.font.bodySmall
            implicitHeight: settingsCard.controlHeight
            Accessible.name: settingsCard.strings.firstCheckDelayMinutes
            onEdited: function(v) {
              var n = parseInt(String(v), 10)
              if (!isFinite(n) || n < 0 || n > 1440) return
              if (n !== settingsCard.editDelay) settingsCard.delayModified(n)
            }
            onAccepted: numbersRoot.commitDelay()
            onActiveFocusChanged: if (!activeFocus) numbersRoot.commitDelay()
            onCanceled: settingsCard.cancelRequested()
          }

          Button {
            text: "−"
            width: settingsCard.controlHeight
            horizontalPadding: Style.spacing.xs
            enabled: !settingsCard.settingsBusy
            focusable: true
            foreground: settingsCard.foreground
            accent: Color.accent
            fontFamily: settingsCard.fontFamily
            fontSize: Style.font.bodySmall
            implicitHeight: settingsCard.controlHeight
            Accessible.name: settingsCard.strings.firstCheckDelayMinutes + " −"
            onClicked: numbersRoot.stepDelay(-60)
          }

          Button {
            text: "+"
            width: settingsCard.controlHeight
            horizontalPadding: Style.spacing.xs
            enabled: !settingsCard.settingsBusy
            focusable: true
            foreground: settingsCard.foreground
            accent: Color.accent
            fontFamily: settingsCard.fontFamily
            fontSize: Style.font.bodySmall
            implicitHeight: settingsCard.controlHeight
            Accessible.name: settingsCard.strings.firstCheckDelayMinutes + " +"
            onClicked: numbersRoot.stepDelay(60)
          }
        }
      }
    }
  }
}
