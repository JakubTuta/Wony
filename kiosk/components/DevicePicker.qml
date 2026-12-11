import QtQuick
import "../theme"

// The Spotify devices to play on, one chip each. The dark chip is where music
// goes now; tapping another asks the screen to choose it.
Column {
    id: root

    property var devices: []
    signal chosen(string name)

    spacing: 16

    Txt {
        text: "PLAY ON"
        color: Theme.muted
        font.pixelSize: 15
        font.weight: Font.DemiBold
        font.letterSpacing: 1.5
    }

    Flow {
        width: parent.width
        spacing: 10

        Repeater {
            model: root.devices

            Pressable {
                id: device
                required property var modelData
                height: 60
                width: deviceName.implicitWidth + 40
                radius: 30
                color: modelData.selected ? Theme.text : Theme.surface
                onClicked: root.chosen(modelData.name)

                Txt {
                    id: deviceName
                    anchors.centerIn: parent
                    text: device.modelData.name
                    color: device.modelData.selected ? Theme.panel : Theme.text
                    font.pixelSize: 18
                    font.weight: Font.DemiBold
                }
            }
        }
        Txt {
            visible: root.devices.length === 0
            text: "No devices found."
            color: Theme.muted
            font.pixelSize: 16
        }
    }
}
