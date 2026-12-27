import QtQuick
import "../theme"
import "../state"
import "../components"
import "../lib/layout.mjs" as Layout
import "../lib/tiles.mjs" as Tiles
import "../lib/time.mjs" as Time

// The tile grid on the left; what is playing and what is coming up on the right.
Item {
    id: root

    property bool editing: false

    // What the user arranged, or null while nobody has.
    property var saved: null
    property bool savedKnown: false
    property bool addOpen: false
    property bool sleepOpen: false
    // Counts seconds so timer tiles and the "Coming up" countdowns move.
    property int tick: 0

    readonly property int columns: Wony.config ? Wony.config.kiosk.home_columns : 3
    readonly property var music: Live.music.data
    readonly property bool hasMusic: Wony.panels === null || Wony.panels.indexOf("music") !== -1

    // Until someone edits, Home follows the house: a device that connects later
    // shows up by itself. Going through a string keeps the list from being
    // rebuilt (and every tile with it) each time a light changes state.
    readonly property string starterKey: JSON.stringify(Tiles.starterTiles(
        Live.routines.data ? Live.routines.data.routines : [], Live.devices.data, columns, Wony.panels))
    readonly property var starter: JSON.parse(starterKey)
    // Held back until devices and routines have answered once, and the server
    // has said which features are on, so the starter set is not drawn bare and
    // then redrawn a moment later.
    readonly property bool ready: savedKnown && Wony.panels !== null
                                  && (saved !== null || (Live.devices.loaded && Live.routines.loaded))

    // What is arranged, whether or not each tile can work right now.
    readonly property var arranged: !ready ? null : (saved !== null ? saved : starter)
    // null until there is something to draw. A saved tile of a feature that is
    // switched off is skipped, not deleted: it is still in `arranged`.
    readonly property var tileIds: arranged === null ? null : arranged.filter(function (id) {
        return Tiles.availableTile(id, Wony.panels)
    })
    readonly property int gridCount: (tileIds ? tileIds.length : 0) + (editing ? 1 : 0)

    // Reminders and calendar events together, soonest three. Only the data
    // decides the list; the countdown text re-reads tick by itself.
    readonly property var upcoming: {
        var items = []
        var reminders = Live.reminders.data ? Live.reminders.data.reminders : []
        for (var i = 0; i < reminders.length; i++) {
            var r = reminders[i]
            if (!r.next_run)
                continue
            items.push({
                key: "r-" + r.id,
                iso: r.next_run,
                whenMs: new Date(r.next_run).getTime(),
                title: r.text || (r.action_job ? "Run " + r.action_job : "Timer"),
                meta: "Reminder"
            })
        }
        var events = Live.agenda.data ? Live.agenda.data.events : []
        for (var j = 0; j < events.length; j++) {
            var e = events[j]
            items.push({
                key: "e-" + e.id,
                iso: e.start,
                whenMs: new Date(e.start).getTime(),
                title: e.title,
                meta: e.location || e.account || "Calendar"
            })
        }
        items.sort(function (a, b) { return a.whenMs - b.whenMs })
        return items.slice(0, 3)
    }

    function persist(next) {
        saved = next
        Api.saveKioskTiles(next)
    }

    function removeTile(id) {
        persist(arranged.filter(function (t) { return t !== id }))
    }

    function addTile(id) {
        persist(arranged.concat([id]))
        addOpen = false
    }

    function candidates() {
        var all = Tiles.candidateTiles(
            Live.routines.data ? Live.routines.data.routines : [], Live.devices.data, Wony.panels)
        return all.filter(function (item) { return arranged.indexOf(item.id) === -1 })
    }

    function run(action) {
        switch (action.type) {
        case "routine":
            Ui.runRoutine(action.name)
            break
        case "notice":
            Ui.toast(action.text)
            break
        case "device":
            DeviceActions.tap(action)
            break
        case "timer-start":
            Api.invokeJob("add_reminder", { when: "in " + action.minutes + " minutes", text: action.text }, function () {
                Live.reminders.refresh()
            })
            Ui.toast(action.minutes + " minute timer started")
            break
        case "timer-cancel":
            Ui.confirm({
                title: action.confirm.title,
                sig: action.confirm.sig,
                yesLabel: action.confirm.yesLabel,
                onConfirm: function () {
                    Api.invokeJob("manage_reminders", { action: "cancel", id_or_text: action.id }, function () {
                        Live.reminders.refresh()
                    })
                }
            })
            break
        case "watch":
            Api.invokeJob("manage_triggers", { action: action.on ? "on" : "off", name: action.name }, function (result) {
                Wony.refreshTriggers()
                Ui.toast(result.ok && !result.error ? action.title + (action.on ? " on" : " off")
                                                    : result.error || Api.failed)
            })
            break
        case "music":
            transport("toggle")
            break
        case "sleep":
            sleepOpen = true
            break
        }
    }

    function transport(action) {
        Api.invokeJob("control_playback", { action: action }, function () {
            Live.music.refresh()
        })
    }

    Component.onCompleted: {
        // A watcher may have been switched by voice since the panel last looked.
        Wony.refreshTriggers()
        Api.fetchKioskTiles(function (tiles) {
            root.saved = tiles
            root.savedKnown = true
        })
    }

    Timer {
        running: true
        repeat: true
        interval: 1000
        onTriggered: root.tick++
    }

    // ── Tiles ───────────────────────────────────────────────────────────────

    Item {
        id: tilesArea
        width: parent.width - 380
        height: parent.height

        Column {
            visible: root.tileIds !== null && root.tileIds.length === 0 && !root.editing
            anchors.centerIn: parent
            spacing: 8

            Txt {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "No tiles yet"
                font.pixelSize: 30
                font.weight: Font.Bold
                font.letterSpacing: -0.3
                lh: 1.15
            }
            Txt {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "Tap Edit, then + Add tile, to build your home screen."
                color: Theme.muted
                font.pixelSize: 18
            }
        }

        Scroller {
            id: scroller
            anchors.fill: parent
            visible: root.gridCount > 0
            readonly property real cell: Layout.rowHeight(root.gridCount, root.columns, height, 16, 140)
            contentHeight: Layout.gridHeight(root.gridCount, root.columns, cell, 16)

            Grid {
                columns: root.columns
                spacing: 16

                Repeater {
                    model: root.tileIds

                    Item {
                        id: slot
                        required property string modelData
                        objectName: "tile-" + modelData
                        width: (tilesArea.width - (root.columns - 1) * 16) / root.columns
                        height: scroller.cell

                        Loader {
                            anchors.fill: parent
                            sourceComponent: slot.modelData === "volume" ? volumeTile : plainTile
                        }

                        Component {
                            id: plainTile
                            Tile {
                                tileId: slot.modelData
                                tick: root.tick
                                editing: root.editing
                                onTapped: function (action) { root.run(action) }
                                onRemoveRequested: root.removeTile(slot.modelData)
                            }
                        }
                        Component {
                            id: volumeTile
                            VolumeTile {
                                editing: root.editing
                                onRemoveRequested: root.removeTile("volume")
                            }
                        }
                    }
                }

                DashedBox {
                    visible: root.editing
                    width: (tilesArea.width - (root.columns - 1) * 16) / root.columns
                    height: scroller.cell
                    radius: Theme.radiusTile
                    onClicked: root.addOpen = true

                    Txt {
                        anchors.centerIn: parent
                        text: "+ Add tile"
                        color: Theme.muted
                        font.pixelSize: 26
                        font.weight: Font.DemiBold
                    }
                }
            }
        }
    }

    // ── Right column ────────────────────────────────────────────────────────

    Column {
        x: parent.width - 360
        width: 360
        height: parent.height
        spacing: 16

        Rectangle {
            // Without Spotify there is nothing to play, so Coming up gets the column.
            visible: root.hasMusic
            width: parent.width
            height: nowPlaying.implicitHeight + 44
            radius: Theme.radiusTile
            color: Theme.surface

            Column {
                id: nowPlaying
                x: 22
                y: 22
                width: parent.width - 44
                spacing: 18

                Row {
                    width: parent.width
                    spacing: 16

                    Cover {
                        width: 84
                        height: 84
                        radius: 16
                        source: root.music && root.music.art_url ? root.music.art_url : ""
                    }
                    Column {
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width - 100
                        spacing: 4

                        Txt {
                            width: parent.width
                            text: root.music && root.music.title ? root.music.title : "Nothing playing"
                            elide: Text.ElideRight
                            font.pixelSize: 24
                            font.weight: Font.Bold
                        }
                        Txt {
                            width: parent.width
                            text: root.music && root.music.artist ? root.music.artist : ""
                            elide: Text.ElideRight
                            color: Theme.muted
                            font.pixelSize: 18
                        }
                    }
                }

                Item {
                    width: parent.width
                    height: 72

                    // '1fr 1.3fr 1fr' with 10 px gaps.
                    readonly property real fr: (width - 20) / 3.3

                    Pressable {
                        width: parent.fr
                        height: 72
                        radius: 20
                        color: Theme.surface2
                        onClicked: root.transport("previous")
                        Icon { anchors.centerIn: parent; name: "skip-back"; size: 22 }
                    }
                    Pressable {
                        x: parent.fr + 10
                        width: parent.fr * 1.3
                        height: 72
                        radius: 20
                        color: Theme.accent
                        onClicked: root.transport("toggle")
                        Icon {
                            anchors.centerIn: parent
                            name: root.music && root.music.is_playing ? "pause" : "play"
                            size: 24
                            filled: true
                            color: Theme.accentInk
                        }
                    }
                    Pressable {
                        x: parent.fr * 2.3 + 20
                        width: parent.fr
                        height: 72
                        radius: 20
                        color: Theme.surface2
                        onClicked: root.transport("next")
                        Icon { anchors.centerIn: parent; name: "skip-forward"; size: 22 }
                    }
                }
            }
        }

        Rectangle {
            width: parent.width
            height: parent.height - y
            radius: Theme.radiusTile
            color: Theme.surface

            Column {
                x: 22
                y: 22
                width: parent.width - 44
                spacing: 16

                Txt {
                    text: "COMING UP"
                    color: Theme.muted
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    font.letterSpacing: 1.5
                }

                Txt {
                    visible: root.upcoming.length === 0
                    text: "Nothing on the way."
                    color: Theme.muted
                    font.pixelSize: 17
                }

                Column {
                    width: parent.width
                    spacing: 12

                    Repeater {
                        model: root.upcoming

                        Item {
                            id: item
                            required property var modelData
                            width: parent.width
                            height: info.implicitHeight

                            Txt {
                                width: 88
                                text: { root.tick; return Time.upcomingTime(item.modelData.iso) }
                                color: Theme.accent
                                font.weight: Font.Bold
                                tabular: true
                            }
                            Column {
                                id: info
                                x: 104
                                width: parent.width - 104
                                spacing: 2

                                Txt {
                                    width: parent.width
                                    text: item.modelData.title
                                    elide: Text.ElideRight
                                    font.weight: Font.DemiBold
                                }
                                Txt {
                                    width: parent.width
                                    text: item.modelData.meta
                                    elide: Text.ElideRight
                                    color: Theme.muted
                                    font.pixelSize: 16
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ── Sheets ──────────────────────────────────────────────────────────────

    Loader {
        active: root.addOpen
        sourceComponent: AddTileSheet {
            items: root.candidates()
            onPicked: function (id) { root.addTile(id) }
            onClosed: root.addOpen = false
        }
    }

    Loader {
        active: root.sleepOpen
        sourceComponent: SleepSheet {
            onSleeping: root.sleepOpen = false
            onClosed: root.sleepOpen = false
        }
    }
}
