import QtQuick
import "../theme"
import "../components"

// Correct one remembered fact with the on-screen keyboard.
BottomSheet {
    id: root

    required property var fact
    required property string topicName

    signal saved(string value)

    title: "Correct"
    subtitle: topicName

    function save() {
        var value = field.text.trim()
        if (value)
            root.saved(value)
    }

    Field {
        id: field
        objectName: "factField"
        width: parent.width
        multiline: true
        onEdited: function (next) { field.text = next }
        onAccepted: root.save()
        Component.onCompleted: {
            text = root.fact.value
            inner.forceActiveFocus()
            inner.cursorPosition = inner.length
        }
    }

    footer: [
        Pressable {
            objectName: "saveFact"
            width: parent.width
            height: 56
            radius: 28
            color: Theme.accent
            opacity: enabled ? 1 : 0.5
            enabled: field.text.trim() !== ""
            onClicked: root.save()

            Txt {
                anchors.centerIn: parent
                color: Theme.accentInk
                text: "Save"
            }
        }
    ]
}
