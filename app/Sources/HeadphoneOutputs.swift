import Foundation
import CoreAudio
import SwiftUI

/// Headphone surround only on headphones (Settings › Audio › Headphone surround › Outputs):
/// the Mac's outputs, whether macOS says each is headphones, and the player's own marks, kept in
/// <root>/headphone-outputs.tsv ("<device UID>\theadphones" or "…\tnot-headphones" per line). The
/// worker passes that file to Wine as WINE_HEADPHONE_OUTPUTS, and Wine's Core Audio driver applies
/// surround to a stereo output only when it's headphones, by the same rules as `detected` here
/// (SvallAudio's list first, when it has one)
/// (patches/wine-coreaudio-surround-headphones-only.patch). Decided when a sound starts playing.
enum HeadphoneOutputs {
    struct Output:Identifiable,Equatable {
        /// detected: what Wine decides without a mark in Recall (SvallAudio's list, else macOS).
        let uid:String, name:String, detected:Bool, isDefault:Bool, markedInSvallAudio:Bool
        var id:String { uid }
    }

    /// SvallAudio's list of which outputs are headphones (~/Library/Application Support/SvallAudio/
    /// outputs.json), which Wine's driver also reads for outputs Recall's list doesn't mark.
    static func svallAudioMarks()->[String:Bool] {
        let file=FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/SvallAudio/outputs.json")
        guard let data=try? Data(contentsOf:file),let json=try? JSONSerialization.jsonObject(with:data) as? [String:String] else { return [:] }
        return json.compactMapValues { $0 == "headphones" ? true : $0 == "not-headphones" ? false : nil }
    }

    static func file(root:URL)->URL { root.appendingPathComponent("headphone-outputs.tsv") }

    static func marks(root:URL)->[String:Bool] {
        guard let text=try? String(contentsOf:file(root:root),encoding:.utf8) else { return [:] }
        var marks=[String:Bool]()
        for line in text.split(whereSeparator:\.isNewline) {
            let parts=line.split(separator:"\t",maxSplits:1).map(String.init)
            if parts.count == 2,parts[1] == "headphones" || parts[1] == "not-headphones" { marks[parts[0]]=parts[1] == "headphones" }
        }
        return marks
    }

    /// Writes the marks; a mark that agrees with macOS's detection is left out, so a later macOS
    /// that detects better isn't overruled for nothing.
    static func save(_ marks:[String:Bool], outputs:[Output], root:URL) {
        let kept=marks.filter { uid,yes in outputs.first { $0.uid == uid }.map { $0.detected != yes } ?? true }
        let text=kept.sorted { $0.key < $1.key }.map { "\($0.key)\t\($0.value ? "headphones" : "not-headphones")\n" }.joined()
        if text.isEmpty { try? FileManager.default.removeItem(at:file(root:root)) }
        else { try? text.write(to:file(root:root),atomically:true,encoding:.utf8) }
    }

    /// Every device with output streams, the default output first.
    static func outputs()->[Output] {
        let system=AudioObjectID(kAudioObjectSystemObject)
        var address=AudioObjectPropertyAddress(mSelector:kAudioHardwarePropertyDevices,mScope:kAudioObjectPropertyScopeGlobal,mElement:kAudioObjectPropertyElementMain)
        var size:UInt32=0
        guard AudioObjectGetPropertyDataSize(system,&address,0,nil,&size) == noErr else { return [] }
        var devices=[AudioDeviceID](repeating:0,count:Int(size)/MemoryLayout<AudioDeviceID>.size)
        guard AudioObjectGetPropertyData(system,&address,0,nil,&size,&devices) == noErr else { return [] }
        var defaultDevice=AudioDeviceID(0);size=UInt32(MemoryLayout<AudioDeviceID>.size)
        address.mSelector=kAudioHardwarePropertyDefaultOutputDevice
        AudioObjectGetPropertyData(system,&address,0,nil,&size,&defaultDevice)
        let shared=svallAudioMarks()
        return devices.compactMap { device in
            guard streams(device).count > 0,let uid=string(device,kAudioDevicePropertyDeviceUID),let name=string(device,kAudioObjectPropertyName),
                  uid != "SvallAudio_UID" else { return nil }   // SvallAudio itself: Wine plays past it (svallaudio-bypass)
            return Output(uid:uid,name:name,detected:shared[uid] ?? detectedHeadphones(device,name:name),isDefault:device == defaultDevice,
                          markedInSvallAudio:shared[uid] != nil)
        }.sorted { $0.isDefault && !$1.isDefault }
    }

    private static func streams(_ device:AudioDeviceID)->[AudioStreamID] {
        var address=AudioObjectPropertyAddress(mSelector:kAudioDevicePropertyStreams,mScope:kAudioObjectPropertyScopeOutput,mElement:kAudioObjectPropertyElementMain)
        var size:UInt32=0
        guard AudioObjectGetPropertyDataSize(device,&address,0,nil,&size) == noErr,size > 0 else { return [] }
        var ids=[AudioStreamID](repeating:0,count:Int(size)/MemoryLayout<AudioStreamID>.size)
        guard AudioObjectGetPropertyData(device,&address,0,nil,&size,&ids) == noErr else { return [] }
        return ids
    }

