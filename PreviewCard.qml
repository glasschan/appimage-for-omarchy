import QtQuick
import qs.Commons
import qs.Ui
import "lib/Model.js" as Model

// Confirm-before-integrate preview card. Rendered inside IntegratePicker.qml;
// the panel owns the preview state and the confirm/dismiss handlers.
//
// Rendered from Model.parsePreviewJson's defensive mapping (unknown keys
// tolerated). The reduced-assurance line is deliberately prominent, bold and
// urgent-colored, because informing BEFORE the download is the whole point of
// the preview. Enter confirms, Escape goes back.
BorderSurface {
  id: previewCard

  // Rendered state (owned by Panel.qml). appLine/destinationLine are the
  // panel's previewAppLine()/previewDestinationLine() results.
  property bool previewOpen: false
  property var previewDoc: null
  property bool busyIntegrate: false
  property bool busyPreview: false
  property string appLine: ""
  property string destinationLine: ""
  property var strings
  property color foreground
  property color dim
  property color urgent
  property string fontFamily
  property real controlHeight

  // Enter/Confirm → confirmed(); Esc/Cancel → dismissed(). Both disabled
  // while either flow leg is in flight.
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
  visible: previewOpen
  implicitHeight: visible ? previewCol.implicitHeight + Style.spacing.sm * 2 : 0
  color: Util.alpha(Color.accent, 0.09)
  borderSpec: Border.flat(Util.alpha(Color.accent, 0.45), Math.max(1, Style.normalBorderWidth))
  radius: Style.cornerRadius

  Column {
    id: previewCol
    width: parent.width - Style.spacing.sm * 2
    anchors.centerIn: parent
    spacing: Style.spacing.xs

    Text {
      text: previewCard.strings.previewTitle
      // Every line on this card is plain text: app/version/destination/note
      // derive from desktop entries, user paths and backend copy.
      textFormat: Text.PlainText
      color: previewCard.foreground
      font.family: previewCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: true
    }

    Text {
      text: previewCard.appLine
      textFormat: Text.PlainText
      color: previewCard.foreground
      font.family: previewCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      elide: Text.ElideRight
      width: parent.width
    }

    Text {
      visible: previewCard.previewDoc && previewCard.previewDoc.appVersion !== ""
      text: previewCard.previewDoc
        ? Model.formatCount(previewCard.previewDoc.appVersion,
            previewCard.strings.previewVersion) : ""
      textFormat: Text.PlainText
      color: previewCard.dim
      font.family: previewCard.fontFamily
      font.pixelSize: Style.font.caption
    }

    Text {
      text: previewCard.destinationLine
      textFormat: Text.PlainText
      color: previewCard.dim
      font.family: previewCard.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
      width: parent.width
    }

    Text {
      visible: previewCard.previewDoc && previewCard.previewDoc.reducedAssurance
      text: previewCard.strings.previewReducedAssurance
      textFormat: Text.PlainText
      color: previewCard.urgent
      font.family: previewCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: true
      wrapMode: Text.WordWrap
      width: parent.width
    }

    // The backend's own sentence, rendered verbatim (the
    // contract designates `note` as panel-copy).
    Text {
      text: previewCard.previewDoc ? previewCard.previewDoc.verificationNote : ""
      textFormat: Text.PlainText
      color: previewCard.dim
      font.family: previewCard.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
      width: parent.width
    }

    Text {
      visible: previewCard.previewDoc && previewCard.previewDoc.alreadyIntegrated
      text: previewCard.strings.previewAlreadyIntegrated
      textFormat: Text.PlainText
      color: previewCard.foreground
      font.family: previewCard.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
      width: parent.width
    }

    Text {
      visible: previewCard.previewDoc && previewCard.previewDoc.nameConflict
      text: previewCard.strings.previewNameConflict
      textFormat: Text.PlainText
      color: previewCard.foreground
      font.family: previewCard.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
      width: parent.width
    }

    Row {
      spacing: Style.spacing.xs

      Button {
        id: confirmButton
        text: previewCard.strings.previewConfirm
        enabled: !previewCard.busyIntegrate && !previewCard.busyPreview
        focusable: true
        foreground: previewCard.foreground
        accent: Color.accent
        fontFamily: previewCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: previewCard.controlHeight
        Accessible.role: Accessible.Button
        Accessible.name: previewCard.strings.previewConfirm
        Accessible.focusable: true
        onClicked: previewCard.confirmed()
      }

      Button {
        id: cancelButton
        text: previewCard.strings.pickerCancel
        enabled: !previewCard.busyIntegrate && !previewCard.busyPreview
        focusable: true
        foreground: previewCard.foreground
        accent: Color.accent
        fontFamily: previewCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: previewCard.controlHeight
        Accessible.role: Accessible.Button
        Accessible.name: previewCard.strings.pickerCancel
        Accessible.focusable: true
        onClicked: previewCard.dismissed()
      }
    }

    Text {
      text: previewCard.strings.previewKeysHint
      textFormat: Text.PlainText
      color: previewCard.dim
      font.family: previewCard.fontFamily
      font.pixelSize: Style.font.caption
    }
  }
}
