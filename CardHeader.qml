import QtQuick
import qs.Commons
import qs.Ui

// Header: title, counts, actions. Pure view: every flag it renders and every
// action it reports stay owned by Panel.qml.
//
// The shell Button has no image slot (its iconText is a Nerd Font glyph), so
// each action supplies the tabler icon in an inner Row while Button keeps
// owning every state visual. The width override mirrors Button's own
// label-based sizing math over that row. The caption lives in the tooltip.
Item {
  id: cardHeader

  // Rendered state (owned by Panel.qml).
  property bool pickerOpen: false
  property bool busyList: false
  property bool busyUpdates: false
  // The apps a batch update would touch: the Update-all button is enabled
  // exactly while this is not empty.
  property var pendingIds: []
  property bool pinned: false
  property string subtitleText: ""
  property var strings
  property color foreground
  property color dim
  property string fontFamily
  property real controlHeight

  // The [Integrate] button toggles the picker; refresh/check-updates run their
  // verbs; update-all opens the consent card; pin flips the overlay into a
  // floating window; settings toggles the settings card. All handled by the
  // panel.
  signal integrateClicked()
  signal refreshClicked()
  signal checkUpdatesClicked()
  signal updateAllClicked()
  signal pinToggled()
  signal settingsClicked()

  // Keyboard focus API for Panel.qml's focus chain (new, additive):
  //   focusable: true means this header participates in traversal.
  //   focusAction(index) focuses 0=integrate, 1=refresh, 2=check updates,
  //   3=update all, 4=pin, 5=settings; returns false for out-of-range or
  //   disabled controls.
  //   focusFirstAction() focuses the first enabled action.
  property bool focusable: true

  function focusAction(index) {
    var actions = [integrateButton, refreshButton, checkUpdatesButton,
                   updateAllButton, pinButton, settingsButton]
    if (index < 0 || index >= actions.length) return false
    var target = actions[index]
    if (!target || !target.visible || !target.enabled) return false
    target.forceActiveFocus()
    return true
  }

  function focusFirstAction() {
    for (var i = 0; i < 6; i++) {
      if (focusAction(i)) return true
    }
    return false
  }

  // L13: Button keeps _reservedBorderLeft/Right private (the largest border
  // any state can paint, so hover/focus never relayouts neighbours). Recompute
  // that public layout formula with Border's public helpers instead of reading
  // the shell's underscore members.
  function reservedBorderSide(button, side) {
    var focusSpec = Border.controlSpec("focus", button.foreground, button.accent)
    var hoverSpec = Border.controlSpec("hover-cursor", button.foreground, button.accent)
    var selectedSpec = Border.controlSpec("selected", button.foreground, button.accent)
    var normalSpec = Border.controlSpec("normal", button.foreground, button.accent)
    var measure = side === "left" ? Border.left : Border.right
    return Math.max(
      button.focusable ? measure(focusSpec) : 0,
      measure(hoverSpec),
      measure(selectedSpec),
      button.bordered ? measure(normalSpec) : 0)
  }

  function buttonWidth(button, contentWidth) {
    return contentWidth + button.horizontalPadding * 2
      + reservedBorderSide(button, "left")
      + reservedBorderSide(button, "right")
  }

  width: parent.width
  implicitHeight: headerRow.implicitHeight

  Item {
    id: headerRow
    anchors.left: parent.left
    anchors.right: parent.right
    implicitHeight: Math.max(headerText.implicitHeight, actionsRow.implicitHeight)

    Column {
      id: headerText
      spacing: Style.spacing.xxs
      anchors.left: parent.left
      anchors.verticalCenter: parent.verticalCenter

      Text {
        text: cardHeader.strings.panelTitle
        textFormat: Text.PlainText
        color: cardHeader.foreground
        font.family: cardHeader.fontFamily
        font.pixelSize: Style.font.heading
        font.bold: true
      }

      Text {
        text: cardHeader.subtitleText
        textFormat: Text.PlainText
        color: cardHeader.dim
        font.family: cardHeader.fontFamily
        font.pixelSize: Style.font.caption
      }
    }

    Row {
      id: actionsRow
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.spacing.controlGap

    Button {
      id: integrateButton
      text: ""
      focusable: true
      anchors.verticalCenter: parent.verticalCenter
      foreground: cardHeader.foreground
      accent: Color.accent
      fontFamily: cardHeader.fontFamily
      fontSize: Style.font.bodySmall
      implicitHeight: cardHeader.controlHeight
      tooltipText: (cardHeader.pickerOpen ? cardHeader.strings.pickerCancel
        : cardHeader.strings.integrate) + " (i)"
      implicitWidth: cardHeader.buttonWidth(integrateButton, integrateRow.implicitWidth)
      Accessible.role: Accessible.Button
      Accessible.name: tooltipText
      Accessible.focusable: true

      Row {
        id: integrateRow
        anchors.centerIn: parent
        spacing: Style.spacing.xs

        ThemeIcon {
          name: "plus"
          size: Style.font.icon
          strokeWidth: 1.75
          color: integrateButton.foreground
          anchors.verticalCenter: parent.verticalCenter
        }

        Text {
          text: cardHeader.pickerOpen
            ? cardHeader.strings.pickerCancel
            : cardHeader.strings.integrate
          textFormat: Text.PlainText
          color: integrateButton.foreground
          font.family: cardHeader.fontFamily
          font.pixelSize: Style.font.bodySmall
          anchors.verticalCenter: parent.verticalCenter
        }
      }

      onClicked: cardHeader.integrateClicked()
    }

    Button {
      id: refreshButton
      text: ""
      enabled: !cardHeader.busyList
      focusable: true
      anchors.verticalCenter: parent.verticalCenter
      foreground: cardHeader.foreground
      accent: Color.accent
      fontFamily: cardHeader.fontFamily
      fontSize: Style.font.bodySmall
      implicitHeight: cardHeader.controlHeight
      tooltipText: cardHeader.strings.refresh + " (r)"
      implicitWidth: cardHeader.buttonWidth(refreshButton, refreshRow.implicitWidth)
      Accessible.role: Accessible.Button
      Accessible.name: tooltipText
      Accessible.focusable: true

      Row {
        id: refreshRow
        anchors.centerIn: parent
        spacing: Style.spacing.xs

        ThemeIcon {
          name: "refresh"
          size: Style.font.icon
          strokeWidth: 1.75
          color: refreshButton.foreground
          anchors.verticalCenter: parent.verticalCenter
        }
      }

      onClicked: cardHeader.refreshClicked()
    }

    // Icon-only header button (tooltip carries the caption); same
    // Button+ThemeIcon row pattern as Integrate/Refresh above.
    Button {
      id: checkUpdatesButton
      text: ""
      enabled: !cardHeader.busyUpdates
      focusable: true
      anchors.verticalCenter: parent.verticalCenter
      foreground: cardHeader.foreground
      accent: Color.accent
      fontFamily: cardHeader.fontFamily
      fontSize: Style.font.bodySmall
      implicitHeight: cardHeader.controlHeight
      tooltipText: cardHeader.strings.checkUpdates + " (u)"
      implicitWidth: cardHeader.buttonWidth(checkUpdatesButton, checkUpdatesRow.implicitWidth)
      Accessible.role: Accessible.Button
      Accessible.name: tooltipText
      Accessible.focusable: true

      Row {
        id: checkUpdatesRow
        anchors.centerIn: parent
        spacing: Style.spacing.xs

        ThemeIcon {
          name: "cloud-download"
          size: Style.font.icon
          strokeWidth: 1.75
          color: checkUpdatesButton.foreground
          anchors.verticalCenter: parent.verticalCenter
        }
      }

      onClicked: cardHeader.checkUpdatesClicked()
    }

    // "Update all": one action for every pending app, reusing the row's
    // arrow-up icon. The click only OPENS the consent card; nothing is spawned
    // until the user accepts it.
    Button {
      id: updateAllButton
      text: ""
      visible: cardHeader.pendingIds.length > 0
      enabled: cardHeader.pendingIds.length > 0
      focusable: true
      anchors.verticalCenter: parent.verticalCenter
      foreground: cardHeader.foreground
      accent: Color.accent
      fontFamily: cardHeader.fontFamily
      fontSize: Style.font.bodySmall
      implicitHeight: cardHeader.controlHeight
      tooltipText: cardHeader.pendingIds.length > 0
        ? cardHeader.strings.updateAllTooltip + " (" + cardHeader.pendingIds.length + ")"
        : cardHeader.strings.updateAllTooltip
      implicitWidth: cardHeader.buttonWidth(updateAllButton, updateAllRow.implicitWidth)
      Accessible.role: Accessible.Button
      Accessible.name: tooltipText
      Accessible.focusable: true

      Row {
        id: updateAllRow
        anchors.centerIn: parent
        spacing: Style.spacing.xs

        ThemeIcon {
          name: "arrow-up"
          size: Style.font.icon
          strokeWidth: 1.75
          color: updateAllButton.enabled
            ? Color.accent
            : cardHeader.dim
          anchors.verticalCenter: parent.verticalCenter
        }
      }

      onClicked: cardHeader.updateAllClicked()
    }

    // Thin vertical divider separating the update cluster from pin/settings.
    Rectangle {
      width: 1
      height: Math.max(1, cardHeader.controlHeight * 0.6)
      anchors.verticalCenter: parent.verticalCenter
      color: Util.alpha(cardHeader.dim, 0.4)
    }

    // Pin toggle: flips the overlay into a compact floating window
    // (session-only).
    Button {
      id: pinButton
      text: ""
      focusable: true
      anchors.verticalCenter: parent.verticalCenter
      foreground: cardHeader.foreground
      accent: Color.accent
      fontFamily: cardHeader.fontFamily
      fontSize: Style.font.bodySmall
      implicitHeight: cardHeader.controlHeight
      tooltipText: cardHeader.pinned ? cardHeader.strings.pinTooltipUnpin : cardHeader.strings.pinTooltip
      implicitWidth: cardHeader.buttonWidth(pinButton, pinRow.implicitWidth)
      Accessible.role: Accessible.Button
      Accessible.name: tooltipText
      Accessible.focusable: true

      Row {
        id: pinRow
        anchors.centerIn: parent
        spacing: Style.spacing.xs

        ThemeIcon {
          name: "pin"
          size: Style.font.icon
          strokeWidth: 1.75
          color: cardHeader.pinned ? Color.accent : pinButton.foreground
          anchors.verticalCenter: parent.verticalCenter
        }
      }

      onClicked: cardHeader.pinToggled()
    }

    // Settings gear: toggles the settings card below.
    Button {
      id: settingsButton
      text: ""
      focusable: true
      anchors.verticalCenter: parent.verticalCenter
      foreground: cardHeader.foreground
      accent: Color.accent
      fontFamily: cardHeader.fontFamily
      fontSize: Style.font.bodySmall
      implicitHeight: cardHeader.controlHeight
      tooltipText: cardHeader.strings.settingsTitle
      implicitWidth: cardHeader.buttonWidth(settingsButton, settingsRow.implicitWidth)
      Accessible.role: Accessible.Button
      Accessible.name: tooltipText
      Accessible.focusable: true

      Row {
        id: settingsRow
        anchors.centerIn: parent
        spacing: Style.spacing.xs

        ThemeIcon {
          name: "settings"
          size: Style.font.icon
          strokeWidth: 1.75
          color: settingsButton.foreground
          anchors.verticalCenter: parent.verticalCenter
        }
      }

      onClicked: cardHeader.settingsClicked()
    }
    }
  }
}
