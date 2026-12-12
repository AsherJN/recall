import SwiftUI
import AppKit

/// Key combos (KeyOverrides): the player's combos as key caps in a list that scrolls once it gets
/// long, what macOS uses each for today, and a + under the list that records the next key combo.
/// Battle.net carries the list from when it opens, so it changes only while Battle.net is closed.
struct KeyOverridesSheet:View {
    @Bindable var model:AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var recording=false
    @State private var notice=""
    @State private var recorder=KeyComboRecorder()

    private var locked:Bool { model.running != nil }

    var body:some View {
        VStack(spacing:16) {
            LauncherHeading(title:L("Key combos"),subtitle:"",compact:true)
            Text(L("Choose macOS shortcuts that go to Overwatch instead while it’s in front. For example, ⌃ Space normally switches your keyboard input on a Mac. In Overwatch, ⌃ is Ctrl, ⌘ is Alt and ⇧ is Shift. When you switch to another app, macOS gets them back."))
                .font(LauncherStyle.font(12)).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
                .frame(maxWidth:.infinity,alignment:.leading)
            LauncherPanel(inset:12) {
                VStack(alignment:.leading,spacing:0) {
                    ScrollView {
                        VStack(alignment:.leading,spacing:6) {
                            if model.keyOverrides.isEmpty && !recording {
                                Text(L("No key combos yet.")).font(LauncherStyle.font(12)).foregroundStyle(.secondary).padding(.vertical,6)
                            }
                            ForEach(model.keyOverrides,id:\.self) { row($0) }
                        }.frame(maxWidth:.infinity,alignment:.leading)
                    }.frame(maxHeight:240).fixedSize(horizontal:false,vertical:true)
                    Divider().padding(.vertical,8)
                    addRow
                }
            }.disabled(locked).opacity(locked ? 0.6 : 1)
            if locked {
                LauncherNotice(text:L("Close Battle.net to change this."))
            } else if !notice.isEmpty {
                LauncherNotice(text:notice)
            }
            Text(L("Force Quit (⌥⌘⎋), Lock Screen (⌃⌘Q) and other apps’ own shortcuts always stay with macOS."))
                .font(LauncherStyle.font(11)).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
                .frame(maxWidth:.infinity,alignment:.leading)
            HStack {
                Spacer()
                Button(L("Done")) { recorder.stop();dismiss() }.buttonStyle(.bordered).buttonBorderShape(.capsule).controlSize(.large)
                    .keyboardShortcut(recording ? nil : .cancelAction)
            }
        }.font(LauncherStyle.font(14)).padding(.horizontal,32).padding(.vertical,28).frame(width:540)
            .tint(.primary).background { LauncherBackground() }
            .onDisappear { recorder.stop() }
    }

    private func row(_ combo:String)->some View {
        let use=KeyOverrides.macOSUse(combo)
        return HStack(spacing:10) {
            HStack(spacing:4) {
                ForEach(Array(KeyOverrides.caps(combo).enumerated()),id:\.offset) { _,cap in
                    Text(verbatim:cap).font(LauncherStyle.font(12,.semibold)).monospaced()
                        .padding(.horizontal,7).padding(.vertical,3)
                        .background(.primary.opacity(0.08),in:RoundedRectangle(cornerRadius:6,style:.continuous))
                }
                Text(verbatim:"/ "+KeyOverrides.windows(combo)).font(LauncherStyle.font(11)).foregroundStyle(.secondary).lineLimit(1).fixedSize()
            }.frame(width:200,alignment:.leading)
            VStack(alignment:.leading,spacing:1) {
                Text(use ?? L("Not a macOS shortcut")).font(LauncherStyle.font(13,.medium)).fixedSize(horizontal:false,vertical:true)
                Text(use==nil ? L("Overwatch gets it anyway") : L("Goes to Overwatch instead"))
                    .font(LauncherStyle.font(11)).foregroundStyle(.secondary)
            }
            Spacer(minLength:8)
            Button { remove(combo) } label: { Image(systemName:"minus.circle.fill").foregroundStyle(.secondary) }
                .buttonStyle(.borderless).help(L("Give it back to macOS")).accessibilityLabel(L("Give it back to macOS"))
        }.padding(.vertical,3)
    }

    @ViewBuilder private var addRow:some View {
        if recording {
            HStack(spacing:10) {
                Image(systemName:"keyboard").foregroundStyle(.secondary)
                Text(L("Press a key combo…")).font(LauncherStyle.font(13,.medium))
                Spacer()
                Button(L("Cancel")) { recorder.stop();recording=false }.buttonStyle(.borderless)
            }
        } else {
            Button { startRecording() } label: {
                Label(L("Add a key combo"),systemImage:"plus.circle.fill").font(LauncherStyle.font(13,.medium))
            }.buttonStyle(.borderless)
        }
    }

    private func startRecording() {
        notice="";recording=true
        recorder.start { combo in
            recording=false
            if model.keyOverrides.contains(combo) {
                notice=L("{0} is already in the list.",KeyOverrides.caps(combo).joined(separator:" "))
                return
            }
            model.keyOverrides.append(combo)
        }
    }
    private func remove(_ combo:String) { notice="";model.keyOverrides.removeAll { $0==combo } }
}
