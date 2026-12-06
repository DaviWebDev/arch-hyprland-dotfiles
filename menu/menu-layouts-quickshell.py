#!/usr/bin/env python3
"""Open the window control menu using the adjacent snap-layout-apply.py."""
from dataclasses import dataclass, replace
from fractions import Fraction
import importlib.util
import json
import os
import platform
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import sqlite3
from functools import lru_cache
import fcntl
from contextlib import closing

QML = r'''import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtCore as Core
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import "model.js" as Data

ShellRoot {
    id: root
    readonly property bool startup: Data.model.startup === true
    property bool startupEnding:false
    property var monitors: Data.model.monitors
    property var layouts: Data.model.layouts
    property int mi: Math.max(0, monitors.findIndex(m => m.name === Data.model.active))
    property int li: Math.max(0,layouts.findIndex(l => l.key === "main-plus-two"))
    property var monitor: monitors[mi]
    property var layout: layouts[li]
    property var targetScreen: Quickshell.screens.find(s => s.name ===
        (startup ? Hyprland.focusedMonitor?.name : monitor.name)) || (startup ? Quickshell.screens[0] : null)
    property var picks: []
    property var planned: null
    property var savedPresets: Data.model.presets || []
    property var selectedPreset: null
    property string presetStatus: ""
    function choosePreset(record) {
        changeLayout(layouts.findIndex(l => l.key === record.layout))
        selectedPreset = record
        picks = []
        planned = null
        searching = false
        slot = 0
        message = record.name + " · Ready to apply"
        presetDialog.close()
    }
    function storePreset() {
        if (!request() || selectedPreset || !presetName.text.trim() || persist.running) return
        const apps = request().apps.map(a => ({app:a.app, name:a.name, desktop:a.desktop, newWindow:a.newWindow}))
        const data = {name:presetName.text.trim(), layout:layout.key, apps:apps, rects:planned && planned.key === key() ? planned.rects : layout.rects}
        persist.deleting = false
        persist.command = ["/usr/bin/python3",Data.model.script,"--save-preset",JSON.stringify(data)]
        persist.running = true
    }
    Process {
        id:persist
        property bool deleting:false
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    const result = JSON.parse(text)
                    if (result.error) { root.presetStatus=result.error; return }
                    root.savedPresets=result.presets
                    root.presetStatus=persist.deleting ? "Preset deleted." : "Preset saved."
                    presetDialog.deleteName=""
                    presetName.clear()
                } catch (_) { root.presetStatus="Could not update presets." }
            }
        }
    }

    property string message: ""
    property var liveWindows: null
    function onTarget(w) {
        if (!w.address) return true
        if (!liveWindows) return true
        const current = liveWindows[w.address.toLowerCase()]
        if (!current || current.monitor !== monitor.id || !current.mapped || current.hidden) return false
        const stable = current.stableId ?? current.stableID
        return (typeof stable === "string" ? parseInt(stable,16) : stable) === w.identity[1]
    }
    readonly property var entries: monitor.windows.concat(Data.model.catalog.map(app => {
        const count = monitor.windows.filter(w => w.desktop === app.desktop && root.onTarget(w)).length
        return Object.assign({}, app, {newWindow:true, label:app.name + " · New window" +
                             (count ? " · " + count + " open here" : "")})
    }))
    readonly property var names: entries.map(w => w.label || w.name)
    Timer {
        interval:700; repeat:true; running:!root.startup && !root.loading
        triggeredOnStart:true
        onTriggered: if (!liveClients.running) liveClients.running = true
    }
    Process {
        id:liveClients
        command:["/usr/bin/hyprctl","-j","clients"]
        stdout:StdioCollector {
            onStreamFinished: {
                try {
                    const windows = JSON.parse(text)
                    root.liveWindows = Object.fromEntries(windows.map(w => [w.address.toLowerCase(),w]))
                    if (root.picks.some(i => root.entries[i] && !root.onTarget(root.entries[i]))) {
                        root.picks = root.picks.map(i => root.entries[i] && root.onTarget(root.entries[i]) ? i : -1)
                        root.planned = null
                        root.message = "A selected window moved or closed."
                    }
                } catch (_) {}
            }
        }
    }
    function cellApp(i) {
        if (!selectedPreset) return entries[picks[i]]
        const saved = selectedPreset.apps[i]
        return Data.model.catalog.find(a => a.desktop === saved.desktop) || saved
    }
    Core.Settings {
        id: prefs
        location: Data.model.settings
        property string anchor: "top"
    }
    function selectMonitor(i) {
        if (i >= 0 && i !== mi) { mi = i; slot = 0; searching = false; query = ""; reset() }
    }
    function reset() { picks = []; refresh() }
    function refresh() {
        planned = null
        message = ""
        timer.restart()
    }
    function request() {
        const apps = []
        const addresses = []
        for (let i=0; i<layout.slots.length; ++i) {
            const w = entries[picks[i]]
            if (!w || !onTarget(w)) return null
            const explicit = w.address && !addresses.includes(w.address)
            apps.push({app:w.app, name:w.name, desktop:w.desktop, aliases:w.aliases, newWindow:!!w.newWindow,
                       identity:explicit ? w.identity : null})
            addresses.push(explicit ? w.address : null)
        }
        return {layout:layout.key, monitor:monitor.name, apps:apps,
                addresses:addresses.every(Boolean) && picks.every(i => entries[i].workspace === monitor.workspace) ? addresses : null}
    }
    function key() { return JSON.stringify(request()) }
    function submit() {
        if (!selectedPreset && (!planned || planned.key !== key())) return
        const req = selectedPreset ? {apps:selectedPreset.apps, rects:selectedPreset.rects, layout:selectedPreset.layout, monitor:monitor.name} : request()
        if (!selectedPreset) req.rects = planned.rects
        if (loading) return
        loading=true; tucked=false; failure=""; ready=0; pendingSlots=layout.slots.length
        phase="Preparing layout"; searching=false
        save.command=["/usr/bin/python3","-u",Data.model.script,"--apply-menu",JSON.stringify(req)]
        save.running = true
    }
    Timer {
        id: timer
        interval: 100
        onTriggered: {
            if (!root.request() || preview.running) return
            if (!root.request().addresses) { root.planned = {key:root.key(),rects:root.layout.rects}; return }
            preview.forKey = root.key()
            preview.command = ["/usr/bin/python3",Data.model.script,"--prever",preview.forKey]
            preview.running = true
        }
    }
    Process {
        id: preview
        property string forKey
        stdout: StdioCollector {
            onStreamFinished: {
                if (preview.forKey !== root.key()) return
                try {
                    const data = JSON.parse(text)
                    if (data.error) root.message = data.error
                    else root.planned = {key:preview.forKey,rects:data.rects}
                } catch(e) { root.message = "Could not read the preview." }
            }
        }
        onExited: if (forKey !== root.key()) timer.restart()
    }
    property bool loading:startup
    property bool tucked:false
    property string failure:""
    property string phase:""
    property int ready:0
    property int pendingSlots:0
    Process {
        id:save
        stdout:SplitParser {
            onRead:data=>{
                if (!data.startsWith("SNAP_UI ")) { console.log(data); return }
                const event=JSON.parse(data.slice(8))
                root.phase=event.text
                if (event.ready!==undefined) root.ready=event.ready
                if (event.error) { root.failure=event.text; root.tucked=false }
            }
        }
        onExited:(code,status)=>{
            if (code===0 && status===0) Qt.quit()
            else {
                root.tucked=false
                if (!root.failure) root.failure="Layout interrupted. Check the terminal for details."
            }
        }
    }
    property var rects: selectedPreset ? selectedPreset.rects : planned ? planned.rects : layout.rects
    property int slot: 0
    property string query: ""
    property bool searching: false
    readonly property var choices: names.map((name,i) => ({name:name, id:i})).filter(a => root.onTarget(entries[a.id]) && [a.name,entries[a.id].desktop,entries[a.id].app].join(" ").toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))
    SystemPalette { id: systemColors; colorGroup: SystemPalette.Active }
    FileView {
        id: materialFile
        path: Data.model.paletteFile
        watchChanges: true
        onFileChanged: reload()
        onLoaded: {
            try { theme.roles = JSON.parse(text()) } catch (_) { theme.roles = ({}) }
        }
        onLoadFailed: theme.roles = ({})
    }
    QtObject {
        id: theme
        property var roles: ({})
        function role(keys, fallback) {
            const values = roles.colors || roles
            for (const name of keys) {
                const value = values[name] || values["m3" + name]
                if (typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value)) return value
            }
            return fallback
        }
        readonly property color window: role(["surface","background"],systemColors.window)
        readonly property color base: role(["surface_container_lowest","surfaceContainerLowest"],systemColors.base)
        readonly property color text: role(["on_surface","onSurface"],systemColors.windowText)
        readonly property color windowText: text
        readonly property color highlight: role(["primary"],systemColors.highlight)
        readonly property color mid: root.tint(window,text,0.19)
        readonly property color muted: root.tint(window,text,0.69)
        readonly property color shadow: systemColors.shadow
        readonly property color plate: root.tint(window,text,0.055)
        readonly property color raised: root.tint(window,text,0.085)
    }
    function tint(base, accent, amount) {
        return Qt.rgba(base.r*(1-amount)+accent.r*amount, base.g*(1-amount)+accent.g*amount, base.b*(1-amount)+accent.b*amount, 1)
    }
    function pickSlot(i) {
        if (selectedPreset) return
        slot = i
        query = ""
        search.forceActiveFocus()
        searching = true
    }
    function swapSpaces(from, to) {
        if (from === to || to < 0 || !cellApp(from)) return
        const items = selectedPreset ? selectedPreset.apps.slice() : picks.slice()
        const previous = items[to]
        items[to] = items[from]
        items[from] = previous
        slot = to
        searching = false
        if (selectedPreset)
            selectedPreset = Object.assign({}, selectedPreset, {apps:items})
        else {
            picks = items
            refresh()
        }
    }
    function assign(id) {
        if (!entries[id] || !onTarget(entries[id])) return
        const next = picks.slice()
        next[slot] = id
        picks = next
        query = ""
        searching = false
        refresh()
    }
    function changeLayout(i) {
        if (i === li) return
        selectedPreset = null
        li = i
        slot = Math.min(slot,layout.slots.length-1)
        picks = picks.slice(0,layout.slots.length)
        searching = false
        refresh()
    }
    function badgeColor(id) {
        const w = entries[id]
        if (!w) return "transparent"
        let hash = 0
        for (const letter of w.app) hash = (Math.imul(31, hash) + letter.charCodeAt(0)) >>> 0
        const hue = (Math.max(0,theme.highlight.hslHue) + (hash % 360)/360) % 1
        return Qt.hsla(hue, 0.46, theme.text.hslLightness > 0.5 ? 0.37 : 0.81, 1)
    }
    function iconSource(w) {
        if (!w) return ""
        for (const icon of (w.icons || [])) {
            if (icon.startsWith("/")) return "file://" + icon
            const url = Quickshell.iconPath(icon, true)
            if (url && url.toString().length) return url
        }
        return ""
    }
    function iconFor(id) { return iconSource(entries[id]) }
    component Glyph: Item {
        id: glyph
        required property var cells
        property color ink: theme.text
        Repeater {
            model: glyph.cells
            Rectangle {
                required property var modelData
                x: modelData[0]*glyph.width+1; y:modelData[1]*glyph.height+1
                width: Math.max(1,(modelData[2]-modelData[0])*glyph.width-2)
                height: Math.max(1,(modelData[3]-modelData[1])*glyph.height-2)
                color: Qt.alpha(glyph.ink,0.07); border.color:glyph.ink; radius:1
            }
        }
    }
    component Micro: Label {
        font.pixelSize: 10
        font.family: "monospace"
        font.letterSpacing: 0.7
        color: theme.muted
    }
    component SectionTitle: RowLayout {
        required property string number
        required property string title
        property string hint: ""
        Layout.fillWidth:true
        Micro { text:parent.number
            Rectangle { visible:stage.wide; x:-9; y:-18; width:1; height:145; color:Qt.alpha(theme.mid,0.5) }
        }
        Heading { text:parent.title; font.pixelSize:13 }
        Micro { text:parent.hint }
    }
    function luminance(color) {
        const linear = v => v <= 0.04045 ? v/12.92 : Math.pow((v+0.055)/1.055,2.4)
        return 0.2126*linear(color.r)+0.7152*linear(color.g)+0.0722*linear(color.b)
    }
    function rowInk(bg) {
        const b=luminance(bg), t=luminance(theme.text)
        if ((Math.max(b,t)+0.05)/(Math.min(b,t)+0.05)>=4.5) return theme.text
        return b>0.179 ? "black" : "white"
    }
    component MenuRow: ItemDelegate {
        id:row
        implicitHeight:38; hoverEnabled:true
        readonly property color fill:highlighted || hovered || visualFocus ? root.tint(theme.base,theme.highlight,0.32) : theme.base
        background:Rectangle {radius:5;color:row.fill}
        contentItem:Text {text:row.text;color:root.rowInk(row.fill);font:row.font;elide:Text.ElideRight;verticalAlignment:Text.AlignVCenter;
            leftPadding:row.icon.source.toString().length ? 30 : 0
            Image {visible:source.toString().length>0;source:row.icon.source;width:22;height:22;anchors.verticalCenter:parent.verticalCenter}
        }
    }
    component Selector: ComboBox {
        id: selector
        Layout.fillWidth:true
        property bool layoutsMode: false
        delegate:MenuRow {
            required property int index
            width:selector.popup.availableWidth
            text:selector.textAt(index)
            highlighted:selector.highlightedIndex===index
            font.bold:selector.currentIndex===index
        }
        popup:Popup {
            y:selector.height+2; width:selector.width; padding:4
            implicitHeight:Math.min(240,rows.contentHeight+8)
            background:Rectangle {color:theme.base;border.color:theme.mid;radius:7}
            contentItem:ListView { id:rows; clip:true; model:selector.popup.visible ? selector.delegateModel : null
                                   currentIndex:selector.highlightedIndex }
        }
        implicitHeight:44
        leftPadding:42; rightPadding:28
        hoverEnabled:true
        background: Rectangle {
            radius:8; color:selector.hovered ? theme.raised : theme.plate
            border.color:selector.visualFocus || selector.popup.visible ? theme.highlight : theme.mid
        }
        contentItem: Text {
            text:selector.displayText; font.pixelSize:13
            verticalAlignment:Text.AlignVCenter; elide:Text.ElideRight; color:theme.text
        }
        Glyph { visible:selector.layoutsMode; x:12; anchors.verticalCenter:parent.verticalCenter
                width:21; height:17; cells:root.layout.rects; ink:theme.highlight }
        Rectangle {
            visible:!selector.layoutsMode; x:13; anchors.verticalCenter:parent.verticalCenter
            width:16; height:11; radius:2; color:"transparent"; border.color:theme.highlight
            Rectangle { anchors.top:parent.bottom; anchors.horizontalCenter:parent.horizontalCenter
                        width:2; height:3; color:theme.highlight }
            Rectangle { y:14; anchors.horizontalCenter:parent.horizontalCenter; width:8; height:1; color:theme.highlight }
        }
        indicator: Item {
            x:selector.width-width-11; y:(selector.height-height)/2
            width:9; height:7
            Rectangle { width:6; height:1.5; rotation:45; x:0; y:3; color:theme.muted }
            Rectangle { width:6; height:1.5; rotation:-45; x:4; y:3; color:theme.muted }
        }
        palette.window:theme.window; palette.base:theme.base; palette.text:theme.text
        palette.windowText:theme.text; palette.buttonText:theme.text; palette.highlight:theme.highlight
    }
    component Action: Button {
        id: action
        property bool primary:false
        font.pixelSize:12; implicitHeight:32; horizontalPadding:14
        contentItem:Text {
            text:action.text; font:action.font
            color:action.enabled ? theme.text : theme.muted
            horizontalAlignment:Text.AlignHCenter; verticalAlignment:Text.AlignVCenter
        }
        background:Rectangle {
            radius:6
            color:action.primary && action.enabled ? root.tint(theme.plate,theme.highlight,0.22) :
                  action.hovered ? theme.raised : theme.plate
            border.color:action.visualFocus || (action.primary && action.enabled) ? theme.highlight : theme.mid
        }
    }
    component Heading: Label {
        font.weight: Font.Medium
        color: theme.windowText
        elide: Text.ElideRight
        Layout.fillWidth: true
    }

    Region { id: startupInputMask }
    Timer {
        interval: 3050
        running: root.startup && dock.visible
        onTriggered: root.startupEnding = true
    }
    Timer {
        interval: 360
        running: root.startupEnding
        onTriggered: Qt.quit()
    }
    PanelWindow {
        visible:!root.startup && root.loading && root.tucked && !!root.targetScreen
        screen:root.targetScreen
        anchors { right:true; bottom:true }
        margins { right:16; bottom:16 }
        implicitWidth:214
        implicitHeight:53
        exclusionMode:ExclusionMode.Ignore
        WlrLayershell.namespace:"snap-layout-progress"
        WlrLayershell.layer:WlrLayer.Overlay
        WlrLayershell.keyboardFocus:WlrKeyboardFocus.None
        color:"transparent"
        Button {
            id:progressButton
            anchors.fill:parent
            onClicked:root.tucked=false
            Accessible.name:"Show layout progress"
            Accessible.description:root.phase
            background:Rectangle {
                radius:9; color:progressButton.hovered ? theme.raised : theme.plate
                border.color:theme.highlight
            }
            contentItem:ColumnLayout {
                spacing:4
                RowLayout {
                    Layout.fillWidth:true
                    Label { text:"Layout progress"; font.weight:Font.DemiBold; color:theme.text }
                    Item { Layout.fillWidth:true }
                    Label { text:root.ready+" / "+root.pendingSlots; color:theme.highlight }
                }
                Label { Layout.fillWidth:true; text:root.phase; elide:Text.ElideRight
                        color:theme.muted; font.pixelSize:11 }
                Rectangle {
                    Layout.fillWidth:true; implicitHeight:2; radius:1; color:theme.mid
                    Rectangle { height:parent.height; radius:1; color:theme.highlight
                                width:parent.width*root.ready/Math.max(1,root.pendingSlots) }
                }
            }
        }
    }
    PanelWindow {
        id: dock
        visible:!root.tucked && !!root.targetScreen
        screen: root.targetScreen
        anchors { top:true; bottom:true; left:true; right:true }
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.namespace: root.startup ? "reaper-login-splash" : "snap-layout-menu"
        WlrLayershell.layer: WlrLayer.Overlay
        readonly property bool outputFocused: !Hyprland.focusedMonitor || Hyprland.focusedMonitor.name === root.monitor.name
        mask: root.startup ? startupInputMask : null
        WlrLayershell.keyboardFocus: !root.startup && outputFocused ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None
        onOutputFocusedChanged: if (!outputFocused) root.searching = false
        color: root.startup ? "transparent" : Qt.rgba(theme.shadow.r,theme.shadow.g,theme.shadow.b,0.25)
        // BLUR_PANEL
        Shortcut { sequence: "Escape"; enabled: !presetDialog.visible && !root.loading; onActivated: { if (!save.running) Qt.quit() } }
        Shortcut { sequence: "Ctrl+K"; enabled:!root.loading; onActivated: root.pickSlot(root.slot) }
        Rectangle {
            id:loaderPanel
            anchors.fill:parent
            visible:root.loading
            opacity:root.startupEnding ? 0 : 1
            Behavior on opacity { NumberAnimation { duration:320; easing.type:Easing.InOutQuad } }
            color:root.tint(theme.base,theme.window,0.6)
            readonly property color accent:theme.highlight
            property real sequence:0
            readonly property real opening:root.failure ? 1 : 0.10*ease((sequence-0.36)/0.34)+0.90*ease((sequence-1.04)/0.94)
            readonly property real vigil:root.failure ? 1 : ease((sequence-0.31)/0.64)
            readonly property bool narrow:width<740
            function ease(x){ x=Math.max(0,Math.min(1,x)); return x*x*(3-2*x) }
            property real phase:0
            Timer {
                interval:loaderPanel.sequence<2.2 ? 25 : 65;repeat:true
                running:loaderPanel.visible && !root.tucked && !root.failure
                onTriggered:{
                    loaderPanel.sequence=Math.min(2.3,loaderPanel.sequence+interval/1000)
                    loaderPanel.phase=(loaderPanel.phase+interval/1000)%7.2
                }
            }
            Canvas {
                anchors.fill:parent
                property color ink:loaderPanel.accent
                onInkChanged:requestPaint()
                onVisibleChanged:if(visible)requestPaint()
                onPaint:{
                    const ctx=getContext("2d"), w=width, h=height
                    ctx.clearRect(0,0,w,h); ctx.strokeStyle=ink.toString()
                    ctx.globalAlpha=0.075; ctx.lineWidth=1; ctx.beginPath()
                    for(let x=0;x<w;x+=48){ctx.moveTo(x,0);ctx.lineTo(x,h)}
                    for(let y=0;y<h;y+=48){ctx.moveTo(0,y);ctx.lineTo(w,y)}
                    ctx.stroke(); ctx.globalAlpha=0.32; ctx.beginPath()
                    ctx.moveTo(w*0.14,h);ctx.lineTo(w*0.81,0);ctx.stroke()
                }
            }
            Canvas {
                anchors.fill:parent
                readonly property real elapsed:loaderPanel.sequence
                opacity:1-loaderPanel.ease((elapsed-0.90)/0.76)
                visible:opacity>0 && !root.failure
                onElapsedChanged:if(visible)requestPaint()
                onVisibleChanged:if(visible)requestPaint()
                onPaint:{
                    const c=getContext("2d");c.reset()
                    const w=width,h=height
                    // All forks grow from a point already reached by their parent.
                    const impact=[0.145*w,0.26*h],fork=[0.24*w,0.34*h]
                    const joint=[rift.x+0.23*rift.width,rift.y+(0.76-0.55*0.23)*rift.height]
                    function ray(points,start,duration,weight,seed){
                        const progress=Math.min(1,(elapsed-start)/duration)
                        if(progress<=0)return
                        c.beginPath();c.moveTo(points[0][0],points[0][1])
                        for(let n=1;n<points.length;n++){
                            const a=points[n-1],b=points[n],dx=b[0]-a[0],dy=b[1]-a[1]
                            const portion=Math.min(1,progress*(points.length-1)-(n-1))
                            if(portion<=0)break
                            for(let j=1;j<=8;j++){
                                const u=Math.min(j/8,portion)
                                const wiggle=0.044*Math.sin(u*Math.PI)*Math.sin(u*21+n*3+seed)
                                c.lineTo(a[0]+u*dx-dy*wiggle,a[1]+u*dy+dx*wiggle)
                                if(u===portion)break
                            }
                        }
                        c.strokeStyle=loaderPanel.accent.toString();c.lineWidth=weight*3.5;c.globalAlpha=0.16;c.stroke()
                        c.strokeStyle=root.tint(theme.text,loaderPanel.accent,0.46).toString()
                        c.lineWidth=weight;c.globalAlpha=0.87;c.stroke()
                    }
                    ray([impact,fork,[0.22*w,0.46*h],joint],0,0.34,1.8,1)
                    ray([impact,[0.078*w,0.30*h],[-2,0.21*h]],0.025,0.18,1.2,3)
                    ray([impact,[0.16*w,0.15*h],[0.105*w,-2]],0.045,0.25,1.1,4)
                    ray([fork,[0.35*w,0.29*h],[0.41*w,0.31*h],[0.56*w,0.13*h],[0.73*w,-2]],0.13,0.44,1.1,7)
                    ray([joint,[0.18*w,0.77*h],[0.09*w,0.86*h],[0.065*w,h+2]],0.34,0.36,1.1,2)
                    const right=[rift.x+0.84*rift.width,rift.y+0.298*rift.height]
                    ray([right,[0.88*w,0.35*h],[0.93*w,0.37*h],[w+2,0.25*h]],0.63,0.28,1.3,8)
                }
            }
            Row {
                anchors.left:parent.left;anchors.bottom:parent.bottom;anchors.margins:22
                spacing:8;z:2
                Canvas {
                    width:22;height:22
                    property color ink:theme.highlight
                    onInkChanged:requestPaint()
                    onVisibleChanged:if(visible)requestPaint()
                    // Hyprland mark from Simple Icons, 24-unit viewbox.
                    onPaint:{const c=getContext("2d");c.reset();c.scale(width/24,height/24)
                             c.beginPath();c.path="M13.0998.001c.071.0753.1162.1116.1476.1576.5693.8424 1.13 1.691 1.7078 2.5277.3326.4816.6866.9486 1.0416 1.4141.3433.451.7058.8869 1.0494 1.3378.3975.5215.8003 1.0402 1.1696 1.5813.473.6933.9496 1.388 1.3588 2.1188.348.6213.626 1.285.8919 1.9477.1882.4691.3144.9646.4491 1.4537.0624.2267.0799.4659.1163.6994.0449.2858.1211.5717.1258.8583.0125.7465.0773 1.4954-.0528 2.2386-.1433.8195-.3832 1.6041-.74 2.3609-.3607.7646-.7978 1.4708-1.3328 2.1241-.4848.5921-1.054 1.0812-1.6697 1.5296-.452.329-.93.6085-1.4387.8306-.4577.1996-.9293.3597-1.4148.4951-1.0961.3052-2.2076.3722-3.3269.2934-.6747-.0474-1.3574-.1301-2-.3729-.5284-.1996-1.0606-.3967-1.5657-.6462-.3988-.1968-.781-.4435-1.131-.7183-.4591-.3604-.9097-.7418-1.3072-1.167-.356-.3808-.6644-.8153-.941-1.2587-.2916-.468-.5486-.9629-.7693-1.4687-.2385-.546-.3925-1.121-.518-1.71-.1953-.9164-.1322-1.8336-.0923-2.748.0229-.525.1615-1.0504.2945-1.5634.14-.541.3094-1.0786.5147-1.5983.2057-.5205.4445-1.0324.718-1.5204.3432-.6124.7218-1.2066 1.1121-1.7905.3543-.5304.7372-1.0423 1.1218-1.5513.3098-.41.6477-.7988.9614-1.206.3172-.4116.6224-.8326.9293-1.2522.3247-.4441.652-.8865.9656-1.3385.3979-.5728.781-1.156 1.1753-1.7314.0563-.0823.1383-.1475.2082-.2206.0139.0078.0278.0157.042.0235.003.0631.0082.1262.0082.1893.0004.9386.0053 1.8771-.006 2.8157-.0019.1376-.0578.2905-.1327.4085-.303.4795-.6127.9553-.9403 1.4184-.3105.4388-.6459.8601-.9703 1.289-.2673.3532-.5336.7068-.8027 1.0587-.1868.2441-.3829.4812-.5654.7286-.2552.3465-.5115.6933-.7496 1.0515-.2873.432-.57.8684-.828 1.3179-.1847.3215-.3302.6662-.4845 1.0041-.0856.1875-.1644.3793-.2267.5754-.1105.3479-.199.7026-.3094 1.0505-.3109.9774-.245 1.983-.1754 2.9764.0353.5044.2178 1.0035.3707 1.4933.2142.6858.5817 1.294.9963 1.88.283.4003.6042.762.9675 1.0822.299.263.6238.5051.9649.71.3882.2332.7924.4553 1.2163.6085.4523.1637.9303.2849 1.4073.3451.5678.0717 1.1464.0563 1.72.0834.5325.025 1.049-.0816 1.5659-.1832.6562-.129 1.2558-.412 1.8386-.7222.6969-.3707 1.2826-.8958 1.7955-1.4875.5244-.605.9646-1.285 1.2448-2.0319.2955-.7878.5418-1.603.5044-2.4688-.0203-.468.0053-.939-.0378-1.4041-.0317-.3426-.129-.6813-.2196-1.016-.1062-.3932-.215-.7878-.3622-1.1667-.1465-.3775-.3336-.7396-.5175-1.1014-.163-.3205-.3323-.6388-.5226-.9432a16.5743 16.5743 0 0 0-.7372-1.0848c-.3939-.5311-.8106-1.0451-1.2088-1.5727-.4662-.6177-.9314-1.2362-1.382-1.8654-.3889-.5425-.7596-1.0982-1.1303-1.6536-.0595-.0891-.107-.2064-.108-.3108-.0082-1.0156-.0053-2.0312-.0046-3.0467 0-.0339.0086-.0681.0206-.1583z";c.fillStyle=ink.toString();c.fill()}
                }
                Label {anchors.verticalCenter:parent.verticalCenter;color:theme.muted
                       text:Data.model.osName+"  ·  Hyprland";font.pixelSize:13;font.weight:Font.Medium}
            }
            Item {
                anchors.fill:parent
                Canvas {
                    id:guardian
                    width:rift.width; height:Math.min(parent.height*0.86,width*0.76)
                    x:rift.x
                    y:Math.max(0,rift.y+rift.height*0.17-height*0.53)+(1-loaderPanel.vigil)*height*0.53
                    readonly property real clock:loaderPanel.phase
                    onClockChanged:requestPaint()
                    function grip(side){
                        const u=side<0 ? 0.24 : 0.82
                        const edge=(rift.y-y+rift.edgeY(u))*440/height
                        const reach=root.failure ? 1 : loaderPanel.ease((loaderPanel.sequence-(side<0 ? 0.50 : 0.60))/0.42)
                        return [135+(Math.abs(u-0.5)*760-135)*reach,
                                178+(edge-178)*reach]
                    }
                    opacity:loaderPanel.vigil; visible:opacity>0
                    property color ink:theme.highlight
                    onInkChanged:requestPaint()
                    onVisibleChanged:if(visible)requestPaint()
                    onPaint:{
                        const c=getContext("2d"),t=clock*Math.PI/3.6
                        const shoulder=1.4*Math.sin(t),cloth=4*Math.sin(t-0.7)
                        c.reset();c.scale(width/760,height/440)
                        c.beginPath();c.moveTo(0,-500);c.lineTo(760,-500)
                        for(let i=8;i>=0;i--){
                            const u=rift.lip[i][0]
                            c.lineTo(u*760,(rift.y-y+rift.edgeY(u))*440/height+1)
                        }
                        c.closePath();c.clip()
                        const dark="#0a0b10", hollow="#040509"
                        const rim=root.tint(theme.base,ink,0.54).toString()
                        const steel=root.tint(theme.base,ink,0.33).toString()
                        const velvet=c.createLinearGradient(0,60,0,410)
                        velvet.addColorStop(0,root.tint(darkColor,ink,0.31).toString())
                        velvet.addColorStop(0.45,dark);velvet.addColorStop(1,steel)
                        function path(d,fill,stroke,line){
                            c.beginPath();c.path=d
                            if(fill){c.fillStyle=fill;c.fill()}
                            if(stroke){c.strokeStyle=stroke;c.lineWidth=line;c.stroke()}
                        }
                        c.translate(0,shoulder)
                        const mantle=c.createRadialGradient(353,105,6,380,177,226)
                        mantle.addColorStop(0,steel);mantle.addColorStop(0.43,dark)
                        mantle.addColorStop(0.72,root.tint(darkColor,ink,0.21).toString())
                        mantle.addColorStop(1,dark)
                        // Wind-torn tips frame the softer folds inside the mantle.
                        const mantleEdge=root.tint(darkColor,ink,0.37).toString()
                        path("M380 55 Q348 89 322 102 C264 112 235 104 202 134 L184 155 L201 149 C165 181 160 225 139 268 L158 260 C147 307 133 352 114 415 C149 395 164 381 176 359 L171 426 C215 391 242 340 268 300 C294 354 327 381 380 399 C426 384 462 356 486 310 C519 348 543 410 592 427 L585 369 C610 396 630 409 662 419 C642 362 625 309 617 263 L637 273 C613 230 607 185 581 151 L598 159 L569 133 C535 107 478 113 449 106 Q411 91 380 55 Z",mantle,mantleEdge,1.1)
                        for(let side of [-1,1]){
                            c.save();c.translate(380,0);c.scale(side,1)
                            for(let i=0;i<4;i++){
                                const a=29+22*i,b=104+7*i
                                const fold=c.createLinearGradient(a,b,a+68,b+12)
                                fold.addColorStop(0,dark);fold.addColorStop(0.5,steel);fold.addColorStop(1,dark)
                                c.beginPath();c.moveTo(a,b)
                                c.bezierCurveTo(a+49,b+4,a+43,b+79+cloth,a+100,b+132+cloth)
                                c.bezierCurveTo(a+58,b+112+cloth,a+33,b+35,a,b)
                                c.fillStyle=fold;c.globalAlpha=0.40;c.fill();c.globalAlpha=1
                            }
                            const g=grip(side),wx=g[0],wy=g[1]-shoulder
                            const dx=wx-108,dy=wy-135,length=Math.max(1,Math.hypot(dx,dy))
                            const bend=Math.max(10,52-0.13*length)+3*Math.sin(t+side)
                            const ex=108+dx*0.49-dy*bend/length,ey=135+dy*0.49+dx*bend/length
                            // One draped sleeve follows both joints, gathering at the wrist.
                            const sleeve=c.createLinearGradient(ex-12,ey-27,ex+3,ey+14)
                            sleeve.addColorStop(0,dark);sleeve.addColorStop(0.42,steel)
                            sleeve.addColorStop(0.70,root.tint(darkColor,ink,0.18).toString())
                            sleeve.addColorStop(1,dark)
                            c.beginPath();c.moveTo(72,111)
                            c.bezierCurveTo(111,92,ex-22,ey-31,ex+1,ey-23)
                            c.bezierCurveTo(ex+20,ey-20,wx-18,wy-24,wx+1,wy-12)
                            c.quadraticCurveTo(wx+9,wy-3,wx+2,wy+10)
                            c.bezierCurveTo(wx-18,wy+12,ex+23,ey+30,ex,ey+24)
                            c.bezierCurveTo(ex-26,ey+23,108,165,74,153)
                            c.quadraticCurveTo(62,134,72,111);c.fillStyle=sleeve;c.fill()
                            c.beginPath();c.moveTo(88,121)
                            c.bezierCurveTo(115,116,ex-15,ey+3,ex+3,ey+3)
                            c.quadraticCurveTo(ex+17,ey+2,wx-12,wy-5)
                            c.strokeStyle=rim;c.globalAlpha=0.43;c.lineWidth=1.3;c.stroke();c.globalAlpha=1
                            c.restore()
                        }
                        // The overhanging brow casts an unbroken shadow across the face.
                        c.save();c.translate(0,-2+Math.sin(t)*1.1)
                        const hood=c.createRadialGradient(351,49,3,380,90,83)
                        hood.addColorStop(0,rim);hood.addColorStop(0.28,steel)
                        hood.addColorStop(0.67,root.tint(darkColor,ink,0.17).toString());hood.addColorStop(1,dark)
                        path("M390 7 C367 15 344 26 331 49 C314 77 323 95 299 123 C290 136 289 143 284 150 C304 146 315 133 330 135 C347 136 357 152 378 155 C401 159 421 137 440 134 C451 131 459 139 468 141 C451 119 453 103 446 79 C439 49 427 27 405 17 C399 14 397 5 390 7 Z",hood,null,0)
                        path("M316 118 C325 92 347 66 369 58 C389 50 418 66 434 94 C428 110 419 126 400 137 C382 147 363 138 351 131 C335 122 327 117 316 118 Z",hollow,null,0)
                        path("M302 133 C324 108 327 78 353 57 C366 46 380 41 389 22 C386 43 373 50 361 60 C341 76 329 104 302 133 Z",velvet,null,0)
                        path("M327 121 C351 126 368 151 391 143 C409 137 423 120 430 111",null,steel,1.3)
                        path("M336 58 C346 38 374 28 386 17 M407 28 C426 41 434 60 437 76",null,steel,1.1)
                        c.restore()
                    }
                    readonly property color darkColor:"#0a0b10"
                }
                Canvas {
                    id:rift
                    width:Math.min(parent.width*0.88,1320)
                    height:Math.max(details.implicitHeight*1.65+64,Math.min(parent.height*0.53,width*0.51))
                    x:(parent.width-width)/2; y:(parent.height-height)/2+parent.height*(0.05+0.14*loaderPanel.opening)
                    readonly property var lip:[[0.014,0.75],[0.12,0.27],[0.24,0.21],[0.32,0.12],[0.46,0.17],
                            [0.58,0.07],[0.74,0.12],[0.82,0.05],[0.986,0.22],[0.89,0.65],
                            [0.86,0.78],[0.76,0.83],[0.68,0.9],[0.53,0.85],[0.44,0.96],[0.3,0.87],[0.17,0.92]]
                    function edgeY(u){
                        const p=lip.find(v=>Math.abs(v[0]-u)<0.00001)
                        const mid=0.76-0.55*u
                        return (mid+(p[1]-mid)*aperture)*height
                    }
                    property real aperture:loaderPanel.opening
                    property real incision:loaderPanel.ease((loaderPanel.sequence-0.30)/0.40)
                    property real scatter:loaderPanel.ease((loaderPanel.sequence-0.64)/1.27)
                    onScatterChanged:requestPaint()
                    onIncisionChanged:requestPaint()
                    property color ink:theme.highlight
                    onApertureChanged:requestPaint()
                    onInkChanged:requestPaint()
                    onVisibleChanged:if(visible)requestPaint()
                    onPaint:{
                        const c=getContext("2d"), k=aperture, w=width,h=height
                        c.reset()
                        if(incision>0 && k<1){
                            c.beginPath()
                            for(const side of [-1,1]){
                                c.moveTo(w*0.23,h*(0.76-0.55*0.23))
                                for(let n=1;n<=12;n++){
                                    const u=Math.min(incision,n/12)
                                    const x=0.23+side*u*(side<0 ? 0.216 : 0.756)
                                    const kink=Math.sin(u*41+side)*Math.sin(u*Math.PI)*0.045
                                    c.lineTo(w*x,h*(0.76-0.55*x+kink))
                                    if(u===incision)break
                                }
                            }
                            c.strokeStyle=ink.toString();c.globalAlpha=(1-k)*0.25;c.lineWidth=7;c.stroke()
                            c.strokeStyle=theme.text.toString();c.globalAlpha=(1-k)*0.9;c.lineWidth=1.4;c.stroke()
                        }
                        // Split a fan of glass into facets; narrow specular edges turn as they drift.
                        if(incision>0){

                            for(let i=0;i<18;i++){
                                const u=0.12+0.77*((i*7)%18)/17
                                const originX=w*u,originY=h*(0.76-0.55*u)
                                if(u>0.23+0.76*incision)continue
                                const angle=i*2.39996,dx=Math.cos(angle),dy=Math.sin(angle)
                                const len=(0.17+0.12*((i*7)%9)/8)*w
                                const rise=(0.24+0.19*((i*5)%7)/6)*h
                                const x=originX+dx*len*(0.25+scatter*1.12)
                                const y=originY+dy*rise*(0.22+scatter*1.05)
                                c.save();c.translate(x,y);c.rotate(angle+scatter*(i%2 ? 1.4 : -1.1))
                                const radius=5+(i*13)%22
                                c.scale(0.35+0.65*Math.abs(Math.cos(scatter*2+i)),1)
                                c.beginPath();c.moveTo(-radius,-radius*0.27);c.lineTo(radius*0.76,-radius*0.48)
                                c.lineTo(radius*0.21,radius*0.91);c.closePath()
                                c.fillStyle=ink.toString();c.globalAlpha=incision*(0.42-0.23*scatter);c.fill()
                                c.strokeStyle=theme.text.toString();c.lineWidth=1;c.stroke()
                                c.beginPath();c.moveTo(-radius,-radius*0.27);c.lineTo(radius*0.21,radius*0.91)
                                c.globalAlpha*=1.6;c.stroke();c.restore()
                                c.beginPath();c.moveTo(originX,originY)
                                c.lineTo(originX+dx*len*0.44,originY+dy*rise*0.48)
                                c.lineTo(originX+dx*len*0.55+7,originY+dy*rise*0.55)
                                c.lineTo(originX+dx*len*incision,originY+dy*rise*incision)
                                c.globalAlpha=incision*(1-scatter)*0.82;c.strokeStyle=ink.toString();c.lineWidth=1;c.stroke()
                            }
                        }
                        if(k<=0)return
                        // Each lip opens away from the original diagonal incision.
                        function point(i){const x=lip[i][0],mid=0.76-0.55*x;return [x*w,(mid+(lip[i][1]-mid)*k)*h]}
                        c.beginPath()
                        for(let i=0;i<lip.length;i++){const v=point(i);if(i)c.lineTo(v[0],v[1]);else c.moveTo(v[0],v[1])}
                        c.closePath()
                        const voidFill=c.createLinearGradient(0,0,w,h)
                        voidFill.addColorStop(0,root.tint(theme.base,ink,0.27).toString())
                        voidFill.addColorStop(0.35,theme.base.toString());voidFill.addColorStop(0.74,theme.window.toString())
                        voidFill.addColorStop(1,root.tint(theme.base,ink,0.34).toString())
                        c.globalAlpha=0.94;c.fillStyle=voidFill;c.fill();c.strokeStyle=ink.toString()
                        c.globalAlpha=0.10;c.lineWidth=9;c.stroke();c.globalAlpha=0.9;c.lineWidth=1.4;c.stroke()
                        for(let i=1;i<lip.length-1;i+=2){
                            const a=point(i),b=point(i+1),out=(i<8?-1:1)*k
                            c.beginPath();c.moveTo(a[0],a[1]+4*out);c.lineTo(b[0],b[1]+6*out)
                            c.lineTo(a[0]+(b[0]-a[0])*0.38,a[1]+20*out);c.closePath()
                            c.fillStyle=ink.toString();c.globalAlpha=0.19*k;c.fill()
                            c.globalAlpha=0.44*k;c.lineWidth=0.8;c.stroke()
                        }
                    }
                }
                Canvas {
                    id:hands
                    x:guardian.x;y:guardian.y;width:guardian.width;height:guardian.height
                    opacity:guardian.opacity;visible:opacity>0
                    readonly property real clock:loaderPanel.phase
                    onClockChanged:requestPaint()
                    onVisibleChanged:if(visible)requestPaint()
                    onPaint:{
                        const c=getContext("2d");c.reset();c.scale(width/760,height/440)
                        // The side panels hang over the outer edges, away from the loading text.
                        const drop=loaderPanel.ease((loaderPanel.opening-0.12)/0.75)
                        const sway=3*Math.sin(clock*Math.PI/3.6)
                        for(const side of [-1,1]){
                            const u=side<0 ? 0.24 : 0.82
                            const edge=(rift.y-guardian.y+rift.edgeY(u))*440/guardian.height
                            const x=u*760
                            const hem=edge+(side<0 ? 137 : 173)*drop
                            const fabric=c.createLinearGradient(-49,0,5,0)
                            fabric.addColorStop(0,"#0a0b10")
                            fabric.addColorStop(0.45,root.tint(theme.base,theme.highlight,0.31).toString())
                            fabric.addColorStop(1,"#090a10")
                            c.save();c.translate(x,0);c.scale(side<0 ? 1 : -1,1)
                            c.beginPath();c.moveTo(-40,edge-8)
                            c.bezierCurveTo(-35,edge-19,-11,edge-18,1,edge-4)
                            c.bezierCurveTo(-5,edge+35*drop,-10,hem-27,-16+sway,hem+8)
                            c.quadraticCurveTo(-28,hem-8,-30,hem-22)
                            c.quadraticCurveTo(-34,hem-6,-50+sway,hem+20)
                            c.bezierCurveTo(-45,hem-19,-50,edge+26*drop,-40,edge-8)
                            c.closePath();c.fillStyle=fabric;c.globalAlpha=drop*0.96;c.fill()
                            c.strokeStyle=root.tint(theme.base,theme.highlight,0.34).toString()
                            c.lineWidth=1;c.stroke()
                            c.beginPath();c.moveTo(-23,edge-8)
                            c.bezierCurveTo(-26,edge+30*drop,-26,hem-48,-37+sway,hem-4)
                            c.globalAlpha=drop*0.46;c.stroke();c.restore()
                        }
                        for(const side of [-1,1]){
                            const g=guardian.grip(side)
                            const hold=root.failure ? 1 : loaderPanel.ease((loaderPanel.sequence-(side<0 ? 0.83 : 0.91))/0.22)
                            c.save();c.translate(380+side*g[0],g[1]);c.scale(side,1)
                            c.rotate(side<0 ? 0.35 : 0.17)
                            const bone=root.tint(theme.text,theme.highlight,0.22).toString()
                            function segment(ax,ay,bx,by,thickness){
                                c.beginPath();c.moveTo(ax,ay);c.lineTo(bx,by)
                                c.lineCap="round";c.strokeStyle="#13131b";c.lineWidth=thickness+1.8;c.stroke()
                                c.strokeStyle=bone;c.lineWidth=thickness;c.stroke()
                            }
                            segment(-9,-7,-4,-4,5)
                            for(let finger=0;finger<4;finger++){
                                const x=-4+finger*5.5
                                const knuckleY=1+Math.abs(finger-1.5)
                                const curl=x+3-4*hold
                                const tip=18+hold*(4-finger)-Math.abs(finger-1)*2
                                segment(-5+finger*1.8,-7,x,knuckleY,3.6)
                                segment(x,knuckleY,x+2,9,3.3)
                                segment(x+2,10.5,curl+1,tip-5,2.8)
                                segment(curl+0.5,tip-3.6,curl-1,tip,2.3)
                            }
                            segment(-8,-4,-13,2,3.7)
                            segment(-13,3.5,-11,8,3)
                            c.restore()
                        }
                    }
                }
                Item {
                    width:rift.width*0.57; height:details.implicitHeight+12
                    anchors.centerIn:rift
                    opacity:loaderPanel.ease((loaderPanel.opening-0.74)/0.26)
                    visible:opacity>0
                    enabled:opacity>0.8
                    ColumnLayout {
                        id:details; anchors.left:parent.left;anchors.right:parent.right;anchors.verticalCenter:parent.verticalCenter
                        anchors.leftMargin:4;anchors.rightMargin:4;spacing:8
                        RowLayout {
                            Layout.fillWidth:true
                            Label { Layout.fillWidth:true; text:root.startup ? Data.model.osName : root.monitor.name; color:theme.highlight; font.family:"monospace" }
                            Label { visible:!root.startup; text:root.ready+" / "+root.layout.slots.length+" ready";color:theme.muted }
                        }
                        Label {Layout.fillWidth:true;text:root.failure ? "Layout interrupted" : root.layout.name
                               color:theme.text;font.pixelSize:loaderPanel.narrow ? 26 : 39;font.weight:Font.DemiBold}
                        Rectangle {
                            visible:root.startup
                            Layout.fillWidth:true;implicitHeight:4;radius:2;color:theme.mid
                            Rectangle {
                                height:parent.height;radius:2;color:theme.highlight
                                width:parent.width*Math.min(1,loaderPanel.sequence/2.3)
                            }
                        }
                        RowLayout {
                            visible:!root.startup
                            Layout.fillWidth:true;spacing:5
                            Repeater {model:root.layout.slots.length
                                Rectangle {required property int index;Layout.fillWidth:true;height:4;radius:2
                                           color:index<root.ready ? theme.highlight : theme.mid}
                            }
                        }
                        Label {Layout.fillWidth:true;wrapMode:Text.Wrap;text:root.failure || root.phase;color:theme.text;font.pixelSize:loaderPanel.narrow ? 14 : 18}
                        Action {visible:!root.startup;Layout.alignment:Qt.AlignRight;text:root.failure ? "Close" : "Hide"
                                onClicked:if(root.failure) Qt.quit(); else root.tucked=true}
                    }
                }
            }
        }
        Item {
            id: stage
            visible:!root.loading
            readonly property bool menuFocused: Window.active
            onMenuFocusedChanged: if (!menuFocused) root.searching = false
            anchors.fill: parent
            anchors.margins: 8
            readonly property bool horizontal: prefs.anchor === "top" || prefs.anchor === "bottom"
            readonly property bool wide: horizontal && width >= 1100
            readonly property bool stacked: width < 720 || (horizontal && !wide)
            readonly property bool free: prefs.anchor === "floating"
            property real freeX: -1
            property real freeY: 0
            readonly property real gap: 4
            Rectangle {
                id: card
                x: !stage.free && !stage.stacked && prefs.anchor==="left" ? menu.width+stage.gap : 0
                y: !stage.free && (prefs.anchor==="top" || (stage.stacked && prefs.anchor!=="bottom")) ? menu.height+stage.gap : 0
                width: stage.width-(!stage.free && !stage.horizontal && !stage.stacked ? menu.width+stage.gap : 0)
                height: Math.max(1,stage.height-(!stage.free && (stage.horizontal || stage.stacked) ? menu.height+stage.gap : 0))
                radius: 14; color: Qt.alpha(theme.window,0.91); border.color: theme.mid
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 14; spacing: 9
                    RowLayout {
                        Layout.fillWidth: true
                        Micro { text:"LAYOUT PREVIEW"; Layout.fillWidth:true }
                        Label { text:root.monitor.name+" · "+root.layout.name; color:theme.windowText }
                    }
                    Item {
                        id: canvas
                        Rectangle { anchors.fill:parent; radius:10; color:theme.base; border.color:theme.mid }
                        Layout.fillWidth:true; Layout.fillHeight:true
                        Repeater {
                            id:spaceCells
                            model:root.rects
                            Button {
                                id: cell
                                required property int index
                                required property var modelData
                                x:modelData[0]*canvas.width+4; y:modelData[1]*canvas.height+4
                                width:Math.max(1,(modelData[2]-modelData[0])*canvas.width-8)
                                height:Math.max(1,(modelData[3]-modelData[1])*canvas.height-8)
                                readonly property bool selected: root.slot===index
                                readonly property string appName:root.selectedPreset ? root.selectedPreset.apps[index].name : (root.cellApp(index) || {}).name || ""
                                Accessible.name:"Space "+(index+1)+" · "+(appName || "Choose app")
                                onClicked:root.pickSlot(index)
                                background: Rectangle {
                                    radius:8
                                    gradient:Gradient {
                                        GradientStop { position:0; color:root.tint(theme.raised,theme.highlight,cell.selected ? 0.075 : cell.hovered ? 0.055 : 0.012) }
                                        GradientStop { position:1; color:root.tint(theme.plate,theme.highlight,cell.selected ? 0.04 : 0.006) }
                                    }
                                    border.color:gesture.over===cell.index || cell.selected ? theme.highlight : theme.mid
                                    border.width:cell.activeFocus ? 2 : 1
                                    Micro { x:10; y:8; text:"0"+(cell.index+1); color:cell.selected ? theme.highlight : theme.muted }
                                }
                                contentItem: Item {
                                    Column {
                                        anchors.centerIn:parent; width:parent.width-12; spacing:5
                                        opacity:gesture.moving && gesture.origin===cell.index ? 0.35 : 1
                                        Rectangle {
                                            anchors.horizontalCenter:parent.horizontalCenter
                                            width:42; height:42; radius:11
                                            color:cell.appName ? (appIcon.status===Image.Ready ? theme.raised : root.badgeColor(root.picks[cell.index])) : "transparent"
                                            border.color:cell.selected ? Qt.alpha(theme.highlight,0.5) : theme.mid
                                            Image { id:appIcon; anchors.centerIn:parent; width:32; height:32
                                                    source:root.iconSource(root.cellApp(cell.index)); fillMode:Image.PreserveAspectFit }
                                            Text { visible:appIcon.status!==Image.Ready; anchors.centerIn:parent
                                                   text:cell.appName ? cell.appName[0] : "+"; color:theme.text; font.pixelSize:20 }
                                        }
                                        Label { width:parent.width; horizontalAlignment:Text.AlignHCenter; elide:Text.ElideRight
                                                text:cell.appName || "Choose app"; color:theme.text }
                                        Micro { width:parent.width; horizontalAlignment:Text.AlignHCenter; elide:Text.ElideRight
                                                text:(root.cellApp(cell.index) || {}).description || ""; visible:text.length>0 }
                                    }
                                }
                            }
                        }
                        MouseArea {
                            id:gesture
                            anchors.fill:parent
                            property int origin:-1
                            property int over:-1
                            property point start
                            property bool moving:false
                            function hit(x,y) {
                                for (let i=0;i<spaceCells.count;i++) {
                                    const c=spaceCells.itemAt(i)
                                    if (c && x>=c.x && x<c.x+c.width && y>=c.y && y<c.y+c.height) return i
                                }
                                return -1
                            }
                            onPressed: mouse => {
                                start=Qt.point(mouse.x,mouse.y)
                                origin=hit(mouse.x,mouse.y); moving=false
                            }
                            onPositionChanged: mouse => {
                                if (!pressed || origin<0) return
                                if (Math.hypot(mouse.x-start.x,mouse.y-start.y)>=Qt.styleHints.startDragDistance)
                                    moving=true
                                over=moving && root.cellApp(origin) ? hit(mouse.x,mouse.y) : -1
                            }
                            onReleased: mouse => {
                                const to=hit(mouse.x,mouse.y)
                                if (moving && origin>=0) root.swapSpaces(origin,to)
                                else if (origin>=0 && origin===to) root.pickSlot(origin)
                                moving=false; origin=-1; over=-1
                            }
                            onCanceled:{moving=false; origin=-1; over=-1}
                            cursorShape:moving ? Qt.ClosedHandCursor : Qt.ArrowCursor
                            Rectangle {
                                readonly property var app:gesture.origin>=0 ? root.cellApp(gesture.origin) : null
                                visible:gesture.moving && !!app
                                x:gesture.mouseX+9; y:gesture.mouseY+9
                                width:44; height:44; radius:11; opacity:0.74
                                color:theme.raised; border.color:theme.highlight
                                Image { id:dragIcon; anchors.centerIn:parent; width:34; height:34
                                        source:parent.visible ? root.iconSource(parent.app) : ""; fillMode:Image.PreserveAspectFit }
                                Label { anchors.centerIn:parent; color:theme.text; font.pixelSize:20
                                        visible:dragIcon.status!==Image.Ready; text:parent.app ? parent.app.name.charAt(0) : "" }
                            }
                        }
                    }
                    Micro { horizontalAlignment:Text.AlignHCenter; text:"Click a space to choose an app, or drag between spaces to swap."; color:theme.windowText; wrapMode:Text.Wrap; Layout.fillWidth:true }
                }
            }
            Rectangle {
                id: menu
                width: stage.free ? Math.min(470,stage.width) : stage.horizontal || stage.stacked ? stage.width : Math.min(390,stage.width*0.46)
                height: stage.wide ? Math.min(200,stage.height*0.45) : stage.free ? Math.min(530,stage.height) :
                        stage.stacked ? Math.min(265,stage.height*0.50) : stage.height
                x: stage.free ? Math.max(0,Math.min(stage.width-width,stage.freeX<0 ? stage.width-width : stage.freeX)) :
                   prefs.anchor==="right" ? stage.width-width : 0
                y: stage.free ? Math.max(0,Math.min(stage.height-height,stage.freeY)) : prefs.anchor==="bottom" ? stage.height-height : 0
                radius:14; border.color:theme.mid
                gradient:Gradient {
                    GradientStop { position:0; color:Qt.alpha(root.tint(theme.window,theme.text,0.028),0.97) }
                    GradientStop { position:1; color:Qt.alpha(theme.window,0.96) }
                }
                ColumnLayout {
                    anchors.fill:parent; anchors.margins:16; spacing:8
                    ScrollView {
                        Layout.fillWidth:true; Layout.fillHeight:true; clip:true
                        contentWidth:availableWidth
                        GridLayout {
                            width:controlsScroll.availableWidth
                            columns:stage.wide ? 5 : stage.stacked && !stage.free ? 2 : 1
                            columnSpacing:16; rowSpacing:10
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                                Layout.preferredWidth: stage.wide ? controlsScroll.availableWidth * 12/100 - 16 : 180
                                Label { text:"HYPRLAND · WORKSPACE "+root.monitor.workspace; color:theme.windowText; font.pixelSize:10; font.letterSpacing:1 }
                                Heading { text:stage.wide ? "Window\ncontrol" : "Window control"; font.pixelSize:22; font.weight:Font.Medium }
                                DragHandler {
                                    enabled:stage.free; target:null
                                    property real startX
                                    property real startY
                                    onActiveChanged: if (active) { startX=menu.x; startY=menu.y }
                                    onTranslationChanged: if (active) { stage.freeX=startX+translation.x; stage.freeY=startY+translation.y }
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                                Layout.preferredWidth: stage.wide ? controlsScroll.availableWidth * 30/100 - 16 : 180
                                RowLayout {
                                    Layout.fillWidth:true
                                    Micro { text:"ASSIGN APPLICATION"; Layout.fillWidth:true
                                        Rectangle { visible:stage.wide; x:-9; y:-18; width:1; height:145; color:Qt.alpha(theme.mid,0.5) }
                                    }
                                    Micro { text:"SPACE "+(root.slot+1)+" SELECTED" }
                                }
                                TextField {
                                    id:search; enabled:!root.selectedPreset; Layout.fillWidth:true; implicitHeight:43
                                    leftPadding:32; rightPadding:53; font.pixelSize:13; color:theme.text; placeholderTextColor:theme.muted
                                    placeholderText:"Search apps for space "+(root.slot+1)+"…"
                                    background: Rectangle { radius:7; color:theme.base; border.color:search.activeFocus ? theme.highlight : theme.mid }
                                    Label { anchors.left:parent.left; anchors.leftMargin:9; anchors.verticalCenter:parent.verticalCenter; text:""; width:15; height:15
                                        Rectangle { width:9; height:9; radius:5; border.color:theme.muted; color:"transparent" }
                                        Rectangle { x:7; y:9; rotation:45; width:6; height:1.5; color:theme.muted } }
                                    Rectangle { anchors.right:parent.right; anchors.rightMargin:8; anchors.verticalCenter:parent.verticalCenter
                                        width:41; height:20; radius:4; color:theme.raised; border.color:theme.mid
                                        Micro { anchors.centerIn:parent; text:"Ctrl K"; font.pixelSize:9 } }
                                    text:root.query
                                    onTextEdited:{ root.query=text; root.searching=true }
                                    onPressed:root.searching=true
                                    onAccepted: if(root.choices.length) root.assign(root.choices[0].id)
                                    Popup {
                                        id:results
                                        visible:root.searching
                                        y:search.height; width:Math.max(search.width,200)
                                        height:Math.min(220,Math.max(48,root.choices.length*38+10))
                                        modal:false; focus:false; padding:5
                                        background:Rectangle { radius:8; color:theme.window; border.color:theme.mid }
                                        closePolicy:Popup.CloseOnPressOutside
                                        onClosed:root.searching=false
                                        contentItem:ListView {
                                            clip:true; model:root.choices
                                            Label { visible:root.choices.length===0; color:root.rowInk(theme.window); text:"No matching applications" }
                                            delegate:MenuRow {
                                                required property var modelData
                                                width:ListView.view.width; height:38
                                                palette.buttonText:theme.text; palette.highlight:theme.highlight
                                                text:modelData.name; icon.source:root.iconFor(modelData.id)
                                                onClicked:root.assign(modelData.id)
                                            }
                                        }
                                    }
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                                Layout.preferredWidth: stage.wide ? controlsScroll.availableWidth * 18/100 - 16 : 180
                                SectionTitle { number:"01"; title:"Layout"; hint:root.layout.slots.length+" SPACES" }
                                Selector { layoutsMode:true; model:root.layouts; textRole:"name"; currentIndex:root.li; onActivated:i=>root.changeLayout(i) }
                                RowLayout {
                                    Layout.fillWidth:true; spacing:5
                                    Repeater {
                                        model:root.layouts
                                        ToolButton {
                                            required property var modelData
                                            required property int index
                                            id:layoutKey
                                            Layout.fillWidth:true; implicitHeight:32; highlighted:root.li===index
                                            background:Rectangle { radius:5; color:layoutKey.highlighted ? root.tint(theme.plate,theme.highlight,0.13) : theme.plate
                                                border.color:layoutKey.highlighted || layoutKey.visualFocus ? theme.highlight : "transparent" }
                                            Accessible.name:modelData.name
                                            contentItem:Item { Glyph { anchors.centerIn:parent; width:22; height:14; cells:modelData.rects; ink:layoutKey.highlighted ? theme.highlight : theme.muted } }
                                            onClicked:root.changeLayout(index)
                                        }
                                    }
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                                Layout.preferredWidth: stage.wide ? controlsScroll.availableWidth * 20/100 - 16 : 180
                                SectionTitle { number:"02"; title:"Monitor"; hint:"ACTIVE OUTPUT" }
                                Selector { model:root.monitors; textRole:"label"; currentIndex:root.mi; onActivated:i=>root.selectMonitor(i) }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                                Layout.preferredWidth: stage.wide ? controlsScroll.availableWidth * 20/100 - 16 : 180
                                SectionTitle { number:"03"; title:"Menu position" }
                                RowLayout {
                                    Layout.fillWidth:true; spacing:4
                                    Repeater {
                                        model:[["top","Top"],["right","Right"],["bottom","Bottom"],["left","Left"],["floating","Free"]]
                                        Button {
                                            required property var modelData
                                            id: positionButton
                                            Layout.fillWidth:true; implicitWidth:36; implicitHeight:46
                                            highlighted:prefs.anchor===modelData[0]
                                            background: Rectangle { radius:6; color:root.tint(theme.window,theme.highlight,positionButton.highlighted ? 0.17 : 0.04)
                                                border.color:positionButton.highlighted || positionButton.activeFocus ? theme.highlight : theme.mid }
                                            contentItem: Column {
                                                spacing:2
                                                Rectangle { anchors.horizontalCenter:parent.horizontalCenter; width:20; height:14; radius:2; color:"transparent"; border.color:theme.text
                                                    Rectangle {
                                                        readonly property string edge:positionButton.modelData[0]
                                                        width:edge==="top" || edge==="bottom" ? 16 : edge==="floating" ? 9 : 4
                                                        height:edge==="left" || edge==="right" ? 10 : edge==="floating" ? 6 : 3
                                                        x:edge==="right" ? 14 : edge==="floating" ? 6 : 2
                                                        y:edge==="bottom" ? 9 : edge==="floating" ? 4 : 2
                                                        color:theme.text
                                                    }
                                                }
                                                Micro { anchors.horizontalCenter:parent.horizontalCenter; text:positionButton.modelData[1].toUpperCase(); font.pixelSize:9 }
                                            }
                                            Accessible.name:modelData[1]; ToolTip.visible:hovered; ToolTip.text:modelData[1]
                                            onClicked:{ root.searching=false; prefs.anchor=modelData[0]; prefs.sync() }
                                        }
                                    }
                                }
                            }
                        }
                        id:controlsScroll
                    }
                    Rectangle { Layout.fillWidth:true; implicitHeight:1; color:theme.mid }
                    Popup {
                        id:presetDialog
                        property string deleteName:""
                        parent:Overlay.overlay
                        anchors.centerIn:parent
                        width:Math.min(410,parent.width-24)
                        padding:16
                        focus:true
                        modal:true
                        onOpened:{deleteName="";root.presetStatus="";presetName.clear();if(root.request()) presetName.forceActiveFocus()}
                        background:Rectangle { radius:10; color:theme.window; border.color:theme.mid }
                        contentItem:ColumnLayout {
                            spacing:10
                            Heading { text:"Window presets" }
                            ListView {
                                Layout.fillWidth:true
                                Layout.preferredHeight:Math.min(180,Math.max(38,count*38))
                                clip:true
                                model:root.savedPresets
                                Micro { visible:root.savedPresets.length===0; text:"No saved presets yet." }
                                delegate:RowLayout {
                                    id:presetRow
                                    required property var modelData
                                    width:ListView.view.width; height:38
                                    MenuRow { Layout.fillWidth:true; text:presetRow.modelData.name
                                        onClicked:root.choosePreset(presetRow.modelData) }
                                    Action {
                                        text:presetDialog.deleteName===presetRow.modelData.name ? "Confirm" : "Delete"
                                        enabled:!persist.running
                                        onClicked:{
                                            const name=presetRow.modelData.name
                                            if (presetDialog.deleteName!==name) { presetDialog.deleteName=name; return }
                                            persist.deleting=true
                                            persist.command=["/usr/bin/python3",Data.model.script,"--delete-preset",name]
                                            persist.running=true
                                        }
                                    }
                                }
                            }
                            TextField {
                                id:presetName; Layout.fillWidth:true; maximumLength:80
                                placeholderText:"Name this arrangement"
                                enabled:!!root.request() && !root.selectedPreset
                                onAccepted:root.storePreset()
                                color:theme.text; placeholderTextColor:theme.muted
                                background:Rectangle {radius:6;color:theme.base;border.color:theme.mid}
                            }
                            Micro { Layout.fillWidth:true; wrapMode:Text.Wrap
                                    text:root.presetStatus || (root.request() ? "Enter a name and save this arrangement." : "Close this panel and assign a window to space " + (root.layout.slots.findIndex((_,i) => !root.entries[root.picks[i]]) + 1) + " to continue.") }
                            RowLayout {
                                Action {text:"Save preset"; enabled:presetName.enabled && !!presetName.text.trim() && !persist.running; onClicked:root.storePreset()}
                                Action {text:"Close"; onClicked:presetDialog.close()}
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth:true
                        Rectangle { implicitWidth:6; implicitHeight:6; radius:3; color:theme.highlight }
                        Micro { Layout.fillWidth:true; elide:Text.ElideRight; color:theme.muted
                                text:root.message || (root.planned ? "Preview ready" : stage.free ? "Drag by the title" : "Space "+(root.slot+1)+" selected")
                                ToolTip.visible:infoHover.hovered && !!root.message; ToolTip.text:root.message
                                HoverHandler { id:infoHover } }
                        Action { text:root.selectedPreset ? "Manual" : "Presets"; onClicked:{
                            if (root.selectedPreset) {root.selectedPreset=null;root.reset()} else presetDialog.open()
                        } }
                        Action { text:"Close · Esc"; enabled:!save.running; onClicked:Qt.quit() }
                        Action { primary:true; text:"Apply"; enabled:(!!root.selectedPreset || (!!root.planned && root.planned.key===root.key())) && !save.running; onClicked:root.submit() }
                    }
                }
            }
        }
    }

}
'''


