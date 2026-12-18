// What the user calls each watcher in helpers/triggers.py; the ids are internal.
const LABELS = {
    too_hot: "device running hot",
    disk_low: "disk nearly full",
    event_soon: "meeting reminder",
    new_email: "new mail",
    new_event: "new calendar event",
}

const PREFIX = "trigger:"

// "trigger:event_soon" reads "meeting reminder"; any other source is left as it is.
export function sourceLabel(source) {
    if (source.indexOf(PREFIX) !== 0) return source
    const name = source.slice(PREFIX.length)
    return LABELS[name] || name
}
