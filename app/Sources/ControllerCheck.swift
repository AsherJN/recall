import Foundation
import Observation

/// Settings › General › Controller › Check (ControllerCheckSheet): what Overwatch would get from the
/// player's controller. controller_check.exe (scripts/controller_check.c, in the app's Resources) runs
/// with the active runtime's Wine in a prefix of its own (<root>/controller-check/prefix, made on
/// first use), never the game's, and streams what XInput reports. The check names one input at a
/// time; once the pad is at rest, the first button pressed or trigger pulled is what arrived for it.
/// The sticks are left out, so drift can't count. While a stick moves, the probe's update count is
/// the pad's report rate as a game sees it.
@MainActor @Observable
final class ControllerCheck {
    enum Input:CaseIterable {
        case a,b,x,y,lb,rb,lt,rt,up,down,left,right,start,back,leftStick,rightStick
        var name:String {
            switch self {
            case .a: "A"
            case .b: "B"
            case .x: "X"
            case .y: "Y"
            case .lb: "LB"
            case .rb: "RB"
            case .lt: "LT"
            case .rt: "RT"
            case .up: L("D-pad up")
            case .down: L("D-pad down")
            case .left: L("D-pad left")
            case .right: L("D-pad right")
            case .start: L("Menu")
            case .back: L("View")
            case .leftStick: L("Left stick click")
            case .rightStick: L("Right stick click")
            }
        }
        /// XInput's wButtons bit; the triggers have none.
        var bit:UInt16? {
            switch self {
            case .up: 0x0001
            case .down: 0x0002
            case .left: 0x0004
            case .right: 0x0008
            case .start: 0x0010
            case .back: 0x0020
            case .leftStick: 0x0040
            case .rightStick: 0x0080
            case .lb: 0x0100
            case .rb: 0x0200
            case .a: 0x1000
            case .b: 0x2000
            case .x: 0x4000
            case .y: 0x8000
            case .lt,.rt: nil
            }
        }
    }
    enum Phase:Equatable { case idle, preparing, starting, waiting, checking, done, failed(String) }

    private(set) var phase=Phase.idle
    /// What arrived for each input, in Input.allCases order; nil until it's been asked for.
    private(set) var got=[Input?](repeating:nil,count:Input.allCases.count)
    private(set) var current=0
    /// The highest update count of the last three seconds: about the pad's rate while a stick moves.
    private(set) var rate:Int?
    private var recentRates=[Int]()
    private var armed=false
    private var process:Process?
    private let runtime:URL, prefix:URL

    init(root:URL, runtime:String) {
        self.runtime=root.appendingPathComponent("runtimes/\(runtime)")
        prefix=root.appendingPathComponent("controller-check/prefix")
    }

    var wrong:[(expected:Input,got:Input)] {
        zip(Input.allCases,got).compactMap { expected,got in got.flatMap { $0 == expected ? nil : (expected,$0) } }
    }

    func start() {
        guard phase == .idle || phase == .done || isFailed else { return }
        restartSteps()
        guard let probe=Bundle.main.url(forResource:"controller_check",withExtension:"exe") else {
            phase = .failed(L("This copy of {0} doesn’t include the controller check.",Brand.name));return
        }
        let wine=runtime.appendingPathComponent("bin/wine")
        guard FileManager.default.isExecutableFile(atPath:wine.path) else {
            phase = .failed(L("Install Overwatch’s environment first."));return
        }
        let environment=environment, prefix=prefix, firstTime = !FileManager.default.fileExists(atPath:prefix.appendingPathComponent("system.reg").path)
        phase=firstTime ? .preparing : .starting
        Task.detached(priority:.userInitiated) { [weak self] in
            if firstTime {
                try? FileManager.default.createDirectory(at:prefix,withIntermediateDirectories:true)
                let ok=Self.run(wine,["wineboot","-i"],environment) && Self.run(wine.deletingLastPathComponent().appendingPathComponent("wineserver"),["-w"],environment)
                if !ok {
                    await self?.fail(L("Couldn’t prepare the check’s Windows folder."));return
                }
            }
            await self?.launch(wine:wine,probe:probe,environment:environment)
        }
    }

    func restart() {
        if process != nil { restartSteps() } else { start() }
    }