LAYOUT_NAMES = {"two-columns": "Two columns", "three-columns": "Three columns",
                "main-plus-two": "Main + two", "grid-2x2": "Grid 2 × 2"}


def preset_db():
    folder = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config")) / "snap-layout-menu"
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "presets.sqlite3")
    db.execute("CREATE TABLE IF NOT EXISTS presets (name TEXT PRIMARY KEY COLLATE NOCASE, data TEXT NOT NULL)")
    return db


def presets():
    with closing(preset_db()) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT data FROM presets ORDER BY name")]


def save_preset(record):
    name = record["name"].strip()
    key = record["layout"]
    count = {"two-columns": 2, "three-columns": 3, "main-plus-two": 3, "grid-2x2": 4}.get(key)
    if not name or len(name) > 80 or count != len(record["apps"]) or count != len(record["rects"]):
        raise ValueError("Enter a name and assign every space before saving.")
    for app in record["apps"]:
        if not app.get("app"):
            raise ValueError("A selected window has no application class.")
        entry = resolve_launcher(app)
        app["desktop"] = entry.get_id().removesuffix(".desktop")
    record["name"] = name
    with closing(preset_db()) as db, db:
        try:
            db.execute("INSERT INTO presets VALUES (?,?)", (name, json.dumps(record)))
        except sqlite3.IntegrityError:
            raise ValueError("That preset name already exists. Choose a new name.") from None
    return record


