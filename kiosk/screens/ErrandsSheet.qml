import QtQuick
import "../theme"
import "../state"
import "../components"

// Long jobs running in the background (helpers/automation/errands.py): how far each is,
// what it asks before changing anything, and what it found.
BottomSheet {
    id: root

    title: "Errands"
    subtitle: "Ask Wony for something long, and it asks here before changing anything"
    objectName: "errandsSheet"

    readonly property var labels: ({
        queued: "Waiting to start", running: "Working", waiting: "Needs your answer",
        done: "Done", failed: "Failed", stopped: "Stopped",
    })

    Timer {
        interval: 3000
        repeat: true
        running: true
        triggeredOnStart: true
        onTriggered: Live.refreshErrands()
    }

    function answer(id, yes) {
        Api.answerErrand(id, yes, function (message) {
            Ui.toast(message)
            Live.refreshErrands()
        })
    }

    Txt {
        visible: Live.errands.length === 0
        topPadding: 12
        bottomPadding: 24
        text: "No errands."
        color: Theme.muted
        font.pixelSize: 21
    }

    Repeater {
        model: Live.errands

        Rectangle {
            id: card
            required property var modelData
            readonly property bool open: ["queued", "running", "waiting"].indexOf(modelData.status) >= 0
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

                Txt {
                    width: parent.width
                    text: card.modelData.goal
                    wrapMode: Text.Wrap
                    font.pixelSize: 21
                    font.weight: Font.Bold
                }
                Txt {
                    width: parent.width
                    text: root.labels[card.modelData.status]
                        + (card.modelData.cost >= 0.005 ? " · $" + card.modelData.cost.toFixed(2) : "")
                    color: card.modelData.status === "waiting" ? Theme.accent : Theme.muted
                    font.pixelSize: 17
                    font.weight: Font.DemiBold
                }

                Repeater {
                    model: card.open ? card.modelData.plan : []

                    Txt {
                        required property var modelData
                        required property int index
                        width: body.width
                        text: (index < card.modelData.step ? "✓  " : (index + 1) + ".  ") + modelData
                        wrapMode: Text.Wrap
                        color: index < card.modelData.step ? Theme.muted : Theme.text
                        font.pixelSize: 18
                    }
                }

                Repeater {
                    model: card.modelData.questions

                    Column {
                        id: question
                        required property var modelData
                        width: body.width
                        topPadding: 8
                        spacing: 10

                        Txt {
                            width: parent.width
                            text: "May I run " + question.modelData.text + "?"
                            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                            font.pixelSize: 20
                            font.weight: Font.DemiBold
                        }
                        Row {
                            spacing: 12

                            TextButton {
                                objectName: "errandYes"
                                color: Theme.accent
                                textColor: Theme.accentInk
                                text: "Yes"
                                onClicked: root.answer(question.modelData.id, true)
                            }
                            TextButton {
                                objectName: "errandNo"
                                color: Theme.panel
                                text: "No"
                                onClicked: root.answer(question.modelData.id, false)
                            }
                        }
                    }
                }

                Txt {
                    visible: card.modelData.result !== ""
                    width: parent.width
                    text: card.modelData.result
                    wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                    font.pixelSize: 19
                    lh: 1.3
                }

                TextButton {
                    objectName: "errandStop"
                    visible: card.open
                    color: Theme.panel
                    text: "Stop"
                    textSize: 18
                    hPad: 20
                    onClicked: Api.stopErrand(card.modelData.id, function (message) {
                        Ui.toast(message)
                        Live.refreshErrands()
                    })
                }
            }
        }
    }
}
