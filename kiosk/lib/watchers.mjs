// What the user calls each watcher in helpers/automation/triggers.py; the ids are internal.
const LABELS = {
    too_hot: "device running hot",
    disk_low: "disk nearly full",
    event_soon: "meeting reminder",
    leave_time: "time to leave",
    new_email: "new mail",
    new_event: "new calendar event",
}

const PREFIX = "trigger:"

// "trigger:event_soon" reads "meeting reminder"; any other source is left as it is.
export function sourceLabel(source) {
    // The number after it says which question a "yes" answers.
    if (source.indexOf("errand-question:") === 0) return "errand"
    if (source.indexOf(PREFIX) !== 0) return source
    const name = source.slice(PREFIX.length)
    // Something the user asked to be told about; its id means nothing to them.
    if (name.indexOf("watch:") === 0) return "you asked to be told"
    return LABELS[name] || name
}

// Only a text reminder can be said again (modules/scheduler.py): not a timer that
// ran a job, and nothing that did not come from the scheduler.
export function canSnooze(notification) {
    return notification.id !== null && notification.kind === "reminder"
        && notification.source === "scheduler"
        && /^Reminder( \(missed[^)]*\))?: /.test(notification.text)
}