@lru_cache(maxsize=1)
def desktop_info_type():
    import gi
    try:
        gi.require_version("GioUnix", "2.0")
        from gi.repository import GioUnix
        return GioUnix.DesktopAppInfo
    except (ImportError, ValueError):
        from gi.repository import Gio
        return Gio.DesktopAppInfo


# Native and Flatpak desktop IDs can describe the same Wayland/X11 class.
APP_FAMILIES = (
    ("brave-browser", "brave-browser-stable", "brave", "com.brave.browser"),
    ("google-chrome", "google-chrome-stable", "com.google.chrome"),
    ("chromium", "chromium-browser", "org.chromium.chromium"),
    ("code", "com.visualstudio.code", "com.microsoft.vscode"),
    ("firefox", "org.mozilla.firefox"),
    ("dolphin", "org.kde.dolphin"),
)


def resolve_launcher(app):
    try:
        from gi.repository import Gio
    except ImportError:
        raise ValueError("Install python-gobject to use window presets.") from None
    for candidate in (app.get("desktop"), app["app"]):
        if candidate and "/" not in candidate:
            try:
                entry = desktop_info_type().new(candidate.removesuffix(".desktop") + ".desktop")
            except TypeError:
                continue
            if entry:
                return entry
    target = app["app"].casefold()
    matches = [entry for entry in Gio.AppInfo.get_all()
               if isinstance(entry, desktop_info_type()) and target in {
                   (entry.get_startup_wm_class() or "").casefold(),
                   entry.get_id().removesuffix(".desktop").casefold(),
                   Path(entry.get_executable() or "").name.casefold()}]
    if len(matches) == 1:
        return matches[0]
    reason = "Multiple desktop launchers match" if matches else "No desktop launcher matches"
    raise ValueError(f"{reason} {app['name']} ({app['app']}).")


