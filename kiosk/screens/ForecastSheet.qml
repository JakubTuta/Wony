import QtQuick
import "../theme"
import "../state"
import "../components"
import "../lib/time.mjs" as Time

// The next few days, one row each. Read once when the sheet opens: the forecast
// is only wanted while somebody is looking at it.
BottomSheet {
    id: root

    readonly property Panel forecast: Panel { key: "forecast"; active: true }
    readonly property var data: forecast.data
    readonly property string problem: forecast.error ? String(forecast.error) : (data && data.error ? data.error : "")

    objectName: "forecastSheet"
    title: data && data.city ? data.city : "Forecast"
    subtitle: data && data.unit ? "Highs and lows in " + data.unit : ""

    Txt {
        visible: !root.forecast.loaded
        width: parent.width
        text: "Loading…"
        color: Theme.muted
        lh: 1.4
    }
    Txt {
        visible: root.problem !== ""
        width: parent.width
        text: root.problem
        color: Theme.warn
        wrapMode: Text.Wrap
        lh: 1.4
    }

    Repeater {
        model: root.data && !root.problem ? root.data.days : []

        Rectangle {
            id: row
            required property var modelData
            width: parent.width
            height: 64
            radius: 16
            color: Theme.surface2

            Txt {
                x: 16
                anchors.verticalCenter: parent.verticalCenter
                width: 130
                text: Time.forecastDay(row.modelData, root.data.today)
                font.weight: Font.DemiBold
            }
            Txt {
                x: 160
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width - 160 - 140
                text: row.modelData.description
                elide: Text.ElideRight
                color: Theme.muted
            }
            Txt {
                anchors.right: parent.right
                anchors.rightMargin: 16
                anchors.verticalCenter: parent.verticalCenter
                text: row.modelData.high + "° / " + row.modelData.low + "°"
                font.weight: Font.DemiBold
                tabular: true
            }
        }
    }

    // Open-Meteo's licence (CC BY 4.0) asks for the credit beside its numbers.
    Txt {
        visible: root.data !== null && root.data !== undefined && !root.problem
        width: parent.width
        text: "Weather data by Open-Meteo.com"
        color: Theme.muted
        font.pixelSize: 16
    }
}
