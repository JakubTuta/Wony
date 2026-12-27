pragma Singleton
import QtQuick

// One poll per live panel, shared by the header, Home, Smart home, Music and
// Macros, so two screens never poll the same data side by side.
QtObject {
    id: live

    // Nothing is shown while asleep or idle, so nothing is fetched.
    readonly property bool polling: !Wony.sleep.asleep && !Ui.idle

    readonly property Panel weather: Panel { key: "weather"; interval: 10 * 60000; active: live.polling }
    readonly property Panel agenda: Panel { key: "agenda"; interval: 5 * 60000; active: live.polling }
    readonly property Panel inbox: Panel { key: "inbox"; interval: 5 * 60000; active: live.polling }
    readonly property Panel reminders: Panel { key: "reminders"; interval: 30000; active: live.polling }
    readonly property Panel devices: Panel { key: "devices"; interval: 30000; active: live.polling }
    readonly property Panel music: Panel { key: "music"; interval: 5000; active: live.polling }
    readonly property Panel library: Panel { key: "music_library"; interval: 5 * 60000; active: live.polling }
    readonly property Panel routines: Panel { key: "routines"; interval: 5 * 60000; active: live.polling }

    // Background errands: the header's button and the sheet behind it.
    property var errands: []
    property string _errands: "[]"
    readonly property int errandQuestions: errands.reduce(function (sum, e) { return sum + e.questions.length }, 0)

    function refreshErrands() {
        Api.fetchErrands(function (found) {
            var json = JSON.stringify(found)
            if (found === null || json === live._errands)
                return
            live._errands = json
            live.errands = found
        })
    }

    // Automations: the Routines screen's button and the sheet behind it.
    property var automations: []
    property string _automations: "[]"

    function refreshAutomations() {
        Api.fetchAutomations(function (found) {
            var json = JSON.stringify(found)
            if (found === null || json === live._automations)
                return
            live._automations = json
            live.automations = found
        })
    }

    property Timer _errandTimer: Timer {
        interval: 15000
        repeat: true
        running: live.polling
        triggeredOnStart: true
        onTriggered: live.refreshErrands()
    }
}