def launch_entry(app):
    entry = resolve_launcher(app)
    action = next((a for a in entry.list_actions() if a.lower().replace("-", "").replace("_", "") == "newwindow"), None)
    return entry, action


def app_aliases(app):
    aliases = {v.casefold() for v in [app.get("app"), app.get("desktop"), *app.get("aliases", [])] if v}
    for family in APP_FAMILIES:
        if aliases.intersection(family):
            aliases.update(family)
    return aliases


def matches_app(window, app):
    aliases = app_aliases(app)
    classes = {v.casefold() for v in (window.get("class"), window.get("initialClass")) if v}
    if aliases & classes:
        return True
    # Flatpak may export a different desktop ID from the client app_id.
    pid = window.get("pid")
    return bool(app.get("desktop") and type(pid) is int and pid > 0
                and flatpak_id(pid) == app["desktop"].casefold())


@lru_cache(maxsize=512)
def flatpak_id(pid):
    from configparser import ConfigParser, Error
    info = ConfigParser(interpolation=None)
    try:
        info.read(f"/proc/{pid}/root/.flatpak-info")
        return info.get("Application", "name", fallback="").casefold()
    except (Error, OSError, UnicodeError):
        return ""


FILL_TAG = re.compile(r"desktop-v5-max_(-?[0-9]+)_(-?[0-9]+)_([0-9]+)_([0-9]+)\Z")


