import SwiftUI
import UniformTypeIdentifiers

/// Settings › Audio › Headphone surround › Settings…: the live preview with every setting
/// (SurroundSettings.swift). Changes are heard at once; Save makes Overwatch use them. From SteamDriver.
struct SurroundSettingsSheet:View {
    @Bindable var model:AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var s:SurroundSettings?
    @State private var scrub:Double?
    @State private var saving=false

    var body:some View {
        VStack(spacing:16) {
            LauncherHeading(title:L("Headphone surround"),subtitle:"",compact:true)
            if let s {
                player(s)
                ScrollView {
                    VStack(alignment:.leading,spacing:14) {
                        ForEach(SurroundKnobs.Group.allCases,id:\.self) { group in
                            VStack(alignment:.leading,spacing:6) {
                                Text(group.title).font(LauncherStyle.font(13,.semibold))
                                ForEach(SurroundKnobs.all.filter { $0.group == group }) { knob in slider(knob,s) }
                            }
                        }
                    }.padding(.horizontal,2)
                }.scrollIndicators(.hidden).frame(maxHeight:340)
                Text(s.notice.isEmpty ? L("Changes are heard at once. Save to use them in Overwatch, from its next launch.") : s.notice)
                    .font(LauncherStyle.font(12)).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
                    .frame(maxWidth:.infinity,alignment:.leading)
                HStack {
                    Button(L("Reset to Fitted")) { s.resetToFitted() }
                        .buttonStyle(.borderless).disabled(s.isFitted)
                        .help(L("The settings fitted to a reference headphone renderer"))
                    Spacer()
                    Button(L("Close")) { s.discardChanges();s.stop();dismiss() }
                        .buttonStyle(.bordered).buttonBorderShape(.capsule).keyboardShortcut(.cancelAction)
                    Button(saving ? L("Saving…") : L("Save")) {
                        saving=true
                        s.save { _ in saving=false }
                    }
                    .buttonStyle(.borderedProminent).buttonBorderShape(.capsule).disabled(!s.changed || saving)
                }
            }
        }
        .font(LauncherStyle.font(14)).padding(.horizontal,28).padding(.vertical,24).frame(width:560)
        .tint(.primary).background { LauncherBackground() }
        .onAppear {
            if s == nil { s=SurroundSettings(root:model.root) }
            s?.notice="";s?.start()
        }
        .onDisappear { s?.stop() }
    }

    private func player(_ s:SurroundSettings)->some View {
        HStack(alignment:.center,spacing:14) {
            SurroundSpeakers(angle:s.isPlaying ? s.angle : nil)
            VStack(alignment:.leading,spacing:8) {
                HStack(spacing:8) {
                    Button(L("Play a File…")) { chooseFile(s) }
                        .buttonStyle(.bordered).buttonBorderShape(.capsule)
                        .help(L("A 5.1 or 7.1 WAV file of your own, heard with these settings"))
                    if s.fileName != nil {
                        Button(L("Back to the Test")) { s.backToTest() }.buttonStyle(.borderless).font(LauncherStyle.font(12,.medium))
                    }
                    Spacer(minLength:8)
                    Picker("",selection:Binding(get:{ s.surround },set:{ s.surround=$0 })) {
                        Text(L("Surround On")).tag(true);Text(L("Off")).tag(false)
                    }.pickerStyle(.segmented).labelsHidden().fixedSize()
                    .help(L("Off is a plain stereo mix of the same sound, what Overwatch plays on headphones without headphone surround"))
                }
                HStack(spacing:10) {
                    Button { scrub=nil;s.playPause() } label:{ Image(systemName:s.isPlaying ? "pause.fill" : "play.fill").frame(width:14) }
                        .buttonStyle(.borderless).disabled(s.phase != .ready && s.phase != .playing)
                        .help(s.isPlaying ? L("Pause") : L("Play")).accessibilityLabel(s.isPlaying ? L("Pause") : L("Play"))
                    Button { scrub=nil;s.replay() } label:{ Image(systemName:"arrow.counterclockwise") }
                        .buttonStyle(.borderless).disabled(s.phase != .ready && s.phase != .playing)
                        .help(L("From the start")).accessibilityLabel(L("From the start"))
                    Slider(value:Binding(get:{ scrub ?? s.time },set:{ scrub=$0 }),in:0...max(s.length,0.1)) { editing in
                        if !editing,let to=scrub { s.seek(to:to);scrub=nil }
                    }.controlSize(.small).disabled(s.length == 0)
                    Text(verbatim:clock(scrub ?? s.time)+" / "+clock(s.length)).font(LauncherStyle.font(11).monospacedDigit()).foregroundStyle(.secondary).fixedSize()
                }
                HStack(spacing:8) {
                    Image(systemName:"speaker.fill").font(.system(size:10)).foregroundStyle(.secondary)
                    Slider(value:Binding(get:{ s.volume },set:{ s.volume=$0 }),in:0...1).controlSize(.small).frame(maxWidth:180)
                        .accessibilityLabel(L("Preview volume"))
                    Image(systemName:"speaker.wave.3.fill").font(.system(size:10)).foregroundStyle(.secondary)
                    Text((s.volume).formatted(.percent.precision(.fractionLength(0)))).font(LauncherStyle.font(11).monospacedDigit()).foregroundStyle(.secondary)
                }
                Text(status(s)).font(LauncherStyle.font(12)).foregroundStyle(s.isFailed ? .orange : .secondary).fixedSize(horizontal:false,vertical:true)
            }
        }
    }

