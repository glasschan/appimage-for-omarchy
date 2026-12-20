import QtQuick
import qs.Commons
import qs.Ui
import "lib/Model.js" as Model

// One installed-app row plus its inline per-app source editor. Pure view:
// the listing item arrives as `modelData`, every rendered flag is a property,
// and every action is reported as a signal the panel handles.
//
// Row meta prints on separate bounded, elided StyledText lines from
// metaText(). A Row of separate Texts is forbidden here: it has no width bound
// and would paint over the action buttons.
//
// Text entry goes through SafeTextField: no native editable input may exist
// even while its card is open, because the Qt 6.12 clipboard hook arms on
// every readOnly: false QQuickTextInput. The Repeater's model is row-gated, so
// a hidden editor card never instantiates a field at all.
Column {
  id: rowOuter

  // The listing item. NOT a `required` property: this component is the
  // Repeater's delegate and this Qt does not auto-initialize required
  // delegate properties.
  property var modelData

  // Rendered state (owned by Panel.qml). jobActive is THIS row's active
  // background job; progressLabel is its live progress line ("").
  property bool jobActive: false
  property string progressLabel: ""
  // desktop_id whose Remove button is armed for the second click.
  property string confirmRemoveId: ""
  property bool busyRemove: false
  // Inline source editor state (panel-owned working copies).
  property string sourceEditId: ""
  property string sourceEditName: ""
  property string sourceEditManager: ""
  property var sourceEditValues: ({})
  property bool sourceBusy: false
  // Source prefill lifecycle + static-source warning (owned by Panel.qml).
  // Loading disables the fields/dropdown and Save; a failed prefill keeps Save
  // blocked so blank defaults can never overwrite stored config.
  property bool sourceLoading: false
  property bool sourcePrefillFailed: false
  property string sourceWarning: ""
  property string sourceError: ""
  property bool sourceUnsetArmed: false
  property var managerOptions: []
  property var strings
  property color foreground
  property color dim
  property color urgent
  property string fontFamily
  property real controlHeight

  // Row actions.
  signal launchRequested()
  signal updateRequested()
  signal removeRequested()
  signal removeCancelRequested()
  signal sourceEditRequested()
  signal sourceSaveRequested()
  signal sourceUnsetRequested()
  // Escape pressed inside a source editor field; the panel routes it through
  // routeEscape (dismiss cards/preview/picker, otherwise close the panel).
  signal sourceCancelRequested()
  // A field value changed (key, string value — bools travel as
  // "true"/"false").
  signal sourceValueChanged(string key, string value)
  // The manager dropdown picked a value (the panel swaps the field set).
  signal managerSelected(string value)
  // The dropdown's popup opened/closed; the panel mirrors it so the key
  // catcher stays blocked while the popup, outside this item tree, owns keys.
  signal popupOpenChanged(bool open)
  // Focus deltas from the Loader-created fields (the panel's key catcher
  // accumulates a focus count across every editable field).
  signal fieldFocusChanged(int delta)

  // Keyboard focus API for Panel.qml's focus chain (new, additive):
  //   focusable: true means this row participates in traversal.
  //   focusRow() focuses the row's launch surface (Enter/Space launches).
  //   focusAction(index) focuses 0=launch, 1=update, 2=source edit,
  //   3=remove/confirm-remove; returns false when that control is hidden or
  //   disabled.
  //   focusDefaultAction() focuses the launch action.
  property bool focusable: true

  function focusControl(control) {
    if (!control || !control.visible || !control.enabled) return false
    control.forceActiveFocus()
    return true
  }

  function focusRow() {
    rowLaunchArea.forceActiveFocus()
    return true
  }

  function focusLaunch() {
    return focusControl(launchButton)
  }

  function focusUpdate() {
    return focusControl(updateButton)
  }

  function focusSourceEdit() {
    return focusControl(sourceRowButton)
  }

  function focusRemove() {
    if (rowOuter.confirmRemoveId === rowOuter.modelData.id) {
      return focusControl(removeConfirmButton)
    }
    return focusControl(removeButton)
  }

  function focusAction(index) {
    if (index === 0) return focusLaunch()
    if (index === 1) return focusUpdate()
    if (index === 2) return focusSourceEdit()
    if (index === 3) return focusRemove()
    return false
  }

  function focusDefaultAction() {
    return focusLaunch()
  }

  // MF16: render the manager class through Model.managersByName()/labelKey
  // with the raw manager name as fallback (newer backend manager).
  function managerLabel(managerName) {
    var raw = String(managerName === null || managerName === undefined
      ? "" : managerName)
    if (raw === "") return ""
    var info = Model.managersByName()[raw]
    var label = ""
    if (info && info.labelKey && rowOuter.strings
        && rowOuter.strings[info.labelKey] !== undefined) {
      label = String(rowOuter.strings[info.labelKey])
    }
    return label !== "" ? label : raw
  }

  width: parent.width
  spacing: Style.spacing.xs

  // MF7/L13: local wrapper for the shell's icon-only PanelActionButton.
  //  - reads only public PanelActionButton API (`hovered`/`hasCursor`) instead
  //    of its private `_hot`, so hover/focus colors survive shell changes;
  //  - exposes the action as a focusable, named accessibility Button;
  //  - carries the optional "update in progress" arrow animation.
  component RowActionButton: PanelActionButton {
    id: actionButton
    property string iconName: ""
    property bool pointerHovered: false
    property bool busy: false
    focusable: true
    onHovered: function(isHovered) { pointerHovered = isHovered }
    Accessible.role: Accessible.Button
    Accessible.name: tooltipText
    Accessible.focusable: true

    readonly property color iconColor: actionButton.enabled
      ? ((actionButton.pointerHovered || actionButton.hasCursor)
          ? actionButton.hoverColor : actionButton.foreground)
      : Util.alpha(actionButton.foreground, 0.4)

    ThemeIcon {
      id: actionIcon
      anchors.centerIn: parent
      name: actionButton.iconName
      size: actionButton.fontSize
      strokeWidth: 1.75
      color: actionButton.iconColor
      transform: Translate {
        id: iconShift
        y: 0
      }

      // Slide+fade loop for an active update job: the arrow floats out the top
      // and slides back into place, "moving up" without spinning.
      SequentialAnimation {
        running: actionButton.busy
        loops: Animation.Infinite

        ParallelAnimation {
          NumberAnimation {
            target: iconShift
            property: "y"
            from: 0
            to: -actionIcon.height * 0.35
            duration: 220
            easing.type: Easing.InQuad
          }
          NumberAnimation {
            target: actionIcon
            property: "opacity"
            from: 1
            to: 0
            duration: 220
            easing.type: Easing.InQuad
          }
        }

        PropertyAction {
          target: iconShift
          property: "y"
          value: actionIcon.height * 0.35
        }

        ParallelAnimation {
          NumberAnimation {
            target: iconShift
            property: "y"
            from: actionIcon.height * 0.35
            to: 0
            duration: 220
            easing.type: Easing.OutQuad
          }
          NumberAnimation {
            target: actionIcon
            property: "opacity"
            from: 0
            to: 1
            duration: 220
            easing.type: Easing.OutQuad
          }
        }

        PauseAnimation { duration: 120 }

        onRunningChanged: if (!running) {
          iconShift.y = 0
          actionIcon.opacity = 1
        }
      }
    }
  }

  // Assemble one row line's segments into a single StyledText: every dynamic
  // fragment is escaped (Model.escapeHtml) and accent segments carry the
  // accent colour.
  function metaText(segs) {
    var parts = []
    for (var i = 0; i < segs.length; i++) {
      parts.push('<span style="color:'
        + (segs[i].accent ? Color.accent : rowOuter.dim)
        + '">'
        + Model.escapeHtml(segs[i].text)
        + "</span>")
    }
    return parts.join(" ")
  }

  BorderSurface {
    id: itemRow
    width: parent.width
    implicitHeight: rowContent.implicitHeight + Style.spacing.sm * 2
    radius: Style.cornerRadius
    color: rowLaunchArea.containsMouse
      ? Util.alpha(Color.accent, 0.08)
      : Style.normalFillFor(rowOuter.foreground, Color.accent, rowOuter.urgent)
    borderSpec: rowLaunchArea.activeFocus
      ? Border.controlSpec("focus", rowOuter.foreground, Color.accent)
      : rowLaunchArea.containsMouse
        ? Border.flat(Util.alpha(Color.accent, 0.35), Math.max(1, Style.normalBorderWidth))
        : Border.none()

    // Clicking anywhere on the card (outside the action buttons, which stack
    // above) launches the app. Focusable and named so the row itself is a
    // keyboard/accessibility launch target.
    MouseArea {
      id: rowLaunchArea
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      acceptedButtons: Qt.LeftButton
      activeFocusOnTab: true
      Accessible.role: Accessible.Button
      Accessible.name: rowOuter.strings
        ? rowOuter.strings.launch + (rowOuter.modelData && rowOuter.modelData.name
            ? ": " + rowOuter.modelData.name : "")
        : ""
      Accessible.focusable: true
      Keys.onReturnPressed: if (rowOuter.enabled) rowOuter.launchRequested()
      Keys.onEnterPressed: if (rowOuter.enabled) rowOuter.launchRequested()
      Keys.onSpacePressed: if (rowOuter.enabled) rowOuter.launchRequested()
      onClicked: rowOuter.launchRequested()
    }

    Item {
      id: rowContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.spacing.sm
      anchors.rightMargin: Style.spacing.sm
      implicitHeight: Math.max(textCol.implicitHeight,
        actionsRow.implicitHeight, iconSlot.height)

      Item {
        id: iconSlot
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        width: Style.font.body * 1.7
        height: width

      // Extracted icons only when the listing proved EACH candidate
      // sanitised by the CURRENT sanitiser (`icon_safe` is a per-candidate
      // verdict dict) and at the exact base the listing verified
      // (`iconBase`): the shell must never open an unproved file. A .png
      // that fails to DECODE falls through to the next candidate (png then
      // svg under the app's own .icons/, tabler glyph otherwise).
      Image {
        id: appIcon
        property int iconIndex: 0
        readonly property var iconCandidates: {
          var list = []
          var base = rowOuter.modelData.iconBase
          var verdicts = rowOuter.modelData.iconSafe
          if (base && verdicts && typeof verdicts === "object") {
            if (verdicts.png === true) {
              list.push(Util.fileUrl(base + ".png"))
            }
            if (verdicts.svg === true) {
              list.push(Util.fileUrl(base + ".svg"))
            }
          }
          return list
        }
        // A refresh can shrink the candidate list: reset the index so a stale
        // one cannot point past the new list.
        onIconCandidatesChanged: iconIndex = 0
        anchors.centerIn: parent
        visible: iconIndex < iconCandidates.length
        source: visible ? iconCandidates[iconIndex] : ""
        width: Style.font.body * 1.7
        height: width
        fillMode: Image.PreserveAspectFit
        asynchronous: true
        onStatusChanged: function(status) {
          if (status === Image.Error) iconIndex++
        }
      }

      ThemeIcon {
        visible: !appIcon.visible || appIcon.status === Image.Error
        anchors.centerIn: parent
        name: "cube-unfolded"
        size: Style.font.body * 1.7
        color: rowOuter.dim
      }
      }

      Column {
        id: textCol
        spacing: Style.spacing.xxs
        anchors.verticalCenter: parent.verticalCenter
        anchors.left: iconSlot.right
        anchors.right: actionsRow.left
        anchors.leftMargin: Style.spacing.sm
        anchors.rightMargin: Style.spacing.sm

        Text {
          text: rowOuter.modelData.name
          // Desktop-entry names are untrusted: never rich-detect them.
          textFormat: Text.PlainText
          color: rowOuter.foreground
          font.family: rowOuter.fontFamily
          font.pixelSize: Style.font.body
          font.bold: true
          elide: Text.ElideRight
          width: parent.width
        }

        // The row's IDENTITY line: the version and the running dot. ONE
        // bounded, elided Text.
        Text {
          width: parent.width
          visible: text !== ""
          textFormat: Text.StyledText
          elide: Text.ElideRight
          color: rowOuter.dim
          font.family: rowOuter.fontFamily
          font.pixelSize: Style.font.caption
          text: rowOuter.metaText(
            Model.rowIdentityMeta(rowOuter.modelData))
        }

        // The row's STATUS line: the pending release (or "cannot verify") only,
        // so the update status never reads as part of the version, and live job
        // progress stays on its own line. One bounded, elided Text like the
        // lines above.
        Text {
          width: parent.width
          visible: text !== ""
          textFormat: Text.StyledText
          elide: Text.ElideRight
          color: rowOuter.dim
          font.family: rowOuter.fontFamily
          font.pixelSize: Style.font.caption
          text: rowOuter.metaText(Model.rowStatusMeta(rowOuter.modelData))
        }

        // The row's live PROGRESS line: its own bounded, elided Text while the
        // row's job is active.
        Text {
          width: parent.width
          visible: rowOuter.jobActive && rowOuter.progressLabel !== ""
          textFormat: Text.StyledText
          elide: Text.ElideRight
          color: rowOuter.dim
          font.family: rowOuter.fontFamily
          font.pixelSize: Style.font.caption
          text: rowOuter.metaText(
            Model.rowProgressMeta(rowOuter.progressLabel))
        }

        // Configured update source under the row's meta. Hidden while this
        // row's job runs so the live progress line takes its slot.
        Text {
          visible: !rowOuter.jobActive
          text: Model.sourceLine(rowOuter.modelData, rowOuter.strings)
          textFormat: Text.PlainText
          color: rowOuter.dim
          font.family: rowOuter.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
          width: parent.width
        }
      }

      Row {
        id: actionsRow
        spacing: Style.spacing.xxs
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter

        // Launch as an icon-only action with a tooltip.
        RowActionButton {
          id: launchButton
          iconName: "player-play"
          tooltipText: rowOuter.strings.launch
          foreground: rowOuter.foreground
          hoverColor: Color.accent
          anchors.verticalCenter: parent.verticalCenter
          onClicked: rowOuter.launchRequested()
        }

        // One-click update, shown only once a pending release is known. Only
        // THIS row's button dims and loops its arrow while its job runs; other
        // rows update in parallel.
        RowActionButton {
          id: updateButton
          iconName: "arrow-up"
          // A source that cannot prove its artifact offers no update action:
          // the backend would refuse the install, so the row shows "cannot
          // verify" instead.
          visible: rowOuter.modelData.hasUpdate === true
            && rowOuter.modelData.installable !== false
          enabled: !rowOuter.jobActive
          busy: rowOuter.jobActive
          tooltipText: rowOuter.strings.updateAction
          foreground: rowOuter.foreground
          hoverColor: Color.accent
          fontFamily: rowOuter.fontFamily
          anchors.verticalCenter: parent.verticalCenter
          onClicked: rowOuter.updateRequested()
        }

        // Open this row's inline source editor.
        RowActionButton {
          id: sourceRowButton
          iconName: "settings"
          tooltipText: rowOuter.strings.sourceEditTooltip
          foreground: rowOuter.foreground
          hoverColor: Color.accent
          anchors.verticalCenter: parent.verticalCenter
          onClicked: rowOuter.sourceEditRequested()
        }

        // Two-click inline remove: first click arms "Remove?" on this row
        // only, second click runs it. Blocked while this row's update job runs:
        // the job is installing over the AppImage, so a remove would delete the
        // target under it.
        Button {
          id: removeConfirmButton
          visible: rowOuter.confirmRemoveId === rowOuter.modelData.id
          text: rowOuter.strings.removeConfirm
          anchors.verticalCenter: parent.verticalCenter
          foreground: rowOuter.urgent
          accent: rowOuter.urgent
          fontFamily: rowOuter.fontFamily
          fontSize: Style.font.caption
          implicitHeight: rowOuter.controlHeight
          enabled: !rowOuter.busyRemove && !rowOuter.jobActive
          focusable: true
          Accessible.role: Accessible.Button
          Accessible.name: rowOuter.strings.removeConfirm
          Accessible.focusable: true
          onClicked: rowOuter.removeRequested()
        }

        Button {
          id: removeCancelButton
          visible: rowOuter.confirmRemoveId === rowOuter.modelData.id
          text: rowOuter.strings.pickerCancel
          anchors.verticalCenter: parent.verticalCenter
          foreground: rowOuter.foreground
          accent: Color.accent
          fontFamily: rowOuter.fontFamily
          fontSize: Style.font.caption
          implicitHeight: rowOuter.controlHeight
          focusable: true
          Accessible.role: Accessible.Button
          Accessible.name: rowOuter.strings.pickerCancel
          Accessible.focusable: true
          onClicked: rowOuter.removeCancelRequested()
        }

        RowActionButton {
          id: removeButton
          iconName: "trash"
          visible: rowOuter.confirmRemoveId !== rowOuter.modelData.id
          // same per-row gate as the update button: only THIS row dims
          // while ITS job runs (other rows stay removable)
          enabled: !rowOuter.jobActive
          tooltipText: rowOuter.strings.removeTooltip
          foreground: rowOuter.foreground
          hoverColor: rowOuter.urgent
          fontFamily: rowOuter.fontFamily
          anchors.verticalCenter: parent.verticalCenter
          onClicked: rowOuter.removeRequested()
        }
      }
    }
  }

  // Inline editor under the row whose gear was clicked: the app name fixes
  // context, the manager dropdown swaps the field set from Model.MANAGERS.
  BorderSurface {
    width: parent.width
    visible: rowOuter.sourceEditId === rowOuter.modelData.id
    implicitHeight: visible ? sourceEditCol.implicitHeight + Style.spacing.xl * 2 : 0
    color: Util.alpha(Color.accent, 0.06)
    borderSpec: Border.flat(Util.alpha(Color.accent, 0.25), Math.max(1, Style.normalBorderWidth))
    radius: Style.cornerRadius

    Column {
      id: sourceEditCol
      width: parent.width - Style.spacing.xl * 2
      anchors.centerIn: parent
      spacing: Style.spacing.xs

      Text {
        text: rowOuter.sourceEditName
        textFormat: Text.PlainText
        color: rowOuter.foreground
        font.family: rowOuter.fontFamily
        font.pixelSize: Style.font.bodySmall
        font.bold: true
        elide: Text.ElideRight
        width: parent.width
      }

      Dropdown {
        id: sourceManagerDropdown
        label: rowOuter.strings.sourceManagerLabel
        width: parent.width
        options: rowOuter.managerOptions
        foreground: rowOuter.foreground
        accent: Color.accent
        fontFamily: rowOuter.fontFamily
        enabled: !rowOuter.sourceBusy && !rowOuter.sourceLoading
        onPopupOpenChanged: rowOuter.popupOpenChanged(sourceManagerDropdown.popupOpen)
        onChanged: function(value) {
          rowOuter.managerSelected(value)
        }

        // selectCurrent() writes `value` directly, which would sever a plain
        // value binding on the persisted delegate; a one-way Binding survives.
        Binding {
          target: sourceManagerDropdown
          property: "value"
          value: rowOuter.sourceEditManager
        }
      }

      Repeater {
        id: sourceFieldsRepeater
        // The model is global (the panel's sourceEditManager), so without the
        // row-visibility gate every other row's hidden editor card would
        // instantiate the same editable inputs. No field may exist while its
        // card is hidden.
        model: {
          if (rowOuter.sourceEditId !== rowOuter.modelData.id) return []
          var mgr = Model.managersByName()[rowOuter.sourceEditManager]
          return mgr ? mgr.fields : []
        }

        Loader {
          // Plain property + explicit assignment (see the modelData note
          // on rowOuter): required delegate properties are never
          // auto-initialized here.
          property var modelData: sourceFieldsRepeater.model[index]
          width: sourceEditCol.width
          sourceComponent: modelData.type === "bool"
            ? sourceBoolFieldComp : sourceStringFieldComp
          onLoaded: item.fieldKey = modelData.key
        }
      }

      Text {
        visible: rowOuter.sourceError !== ""
        text: rowOuter.sourceError
        textFormat: Text.PlainText
        color: rowOuter.urgent
        font.family: rowOuter.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
        width: parent.width
      }

      Text {
        visible: rowOuter.sourceWarning !== ""
        text: rowOuter.sourceWarning
        textFormat: Text.PlainText
        color: rowOuter.urgent
        font.family: rowOuter.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
        width: parent.width
      }

      Row {
        spacing: Style.spacing.xs

        Button {
          id: sourceSaveButton
          text: rowOuter.strings.sourceSave
          enabled: !rowOuter.sourceBusy && !rowOuter.sourceLoading
            && !rowOuter.sourcePrefillFailed
            && rowOuter.sourceEditManager !== ""
          focusable: true
          foreground: rowOuter.foreground
          accent: Color.accent
          fontFamily: rowOuter.fontFamily
          fontSize: Style.font.caption
          implicitHeight: rowOuter.controlHeight
          Accessible.role: Accessible.Button
          Accessible.name: rowOuter.strings.sourceSave
          Accessible.focusable: true
          onClicked: rowOuter.sourceSaveRequested()
        }

        Button {
          id: sourceUnsetButton
          text: rowOuter.sourceUnsetArmed
            ? rowOuter.strings.sourceUnsetConfirm
            : rowOuter.strings.sourceUnset
          enabled: !rowOuter.sourceBusy && !rowOuter.sourceLoading
          focusable: true
          foreground: rowOuter.foreground
          accent: rowOuter.sourceUnsetArmed ? rowOuter.urgent : Color.accent
          fontFamily: rowOuter.fontFamily
          fontSize: Style.font.caption
          implicitHeight: rowOuter.controlHeight
          Accessible.role: Accessible.Button
          Accessible.name: text
          Accessible.focusable: true
          onClicked: rowOuter.sourceUnsetRequested()
        }

        Button {
          id: sourceCancelButton
          text: rowOuter.strings.pickerCancel
          enabled: !rowOuter.sourceBusy && !rowOuter.sourceLoading
          focusable: true
          foreground: rowOuter.foreground
          accent: Color.accent
          fontFamily: rowOuter.fontFamily
          fontSize: Style.font.caption
          implicitHeight: rowOuter.controlHeight
          Accessible.role: Accessible.Button
          Accessible.name: rowOuter.strings.pickerCancel
          Accessible.focusable: true
          onClicked: rowOuter.sourceCancelRequested()
        }
      }
    }
  }

  // Source editor field templates: one Loader per MANAGERS field in the
  // editor above. Bool values are "true"/"false" strings so the Save argv
  // passes them through verbatim; the focus deltas tell the key catcher when
  // a field is typing.
  //
  // `value` mirrors sourceEditValues; `edited` writes it back storage-only
  // (the panel's setSourceValue never reassigns the object, so the value
  // binding never re-evaluates mid-typing).
  Component {
    id: sourceStringFieldComp

    Column {
      property string fieldKey: ""
      width: parent ? parent.width : 0
      spacing: Style.spacing.xxs

      Text {
        text: Model.fieldLabel(fieldKey)
        textFormat: Text.PlainText
        color: rowOuter.dim
        font.family: rowOuter.fontFamily
        font.pixelSize: Style.font.caption
      }

      SafeTextField {
        width: parent.width
        foreground: rowOuter.foreground
        accent: Color.accent
        font.family: rowOuter.fontFamily
        font.pixelSize: Style.font.bodySmall
        implicitHeight: Math.max(Style.spacing.controlHeight, Style.font.body + Style.spacing.controlPaddingY * 2)
        enabled: !rowOuter.sourceBusy && !rowOuter.sourceLoading
        value: rowOuter.sourceEditValues[fieldKey] || ""
        Accessible.name: Model.fieldLabel(fieldKey)
        onEdited: function(v) { rowOuter.sourceValueChanged(fieldKey, v) }
        onActiveFocusChanged: rowOuter.fieldFocusChanged(activeFocus ? 1 : -1)
        onCanceled: rowOuter.sourceCancelRequested()
      }
    }
  }

  Component {
    id: sourceBoolFieldComp

    Row {
      property string fieldKey: ""
      width: parent ? parent.width : 0
      spacing: Style.spacing.sm

      Text {
        text: Model.fieldLabel(fieldKey)
        textFormat: Text.PlainText
        color: rowOuter.foreground
        font.family: rowOuter.fontFamily
        font.pixelSize: Style.font.bodySmall
        anchors.verticalCenter: parent.verticalCenter
      }

      ToggleSwitch {
        checked: rowOuter.sourceEditValues[fieldKey] === "true"
        foreground: rowOuter.foreground
        accent: Color.accent
        enabled: !rowOuter.sourceBusy && !rowOuter.sourceLoading
        Accessible.name: Model.fieldLabel(fieldKey)
        anchors.verticalCenter: parent.verticalCenter
        onToggled: rowOuter.sourceValueChanged(fieldKey,
          rowOuter.sourceEditValues[fieldKey] === "true" ? "false" : "true")
      }
    }
  }
}