def layout_candidate(engine, window, monitor):
    """Project normal mode for selection and preview. Leave the live window alone."""
    internal = window.get("fullscreen")
    client = window.get("fullscreenClient")
    if internal not in (0, 1) or client not in (0, 1):
        raise engine.InvalidGeometry("Exit full-screen mode before placing this window.")
    fill_tags = [tag for tag in window.get("tags", []) if tag.startswith(engine.MAX_PREFIX)]
    if len(fill_tags) > 1:
        raise engine.InvalidGeometry("The window has ambiguous Fill restore data.")
    if fill_tags:
        fill = FILL_TAG.fullmatch(fill_tags[0])
        if not fill:
            raise engine.InvalidGeometry("The window has invalid Fill restore data.")
        engine.size_pair(tuple(int(v) for v in fill.groups()[2:]))
    normal = dict(window, floating=True, fullscreen=0, fullscreenClient=0,
                  tags=[tag for tag in window.get("tags", []) if tag not in fill_tags])
    engine.eligible(normal, monitor)
    return normal, fill_tags[0] if fill_tags else None


def window_on_target(engine, address, expected, monitor):
    live = engine.current_window(address)
    if engine.identity(live) != expected or live.get("monitor") != monitor.id:
        raise engine.InvalidGeometry("A selected window was replaced or moved to another monitor.")
    return live


