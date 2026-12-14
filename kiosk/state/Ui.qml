pragma Singleton
import QtQuick

// What sits above every screen: the toast, the confirm sheet, the keyboard and
// the idle flag. Any tile can ask for one without threading callbacks through
// the screens.
QtObject {
    id: ui

    // The full-frame layer that sheets reparent into, so they cover the header
    // and nav bar as well as their own screen. Set by Shell.
    property Item overlay: null

    // True once nobody has touched the panel for kiosk.idle_minutes.
    property bool idle: false

    property string toastText: ""
    // { title, sig, yesLabel, onConfirm } or null.
    property var confirmRequest: null

    // { title, text, busy, failed } or null: the answer to a tap that asks the
    // assistant something. The panel has no chat, so it gets a dialog.
    property var reply: null
    property int _replyId: 0

    // The Field that has the on-screen keyboard, and how much of the frame's
    // bottom the keyboard covers.
    property var keyTarget: null
    property int keyboardInset: 0

    function toast(text) {
        toastText = text
        toastTimer.restart()
    }

    // Runs a routine through the agent and shows what it said, or why it could not.
    function runRoutine(name) {
        var mine = ++ui._replyId
        ui.reply = { title: name, text: "", busy: true, failed: false }
        Wony.runPrompt("run my " + name + " routine", function (res) {
            if (ui._replyId !== mine)
                return
            ui.reply = { title: name, text: res.text || "Done.", busy: false, failed: !res.ok }
        })
    }

    // Also what makes an answer that arrives later get dropped.
    function dismissReply() {
        ui._replyId++
        ui.reply = null
    }

    function confirm(request) {
        confirmRequest = request
    }

    property Timer _toastTimer: Timer {
        id: toastTimer
        interval: 2600
        onTriggered: ui.toastText = ""
    }
}
