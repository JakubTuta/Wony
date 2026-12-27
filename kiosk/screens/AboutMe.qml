import QtQuick
import "../theme"
import "../state"
import "../components"

// What Wony remembers about you, to correct or forget. Both run the `remember`
// job, the same one a sentence to Wony would.
Item {
    id: root

    readonly property Panel facts: Panel { key: "facts"; active: true }
    readonly property var list: facts.data && facts.data.facts ? facts.data.facts : []
    readonly property int guessed: list.filter(function (fact) { return fact.auto }).length
    property var editing: null

    readonly property string summary: {
        if (!facts.loaded)
            return "Loading…"
        if (facts.error)
            return String(facts.error)
        if (list.length === 0)
            return "Nothing yet. Tell Wony to remember something."
        if (guessed === 0)
            return "All of these you asked Wony to remember."
        return guessed + " of " + list.length + " Wony worked out on its own. Correcting one makes it yours."
    }

    function topic(key) {
        return key.replace(/_/g, " ")
    }

    function change(args) {
        var panel = root.facts
        Api.invokeJob("remember", args, function (response) {
            if (!response.ok)
                Ui.toast(response.error || response.result || "That did not work.")
            panel.refresh()
        })
    }

    function forget(fact) {
        var page = root
        Ui.confirm({
            title: "Forget this?",
            sig: fact.value,
            yesLabel: "Forget",
            onConfirm: function () { page.change({ action: "forget", topic: fact.key }) }
        })
    }

    Scroller {
        id: scroller
        anchors.fill: parent
        contentHeight: rows.implicitHeight + 24

        Column {
            id: rows
            x: 12
            y: 12
            width: scroller.width - 24
            spacing: 6

            Txt {
                width: parent.width
                leftPadding: 8
                bottomPadding: 6
                text: root.summary
                color: Theme.muted
                font.pixelSize: 17
                wrapMode: Text.Wrap
            }

            Repeater {
                model: root.list

                Rectangle {
                    id: row
                    required property var modelData
                    width: rows.width
                    height: Math.max(body.implicitHeight, 56) + 28
                    radius: 16
                    color: Theme.surface2

                    Column {
                        id: body
                        x: 16
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width - 32 - buttons.width - 16
                        spacing: 4

                        Txt {
                            width: parent.width
                            text: root.topic(row.modelData.key).toUpperCase()
                                  + (row.modelData.auto ? "  ·  WORKED OUT" : "")
                            elide: Text.ElideRight
                            color: row.modelData.auto ? Theme.accent : Theme.muted
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                            font.letterSpacing: 1
                        }
                        Txt {
                            width: parent.width
                            text: row.modelData.value
                            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                            font.pixelSize: 20
                            lh: 1.25
                        }
                    }

                    Row {
                        id: buttons
                        anchors.right: parent.right
                        anchors.rightMargin: 16
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 12

                        TextButton {
                            objectName: "correctFact"
                            height: 56
                            color: Theme.panel
                            text: "Correct"
                            textSize: 18
                            hPad: 20
                            onClicked: root.editing = row.modelData
                        }
                        TextButton {
                            objectName: "forgetFact"
                            height: 56
                            color: Theme.panel
                            text: "Forget"
                            textSize: 18
                            hPad: 20
                            onClicked: root.forget(row.modelData)
                        }
                    }
                }
            }
        }
    }

    Loader {
        active: root.editing !== null
        sourceComponent: FactSheet {
            fact: root.editing
            topicName: root.topic(root.editing.key)
            onSaved: function (value) {
                root.change({ action: "save", topic: root.editing.key, fact: value })
                root.editing = null
            }
            onClosed: root.editing = null
        }
    }
}
