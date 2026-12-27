import assert from "node:assert/strict"
import { test } from "node:test"

import { canSnooze, sourceLabel } from "../lib/watchers.mjs"

test("a watcher is named for what it does, not its id", () => {
    assert.equal(sourceLabel("trigger:event_soon"), "meeting reminder")
    assert.equal(sourceLabel("trigger:new_event"), "new calendar event")
})

test("an errand's question reads as the errand's, without its number", () => {
    assert.equal(sourceLabel("errand-question:5"), "errand")
})

test("a watcher with no label keeps its id, and other sources are untouched", () => {
    assert.equal(sourceLabel("trigger:something_new"), "something_new")
    assert.equal(sourceLabel("scheduler"), "scheduler")
    assert.equal(sourceLabel(""), "")
})

test("a watch is not shown by its id", () => {
    assert.equal(sourceLabel("trigger:watch:1a2b3c4d"), "you asked to be told")
})

test("only a text reminder can be snoozed", () => {
    const note = (text, over = {}) => ({ id: 1, kind: "reminder", source: "scheduler", text, ...over })
    assert.ok(canSnooze(note("Reminder: call the bank")))
    assert.ok(canSnooze(note("Reminder (missed at 18:00): call the bank")))
    assert.ok(!canSnooze(note("Timer: the lights are off")))
    assert.ok(!canSnooze(note("Reminder: call", { source: "gmail" })))
    assert.ok(!canSnooze(note("Reminder: call", { kind: "info" })))
    assert.ok(!canSnooze(note("Reminder: call", { id: null })))
})
