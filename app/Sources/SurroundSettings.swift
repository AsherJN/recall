import Foundation
import SwiftUI

/// Settings › Audio › Headphone surround › Settings… (SurroundSettingsSheet): the player's own
/// version of the fitted model, heard live while it's tuned and baked for Wine on Save. From
/// SteamDriver (docs/SURROUND.md there).
///
/// The live preview is Contents/Helpers/surround_preview (scripts/surround_preview.c): the fit's own
/// model (scripts/surround_fit/render2.c) with these settings, played on the Mac's output directly,
/// so a change is heard at once without Wine. Save has it bake the same filters, gains and tail
/// into <root>/surround-settings.sdsurr, which the worker passes to Wine as
/// WINE_HEADPHONE_SURROUND_FILTERS (wine-coreaudio-headphone-surround.patch loads it) from the next
/// launch. Back at the fitted values and saved, the file goes and Wine plays the fitted file the app
/// ships (Resources/Surround/surround-fitted.sdsurr, baked from scripts/surround/fitted.txt).
enum SurroundKnobs {
    struct Knob:Identifiable {
        let key:String,group:Group,fitted:Double,range:ClosedRange<Double>,unit:String
        var id:String { key }
        var title:String {
            switch key {
            case "front","el_front": L("Front")
            case "side","el_side","g_side": L("Sides")
            case "back","el_back","g_back": L("Back")
            case "ild": L("Left/right")
            case "itd": L("Timing")
            case "tail": L("Amount")
            case "rt": L("Length")
            case "lo_g": L("Bass")
            case "hi_g": L("Treble")
            default: key
            }
        }
        var help:String {
            switch key {
            case "front": L("How far left and right the front speakers sit")
            case "side": L("Where the side speakers sit (90° is straight out to the side)")
            case "back": L("Where the back speakers sit (180° is straight behind)")
            case "el_front": L("Higher or lower in front. It also changes the overall tone a little.")
            case "el_side": L("Higher or lower at the sides")
            case "el_back": L("Higher or lower behind")
            case "ild": L("How much louder the near ear is: more is wider")
            case "itd": L("How much earlier the near ear hears it")
            case "tail": L("How much room sound: none is dry and close, more is farther away")
            case "rt": L("How long the room sound lasts")
            case "lo_g": L("Low frequencies, below about 170 Hz")
            case "hi_g": L("High frequencies, above about 5.6 kHz")
            case "g_side": L("The side speakers’ level")
            case "g_back": L("The back speakers’ level")
            default: ""
            }
        }
    }
    enum Group:CaseIterable {
        case positions,tilt,width,room,tone,levels
        var title:String {
            switch self {
            case .positions: L("Speaker positions")
            case .tilt: L("Tilt")
            case .width: L("Width")
            case .room: L("Room")
            case .tone: L("Tone")
            case .levels: L("Levels")
            }
        }
    }
    /// What the page offers, with the fitted values (SteamDriver's docs/SURROUND.md, "The fitted model").
    static let all:[Knob]=[
        Knob(key:"front",group:.positions,fitted:42.6106,range:20...70,unit:"°"),
        Knob(key:"side",group:.positions,fitted:85.3018,range:60...120,unit:"°"),
        Knob(key:"back",group:.positions,fitted:136.767,range:110...170,unit:"°"),
        Knob(key:"el_front",group:.tilt,fitted:-17.9653,range:-30...30,unit:"°"),
        Knob(key:"el_side",group:.tilt,fitted:17.3703,range:-30...45,unit:"°"),
        Knob(key:"el_back",group:.tilt,fitted:3.02427,range:-30...45,unit:"°"),
        Knob(key:"ild",group:.width,fitted:0.747875,range:0.3...1.5,unit:"×"),
        Knob(key:"itd",group:.width,fitted:0.980094,range:0.5...1.5,unit:"×"),
        Knob(key:"tail",group:.room,fitted:0.716398,range:0...2,unit:"×"),
        Knob(key:"rt",group:.room,fitted:0.43569,range:0.15...1.2,unit:" s"),
        Knob(key:"lo_g",group:.tone,fitted:-3.53549,range:-12...6,unit:" dB"),
        Knob(key:"hi_g",group:.tone,fitted:-9.11723,range:-18...6,unit:" dB"),
        Knob(key:"g_side",group:.levels,fitted:0.136804,range:-6...6,unit:" dB"),
        Knob(key:"g_back",group:.levels,fitted:-0.535721,range:-6...6,unit:" dB"),
    ]
    /// The rest of the fitted model, not on the page (render2's knobs).
    static let fixed="ild_lo=0.834084 ild_hi=1.0258 contrast=0.434911 smooth=0.9529 xover=18.1179 eq=0.663981 lo_f=171.974 hi_f=5578.91 d_side=0 d_back=0 early=0 room_lp=1033.36 tail_lp=6271.11 tail_ms=5.04038"
    static var fitted:[String:Double] { Dictionary(uniqueKeysWithValues:all.map { ($0.key,$0.fitted) }) }
}

