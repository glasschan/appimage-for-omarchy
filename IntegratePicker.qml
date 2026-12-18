import QtQuick
import Qt.labs.folderlistmodel
import qs.Commons
import qs.Ui
import "lib/Model.js" as Model

// Integrate picker (Quickshell ships no file dialog). Pure view: the panel
// owns the picker state, the preview flow and every backend call; this card
// renders it and reports the user's intent through signals. The Downloads
// quick-pick sources and their folder models live here.
//
// The URL field is Loader-gated on the card's visibility and is a
// SafeTextField: no native editable input may exist even while the card is
// open. `value` mirrors the panel's pickerPath; Enter previews the current path.
BorderSurface {
  id: pickerCard

  // Rendered state (owned by Panel.qml).
  property bool pickerOpen: false
  property string pickerPath: ""
  property bool busyPick: false
  property bool busyIntegrate: false
  property bool busyPreview: false
  property bool previewOpen: false
  property var previewDoc: null
  // Combined picker-owning busy state (the panel's pickerBusy): Browse, Go
  // and the Downloads quick-picks all disable on exactly this.
  property bool pickerBusy: false
  // Injected HOME (the panel's homeDir); the quick-pick sources hang off it.
  property string homeDir: ""
  // The preview card's derived lines.
  property string previewAppLine: ""
  property string previewDestinationLine: ""
  property var strings
  property color foreground
  property color dim
  // Declared for the embedded PreviewCard, which binds `urgent` to it; the
  // panel passes root.urgent. Undeclared, the binding would resolve to
  // undefined.
  property color urgent
  property string fontFamily
  property real controlHeight

  // The path field's text was edited (the panel stores it and drops a stale
  // preview).
  signal pathEdited(string value)
  signal previewRequested()
  // Browse: the backend's crash-isolated --pick-file dialog.
  signal browseClicked()
  // Go: preview a fresh path, or confirm the shown preview.
  signal goClicked()
  // A Downloads quick-pick was pressed: seed the field with its path and
  // preview.
  signal quickPicked(string path)
  signal previewConfirmed()
  signal previewDismissed()
  // Esc in the path field (the panel routes it through the shared Escape
  // order: preview -> picker -> panel close).
  signal cancelRequested()
  // Focus deltas from the Loader-created field (the panel's key catcher
  // accumulates a focus count).
  signal fieldFocusChanged(int delta)

  // Whether the Loader-created field holds focus (Panel's formEditing reads
  // this).
  readonly property bool fieldFocused:
    fieldLoader.item ? fieldLoader.item.activeFocus : false

  // Put focus into the path field so a picked path can be confirmed with Enter
  // right away.
  function focusField() {
    var field = fieldLoader.item
    if (field) field.forceActiveFocus()
  }

  width: parent.width
  visible: pickerOpen
  implicitHeight: visible ? pickerCol.implicitHeight + Style.spacing.sm * 2 : 0
  color: pickerCard.previewOpen
    ? Style.normalFillFor(pickerCard.foreground, Color.accent, pickerCard.urgent)
    : Util.alpha(Color.accent, 0.06)
  borderSpec: pickerCard.previewOpen
    ? Border.flat(Util.alpha(Color.accent, 0.25), Math.max(1, Style.normalBorderWidth))
    : Border.flat(Util.alpha(Color.accent, 0.35), Math.max(1, Style.normalBorderWidth))
  radius: Style.cornerRadius

  // Rebuild the Downloads quick-picks whenever the card opens and when a folder
  // listing changes.
  onPickerOpenChanged: if (pickerOpen) rebuildPickerFiles()

  // FolderListModel.filePath comes back as a plain path on some Qt builds and
  // as a file:// URL on others; normalize to a local path.
  function pickerUrlToPath(value) {
    var s = String(value || "")
    if (s.indexOf("file://") === 0) {
      s = s.substring("file://".length)
      s = s.split("/").map(decodeURIComponent).join("/")
    }
    return s
  }

  function rebuildPickerFiles() {
    var picks = []
    var models = [downloadsUpper, downloadsLower]
    for (var m = 0; m < models.length; m++) {
      var count = models[m].count
      for (var i = 0; i < count; i++) {
        try {
          var path = pickerUrlToPath(models[m].get(i, "filePath"))
          var name = String(models[m].get(i, "fileName"))
          if (path !== "") picks.push({ name: name, path: path })
        } catch (e) { /* unreadable entry — skip it */ }
      }
    }
    pickerFiles = Model.dedupeQuickPicks(picks)
  }

  // AppImages found in ~/Downloads and ~/downloads — both spellings
  // Omarchy users end up with.
  property var pickerFiles: []

  FolderListModel {
    id: downloadsUpper
    folder: Util.fileUrl(pickerCard.homeDir + "/Downloads")
    nameFilters: ["*.AppImage", "*.appimage", "*.Appimage"]
    showDirs: false
    showDotAndDotDot: false
    sortField: FolderListModel.Name
    onCountChanged: pickerCard.rebuildPickerFiles()
    onFolderChanged: pickerCard.rebuildPickerFiles()
  }

  FolderListModel {
    id: downloadsLower
    folder: Util.fileUrl(pickerCard.homeDir + "/downloads")
    nameFilters: ["*.AppImage", "*.appimage", "*.Appimage"]
    showDirs: false
    showDotAndDotDot: false
    sortField: FolderListModel.Name
    onCountChanged: pickerCard.rebuildPickerFiles()
    onFolderChanged: pickerCard.rebuildPickerFiles()
  }

  Column {
    id: pickerCol
    width: parent.width - Style.spacing.sm * 2
    anchors.centerIn: parent
    spacing: Style.spacing.xs

    Text {
      text: pickerCard.strings.pickerTitle
      textFormat: Text.PlainText
      color: pickerCard.foreground
      font.family: pickerCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: true
    }

    Row {
      width: parent.width
      spacing: Style.spacing.xs

      Loader {
        id: fieldLoader
        active: pickerCard.pickerOpen
        width: parent.width - pickerBrowseButton.width
          - (pickerCard.previewOpen ? 0 : pickerGoButton.width)
          - Style.spacing.xs * (pickerCard.previewOpen ? 1 : 2)
        sourceComponent: pickerFieldComp
      }

      Button {
        id: pickerBrowseButton
        text: pickerCard.busyPick ? pickerCard.strings.pickerBrowsing
          : pickerCard.strings.pickerBrowse
        // Locked with Go/Downloads while a preview runs: a fill mid-call could
        // only produce an answer the stale-drop has to throw away.
        enabled: !pickerCard.pickerBusy
        focusable: true
        anchors.verticalCenter: parent.verticalCenter
        Accessible.name: text
        foreground: pickerCard.foreground
        accent: Color.accent
        fontFamily: pickerCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: pickerCard.controlHeight
        onClicked: pickerCard.browseClicked()
      }

      // The row's primary action tracks the flow's step: Go previews a
      // fresh path, Confirm confirms the shown preview; both show their
      // in-flight copy while busy.
      Button {
        id: pickerGoButton
        // While the preview card is open it owns the one primary confirm
        // action; a second identical Confirm in this row was ambiguous.
        visible: !pickerCard.previewOpen
        text: pickerCard.busyIntegrate ? pickerCard.strings.integrateWorking
          : (pickerCard.busyPreview ? pickerCard.strings.previewChecking
            : pickerCard.strings.pickerGo)
        enabled: !pickerCard.pickerBusy && pickerCard.pickerPath.trim() !== ""
        focusable: true
        anchors.verticalCenter: parent.verticalCenter
        Accessible.name: text
        foreground: pickerCard.foreground
        accent: Color.accent
        fontFamily: pickerCard.fontFamily
        fontSize: Style.font.bodySmall
        implicitHeight: pickerCard.controlHeight
        onClicked: pickerCard.goClicked()
      }
    }

    // ---- Preview card -------------------------------------------------
    PreviewCard {
      previewOpen: pickerCard.previewOpen
      previewDoc: pickerCard.previewDoc
      busyIntegrate: pickerCard.busyIntegrate
      busyPreview: pickerCard.busyPreview
      appLine: pickerCard.previewAppLine
      destinationLine: pickerCard.previewDestinationLine
      strings: pickerCard.strings
      foreground: pickerCard.foreground
      dim: pickerCard.dim
      urgent: pickerCard.urgent
      fontFamily: pickerCard.fontFamily
      controlHeight: pickerCard.controlHeight
      onConfirmed: pickerCard.previewConfirmed()
      onDismissed: pickerCard.previewDismissed()
    }

    Text {
      visible: pickerCard.pickerFiles.length > 0
      text: pickerCard.strings.pickerDownloads
      textFormat: Text.PlainText
      color: pickerCard.dim
      font.family: pickerCard.fontFamily
      font.pixelSize: Style.font.caption
    }

    Item {
      visible: pickerCard.pickerFiles.length > 0
      width: parent.width
      height: Math.min(pickCol.implicitHeight, Style.space(132))

      Flickable {
        id: pickerFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: pickCol.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        interactive: contentHeight > height

        Column {
          id: pickCol
          width: parent.width
          spacing: Style.spacing.xxs

          Repeater {
            id: quickPickRepeater
            model: pickerCard.pickerFiles

            Button {
              // Plain property + explicit assignment: required delegate properties
              // are not auto-initialized here (see AppRow's modelData comment).
              property var modelData: quickPickRepeater.model[index]
              width: pickCol.width
              text: modelData.name
              tooltipText: modelData.path
              foreground: pickerCard.foreground
              accent: Color.accent
              fontFamily: pickerCard.fontFamily
              fontSize: Style.font.caption
              enabled: !pickerCard.pickerBusy
              focusable: true
              Accessible.name: modelData.name
              // Quick-picks ride the same confirm flow: seed the field so the
              // preview (and a later Confirm) name the exact file.
              onClicked: pickerCard.quickPicked(modelData.path)
            }
          }
        }
      }

      // Thin scrollbar thumb: visible only while the quick-pick list overflows.
      Rectangle {
        visible: pickerFlick.contentHeight > pickerFlick.height
        width: Math.max(2, Style.space(3))
        height: Math.max(Style.space(16),
          pickerFlick.height * pickerFlick.height
            / Math.max(1, pickerFlick.contentHeight))
        radius: width / 2
        anchors.right: parent.right
        color: Util.alpha(pickerCard.dim, 0.45)
        y: (pickerFlick.height - height)
          * (pickerFlick.contentY
            / Math.max(1, pickerFlick.contentHeight - pickerFlick.height))
      }
    }

    Text {
      visible: pickerCard.pickerFiles.length === 0
      text: pickerCard.strings.pickerDownloadsEmpty
      textFormat: Text.PlainText
      color: pickerCard.dim
      font.family: pickerCard.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
      width: parent.width
    }
  }

  // The integrate-picker URL field: Loader-created so no text input exists
  // while the card is hidden. `value` mirrors pickerPath, `edited` writes it
  // back, Enter previews the current path.
  Component {
    id: pickerFieldComp

    SafeTextField {
      width: parent ? parent.width : 0
      placeholderText: pickerCard.strings.pickerPlaceholder
      foreground: pickerCard.foreground
      accent: Color.accent
      font.family: pickerCard.fontFamily
      font.pixelSize: Style.font.bodySmall
      implicitHeight: Math.max(Style.spacing.controlHeight, Style.font.body + Style.spacing.controlPaddingY * 2)
      enabled: !pickerCard.busyIntegrate && !pickerCard.busyPreview
      value: pickerCard.pickerPath
      Accessible.name: pickerCard.strings.pickerPlaceholder
      onEdited: function(v) { pickerCard.pathEdited(v) }
      onAccepted: pickerCard.previewRequested()
      onCanceled: pickerCard.cancelRequested()
      // Same count as the editor fields: the key catcher stays blocked while
      // this field types.
      onActiveFocusChanged: pickerCard.fieldFocusChanged(activeFocus ? 1 : -1)
    }
  }
}
