import SwiftUI

/// Settings › General › Controller › Check: ControllerCheck asks for one input at a time and shows,
/// for every input, what Overwatch would get, plus the controller's update rate while a stick moves.
/// It runs Wine of its own, so it waits until Battle.net is closed.
struct ControllerCheckSheet:View {
    @Bindable var model:AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var check:ControllerCheck?

    var body:some View {
        VStack(spacing:16) {
            LauncherHeading(title:L("Controller check"),subtitle:"",compact:true)
            Text(L("Press each button when it’s named. This shows what Overwatch gets from your controller, so you can tell whether every button arrives as itself. The sticks aren’t checked."))
                .font(LauncherStyle.font(12)).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
                .frame(maxWidth:.infinity,alignment:.leading)
            if model.running != nil {
                LauncherNotice(text:L("Close Battle.net to check your controller."))
            } else if let check {
                status(check)
                LauncherPanel(inset:12) {
                    LazyVGrid(columns:Array(repeating:GridItem(.flexible(),spacing:8),count:4),spacing:8) {
                        ForEach(Array(ControllerCheck.Input.allCases.enumerated()),id:\.offset) { index,input in
                            tile(input,got:check.got[index],now:check.phase == .checking && index == check.current)
                        }
                    }
                }
                if let rate=check.rate,check.phase == .checking || check.phase == .done {
                    Text(L("Updates: up to {0} a second. Move a stick to see your controller’s full rate.",rate.formatted()))
                        .font(LauncherStyle.font(11)).foregroundStyle(.secondary).frame(maxWidth:.infinity,alignment:.leading)
                }
            }
            HStack {
                if let check,check.phase == .checking || check.phase == .done {
                    Button(L("Start Over")) { check.restart() }.buttonStyle(.borderless)
                }
                Spacer()
                Button(L("Done")) { dismiss() }.buttonStyle(.bordered).buttonBorderShape(.capsule).controlSize(.large)
                    .keyboardShortcut(.cancelAction)
            }
        }.font(LauncherStyle.font(14)).padding(.horizontal,32).padding(.vertical,28).frame(width:560)
            .tint(.primary).background { LauncherBackground() }
            .onAppear(perform:begin)
            .onChange(of:model.running == nil) { _,closed in if closed { begin() } else { check?.stop() } }
            .onDisappear { check?.stop() }
    }

    private func begin() {
        guard model.running == nil,let runtime=model.state["active_runtime"] as? String else { return }
        if check == nil { check=ControllerCheck(root:model.root,runtime:runtime) }
        check?.start()
    }

    @ViewBuilder private func status(_ check:ControllerCheck)->some View {
        switch check.phase {
        case .idle,.starting: progress(L("Starting…"))
        case .preparing: progress(L("Getting ready. The first time takes up to a minute."))
        case .waiting: progress(L("Connect your controller, or turn it on."))
        case .checking:
            let input=ControllerCheck.Input.allCases[check.current]
            Text(L("Press {0}",input.name)).font(LauncherStyle.font(22,.semibold)).frame(maxWidth:.infinity,alignment:.leading)
                .accessibilityAddTraits(.updatesFrequently)
        case .done:
            let wrong=check.wrong
            if wrong.isEmpty {
                Label(L("Every button arrived as itself."),systemImage:"checkmark.circle.fill")
                    .font(LauncherStyle.font(14,.semibold)).foregroundStyle(.green).frame(maxWidth:.infinity,alignment:.leading)
            } else {
                VStack(alignment:.leading,spacing:4) {
                    Label(L("{0} arrived as something else:",wrong.count.formatted()),systemImage:"exclamationmark.triangle.fill")
                        .font(LauncherStyle.font(14,.semibold)).foregroundStyle(.orange)
                    ForEach(Array(wrong.enumerated()),id:\.offset) { _,pair in
                        Text(L("{0} came through as {1}",pair.expected.name,pair.got.name)).font(LauncherStyle.font(12))
                    }
                }.frame(maxWidth:.infinity,alignment:.leading)
            }
        case .failed(let reason): LauncherNotice(text:reason)
        }
    }

    private func progress(_ text:String)->some View {
        HStack(spacing:8) { ProgressView().controlSize(.small);Text(text).font(LauncherStyle.font(13)) }
            .frame(maxWidth:.infinity,alignment:.leading)
    }

    private func tile(_ input:ControllerCheck.Input, got:ControllerCheck.Input?, now:Bool)->some View {
        let symbol=got.map { $0 == input ? "checkmark.circle.fill" : "xmark.circle.fill" } ?? (now ? "circle.dotted" : "circle")
        let color:Color=got.map { $0 == input ? .green : .orange } ?? (now ? .primary : .secondary)
        return HStack(spacing:6) {
            Image(systemName:symbol).foregroundStyle(color)
            Text(input.name).font(LauncherStyle.font(12,now ? .semibold : .regular)).lineLimit(1).minimumScaleFactor(0.8)
            Spacer(minLength:0)
        }.padding(.horizontal,8).padding(.vertical,6)
            .background(now ? Color.primary.opacity(0.08) : .clear,in:RoundedRectangle(cornerRadius:8,style:.continuous))
            .accessibilityElement(children:.combine)
    }
}
