import QtQuick
import "../theme"
import "../state"

// The four tabs along the bottom. Settings and Accounts live behind the gear.
Item {
    id: root

    property string tab: "home"
    signal changed(string next)

    height: 112

    // Smart home and Music only exist while their feature is on; until the
    // server says which are, every tab shows.
    readonly property var tabs: [
        { id: "home", label: "Home", needs: "" },
        { id: "smarthome", label: "Smart home", needs: "devices" },
        { id: "music", label: "Music", needs: "music" },
        { id: "macros", label: "Macros", needs: "" }
    ].filter(function (t) {
        return t.needs === "" || Wony.panels === null || Wony.panels.indexOf(t.needs) !== -1
    })

    Row {
        x: 32
        width: parent.width - 64
        height: 92
        spacing: 12

        Repeater {
            model: root.tabs

            Pressable {
                id: item
                required property var modelData
                objectName: "tab-" + modelData.id
                readonly property bool active: root.tab === modelData.id
                width: (parent.width - (root.tabs.length - 1) * 12) / root.tabs.length
                height: 92
                radius: 24
                color: active ? Theme.surface2 : "transparent"
                onClicked: root.changed(modelData.id)

                Row {
                    anchors.centerIn: parent
                    spacing: 12

                    Rectangle {
                        anchors.verticalCenter: parent.verticalCenter
                        width: 12
                        height: 12
                        radius: 6
                        color: item.active ? Theme.accent : "transparent"
                    }
                    Txt {
                        text: item.modelData.label
                        color: item.active ? Theme.text : Theme.muted
                        font.pixelSize: 23
                        font.weight: Font.Bold
                    }
                }
            }
        }
    }
}
