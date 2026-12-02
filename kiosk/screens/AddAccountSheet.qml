import QtQuick
import "../theme"
import "../state"
import "../components"

// Name a new Google or Microsoft account and sign it in.
BottomSheet {
    id: root

    // { google: { label, problem }, microsoft: { label, problem } }, from the accounts panel.
    required property var providers
    property string provider: firstReady()
    // Empty when this kind of account can be added; otherwise why not.
    readonly property string problem: providers[provider].problem

    property bool busy: false
    // { text, ok } once the job has answered.
    property var result: null

    // The account exists the moment add returns, whatever the sign-in did, so
    // the list behind is out of date either way.
    signal finished(bool changed)

    title: "Add account"
    subtitle: "Give it a short name"
    onClosed: root.finished(true)

    function firstReady() {
        var names = Object.keys(providers)
        for (var i = 0; i < names.length; i++) {
            if (!providers[names[i]].problem)
                return names[i]
        }
        return names[0]
    }

    function add() {
        var label = name.text.trim()
        if (!label || busy || problem)
            return
        busy = true
        result = null
        Api.invokeJob("manage_accounts", { action: "add", name: label, provider: provider }, function (response) {
            root.result = {
                text: response.ok ? response.result || "Done." : response.error || "Failed.",
                ok: response.ok
            }
            root.busy = false
        })
    }

    Flow {
        width: parent.width
        spacing: 8

        Repeater {
            model: Object.keys(root.providers)

            Pressable {
                id: choice
                required property string modelData
                readonly property bool selected: root.provider === modelData
                height: 44
                width: choiceLabel.implicitWidth + 32
                radius: 12
                border.width: 1
                border.color: selected ? Theme.accent : Theme.line
                enabled: !root.busy
                onClicked: root.provider = modelData

                Txt {
                    id: choiceLabel
                    anchors.centerIn: parent
                    text: root.providers[choice.modelData].label
                    color: choice.selected ? Theme.accent : Theme.muted
                }
            }
        }
    }
    Field {
        id: name
        width: parent.width
        placeholder: "work, personal, …"
        onEdited: function (next) { name.text = next }
        onAccepted: root.add()
        Component.onCompleted: name.inner.forceActiveFocus()
    }
    Txt {
        visible: root.problem !== ""
        width: parent.width
        text: root.problem
        color: Theme.warn
        font.pixelSize: 15
        font.weight: Font.DemiBold
        wrapMode: Text.Wrap
        lh: 1.4
    }
    Txt {
        width: parent.width
        text: "A label for you — the email address is filled in after you sign in."
        color: Theme.muted
        font.pixelSize: 15
        font.weight: Font.DemiBold
        wrapMode: Text.Wrap
        lh: 1.4
    }
    SigningIn {
        visible: root.busy
        width: parent.width
    }
    Txt {
        visible: root.result !== null
        width: parent.width
        text: root.result ? root.result.text : ""
        color: root.result && !root.result.ok ? Theme.danger : Theme.text
        wrapMode: Text.Wrap
        lh: 1.4
    }

    footer: [
        Pressable {
            width: parent.width
            height: 56
            radius: 28
            color: Theme.accent
            opacity: enabled ? 1 : 0.5
            enabled: !root.busy && (root.result !== null || (name.text.trim() !== "" && root.problem === ""))
            onClicked: root.result ? root.finished(true) : root.add()

            Txt {
                anchors.centerIn: parent
                color: Theme.accentInk
                text: root.busy ? "Signing in…" : root.result ? "Done" : "Add and sign in"
            }
        }
    ]
}