    func stop() {
        process?.terminate();process=nil
        let server=runtime.appendingPathComponent("bin/wineserver"),environment=environment
        DispatchQueue.global(qos:.utility).async { _=Self.run(server,["-k"],environment) }
        if phase != .done && !isFailed { phase = .idle }
    }

    private func fail(_ reason:String) { phase = .failed(reason) }

    private var isFailed:Bool { if case .failed=phase { true } else { false } }

    private func restartSteps() {
        got=[Input?](repeating:nil,count:Input.allCases.count);current=0;armed=false
        if process != nil { phase = .checking }
    }

    private var environment:[String:String] {
        ["WINEPREFIX":prefix.path,"WINEARCH":"win64","WINEDEBUG":"-all","WINEDLLOVERRIDES":"mscoree,mshtml=",
         "WINESERVER":runtime.appendingPathComponent("bin/wineserver").path,"WINELOADER":runtime.appendingPathComponent("bin/wine").path,
         "HOME":NSHomeDirectory(),"PATH":"/usr/bin:/bin:/usr/sbin:/sbin"]
    }

    private func launch(wine:URL, probe:URL, environment:[String:String]) {
        guard phase == .preparing || phase == .starting else { return }   // closed meanwhile
        let task=Process(), output=Pipe(), lines=LineReader()
        task.executableURL=wine;task.arguments=[probe.path];task.environment=environment
        task.standardOutput=output;task.standardError=FileHandle.nullDevice
        output.fileHandleForReading.readabilityHandler={ [weak self] handle in
            let data=handle.availableData
            guard !data.isEmpty else { handle.readabilityHandler=nil;return }
            for line in lines.add(data) { Task { @MainActor in self?.handle(line) } }
        }
        task.terminationHandler={ [weak self] _ in
            Task { @MainActor in
                guard let self,self.process === task else { return }
                self.process=nil
                if self.phase != .done { self.phase = .failed(L("The check stopped unexpectedly.")) }
            }
        }
        do { try task.run();process=task } catch { phase = .failed(L("Couldn’t start the check: {0}",error.localizedDescription)) }
    }

    private func handle(_ line:String) {
        let parts=line.split(separator:" ")
        switch parts.first {
        case "waiting","lost":
            if phase != .done { phase = .waiting }
            armed=false
        case "slot":
            if phase != .done { phase = .checking }
        case "rate":
            guard parts.count == 2,let value=Int(parts[1]) else { return }
            recentRates=Array((recentRates+[value]).suffix(3));rate=recentRates.max()
        case "state":
            guard parts.count == 4,let buttons=UInt16(parts[1],radix:16),let lt=Int(parts[2]),let rt=Int(parts[3]) else { return }
            press(buttons:buttons,lt:lt,rt:rt)
        default: break
        }
    }

    /// Back at rest arms the next step; then the first input clearly pressed is what arrived for it.
    private func press(buttons:UInt16, lt:Int, rt:Int) {
        guard phase == .checking,current < got.count else { return }
        if buttons == 0 && lt < 40 && rt < 40 { armed=true;return }
        guard armed else { return }
        let input=Input.allCases.first { $0.bit.map { buttons & $0 != 0 } ?? false }
            ?? (lt > 200 ? .lt : rt > 200 ? .rt : nil)
        guard let input else { return }
        got[current]=input;current+=1;armed=false
        if current == got.count { phase = .done }
    }

    nonisolated private static func run(_ executable:URL, _ arguments:[String], _ environment:[String:String])->Bool {
        let task=Process();task.executableURL=executable;task.arguments=arguments;task.environment=environment
        task.standardOutput=FileHandle.nullDevice;task.standardError=FileHandle.nullDevice
        do { try task.run();task.waitUntilExit();return task.terminationStatus == 0 } catch { return false }
    }
}

/// Splits a pipe's output into lines across reads (the probe's C runtime ends them with "\r\n").
private final class LineReader:@unchecked Sendable {
    private var pending=Data()
    private let lock=NSLock()
    func add(_ data:Data)->[String] {
        lock.lock();defer { lock.unlock() }
        pending.append(data)
        var lines=[String]()
        while let end=pending.firstIndex(of:0x0A) {
            let line=pending[pending.startIndex..<end]
            pending=Data(pending[pending.index(after:end)...])
            if let text=String(data:line,encoding:.utf8)?.trimmingCharacters(in:.whitespacesAndNewlines),!text.isEmpty { lines.append(text) }
        }
        return lines
    }
}
