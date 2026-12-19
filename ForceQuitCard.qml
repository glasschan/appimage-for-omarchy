import QtQuick
import qs.Commons
import qs.Ui
import "lib/Model.js" as Model

// Force-quit confirm card. Pure view: the panel owns the pinned trio (id,
// name, pid count), the confirm handler and the --kill-running grant.
//
// Shown instead of spawning when Update lands on a row the last listing said
// runs. It names the app and how many processes the confirm will close (a
// count of 0, unknown, keeps the count-free sentence). Enter confirms, Esc
// cancels; Cancel spawns nothing.
BorderSurface {
  id: forceQuitCard

  // Rendered state (owned by Panel.qml).
  property string forceQuitId: ""
  property string forceQuitName: ""
  property int forceQuitPids: 0
  // Whether THIS app's background job is active: the confirm button never
  // stacks a second job.
  property bool jobActive: false
  property var strings
  property color foreground
  property color dim
  property color urgent
  property string fontFamily
  property real controlHeight

  // Enter on the key catcher → confirmed(); Esc/Cancel → dismissed().
  signal confirmed()
  signal dismissed()

  // Keyboard focus API for Panel.qml's focus chain (new, additive):
  //   focusable: true means this card participates in traversal.
  //   focusAction(index) focuses 0=Confirm, 1=Cancel; returns false when
  //   that button is disabled.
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
  visible: forceQuitId !== ""
  implicitHeight: visible ? forceQuitCol.implicitHeight + Style.spacing.sm * 2 : 0
  // Opaque surface (the panel's popup background tinted urgent): this card is
  // shown in the modal scrim over the app list, so a transparent tint would
  // let the rows underneath bleed through the text.
  color: Util.mix(Color.popups.background, urgent, 0.10)
  borderSpec: Border.flat(Util.alpha(urgent, 0.45), Math.max(1, Style.normalBorderWidth))
  radius: Style.cornerRadius

  Column {
    id: forceQuitCol
    width: parent.width - Style.spacing.sm * 2
    anchors.centerIn: parent
    spacing: Style.spacing.xs

    Text {
      text: forceQuitCard.strings.forceQuitTitle
      textFormat: Text.PlainText
      color: forceQuitCard.foreground
      font.family: forceQuitCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: true
    }

    Text {
      text: Model.forceQuitBody(forceQuitCard.forceQuitName,
        forceQuitCard.forceQuitPids)
      // The app name comes from a desktop entry: never rich-detect it.
      textFormat: Text.PlainText
      color: forceQuitCard.foreground
      font.family: forceQuitCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
      width: parent.width
    }

    Row {
      spacing: Style.spacing.xs

      Button {
        id: confirmButton
        text: forceQuitCard.strings.forceQuitConfirm
        // The confirm card can outlive its row's job-start reply, so never
        // stack a second job by hand.
        enabled: !forceQuitCard.jobActive
        focusable: true
        foreground: forceQuitCard.foreground
        accent: forceQuitCard.urgent
        fontFamily: forceQuitCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: forceQuitCard.controlHeight
        Accessible.role: Accessible.Button
        Accessible.name: forceQuitCard.strings.forceQuitConfirm
        Accessible.focusable: true
        onClicked: forceQuitCard.confirmed()
      }

      Button {
        id: cancelButton
        text: forceQuitCard.strings.pickerCancel
        focusable: true
        foreground: forceQuitCard.foreground
        accent: Color.accent
        fontFamily: forceQuitCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: forceQuitCard.controlHeight
        Accessible.role: Accessible.Button
        Accessible.name: forceQuitCard.strings.pickerCancel
        Accessible.focusable: true
        onClicked: forceQuitCard.dismissed()
      }
    }

    Text {
      text: forceQuitCard.strings.forceQuitKeysHint
      textFormat: Text.PlainText
      color: forceQuitCard.dim
      font.family: forceQuitCard.fontFamily
      font.pixelSize: Style.font.caption
    }
  }
}