@MainActor @Observable final class SurroundSettings {
    enum Phase:Equatable { case idle, starting, ready, playing, failed(String) }
    var phase:Phase = .idle
    /// The values heard now, and the ones saved for Overwatch.
    var values=SurroundKnobs.fitted
    private(set) var saved=SurroundKnobs.fitted
    var surround=true { didSet { send("surround \(surround ? 1 : 0)") } }
    var volume:Double=0.2 { didSet { send(String(format:"gain %.3f",volume)) } }
    var length:Double=0
    var time:Double=0
    var angle:Double?
    var pattern:Int?
    var fileName:String?
    var fileChannels:Int?
    var notice=""
    var isPlaying:Bool { phase == .playing }
    var isFailed:Bool { if case .failed=phase { true } else { false } }
    var changed:Bool { SurroundKnobs.all.contains { abs((values[$0.key] ?? $0.fitted)-(saved[$0.key] ?? $0.fitted)) > 1e-6 } }
    var isFitted:Bool { SurroundKnobs.all.allSatisfy { abs((values[$0.key] ?? $0.fitted)-$0.fitted) < 1e-6 } }
    static var patternNames:[String] { [L("a slow lap clockwise"),L("two fast laps counterclockwise"),L("jumps clockwise, three hits a spot"),L("front and back"),L("right and left")] }

    /// The settings (JSON, to show them again) and the baked filters Wine loads, in Recall's folder.
    nonisolated static func settingsFile(root:URL)->URL { root.appendingPathComponent("surround-settings.json") }
    nonisolated static func bakedFile(root:URL)->URL { root.appendingPathComponent("surround-settings.sdsurr") }
    /// The filters Wine plays (worker: launch --surround-filters): the player's saved ones, else the
    /// fitted ones baked into Resources/Surround by build_native_app.py. The driver has none built in.
    nonisolated static func filters(root:URL)->URL? {
        let own=bakedFile(root:root)
        if FileManager.default.fileExists(atPath:own.path) { return own }
        return Bundle.main.url(forResource:"surround-fitted",withExtension:"sdsurr",subdirectory:"Surround")
    }

    private let root:URL
    private var task:Process?
    private var input:FileHandle?
    private var pendingSet:Task<Void,Never>?
    private var onBaked:((Bool)->Void)?

    init(root:URL) {
        self.root=root
        if let data=try? Data(contentsOf:Self.settingsFile(root:root)),
           let json=try? JSONSerialization.jsonObject(with:data) as? [String:Double] {
            for knob in SurroundKnobs.all { if let v=json[knob.key] { saved[knob.key]=min(max(v,knob.range.lowerBound),knob.range.upperBound) } }
        }
        values=saved
    }

    /// Starts the preview (when the sheet opens).
    func start() {
        guard task == nil else { return }
        let exe=Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/surround_preview")
        guard FileManager.default.isExecutableFile(atPath:exe.path),
              let head=Bundle.main.url(forResource:"kemar",withExtension:"head",subdirectory:"Surround"),
              let clip=Bundle.main.url(forResource:"ball-bounce",withExtension:"wav",subdirectory:"Surround") else {
            phase = .failed(L("This copy of {0} has no live preview.",Brand.name));return
        }
        let process=Process(),out=Pipe(),inPipe=Pipe(),lines=LineSplitter()
        process.executableURL=exe
        process.arguments=[head.path,clip.path]+SurroundKnobs.fixed.split(separator:" ").map(String.init)+knobArguments()
        process.standardOutput=out;process.standardInput=inPipe;process.standardError=FileHandle.nullDevice
        out.fileHandleForReading.readabilityHandler={ [weak self] handle in
            let data=handle.availableData
            guard !data.isEmpty else { handle.readabilityHandler=nil;return }
            let ready=lines.add(data)
            Task { @MainActor in for line in ready { self?.line(line) } }
        }
        process.terminationHandler={ [weak self] _ in
            Task { @MainActor in
                guard let self else { return }
                self.task=nil;self.input=nil
                if self.phase != .idle,!self.isFailed { self.phase = .idle }
            }
        }
        signal(SIGPIPE,SIG_IGN)
        do { try process.run();task=process;input=inPipe.fileHandleForWriting;phase = .starting;send(String(format:"gain %.3f",volume)) }
        catch { phase = .failed(L("The live preview couldn’t start: {0}",error.localizedDescription)) }
    }
    /// Ends the preview (when the sheet closes).
    func stop() {
        send("quit")
        let running=task
        Task { try? await Task.sleep(for:.seconds(1));if running?.isRunning == true { running?.terminate() } }
        task=nil;input=nil;phase = .idle;angle=nil
    }

    func playPause() {
        switch phase {
        case .playing: send("pause");phase = .ready
        case .ready: send("play");phase = .playing
        default: break
        }
    }
    func replay() { time=0;send("seek 0");send("play");phase = .playing }
    func seek(to seconds:Double) { time=max(0,min(seconds,length));send(String(format:"seek %.2f",time)) }
    func playFile(_ url:URL) { send("pause");phase = .ready;fileName=url.lastPathComponent;fileChannels=nil;send("file \(url.path)") }
    func backToTest() { send("pause");phase = .ready;fileName=nil;fileChannels=nil;send("test") }