def window_state_dispatch(engine, window, monitor, operations):
    address, _ = engine.identity(window)
    selector = engine.lua_quote("address:" + address)
    name = engine.lua_quote(monitor.name)
    workspace = window["workspace"]["id"]
    guard = (f"local w=hl.get_window({selector}); assert(w and w.monitor and w.monitor.name=={name} "
             f"and w.workspace and w.workspace.id=={workspace} and not w.pinned, 'window moved or changed'); ")
    dispatch = " ".join(f"do local result=hl.dispatch(hl.dsp.window.{op}); assert(result.ok,result.error) end"
                        for op in operations)
    engine.evaluate(guard + dispatch)


def prepare_window_mode(engine, monitor, before, fill_tag):
    operations = []
    if before["fullscreen"] or before["fullscreenClient"]:
        operations.append('fullscreen_state({window=w,internal=0,client=0,action="set"})')
    if not before["floating"]:
        operations.append('float({window=w,action="set"})')
    if fill_tag:
        operations.append(f"tag({{window=w,tag={engine.lua_quote('-'+fill_tag)}}})")
    window_state_dispatch(engine, before, monitor, operations)
    identity = engine.identity(before)
    deadline = time.monotonic() + 1.8
    while True:
        live = window_on_target(engine, identity[0], identity, monitor)
        try:
            engine.eligible(live, monitor)
            return live
        except engine.InvalidGeometry:
            if time.monotonic() >= deadline:
                raise engine.InvalidGeometry("Could not return the selected window to floating mode.") from None
            time.sleep(0.05)


def restore_window_mode(engine, monitor, before, fill_tag):
    identity = engine.identity(before)
    current = window_on_target(engine, identity[0], identity, monitor)
    if current["workspace"]["id"] != before["workspace"]["id"]:
        raise engine.InvalidGeometry("The window moved during recovery.")
    operations = []
    if fill_tag and fill_tag not in current["tags"]:
        # The Fill tag carries the original normal rectangle. Recreate the
        # visible Fill geometry first, then return control to the existing tag.
        engine.eligible(current, monitor)
        expected = engine.rect_of(before)
        if engine.rect_of(current) != expected:
            engine.evaluate(engine.move_code(current, monitor, expected))
            current = engine.wait_rect(identity[0], current, monitor, expected)
        operations.append(f"tag({{window=w,tag={engine.lua_quote('+'+fill_tag)}}})")
    if not before["floating"] and current["floating"]:
        operations.append('float({window=w,action="unset"})')
    if (current["fullscreen"], current["fullscreenClient"]) != (before["fullscreen"], before["fullscreenClient"]):
        operations.append(f'fullscreen_state({{window=w,internal={before["fullscreen"]},'
                          f'client={before["fullscreenClient"]},action="set"}})')
    if operations:
        window_state_dispatch(engine, current, monitor, operations)


def source_workspace(engine, window, target):
    workspace = (window.get("workspace") or {}).get("id")
    if not isinstance(workspace, int) or workspace <= 0:
        raise engine.InvalidGeometry("Window is on a special workspace.")
    if window.get("monitor") != target.id:
        raise engine.InvalidGeometry("Window is on another monitor.")
    layout_candidate(engine, window, replace(target, workspace=workspace))
    return workspace


