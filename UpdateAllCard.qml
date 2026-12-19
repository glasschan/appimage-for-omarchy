import QtQuick
import qs.Commons
import qs.Ui
import "lib/Model.js" as Model

// "Update all" consent card. Pure view: the panel owns the pinned app list,
// the derived wording (Model.updateAllSummary) and the batch spawn queue.
//
// Opened by the header's Update-all action; it starts NOTHING by itself. It
// names the apps the batch would update and the processes it would close. Enter
// confirms, Esc cancels; Cancel spawns nothing and closes no app.
BorderSurface {
  id: updateAllCard

  // Rendered state (owned by Panel.qml). appsLine/processLine are the
  // Model.updateAllSummary lines for the pinned app list.
  property bool updateAllOpen: false
  property string appsLine: ""
  property string processLine: ""
  // Confirm is enabled exactly while the batch still has pending apps: the card
  // can outlive a slow spawn, so never stack a second job for an app that is
  // already updating.
  property bool confirmEnabled: false
  // MF9: the apps list is bounded to this many wrapped lines and elided, so a
  // long batch can never push the process line, Confirm, or Cancel off-card.
  // Additive (default 2); raise it to show more names.
  property int maxAppsLines: 2
  // F31: number of apps in the batch and how many names the summary hides.
  property int appCount: 0
  property int moreCount: 0
  // Local disclosure state: "Show all" expands the elided apps line.
  property bool expanded: false
  property var strings
  property color foreground
  property color dim
  property color urgent
  property string fontFamily
  property real controlHeight

  signal confirmed()
  signal dismissed()

  // Keyboard focus API for Panel.qml's focus chain (new, additive):
  //   focusable: true means this card participates in traversal.
  //   focusAction(index) focuses 0=Confirm, 1=Cancel; returns false when
  //   that button is disabled (Confirm is gated by confirmEnabled).
  //   focusDefaultAction() focuses Confirm when enabled, else Cancel.
  property bool focusable: true

  function focusAction(index) {
    var target = index === 0 ? confirmButton : index === 1 ? cancelButton : null
    if (!target || !target.enabled) return false
    target.forceActiveFocus()
    return true
  }

  function focusDefaultAction() {
    return focusAction(0) || focusAction(1)
  }

  width: parent.width
  visible: updateAllOpen
  onUpdateAllOpenChanged: {
    if (!updateAllOpen) expanded = false
  }
  implicitHeight: visible ? updateAllCol.implicitHeight + Style.spacing.sm * 2 : 0
  // Opaque surface (the panel's popup background tinted urgent): this card is
  // shown in the modal scrim over the app list, so a transparent tint would
  // let the rows underneath bleed through the text.
  color: Util.mix(Color.popups.background, urgent, 0.10)
  borderSpec: Border.flat(Util.alpha(urgent, 0.45), Math.max(1, Style.normalBorderWidth))
  radius: Style.cornerRadius

  Column {
    id: updateAllCol
    width: parent.width - Style.spacing.sm * 2
    anchors.centerIn: parent
    spacing: Style.spacing.xs

    Text {
      text: updateAllCard.strings.updateAllTitle
      textFormat: Text.PlainText
      color: updateAllCard.foreground
      font.family: updateAllCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: true
    }

    Text {
      text: updateAllCard.appsLine
      // desktop-entry names are attacker-controlled: never let Text
      // rich-detect them
      textFormat: Text.PlainText
      color: updateAllCard.foreground
      font.family: updateAllCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
      maximumLineCount: updateAllCard.expanded ? 1000 : updateAllCard.maxAppsLines
      elide: updateAllCard.expanded ? Text.ElideNone : Text.ElideRight
      width: parent.width
    }

    Text {
      visible: updateAllCard.moreCount > 0 && !updateAllCard.expanded
      text: Model.formatCount(updateAllCard.moreCount, updateAllCard.strings.moreApps)
      textFormat: Text.PlainText
      color: updateAllCard.dim
      font.family: updateAllCard.fontFamily
      font.pixelSize: Style.font.caption
    }

    Button {
      id: expandButton
      visible: updateAllCard.appCount > 3
      text: updateAllCard.expanded
        ? updateAllCard.strings.showFewerApps
        : Model.formatCount(updateAllCard.appCount, updateAllCard.strings.showAllApps)
      focusable: true
      foreground: updateAllCard.foreground
      accent: Color.accent
      fontFamily: updateAllCard.fontFamily
      fontSize: Style.font.caption
      implicitHeight: updateAllCard.controlHeight
      Accessible.role: Accessible.Button
      Accessible.name: text
      Accessible.focusable: true
      onClicked: updateAllCard.expanded = !updateAllCard.expanded
    }

    Text {
      text: updateAllCard.processLine
      textFormat: Text.PlainText
      color: updateAllCard.foreground
      font.family: updateAllCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
      width: parent.width
    }

    Row {
      spacing: Style.spacing.xs

      Button {
        id: confirmButton
        text: updateAllCard.strings.updateAllConfirm
        enabled: updateAllCard.confirmEnabled
        focusable: true
        foreground: updateAllCard.foreground
        accent: updateAllCard.urgent
        fontFamily: updateAllCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: updateAllCard.controlHeight
        Accessible.role: Accessible.Button
        Accessible.name: updateAllCard.strings.updateAllConfirm
        Accessible.focusable: true
        onClicked: updateAllCard.confirmed()
      }

      Button {
        id: cancelButton
        text: updateAllCard.strings.pickerCancel
        focusable: true
        foreground: updateAllCard.foreground
        accent: Color.accent
        fontFamily: updateAllCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: updateAllCard.controlHeight
        Accessible.role: Accessible.Button
        Accessible.name: updateAllCard.strings.pickerCancel
        Accessible.focusable: true
        onClicked: updateAllCard.dismissed()
      }
    }

    Text {
      text: updateAllCard.strings.updateAllKeysHint
      textFormat: Text.PlainText
      color: updateAllCard.dim
      font.family: updateAllCard.fontFamily
      font.pixelSize: Style.font.caption
    }
  }
}
