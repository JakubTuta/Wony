import QtQuick
import "../state"
import "../lib/time.mjs" as Time

// The black page that catches the tap that wakes the device. The touchscreen
// keeps reporting with the backlight off, so this covers everything to stop the
// tap landing on a tile nobody can see. Where no display backend works, this
// page is the whole of sleep.
Rectangle {
    id: root

    signal wake()

    color: "black"

    // A moment of visible text first, so a mistaken tap on Sleep has an obvious
    // way out and does not look like a crash.
    property bool hint: true

    Timer {
        running: true
        interval: 4000
        onTriggered: root.hint = false
    }

    MouseArea {
        anchors.fill: parent
        onClicked: root.wake()
    }

    Column {
        anchors.centerIn: parent
        spacing: 12

        Txt {
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Sleeping"
            color: "white"
            font.pixelSize: 30
            font.weight: Font.Bold
            lh: 1.15
            opacity: root.hint ? 0.6 : 0
            Behavior on opacity { NumberAnimation { duration: 1000 } }
        }
        Txt {
            anchors.horizontalCenter: parent.horizontalCenter
            color: "white"
            font.pixelSize: 15
            font.weight: Font.DemiBold
            opacity: root.hint ? 0.4 : 0
            Behavior on opacity { NumberAnimation { duration: 1000 } }
            text: Wony.sleep.wake_at
                ? "Waking at " + Time.clock(new Date(Wony.sleep.wake_at)) + " — or touch anywhere"
                : "Touch anywhere"
        }
    }
}
