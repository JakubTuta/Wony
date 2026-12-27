import assert from "node:assert/strict"
import { test } from "node:test"

import { availableTile, candidateTiles, describeTile, parseTileId, starterTiles } from "../lib/tiles.mjs"
import { signature } from "../lib/jobs.mjs"

function device(entityId, domain, name, extra = {}) {
    return {
        name,
        primary: {
            entity_id: entityId, name, domain, state: "off", on: false, available: true, level: null,
            options: [], press: false, number: false, toggle: true, slider: false, guarded: false,
            target: null, current: null, ...extra,
        },
        extras: [],
    }
}

const devices = { locks_allowed: true, areas: [
    { name: "Hall", devices: [
        device("lock.front", "lock", "Front door", { guarded: true, toggle: false }),
        device("light.lamp", "light", "Lamp"),
    ] },
] }
const routines = [{ name: "Good night", steps: "Lights off, door locked." }, { name: "movies", steps: "x" }]

test("tile ids split at the first colon", () => {
    assert.deepEqual(parseTileId("routine:good night"), { kind: "routine", arg: "good night" })
    assert.deepEqual(parseTileId("device:light.a:b"), { kind: "device", arg: "light.a:b" })
    assert.deepEqual(parseTileId("volume"), { kind: "volume", arg: "" })
})

test("an unarranged Home starts with what the house has, then fills two rows", () => {
    assert.deepEqual(starterTiles(routines, devices, 3), [
        "device:light.lamp", "device:lock.front", "routine:Good night", "routine:movies", "timer:10", "watch:event_soon",
    ])
})

test("a house with nothing connected still gets a full first screen", () => {
    assert.deepEqual(starterTiles([], null, 3), [
        "timer:10", "watch:event_soon", "volume", "sleep", "watch:new_email", "timer:5",
    ])
    assert.deepEqual(starterTiles([], { areas: [] }, 3), starterTiles([], null, 3))
})

test("the starter set is two rows of the chosen width, or all it has", () => {
    assert.equal(starterTiles(routines, devices, 4).length, 8)
    assert.equal(starterTiles(routines.slice(0, 1), null, 4).length, 8)
    assert.equal(starterTiles([], null, 4).length, 8)
})

test("everything can be offered as a tile", () => {
    const ids = candidateTiles(routines, devices).map((t) => t.id)
    assert.ok(ids.includes("routine:Good night"))
    assert.ok(ids.includes("device:lock.front"))
    for (const fixed of [
        "timer:5", "timer:10", "timer:15", "timer:30", "music", "volume", "sleep",
        "watch:event_soon", "watch:leave_time", "watch:new_email", "watch:new_event",
    ]) {
        assert.ok(ids.includes(fixed), fixed)
    }
})

test("a starter tile that is removed can be added back", () => {
    const offered = candidateTiles(routines, devices).map((t) => t.id)
    for (const id of starterTiles(routines, devices, 4)) assert.ok(offered.includes(id), id)
    for (const id of starterTiles([], null, 4)) assert.ok(offered.includes(id), id)
})

const withoutMusicOrMail = ["reminders", "agenda", "routines", "devices"]
const withoutCalendarOrTimers = ["music", "inbox", "routines", "devices"]

test("a tile for a feature that is switched off is not offered or started with", () => {
    assert.deepEqual(starterTiles([], null, 3, withoutMusicOrMail), [
        "timer:10", "watch:event_soon", "sleep", "timer:5", "timer:30", "timer:15",
    ])
    assert.deepEqual(starterTiles([], null, 4, ["music"]), ["volume", "sleep", "music"])
    const offered = candidateTiles(routines, devices, withoutCalendarOrTimers).map((t) => t.id)
    for (const gone of ["timer:5", "watch:event_soon", "watch:leave_time", "watch:new_event"]) assert.ok(!offered.includes(gone), gone)
    for (const kept of ["volume", "music", "sleep", "watch:new_email", "routine:movies", "device:light.lamp"]) {
        assert.ok(offered.includes(kept), kept)
    }
})

