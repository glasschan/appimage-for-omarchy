import QtQuick
import qs.Commons
import qs.Ui
import "lib/Model.js" as Model

// Launch-integrate prompt card. Pure view: Panel.qml owns the offered path
// (from Model.launchOffers()), the session skip and the persistent dismissal.
//
// Shown when a locally launched AppImage is not integrated yet. Not now
// (index 1) is the default focus so Enter never confirms Integrate by
// accident; Esc skips this time without persisting anything.
BorderSurface {
  id: launchPromptCard

  // Rendered state (owned by Panel.qml).
  property bool open: false
  property string appName: ""
  property string appPath: ""
  property var strings
  property color foreground
  property color dim
  property color urgent
  property string fontFamily
  property real controlHeight

  signal confirmed()
  signal dismissed()

  // Keyboard focus API for Panel.qml's focus chain:
  //   focusable: true means this card participates in traversal.
  //   focusAction(index) focuses 0=Integrate, 1=Not now; returns false when
  //   that button is missing/disabled.
  //   focusDefaultAction() focuses Not now first so Enter never integrates.
  property bool focusable: true

  function focusAction(index) {
    var target = index === 0 ? integrateButton : index === 1 ? dismissButton : null
    if (!target || !target.enabled) return false
    target.forceActiveFocus()
    return true
  }

  function focusDefaultAction() {
    return focusAction(1) || focusAction(0)
  }

  width: parent.width
  visible: open
  implicitHeight: visible ? launchPromptCol.implicitHeight + Style.spacing.sm * 2 : 0
  // Opaque surface (the panel's popup background tinted accent): this card is
  // shown in the modal scrim over the app list, so a transparent tint would
  // let the rows underneath bleed through the text.
  color: Util.mix(Color.popups.background, Color.accent, 0.10)
  borderSpec: Border.flat(Util.alpha(Color.accent, 0.45), Math.max(1, Style.normalBorderWidth))
  radius: Style.cornerRadius

  Column {
    id: launchPromptCol
    width: parent.width - Style.spacing.sm * 2
    anchors.centerIn: parent
    spacing: Style.spacing.xs

    Text {
      text: launchPromptCard.strings.launchPromptTitle
      textFormat: Text.PlainText
      color: launchPromptCard.foreground
      font.family: launchPromptCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: true
    }

    Text {
      text: launchPromptCard.appName
      // App names come from untrusted desktop entries: never rich-detect.
      textFormat: Text.PlainText
      color: launchPromptCard.foreground
      font.family: launchPromptCard.fontFamily
      font.pixelSize: Style.font.body
      font.bold: true
      wrapMode: Text.WrapAtWordBoundaryOrAnywhere
      maximumLineCount: 2
      elide: Text.ElideRight
      width: parent.width
    }

    Text {
      text: launchPromptCard.appPath
      // Filesystem paths are untrusted data: never rich-detect, and bound
      // the height so a long path cannot push the buttons off-card.
      textFormat: Text.PlainText
      color: launchPromptCard.dim
      font.family: launchPromptCard.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WrapAtWordBoundaryOrAnywhere
      maximumLineCount: 2
      elide: Text.ElideRight
      width: parent.width
    }

    Text {
      text: launchPromptCard.strings.launchPromptHint
      textFormat: Text.PlainText
      color: launchPromptCard.foreground
      font.family: launchPromptCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
      width: parent.width
    }

    Row {
      spacing: Style.spacing.xs

      Button {
        id: integrateButton
        text: launchPromptCard.strings.launchPromptIntegrate
        focusable: true
        foreground: launchPromptCard.foreground
        accent: Color.accent
        fontFamily: launchPromptCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: launchPromptCard.controlHeight
        Accessible.role: Accessible.Button
        Accessible.name: launchPromptCard.strings.launchPromptIntegrate
        Accessible.focusable: true
        onClicked: launchPromptCard.confirmed()
      }

      Button {
        id: dismissButton
        text: launchPromptCard.strings.launchPromptDismiss
        focusable: true
        foreground: launchPromptCard.foreground
        accent: Color.accent
        fontFamily: launchPromptCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: launchPromptCard.controlHeight
        Accessible.role: Accessible.Button
        Accessible.name: launchPromptCard.strings.launchPromptDismiss
        Accessible.focusable: true
        onClicked: launchPromptCard.dismissed()
      }
    }

    Text {
      text: launchPromptCard.strings.launchPromptKeysHint
      textFormat: Text.PlainText
      color: launchPromptCard.dim
      font.family: launchPromptCard.fontFamily
      font.pixelSize: Style.font.caption
    }
  }
}
