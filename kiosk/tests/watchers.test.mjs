import assert from "node:assert/strict"
import { test } from "node:test"

import { sourceLabel } from "../lib/watchers.mjs"

test("a watcher is named for what it does, not its id", () => {
    assert.equal(sourceLabel("trigger:event_soon"), "meeting reminder")
    assert.equal(sourceLabel("trigger:new_event"), "new calendar event")
})

test("a watcher with no label keeps its id, and other sources are untouched", () => {
    assert.equal(sourceLabel("trigger:something_new"), "something_new")
    assert.equal(sourceLabel("scheduler"), "scheduler")
    assert.equal(sourceLabel(""), "")
})
