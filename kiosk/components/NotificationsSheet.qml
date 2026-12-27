import QtQuick
import "../theme"
import "../state"
import "../lib/watchers.mjs" as Watchers

// The bell's list, dropping from the top right, with what Wony was asked to
// watch for underneath. A tap outside closes it.
Scrim {
    id: root

    signal closed()

    // Read when the sheet opens, and again after stopping one.
    readonly property Panel watching: Panel { key: "watches"; active: true }
    readonly property var watches: watching.data && watching.data.watches ? watching.data.watches : []

    function snooze(id) {
        Api.invokeJob("manage_reminders", { action: "snooze", id_or_text: String(id) }, function (response) {
            if (response.ok && String(response.result).indexOf("Snoozed") === 0)
                Wony.ack(id)
        })
    }

    function stopWatching(id) {
        var sheet = root
        Api.invokeJob("watch_for", { action: "remove", id_or_text: id }, function () {
            sheet.watching.refresh()
        })
    }

    onDismissed: root.closed()

    Rectangle {
        x: parent.width - width - 32
        y: 100
        width: 560
        height: column.implicitHeight + 56
        radius: Theme.radiusSheet
        color: Theme.surface

        MouseArea { anchors.fill: parent }

        Column {
            id: column
            x: 28
            y: 28
            width: parent.width - 56
            spacing: 16

            Txt {
                text: "NOTIFICATIONS"
                color: Theme.muted
                font.pixelSize: 15
                font.weight: Font.DemiBold
                font.letterSpacing: 1.5
            }

            Txt {
                visible: Wony.notifications.length === 0
                topPadding: 12
                bottomPadding: 12
                text: "All caught up."
                color: Theme.muted
                font.pixelSize: 21
            }

            Scroller {
                visible: Wony.notifications.length > 0 || root.watches.length > 0
                width: parent.width
                height: Math.min(560, list.implicitHeight)
                contentHeight: list.implicitHeight

                Column {
                    id: list
                    width: parent.width
                    spacing: 16

                    Repeater {
                        model: Wony.notifications

                        Rectangle {
                            id: row
                            required property var modelData
                            readonly property bool snoozable: Watchers.canSnooze(modelData)
                            width: list.width
                            height: Math.max(body.implicitHeight, 64) + 36
                            radius: 22
                            color: Theme.surface2

                            Column {
                                id: body
                                x: 20
                                anchors.verticalCenter: parent.verticalCenter
                                width: parent.width - 40 - (dismiss.visible ? dismiss.width + 16 : 0)
                                spacing: 4

                                Txt {
                                    width: parent.width
                                    text: row.modelData.text
                                    wrapMode: Text.Wrap
                                    font.pixelSize: 21
                                    font.weight: Font.DemiBold
                                    lh: 1.25
                                }
                                Txt {
                                    width: parent.width
                                    text: Watchers.sourceLabel(row.modelData.source)
                                    elide: Text.ElideRight
                                    color: Theme.muted
                                    font.pixelSize: 16
                                }
                                // Two buttons beside the text would squeeze it, so they go under it.
                                Row {
                                    visible: row.snoozable
                                    topPadding: 8
                                    spacing: 12

                                    TextButton {
                                        objectName: "snooze"
                                        color: Theme.panel
                                        text: "Snooze 10 min"
                                        textSize: 18
                                        hPad: 20
                                        onClicked: root.snooze(row.modelData.id)
                                    }
                                    TextButton {
                                        color: Theme.panel
                                        text: "Dismiss"
                                        textSize: 18
                                        hPad: 20
                                        onClicked: Wony.ack(row.modelData.id)
                                    }
                                }
                            }

                            TextButton {
                                id: dismiss
                                visible: row.modelData.id !== null && !row.snoozable
                                anchors.right: parent.right
                                anchors.rightMargin: 20
                                anchors.verticalCenter: parent.verticalCenter
                                radius: 20
                                color: Theme.panel
                                text: "Dismiss"
                                textSize: 18
                                hPad: 20
                                onClicked: Wony.ack(row.modelData.id)
                            }
                        }
                    }

                    Txt {
                        visible: root.watches.length > 0
                        topPadding: 8
                        text: "WATCHING FOR"
                        color: Theme.muted
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                        font.letterSpacing: 1.5
                    }

                    Repeater {
                        model: root.watches

                        Rectangle {
                            id: watch
                            required property var modelData
                            width: list.width
                            height: Math.max(what.implicitHeight, 64) + 24
                            radius: 22
                            color: Theme.surface2

                            Txt {
                                id: what
                                x: 20
                                anchors.verticalCenter: parent.verticalCenter
                                width: parent.width - 40 - stop.width - 16
                                text: watch.modelData.text
                                wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                                font.pixelSize: 19
                                lh: 1.25
                            }
                            TextButton {
                                id: stop
                                objectName: "stopWatching"
                                anchors.right: parent.right
                                anchors.rightMargin: 20
                                anchors.verticalCenter: parent.verticalCenter
                                color: Theme.panel
                                text: "Stop"
                                textSize: 18
                                hPad: 20
                                onClicked: root.stopWatching(watch.modelData.id)
                            }
                        }
                    }
                }
            }
        }
    }
}