test("a saved tile of a switched-off feature is skipped, not forgotten", () => {
    assert.equal(availableTile("volume", withoutMusicOrMail), false)
    assert.equal(availableTile("music", withoutMusicOrMail), false)
    assert.equal(availableTile("timer:10", withoutCalendarOrTimers), false)
    assert.equal(availableTile("watch:new_email", withoutMusicOrMail), false)
    assert.equal(availableTile("routine:x", ["devices"]), false)
    assert.equal(availableTile("sleep", []), true)
    assert.equal(availableTile("volume", ["music"]), true)
    // Until the server has answered nothing is hidden.
    assert.equal(availableTile("volume", null), true)
})

test("a watcher tile shows its state and a tap flips it", () => {
    const off = describeTile("watch:new_email", { triggers: { new_email: false } })
    assert.equal(off.title, "New mail")
    assert.equal(off.sub, "Off · tap to turn on")
    assert.equal(off.active, false)
    assert.deepEqual(off.action, { type: "watch", name: "new_email", on: true, title: "New mail" })

    const on = describeTile("watch:event_soon", { triggers: { event_soon: true } })
    assert.equal(on.title, "Meeting reminders")
    assert.equal(on.active, true)
    assert.deepEqual(on.action, { type: "watch", name: "event_soon", on: false, title: "Meeting reminders" })

    assert.equal(describeTile("watch:new_event", {}).active, false)
})

test("a routine tile runs the routine by name", () => {
    const tile = describeTile("routine:good night", { routines: { routines } })
    assert.equal(tile.title, "Good night")
    assert.deepEqual(tile.action, { type: "routine", name: "Good night" })
    assert.equal(describeTile("routine:gone", { routines: { routines } }).sub, "Routine not found")
})

test("a guarded device asks first, with the job signature", () => {
    const tile = describeTile("device:lock.front", { devices, locksAllowed: true, confirmAllDevices: false })
    assert.equal(tile.sub, "Locked")
    assert.equal(tile.action.type, "device")
    assert.equal(tile.action.confirm.title, "Unlock front door?")
    assert.equal(tile.action.confirm.sig, 'control_home_device(target="front door", action="unlock")')
})

test("a plain device runs straight away unless the setting asks", () => {
    const quiet = describeTile("device:light.lamp", { devices, confirmAllDevices: false })
    assert.equal(quiet.action.confirm, null)
    const careful = describeTile("device:light.lamp", { devices, confirmAllDevices: true })
    assert.equal(careful.action.confirm.title, "Turn on lamp?")
})

test("a lock is blocked until Settings allows it", () => {
    const tile = describeTile("device:lock.front", { devices, locksAllowed: false })
    assert.equal(tile.sub, "Locks off in Settings")
    assert.deepEqual(tile.action, { type: "notice", text: "Locks are off in Settings." })
})

test("a missing device says so", () => {
    const tile = describeTile("device:light.gone", { devices })
    assert.equal(tile.sub, "Unavailable")
    assert.equal(tile.action.type, "notice")
})

test("a timer tile starts, then counts down and offers to cancel", () => {
    const idle = describeTile("timer:5", { reminders: { reminders: [] } })
    assert.equal(idle.sub, "Tap to start")
    assert.deepEqual(idle.action, { type: "timer-start", minutes: 5, text: "5 minute timer" })

    const now = Date.parse("2026-10-16T10:00:00")
    const reminders = { reminders: [{ id: "r1", text: "5 minute timer", next_run: "2026-10-16T10:04:30" }] }
    const running = describeTile("timer:5", { reminders, now })
    assert.equal(running.sub, "4:30 left · tap to cancel")
    assert.equal(running.active, true)
    assert.equal(running.action.type, "timer-cancel")
    assert.equal(running.action.id, "r1")
})

test("music and volume tiles read the playing track", () => {
    const music = { active: true, title: "Song", is_playing: true, volume: 40 }
    assert.equal(describeTile("music", { music }).sub, "Song · playing")
    assert.equal(describeTile("music", { music: { active: false } }).sub, "Nothing playing")
    assert.equal(describeTile("volume", { music }).sub, "40%")
    assert.equal(describeTile("volume", { music: null }).sub, "—")
})

test("job signatures skip empty arguments", () => {
    assert.equal(signature("routine", { name: "briefing" }), 'routine(name="briefing")')
    assert.equal(signature("x", { a: 1, b: "", c: null, d: true }), "x(a=1, d=true)")
    assert.equal(signature("x"), "x()")
})
