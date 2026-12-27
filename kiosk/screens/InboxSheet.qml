import QtQuick
import "../theme"
import "../state"
import "../components"
import "../lib/time.mjs" as Time

// Unread mail from every mailbox together, newest first. Read-only: it shows who
// wrote and what about; reading or answering one is a request to Wony.
BottomSheet {
    id: root

    readonly property var inbox: Live.inbox.data
    // Moves the "5m" / "3h" labels along while the sheet is open.
    property int tick: 0

    objectName: "inboxSheet"
    title: "Inbox"
    subtitle: !inbox ? "" : inbox.unread_total === 1 ? "1 unread email" : inbox.unread_total + " unread emails"

    Component.onCompleted: Live.inbox.refresh()

    Timer {
        running: true
        repeat: true
        interval: 60000
        onTriggered: root.tick++
    }

    Txt {
        visible: root.inbox && root.inbox.error
        width: parent.width
        text: root.inbox && root.inbox.error ? root.inbox.error : ""
        color: Theme.warn
        wrapMode: Text.Wrap
        lh: 1.4
    }
    Txt {
        visible: root.inbox && !root.inbox.error && root.inbox.messages.length === 0
        width: parent.width
        text: "Nothing unread."
        color: Theme.muted
        lh: 1.4
    }

    Repeater {
        model: root.inbox && !root.inbox.error ? root.inbox.messages : []

        Rectangle {
            id: row
            required property var modelData
            width: parent.width
            height: info.implicitHeight + 24
            radius: 16
            color: Theme.surface2

            Column {
                id: info
                x: 16
                y: 12
                width: parent.width - 32
                spacing: 2

                Item {
                    width: parent.width
                    height: sender.implicitHeight

                    Txt {
                        id: sender
                        width: parent.width - when.width - 12
                        text: row.modelData.sender
                        elide: Text.ElideRight
                        font.weight: Font.DemiBold
                    }
                    Txt {
                        id: when
                        anchors.right: parent.right
                        text: { root.tick; return Time.ago(row.modelData.date) }
                        color: Theme.muted
                        font.pixelSize: 16
                    }
                }
                Txt {
                    width: parent.width
                    text: row.modelData.subject
                    elide: Text.ElideRight
                }
                Txt {
                    visible: row.modelData.snippet !== ""
                    width: parent.width
                    text: row.modelData.snippet
                    elide: Text.ElideRight
                    color: Theme.muted
                    font.pixelSize: 16
                }
            }
        }
    }
}