def transfer(engine, identity, source, destination):
    w = engine.current_window(identity[0])
    if engine.identity(w) != identity or w["workspace"]["id"] != source:
        raise ValueError("Window changed workspace before placement.")
    selector = engine.lua_quote("address:"+identity[0])
    engine.evaluate(f"local w=hl.get_window({selector}); assert(w and w.workspace.id=={source}); "
                    f"local r=hl.dispatch(hl.dsp.window.move({{window=w,workspace='{destination}',follow=false}})); "
                    "assert(r.ok,r.error)")
    deadline = time.monotonic()+2
    while True:
        w = engine.current_window(identity[0])
        if engine.identity(w) != identity:
            raise ValueError("Window was replaced during transfer.")
        if w["workspace"]["id"] == destination:
            return
        if time.monotonic() >= deadline:
            raise ValueError("Workspace transfer was not confirmed.")
        time.sleep(.05)


def is_steam(app):
    return any(str(app.get(k, "")).casefold() in {"steam", "com.valvesoftware.steam"}
               for k in ("app", "desktop"))


def startup_surface(window, app, *, check_visibility=True):
    title = (window.get("title") or "").strip().casefold()
    if window.get("acceptsInput") is False or (check_visibility and window.get("visible") is False):
        return True
    if is_steam(app):
        return title != "steam"
    return not title or title.rstrip(".… ") in {"loading", "starting", "splash", "carregando"}


@dataclass
class PendingWindow:
    slot: int
    app: dict
    excluded: set
    deadline: float
    stamp: tuple | None = None
    stable_since: float = 0


def wait_for_windows(engine, monitor, pending, assigned):
    # Every pending app uses the same IPC snapshot. Requests for another
    # window of the same app only start once the current request is resolved.
    phase = ""
    while pending:
        labels = ", ".join(wait.app["name"] for wait in pending)
        if labels != phase:
            progress(f"Waiting for {labels}…",sum(item is not None for item in assigned))
            phase = labels
        clients = engine.query("clients")
        now = time.monotonic()
        for wait in pending[:]:
            candidates = []
            for window in clients:
                if window.get("monitor") != monitor.id or not window.get("mapped"):
                    continue
                if not matches_app(window, wait.app) or startup_surface(window, wait.app):
                    continue
                try:
                    identity = engine.identity(window)
                    if identity in wait.excluded or identity in assigned:
                        continue
                    source_workspace(engine, window, monitor)
                except engine.InvalidGeometry:
                    continue
                stamp = (identity, tuple(window["size"]), window["workspace"]["id"])
                candidates.append(stamp)
            stamp = candidates[0] if len(candidates) == 1 else None
            if stamp != wait.stamp:
                wait.stamp, wait.stable_since = stamp, now
            elif stamp and now - wait.stable_since >= (0.8 if is_steam(wait.app) else 0.22):
                assigned[wait.slot] = stamp[0]
                pending.remove(wait)
                continue
            if now >= wait.deadline:
                raise ValueError(f"{wait.app['name']} did not expose a unique window on {monitor.name}.")
        if pending:
            time.sleep(0.12)


