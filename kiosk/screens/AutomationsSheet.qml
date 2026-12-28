import QtQuick
import "../theme"
import "../state"
import "../components"

// Things Wony does on its own when something happens (helpers/automation/automations.py):
// switch one off, or run it now. They are made by asking in words.
BottomSheet {
    id: root

    title: "Automations"
    subtitle: "What Wony does by itself when something happens"
    objectName: "automationsSheet"

    Timer {
        interval: 5000
        repeat: true
        running: true
        triggeredOnStart: true
        onTriggered: Live.refreshAutomations()
    }

    function say(message) {
        Ui.toast(message)
        Live.refreshAutomations()
    }

    function ran(automation) {
        if (!automation.last_run)
            return "Has not run yet"
        var when = Qt.formatDateTime(new Date(automation.last_run), "d MMM hh:mm")
        return "Ran " + when + (automation.last_result ? " · " + automation.last_result : "")
    }

    Repeater {
        model: Live.automations

        Rectangle {
            id: card
            required property var modelData
            width: parent.width
            height: body.implicitHeight + 36
            radius: 22
            color: Theme.surface2

            Column {
                id: body
                x: 20
                y: 18
                width: parent.width - 40
                spacing: 8

                Row {
                    width: parent.width
                    spacing: 16

                    Column {
                        width: parent.width - toggle.width - parent.spacing
                        spacing: 8

                        Txt {
                            width: parent.width
                            text: "When " + card.modelData.when
                            wrapMode: Text.Wrap
                            font.pixelSize: 21
                            font.weight: Font.Bold
                        }
                        Txt {
                            width: parent.width
                            text: card.modelData.does
                            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                            font.pixelSize: 19
                            lh: 1.3
                        }
                        Txt {
                            width: parent.width
                            text: root.ran(card.modelData)
                            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                            color: Theme.muted
                            font.pixelSize: 17
                        }
                    }
                    ToggleSwitch {
                        id: toggle
                        objectName: "automationSwitch"
                        checked: card.modelData.enabled
                        onClicked: Api.switchAutomation(card.modelData.id, !card.modelData.enabled, root.say)
                    }
                }
                TextButton {
                    objectName: "automationRun"
                    color: Theme.panel
                    text: "Run now"
                    textSize: 18
                    hPad: 20
                    onClicked: {
                        Ui.toast("Running it…")
                        Api.runAutomation(card.modelData.id, root.say)
                    }
                }
            }
        }
    }
}
