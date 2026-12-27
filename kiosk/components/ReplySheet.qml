import QtQuick
import "../theme"

// What the assistant answered to a tap, in words big enough to read from across
// the room: the panel has no chat transcript to put it in. A tap outside closes
// it; closing before the answer arrives drops the answer.
Scrim {
    id: root

    // { title, text, busy, failed }
    required property var reply
    signal closed()

    objectName: "replySheet"
    z: 42
    onDismissed: root.closed()

    Rectangle {
        id: card
        objectName: "replyCard"
        anchors.centerIn: parent
        width: 900
        height: column.implicitHeight + 72
        radius: Theme.radiusSheet
        color: Theme.surface

        Appear { target: card; rise: 24; duration: 240 }

        MouseArea { anchors.fill: parent }

        Column {
            id: column
            x: 36
            y: 36
            width: parent.width - 72
            spacing: 20

            Txt {
                text: "ROUTINE"
                color: Theme.accent
                font.pixelSize: 15
                font.weight: Font.DemiBold
                font.letterSpacing: 1.5
            }
            Txt {
                width: parent.width
                text: root.reply.title
                font.pixelSize: 38
                font.weight: Font.Bold
                font.capitalization: Font.Capitalize
                elide: Text.ElideRight
                lh: 1.15
            }

            Row {
                visible: root.reply.busy
                spacing: 12

                Spinner {
                    anchors.verticalCenter: parent.verticalCenter
                    size: 26
                    color: Theme.muted
                }
                Txt {
                    text: "Working on it…"
                    color: Theme.muted
                    font.pixelSize: 28
                }
            }

            Scroller {
                visible: !root.reply.busy
                width: parent.width
                // Long answers scroll inside the card instead of growing past the frame.
                height: Math.min(380, answer.implicitHeight)
                contentHeight: answer.implicitHeight

                Txt {
                    id: answer
                    objectName: "replyText"
                    width: parent.width
                    text: root.reply.text
                    color: root.reply.failed ? Theme.warn : Theme.text
                    font.pixelSize: 30
                    lh: 1.4
                    wrapMode: Text.Wrap
                }
            }

            TextButton {
                width: parent.width
                height: 88
                radius: 24
                color: root.reply.busy ? Theme.surface2 : Theme.accent
                textColor: root.reply.busy ? Theme.text : Theme.accentInk
                text: "Close"
                textSize: 26
                textWeight: Font.Bold
                onClicked: root.closed()
            }
        }
    }
}