    private func status(_ s:SurroundSettings)->String {
        if case .failed(let why)=s.phase { return why }
        if s.phase == .starting { return L("Starting…") }
        if let name=s.fileName {
            if let ch=s.fileChannels,ch <= 2 { return ch == 1 ? L("{0} is mono: surround works on 5.1 and 7.1 sound.",name) : L("{0} is stereo: surround works on 5.1 and 7.1 sound.",name) }
            return name
        }
        if s.isPlaying,let p=s.pattern {
            return L("Pattern {0} of 5, {1}.",p.formatted(),SurroundSettings.patternNames[max(0,min(4,p-1))])
        }
        return L("Use headphones. The ball bounces around you; move a setting and hear it change.")
    }

    private func slider(_ knob:SurroundKnobs.Knob, _ s:SurroundSettings)->some View {
        let value=s.values[knob.key] ?? knob.fitted
        return HStack(spacing:10) {
            Text(knob.title).font(LauncherStyle.font(12)).frame(width:78,alignment:.leading)
            Slider(value:Binding(get:{ value },set:{ s.set(knob.key,$0) }),in:knob.range).controlSize(.small)
                .accessibilityLabel(L("{0} {1}",knob.group.title,knob.title))
            Text(verbatim:format(value,knob)).font(LauncherStyle.font(11).monospacedDigit()).foregroundStyle(.secondary).frame(width:58,alignment:.trailing)
            Button { s.set(knob.key,knob.fitted) } label:{ Image(systemName:"arrow.uturn.backward").font(.system(size:10)) }
                .buttonStyle(.borderless).opacity(abs(value-knob.fitted) < 1e-6 ? 0 : 1)
                .help(L("Back to the fitted {0}",format(knob.fitted,knob))).accessibilityLabel(L("Back to the fitted {0}",format(knob.fitted,knob)))
        }.help(knob.help)
    }
    private func format(_ v:Double, _ knob:SurroundKnobs.Knob)->String {
        switch knob.unit {
        case "×": String(format:"%.2f×",v)
        case " s": String(format:"%.2f s",v)
        case " dB": String(format:"%+.1f dB",v)
        default: String(format:"%.0f%@",v,knob.unit)
        }
    }
    private func clock(_ seconds:Double)->String { let t=max(0,Int(seconds));return String(format:"%d:%02d",t/60,t%60) }
    private func chooseFile(_ s:SurroundSettings) {
        let panel=NSOpenPanel()
        panel.allowedContentTypes=[.wav];panel.canChooseDirectories=false
        panel.message=L("Choose a 5.1 or 7.1 WAV file to hear with these settings")
        panel.prompt=L("Play")
        if panel.runModal() == .OK,let url=panel.url { s.playFile(url) }
    }
}