    private static func string(_ object:AudioObjectID, _ selector:AudioObjectPropertySelector)->String? {
        var address=AudioObjectPropertyAddress(mSelector:selector,mScope:kAudioObjectPropertyScopeGlobal,mElement:kAudioObjectPropertyElementMain)
        var value:Unmanaged<CFString>?
        var size=UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        guard AudioObjectGetPropertyData(object,&address,0,nil,&size,&value) == noErr,let value else { return nil }
        return value.takeRetainedValue() as String
    }

    private static func uint32(_ object:AudioObjectID, _ selector:AudioObjectPropertySelector, scope:AudioObjectPropertyScope=kAudioObjectPropertyScopeGlobal)->UInt32? {
        var address=AudioObjectPropertyAddress(mSelector:selector,mScope:scope,mElement:kAudioObjectPropertyElementMain)
        var value:UInt32=0,size=UInt32(MemoryLayout<UInt32>.size)
        return AudioObjectGetPropertyData(object,&address,0,nil,&size,&value) == noErr ? value : nil
    }

    /// The driver's rules (macos_says_headphones): a stream whose terminal is headphones, the
    /// built-in jack's headphone source, or a Bluetooth device named like headphones.
    private static func detectedHeadphones(_ device:AudioDeviceID, name:String)->Bool {
        if streams(device).contains(where:{ uint32($0,kAudioStreamPropertyTerminalType) == kAudioStreamTerminalTypeHeadphones }) { return true }
        if uint32(device,kAudioDevicePropertyDataSource,scope:kAudioObjectPropertyScopeOutput) == 0x6864706e { return true }   // 'hdpn'
        guard let transport=uint32(device,kAudioDevicePropertyTransportType),
              transport == kAudioDeviceTransportTypeBluetooth || transport == kAudioDeviceTransportTypeBluetoothLE else { return false }
        let lower=name.lowercased()
        return ["airpods","headphone","headset","buds","beats","earphone","wh-1000","wf-1000","qc ultra","quietcomfort"].contains { lower.contains($0) }
    }
}

/// The outputs as a list: each with a Headphones switch, set from macOS's detection until the
/// player changes it. Saved as it changes; applies to sounds that start after that.
struct HeadphoneOutputsSheet:View {
    @Bindable var model:AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var outputs=[HeadphoneOutputs.Output]()
    @State private var marks=[String:Bool]()

    var body:some View {
        VStack(spacing:16) {
            LauncherHeading(title:L("Headphone outputs"),subtitle:"",compact:true)
            Text(L("Headphone surround plays only on outputs marked as headphones. Speakers stay in stereo. {0} marks the outputs macOS recognizes as headphones; change any that are wrong.",Brand.name))
                .font(LauncherStyle.font(12)).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
                .frame(maxWidth:.infinity,alignment:.leading)
            LauncherPanel(inset:12) {
                VStack(alignment:.leading,spacing:8) {
                    if outputs.isEmpty {
                        Text(L("No sound outputs found.")).font(LauncherStyle.font(12)).foregroundStyle(.secondary)
                    }
                    ForEach(Array(outputs.enumerated()),id:\.element.id) { index,output in
                        if index > 0 { Divider() }
                        row(output)
                    }
                }
            }
            Text(L("Changes apply to sounds that start afterwards."))
                .font(LauncherStyle.font(11)).foregroundStyle(.secondary).frame(maxWidth:.infinity,alignment:.leading)
            HStack {
                Spacer()
                Button(L("Done")) { dismiss() }.buttonStyle(.bordered).buttonBorderShape(.capsule).controlSize(.large)
                    .keyboardShortcut(.cancelAction)
            }
        }.font(LauncherStyle.font(14)).padding(.horizontal,32).padding(.vertical,28).frame(width:520)
            .tint(.primary).background { LauncherBackground() }
            .onAppear { outputs=HeadphoneOutputs.outputs();marks=HeadphoneOutputs.marks(root:model.root) }
    }

    private func row(_ output:HeadphoneOutputs.Output)->some View {
        let marked=marks[output.uid]
        let isOn=Binding(get:{ marked ?? output.detected },set:{ value in
            marks[output.uid]=value
            HeadphoneOutputs.save(marks,outputs:outputs,root:model.root)
        })
        let detail=marked != nil && marked != output.detected ? L("Set by you")
            : output.markedInSvallAudio ? L("Marked in SvallAudio") : (output.detected ? L("Recognized by macOS") : nil)
        return SettingSwitch(title:output.isDefault ? L("{0} (current output)",output.name) : output.name,detail:detail,isOn:isOn)
            .accessibilityLabel(L("{0} is headphones",output.name))
    }
}