def launch_window(engine, monitor, app, launcher, reserved, slot):
    clients = engine.query("clients")
    before = {engine.identity(w) for w in clients if w.get("mapped")}
    excluded = set(reserved)
    excluded.update(before)
    if is_steam(app):
        # Steam can turn its startup surface into the main window in place.
        for w in clients:
            if (w.get("mapped") and matches_app(w,app) and startup_surface(w,app,check_visibility=False)
                    and engine.identity(w) not in reserved):
                excluded.discard(engine.identity(w))
    if is_steam(app):
        mains = [w for w in clients if w.get("mapped") and matches_app(w,app) and not startup_surface(w,app,check_visibility=False)]
        if any(w.get("monitor") != monitor.id or engine.identity(w) in excluded for w in mains):
            raise ValueError("Steam already has its main window. Select its open window on that monitor.")
    entry, action = launcher
    desktop = entry.get_id().removesuffix(".desktop").casefold()
    executable = entry.get_executable()
    native_browser = any(desktop in family and Path(executable).name.casefold() in family
                         for family in APP_FAMILIES[:3])
    if is_steam(app):
        entry.launch_uris(["steam://open/main"], None)
    elif native_browser:
        from gi.repository import GLib
        _, argv = GLib.shell_parse_argv(entry.get_commandline())
        args = [v for v in argv if v not in ("%U", "%u", "%F", "%f")]
        subprocess.Popen([*args, "--new-window", "chrome://newtab/"], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif desktop in {"com.brave.browser", "com.google.chrome", "org.chromium.chromium"} and Path(executable).name == "flatpak":
        from gi.repository import GLib
        _, argv = GLib.shell_parse_argv(entry.get_commandline())
        args = [v for v in argv if v not in ("%U", "%u", "%F", "%f", "@@", "@@u")]
        subprocess.Popen([*args, "--new-window", "chrome://newtab/"], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif action:
        entry.launch_action(action, None)
    else:
        entry.launch([], None)
    return PendingWindow(slot, app, excluded, time.monotonic() + (150 if is_steam(app) else 45))


def progress(text, ready=None, error=False):
    event = {"text":text,"error":error}
    if ready is not None:
        event["ready"] = ready
    print("SNAP_UI " + json.dumps(event), flush=True)


def restore(engine, monitor, preset):
    try:
        from gi.repository import GLib
    except ImportError:
        raise ValueError("Install python-gobject to launch desktop applications.") from None
    catalog = {a["desktop"]:a for a in installed_apps()}
    apps = [dict(catalog.get(a.get("desktop"), {}), **a) for a in preset["apps"]]
    # Recover track boundaries from normalized outer rectangles, cancelling the gaps.
    layout = preset["layout"]
    template = engine.LAYOUTS[layout]
    edges = []
    for axis in (0, 1):
        boundaries = {0: 0, 1: 1}
        for seam in {rect[axis] for rect in template} - {0, 1}:
            left = max(r[axis+2] for t,r in zip(template,preset["rects"]) if t[axis+2] == seam)
            right = min(r[axis] for t,r in zip(template,preset["rects"]) if t[axis] == seam)
            boundaries[seam] = Fraction((left+right)/2).limit_denominator(100000)
        edges.append(boundaries)
    engine.LAYOUTS[layout] = tuple(tuple(edges[d%2][v] for d,v in enumerate(t)) for t in template)
    reserved = {tuple(a["identity"]) for a in apps if a.get("identity")}
    assigned = [None] * len(apps)
    transfers = []
    try:
        progress("Looking for windows on this monitor…",0)
        engine.monitor_unchanged(monitor)
        existing = engine.query("clients")
        missing = []
        for slot, app in enumerate(apps):
            explicit = tuple(app.get("identity") or ())
            candidates = []
            blocked = []
            starting = False
            if not app.get("newWindow"):
                for window in existing:
                    if window.get("monitor") != monitor.id or not window.get("mapped"):
                        continue
                    if not matches_app(window, app):
                        continue
                    try:
                        identity = engine.identity(window)
                        if (explicit and identity != explicit) or identity in assigned:
                            continue
                        if identity in reserved and identity != explicit:
                            continue
                        if not explicit and startup_surface(window, app, check_visibility=False):
                            starting |= not window.get("hidden") and (
                                (window.get("workspace") or {}).get("id", 0) > 0)
                            continue
                        workspace = source_workspace(engine, window, monitor)
                    except engine.InvalidGeometry as err:
                        if explicit or (not window.get("hidden") and engine.supported_title(window.get("title"))):
                            blocked.append(str(err))
                        continue
                    candidates.append((workspace != monitor.workspace, window.get("focusHistoryID",999), identity))
            if candidates:
                assigned[slot] = min(candidates)[-1]
            elif blocked:
                raise ValueError(f"{app['name']} is open but cannot occupy this space: {blocked[0]}")
            elif explicit:
                raise ValueError(f"The selected {app['name']} window is no longer available on {monitor.name}.")
            else:
                missing.append((slot, app, starting))

        launches = []
        while missing:
            pending = []
            deferred = []
            launching = set()
            for slot, app, starting in missing:
                keys = app_aliases(app)
                if keys & launching:
                    deferred.append((slot, app, False))
                    continue
                launching.update(keys)
                excluded = reserved.union(i for i in assigned if i is not None)
                if starting:
                    wait = PendingWindow(slot, app, excluded, time.monotonic()+(150 if is_steam(app) else 45))
                else:
                    if not any(m.get("focused") and m["name"] == monitor.name for m in engine.query("monitors")):
                        engine.evaluate("hl.dispatch(hl.dsp.focus({monitor=" + engine.lua_quote(monitor.name) + "}))")
                    wait = launch_window(engine, monitor, app, launch_entry(app), excluded, slot)
                pending.append(wait)
            launches.extend(pending)
            wait_for_windows(engine, monitor, pending, assigned)
            missing = deferred

        # A fast startup surface can be replaced while other slots open.
        live = {engine.identity(w):w for w in engine.query("clients") if w.get("mapped")}
        replacements = []
        for wait in launches:
            current = live.get(assigned[wait.slot])
            if not current or current.get("monitor") != monitor.id or startup_surface(current, wait.app):
                assigned[wait.slot] = None
                replacements.append(replace(wait, deadline=max(wait.deadline,time.monotonic()+3),
                                            stamp=None, stable_since=0))
        wait_for_windows(engine, monitor, replacements, assigned)
        progress("Checking window geometry…",len(assigned))
        for identity in assigned:
            w = engine.current_window(identity[0])
            if engine.identity(w) != identity:
                raise ValueError("A selected window was replaced.")
            if w.get("monitor") != monitor.id:
                raise ValueError("A selected window moved to another monitor.")
            origin = source_workspace(engine,w,monitor)
            if origin != monitor.workspace:
                transfer(engine,identity,origin,monitor.workspace)
                transfers.append((identity,origin))
        req = {"layout":layout, "addresses":[address for address,_ in assigned]}
        apply(engine, monitor, assigned, req)
    except PlacementCommitted:
        raise
    except (KeyboardInterrupt, GLib.Error, RuntimeError, ValueError, OSError, subprocess.SubprocessError) as err:
        details = []
        for identity,origin in reversed(transfers):
            try:
                transfer(engine,identity,monitor.workspace,origin)
            except (RuntimeError,ValueError,OSError,subprocess.SubprocessError) as rollback:
                details.append(str(rollback))
        if isinstance(err, KeyboardInterrupt) and not details:
            raise
        extra = " Workspace recovery: " + ", ".join(details) if details else ""
        raise ValueError(f"Layout interrupted: {err}.{extra}") from err



def installed_apps():
    try:
        from gi.repository import Gio
    except ImportError:
        raise ValueError("Install python-gobject to list installed applications.") from None
    apps = []
    for entry in Gio.AppInfo.get_all():
        if not isinstance(entry, desktop_info_type()) or entry.get_nodisplay() or entry.get_is_hidden():
            continue
        desktop = entry.get_id().removesuffix(".desktop")
        executable = Path(entry.get_executable() or "").name
        wm_class = entry.get_startup_wm_class()
        aliases = [desktop, wm_class, entry.get_string("X-Flatpak"), entry.get_string("X-GNOME-WMClass")]
        if "--app-id=" not in (entry.get_commandline() or "") and executable not in {"env", "flatpak", "sh", "bash", "python", "python3", "electron"}:
            aliases.append(executable)
        icon = entry.get_icon()
        icons = list(icon.get_names()) if isinstance(icon, Gio.ThemedIcon) else []
        if isinstance(icon, Gio.FileIcon):
            icons = [icon.get_file().get_path()]
        if desktop.casefold() == "org.kde.dolphin":
            icons.extend(["org.kde.dolphin", "system-file-manager", "folder"])
        apps.append(dict(desktop=desktop, app=wm_class or desktop, name=entry.get_display_name(),
                         description=entry.get_generic_name() or "", icons=list(filter(None,icons)),
                         aliases=list(filter(None,aliases))))
    # Some native Wayland clients publish the last component of a reverse-DNS ID.
    short_ids = {}
    for app in apps:
        short_ids.setdefault(app["desktop"].rsplit(".", 1)[-1].casefold(), []).append(app)
    for short, entries in short_ids.items():
        if len(entries) == 1 and len(short) >= 3 and short not in {"browser","editor","app","desktop"}:
            entries[0]["aliases"].append(short)
    return sorted(apps, key=lambda a:a["name"].casefold())


def system_name():
    try:
        return platform.freedesktop_os_release().get("NAME") or "Linux"
    except OSError:
        return "Linux"


def inventory(engine, monitors, clients, focused, outputs=()):
    by_name = {output["name"]: output for output in outputs}
    catalog = installed_apps()
    displays = []
    for monitor in monitors:
        windows = []
        for w in clients:
            if (w.get("monitor") != monitor.id or not w.get("mapped") or w.get("hidden")
                    or (w.get("workspace") or {}).get("id",0) <= 0):
                continue
            matches = [a for a in catalog if matches_app(w,a)]
            try:
                workspace = source_workspace(engine, w, monitor)
            except engine.InvalidGeometry:
                continue
            address, _ = engine.identity(w)
            exact = next((a for a in matches if a["desktop"].casefold()==w["class"].casefold()), None)
            app = exact or (matches[0] if len(matches)==1 else {})
            name = app.get("name", w["class"])
            windows.append(dict(app, address=address, identity=list(engine.identity(w)),
                                app=w["class"], name=name, workspace=workspace, desktop=app.get("desktop",""),
                                label=f"{name} · Open {1+sum(v['name']==name for v in windows)}"
                                + (f" · Workspace {workspace}" if workspace != monitor.workspace else "")))
        output = by_name.get(monitor.name, {})
        label = f"{monitor.name} · {output.get('width', monitor.logical.w)} × {output.get('height', monitor.logical.h)}"
        if output.get("refreshRate"):
            label += f" · {output['refreshRate']:.0f} Hz"
        displays.append({"id": monitor.id, "name": monitor.name, "workspace": monitor.workspace, "label": label,
                         "windows": windows})
    layouts = [{"key": key, "name": LAYOUT_NAMES[key], "slots": engine.SLOT_NAMES[key],
                "rects": [list(map(float, rect)) for rect in regions]}
               for key, regions in engine.LAYOUTS.items()]
    prefs = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config")) / "snap-layout-menu"
    prefs.mkdir(parents=True, exist_ok=True)
    return {"osName":system_name(),"catalog":catalog, "monitors": displays, "layouts": layouts, "active": focused,
            "paletteFile": str(Path(os.environ.get("XDG_STATE_HOME", Path.home()/".local/state")) /
                               "quickshell/user/generated/colors.json"),
            "presets":presets(), "settings": (prefs/"position.ini").as_uri(), "script": str(Path(__file__).resolve())}


def show_login_splash():
    qs = shutil.which("qs") or shutil.which("quickshell")
    if not qs:
        raise ValueError("Quickshell executable not found.")
    model = {
        "startup": True,
        "osName": system_name(),
        "catalog": [],
        "monitors": [{"id": -1, "name": "", "windows": []}],
        "layouts": [{"key": "startup", "name": "Starting Hyprland", "slots": [], "rects": []}],
        "paletteFile": str(Path(os.environ.get("XDG_STATE_HOME", Path.home()/".local/state")) /
                           "quickshell/user/generated/colors.json"),
    }
    with tempfile.TemporaryDirectory(prefix="reaper-login-") as temp:
        folder = Path(temp)
        model["settings"] = (folder / "settings.ini").as_uri()
        qml = folder / "shell.qml"
        qml.write_text(QML, encoding="utf-8")
        (folder / "model.js").write_text(".pragma library\nvar model = " + json.dumps(model), encoding="utf-8")
        subprocess.run([qs, "-p", str(qml)], check=True, timeout=8)


def choose(model, snapshot, engine):
    qs = shutil.which("qs") or shutil.which("quickshell")
    if not qs:
        raise ValueError("Quickshell executable not found.")
    with tempfile.TemporaryDirectory(prefix="menu-layouts-") as temp:
        folder = Path(temp)
        qml = folder / "shell.qml"
        original = folder / "snapshot.json"
        original.write_text(json.dumps(snapshot), encoding="utf-8")
        ui = QML
        # Older Quickshell releases lack the Wayland BackgroundEffect attached type.
        roots = [Path("/usr/lib/qt6/qml"), Path("/usr/lib64/qt6/qml")]
        roots.extend(Path(p) for p in os.environ.get("QML_IMPORT_PATH", "").split(":") if p)
        native = any("BackgroundEffect" in file.read_text(errors="replace")
                     for root in roots for file in (root/"Quickshell/Wayland").glob("*.qmltypes"))
        if native:
            ui = ui.replace("// BLUR_PANEL", "BackgroundEffect.blurRegion: Region { item: dock.contentItem }")
        # The layer rule also covers compositors without ext-background-effect-v1.
        try:
            engine.evaluate('hl.layer_rule({name="snap-layout-menu-blur",match={namespace="^snap-layout-menu$"},blur=true})')
        except RuntimeError as err:
            print("Panel blur rule:", err, file=sys.stderr)
        qml.write_text(ui, encoding="utf-8")
        (folder / "model.js").write_text(".pragma library\nvar model = " + json.dumps(model), encoding="utf-8")
        subprocess.run([qs, "-p", str(qml)], check=True,
                       env=dict(os.environ, SNAP_MENU_SNAPSHOT=str(original)))



def use_compact_steam_bounds(engine):
    original_bounds = engine.window_bounds
    def menu_bounds(window):
        bounds = original_bounds(window)
        if (window.get("xwayland") and window.get("class","").casefold()=="steam"
                and window.get("title","").casefold()=="steam"):
            # The main Steam client can accept layout cells below its X11 hints.
            # Preserve X11 type checks, maximums and the engine's measured-geometry check.
            return dict(bounds, min=[min(bounds["min"][0],480), min(bounds["min"][1],300)])
        return bounds
    engine.window_bounds = menu_bounds


def plan(engine, monitor, clients, request, *, preview=False):
    key = request["layout"]
    addresses = request["addresses"]
    if key not in engine.LAYOUTS or len(addresses) != len(engine.LAYOUTS[key]):
        raise ValueError("Selection does not match the layout.")
    slots = engine.assignments([f"{n}={addr}" for n, addr in enumerate(addresses, 1)], key)
    estimated = False
    if preview:
        expected = {app["identity"][0]: tuple(app["identity"]) for app in request["apps"]}
        clients = []
        for addr in slots.values():
            live = window_on_target(engine, addr, expected[addr], monitor)
            normal, _ = layout_candidate(engine, live, monitor)
            estimated |= normal != live
            clients.append(live)
    area = monitor.usable
    if estimated:
        # Borders and size constraints can change with the window state.
        # Estimate the slot layout here and measure the restored clients on apply.
        jobs = []
        zones = engine.geometry(area, key)
    else:
        jobs = engine.prepare_batch(monitor, clients, key, slots)
        zones = [job for _, job in jobs]
    rects = []
    for zone in zones:
        rect = zone["outer"]
        x = rect["x"] - area.x
        y = rect["y"] - area.y
        rects.append([x/area.w, y/area.h, (x+rect["w"])/area.w, (y+rect["h"])/area.h])
    return jobs, rects


class PlacementCommitted(RuntimeError):
    pass


def apply(engine, monitor, identities, request):
    key = request["layout"]
    with engine.registry_lock() as path:
        data = engine.load_registry(path)
        engine.monitor_unchanged(monitor)
        selected = []
        for address, stable_id in identities:
            live = window_on_target(engine, address, (address, stable_id), monitor)
            normal, fill_tag = layout_candidate(engine, live, monitor)
            selected.append((live, normal, fill_tag))
        changes = []
        normal_sizes = {}
        original_size = engine.original_size
        # Keep the old floating size in the new snap tag when leaving legacy Fill.
        def saved_size(window):
            identity = engine.identity(window)
            if identity in normal_sizes:
                return normal_sizes[identity]
            return original_size(window)
        engine.original_size = saved_size
        try:
            clients = []
            for live, normal, fill_tag in selected:
                if live != normal:
                    changes.append((live, fill_tag))
                    live = prepare_window_mode(engine, monitor, live, fill_tag)
                    if fill_tag:
                        normal_sizes[engine.identity(live)] = engine.size_pair(tuple(
                            int(v) for v in FILL_TAG.fullmatch(fill_tag).groups()[2:]))
                clients.append(live)
            jobs, rects = plan(engine, monitor, clients, request)
            if not changes and request.get("rects") is not None and rects != request["rects"]:
                raise ValueError("Geometry changed since preview. Reopen the menu.")
            progress("Positioning windows…",len(jobs))
            done = engine.apply_batch(monitor, jobs)
        except (Exception, KeyboardInterrupt):
            for before, fill_tag in reversed(changes):
                try:
                    restore_window_mode(engine, monitor, before, fill_tag)
                except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as err:
                    print(f"Window mode recovery failed: {err}", file=sys.stderr)
            raise
        finally:
            engine.original_size = original_size
        try:
            group = engine.make_group(monitor, done)
            engine.save_registry(path, engine.register_group(data, group))
        except Exception as exc:
            raise PlacementCommitted(f"Windows placed, but registration failed: {exc}") from exc
        try:
            engine.activate_group(monitor, group)
        except Exception as exc:
            raise PlacementCommitted(f"Layout applied and registered, but focus was not confirmed: {exc}") from exc
    print("Applied and registered:", LAYOUT_NAMES[key])


def main():
    if sys.argv[1:] == ["--splash"]:
        show_login_splash()
        return
    if sys.argv[1:2] == ["--delete-preset"]:
        with closing(preset_db()) as db, db:
            db.execute("DELETE FROM presets WHERE name=?", (sys.argv[2],))
        print(json.dumps({"presets":presets()}))
        return
    if sys.argv[1:2] == ["--save-preset"]:
        save_preset(json.loads(sys.argv[2]))
        print(json.dumps({"presets":presets()}))
        return
    source = Path(__file__).resolve().with_name("snap-layout-apply.py")
    if not source.is_file():
        raise ValueError(f"Place this menu next to {source.name}.")
    spec = importlib.util.spec_from_file_location("snap_layout_apply", source)
    engine = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = engine
    spec.loader.exec_module(engine)
    use_compact_steam_bounds(engine)
    # The menu's main-and-stack preset uses the same preferred tracks for
    # the diagram, the read-only preflight and the actual placement.
    seam = Fraction(8, 13)
    engine.LAYOUTS["main-plus-two"] = ((0, 0, seam, 1), (seam, 0, 1, Fraction(1, 2)),
                                       (seam, Fraction(1, 2), 1, 1))
    preview = sys.argv[1:2] == ["--prever"]
    worker = sys.argv[1:2] == ["--apply-menu"]
    if preview or worker:
        raw, clients = json.loads(Path(os.environ["SNAP_MENU_SNAPSHOT"]).read_text())
    else:
        raw, clients = engine.query("monitors"), engine.query("clients")
    monitors = [m for row in raw if (m := engine.Monitor.from_json(row)) is not None]
    if not monitors:
        raise ValueError("No monitor available.")
    focused = next((row["name"] for row in raw if row.get("focused")), monitors[0].name)
    if not (preview or worker):
        try:
            cursor = engine.query("cursorpos")
            focused = engine.cursor_monitor(monitors, cursor["x"], cursor["y"]).name
        except (engine.InvalidGeometry, KeyError, TypeError, OSError, subprocess.SubprocessError):
            pass
        choose(inventory(engine, monitors, clients, focused, raw), [raw, clients], engine)
        return
    choice = json.loads(sys.argv[2])
    monitor = next((m for m in monitors if m.name == choice["monitor"]), None)
    if monitor is None:
        raise ValueError("Invalid monitor.")
    if hasattr(engine, "require_resize_sync"):
        engine.require_resize_sync()
    if preview:
        _, rects = plan(engine, monitor, clients, choice, preview=True)
        print(json.dumps({"rects": rects}))
    elif "preset" in choice or choice.get("addresses") is None:
        preset = next((r for r in presets() if r["name"] == choice["preset"]), None) if "preset" in choice else choice
        if preset is None:
            raise ValueError("Preset not found.")
        lock = Path(os.environ["XDG_RUNTIME_DIR"]) / "snap-menu-restore.lock"
        with lock.open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("Another preset is already opening.") from None
            restore(engine, monitor, preset)
    else:
        expected = [tuple(app["identity"]) for app in choice["apps"]]
        if [item[0] for item in expected] != choice["addresses"]:
            raise ValueError("The selected windows changed.")
        apply(engine, monitor, expected, choice)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Cancelled.")
    except (KeyError, OSError, TypeError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as err:
        if sys.argv[1:2] == ["--prever"]:
            print(str(err),file=sys.stderr)
            print(json.dumps({"error":str(err) or "Preview unavailable."}))
        elif sys.argv[1:2] in (["--save-preset"], ["--delete-preset"]):
            print(json.dumps({"error": str(err)}))
        else:
            if sys.argv[1:2] == ["--apply-menu"]:
                progress(str(err),error=True)
            sys.exit(f"Error: {err}")