    /// A slider moved: heard after a short pause in the movement (each change fades the sound briefly).
    func set(_ key:String, _ value:Double) {
        values[key]=value
        pendingSet?.cancel()
        pendingSet=Task { @MainActor in
            try? await Task.sleep(for:.milliseconds(120))
            guard !Task.isCancelled else { return }
            self.send("set "+self.knobArguments().joined(separator:" "))
        }
    }
    func resetToFitted() {
        values=SurroundKnobs.fitted
        send("set "+knobArguments().joined(separator:" "))
    }
    /// Save for Overwatch: bakes the filters (or, at the fitted values, removes the file so Wine
    /// plays the fitted ones the app ships) and keeps the values for next time.
    func save(_ done:@escaping (Bool)->Void) {
        let fm=FileManager.default
        if isFitted {
            try? fm.removeItem(at:Self.bakedFile(root:root));try? fm.removeItem(at:Self.settingsFile(root:root))
            saved=values;notice=L("Saved. Overwatch uses the fitted settings from its next launch.");done(true);return
        }
        guard input != nil else { notice=L("The live preview isn’t running, so nothing was saved.");done(false);return }
        onBaked={ [weak self] ok in
            guard let self else { return }
            if ok,let data=try? JSONSerialization.data(withJSONObject:self.values,options:[.prettyPrinted,.sortedKeys]) {
                try? data.write(to:Self.settingsFile(root:self.root),options:.atomic)
                self.saved=self.values
                self.notice=L("Saved. Overwatch uses these settings from its next launch.")
            } else { self.notice=L("The settings couldn’t be saved.") }
            done(ok)
        }
        send("set "+knobArguments().joined(separator:" "))
        send("bake \(Self.bakedFile(root:root).path)")
    }
    /// Closing without saving: back to the saved values.
    func discardChanges() { values=saved }

    private func knobArguments()->[String] {
        SurroundKnobs.all.map { String(format:"%@=%.6g",$0.key,values[$0.key] ?? $0.fitted) }
    }
    private func send(_ line:String) {
        guard let input,task?.isRunning == true else { return }
        try? input.write(contentsOf:Data((line+"\n").utf8))
    }
    private func line(_ line:String) {
        let parts=line.split(separator:" ",maxSplits:1).map(String.init)
        guard let head=parts.first else { return }
        let rest=parts.count > 1 ? parts[1] : ""
        switch head {
        case "ready": if phase == .starting { phase = .ready }
        case "length": length=Double(rest) ?? length;time=0
        case "time": time=Double(rest) ?? time
        case "hit":
            let v=rest.split(separator:" ").compactMap { Double($0) }
            if v.count == 2 { angle=v[0];pattern=Int(v[1]) }
        case "end": phase = .ready;time=length;angle=nil
        case "file": fileChannels=Int(rest.split(separator:" ").first ?? "")
        case "baked": onBaked?(true);onBaked=nil
        case "error":
            if let onBaked { onBaked(false);self.onBaked=nil }
            else { notice=L("The live preview couldn’t do that: {0}",rest) }
        default: break
        }
    }
}

/// Splits a pipe's output into lines across reads.
private final class LineSplitter:@unchecked Sendable {
    private var pending=Data()
    private let lock=NSLock()
    func add(_ data:Data)->[String] {
        lock.lock();defer { lock.unlock() }
        pending.append(data)
        var lines=[String]()
        while let end=pending.firstIndex(of:0x0A) {
            lines.append(String(decoding:pending[pending.startIndex..<end],as:UTF8.self).trimmingCharacters(in:.whitespacesAndNewlines))
            pending=Data(pending[pending.index(after:end)...])
        }
        return lines
    }
}

/// A head with the seven 7.1 speakers around it (top is in front); the bouncing ball shows as a
/// dot where it is.
struct SurroundSpeakers:View {
    var angle:Double?
    private static let speakers:[(String,Double)]=[("FL",-30),("FC",0),("FR",30),("SR",90),("BR",150),("BL",-150),("SL",-90)]
    var body:some View {
        ZStack {
            Circle().strokeBorder(Color.primary.opacity(0.12),lineWidth:1).frame(width:54,height:54)
            Image(systemName:"headphones").font(.system(size:15,weight:.medium)).foregroundStyle(.secondary)
            ForEach(Self.speakers,id:\.0) { speaker in
                Circle().fill(Color.primary.opacity(0.25)).frame(width:7,height:7)
                    .offset(x:27*sin(speaker.1 * .pi/180),y:-27*cos(speaker.1 * .pi/180))
            }
            if let angle {
                Circle().fill(LauncherStyle.accent).frame(width:11,height:11)
                    .offset(x:27*sin(angle * .pi/180),y:-27*cos(angle * .pi/180))
                    .animation(.easeOut(duration:0.25),value:angle)
            }
        }.frame(width:66,height:66).accessibilityElement().accessibilityLabel(L("Speakers around you"))
    }
}
