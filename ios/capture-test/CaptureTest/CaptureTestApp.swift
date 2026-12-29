import AVFoundation
import RoomPlan
import SwiftUI

@main
struct CaptureTestApp: App {
    var body: some Scene {
        WindowGroup { HomeView() }
    }
}

struct HomeView: View {
    @State private var model: ScanModel?
    @State private var saved: [URL] = []
    @State private var problem: String?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text("Scan three connected rooms without closing the app. After each room, tag its lights. At the end, go back to a light in the first room and use Check again on it from a different spot.")
                    Button("Start test") { Task { await start() } }.disabled(!RoomCaptureSession.isSupported)
                    if !RoomCaptureSession.isSupported { Text("This device has no LiDAR scanner.").foregroundStyle(.red) }
                    if let problem { Text(problem).foregroundStyle(.red) }
                } footer: {
                    Text("Photos of your home stay on this device unless you share them.")
                }
                if !saved.isEmpty {
                    Section("Earlier tests") {
                        ForEach(saved, id: \.self) { folder in
                            NavigationLink(folder.lastPathComponent) { SavedView(folder: folder) }
                        }
                        .onDelete { rows in
                            rows.forEach { try? FileManager.default.removeItem(at: saved[$0]) }
                            refresh()
                        }
                    }
                }
            }
            .navigationTitle("Capture test")
        }
        .onAppear(perform: refresh)
        .fullScreenCover(item: $model, onDismiss: refresh) { ScanView(model: $0) }
    }

    private func start() async {
        guard await AVCaptureDevice.requestAccess(for: .video) else {
            problem = "Allow camera access in Settings to scan."
            return
        }
        let name = Date().formatted(.iso8601.year().month().day().time(includingFractionalSeconds: false).timeSeparator(.omitted))
        let folder = URL.documentsDirectory.appending(path: name)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            model = ScanModel(folder: folder)
        } catch {
            problem = error.localizedDescription
        }
    }

    private func refresh() {
        let all = (try? FileManager.default.contentsOfDirectory(at: .documentsDirectory, includingPropertiesForKeys: nil)) ?? []
        saved = all.filter { FileManager.default.fileExists(atPath: $0.appending(path: "capture.json").path) }
            .sorted { $0.lastPathComponent > $1.lastPathComponent }
    }
}

extension ScanModel: Identifiable {}

struct Hosted: UIViewRepresentable {
    let view: UIView
    /// Called once, when the view is on screen and has a size.
    var onReady: () -> Void = {}

    func makeUIView(context: Context) -> Container { Container(view, onReady) }
    func updateUIView(_ container: Container, context: Context) {}

    final class Container: UIView {
        private let content: UIView
        private var onReady: (() -> Void)?

        init(_ content: UIView, _ onReady: @escaping () -> Void) {
            self.content = content
            self.onReady = onReady
            super.init(frame: .zero)
            addSubview(content)
        }

        required init?(coder: NSCoder) { fatalError("Not used") }

        override func layoutSubviews() {
            super.layoutSubviews()
            content.frame = bounds
            guard window != nil, !bounds.isEmpty, let ready = onReady else { return }
            onReady = nil
            // Next turn, because this changes state that the current layout may be reading.
            DispatchQueue.main.async(execute: ready)
        }
    }
}

struct ScanView: View {
    @ObservedObject var model: ScanModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        ZStack {
            Hosted(view: model.captureView) { if model.capture.rooms.isEmpty { model.startRoom() } }.ignoresSafeArea()
            if model.phase == .between {
                Hosted(view: model.aimView).ignoresSafeArea()
                Image(systemName: "plus.viewfinder").font(.system(size: 44)).foregroundStyle(.white).shadow(radius: 3)
                    .frame(maxWidth: .infinity, maxHeight: .infinity).ignoresSafeArea()
            }
            if model.phase == .done {
                NavigationStack {
                    ResultView(capture: model.capture, folder: model.folder)
                        .toolbar { Button("Done") { dismiss() } }
                }
            } else {
                VStack {
                    HStack {
                        Text(status).padding(10).background(.thinMaterial, in: .rect(cornerRadius: 10))
                        Spacer()
                        Button("Stop test", role: .destructive) { model.shutDown(); dismiss() }.buttonStyle(.borderedProminent)
                    }
                    Spacer()
                    controls.padding().background(.thinMaterial, in: .rect(cornerRadius: 16))
                }
                .padding()
            }
        }
        .onDisappear { model.shutDown() }
    }

    private var status: String {
        switch model.phase {
        case .scanning: "Room \(model.capture.rooms.count): \(model.liveFrames) frames/s, \(model.capture.photos.count) photos"
        case .processing: "Working out room \(model.capture.rooms.count)…"
        case .between: "\(model.capture.rooms.count) rooms, \(model.capture.tags.count) tags"
        case .merging: "Merging rooms…"
        case .done: "Done"
        }
    }

    @ViewBuilder private var controls: some View {
        VStack(spacing: 12) {
            if let message = model.message { Text(message).font(.callout) }
            switch model.phase {
            case .scanning:
                HStack {
                    Button("Photo") { model.takeSharpPhoto() }.buttonStyle(.bordered)
                    Button("Finish room") { model.finishRoom() }.buttonStyle(.borderedProminent)
                }
            case .between:
                HStack {
                    Button("Tag new light") { model.tag() }.buttonStyle(.bordered)
                    Menu("Check again") {
                        ForEach(model.lightNames, id: \.self) { name in Button(name) { model.tag(again: name) } }
                    }
                    .buttonStyle(.bordered).disabled(model.lightNames.isEmpty)
                }
                HStack {
                    Button("Scan next room") { model.startRoom() }.buttonStyle(.bordered)
                    Button("Finish test") { Task { await model.finishAll() } }.buttonStyle(.borderedProminent)
                }
            default:
                ProgressView()
            }
        }
        .controlSize(.large)
        .frame(maxWidth: 480)
    }
}

struct SavedView: View {
    let folder: URL
    var body: some View {
        if let data = try? Data(contentsOf: folder.appending(path: "capture.json")), let capture = try? JSONDecoder().decode(Capture.self, from: data) {
            ResultView(capture: capture, folder: folder)
        } else {
            ContentUnavailableView("This test can't be read", systemImage: "doc.questionmark")
        }
    }
}

struct ResultView: View {
    let capture: Capture
    let folder: URL
    @State private var archive: URL?

    var body: some View {
        List {
            Section("Results") {
                ForEach(Analysis.findings(capture)) { finding in
                    VStack(alignment: .leading, spacing: 4) {
                        Label(finding.question, systemImage: icon(finding.verdict)).font(.headline).foregroundStyle(tint(finding.verdict))
                        Text(finding.detail).font(.callout)
                    }
                }
            }
            Section("From above") {
                PlanView(capture: capture).frame(height: 340)
                Text("Colours: each room as scanned. Grey: after merging. Orange: tags. Dotted: your path.").font(.footnote)
            }
            Section {
                ShareLink("Share report only", item: Analysis.text(capture))
                if let archive {
                    ShareLink("Share everything", item: archive)
                } else {
                    Button("Prepare everything, with photos") { archive = zip() }
                }
            } footer: {
                Text("Everything includes photos of the inside of your home.")
            }
        }
        .navigationTitle("Capture test")
    }

    private func icon(_ v: Verdict) -> String { v == .pass ? "checkmark.circle" : v == .fail ? "xmark.circle" : "questionmark.circle" }
    private func tint(_ v: Verdict) -> Color { v == .pass ? .green : v == .fail ? .red : .secondary }

    /// Asking to read a folder "for uploading" makes the system zip it.
    private func zip() -> URL? {
        var result: URL?
        NSFileCoordinator().coordinate(readingItemAt: folder, options: .forUploading, error: nil) { temporary in
            let copy = URL.temporaryDirectory.appending(path: folder.lastPathComponent + ".zip")
            try? FileManager.default.removeItem(at: copy)
            if (try? FileManager.default.copyItem(at: temporary, to: copy)) != nil { result = copy }
        }
        return result
    }
}

struct PlanView: View {
    let capture: Capture
    private let colors: [Color] = [.blue, .green, .purple, .pink, .teal]

    var body: some View {
        Canvas { context, size in
            let (walls, path) = (capture.alignedWalls, capture.alignedPath)
            let points = (walls + capture.mergedWalls).flatMap { [$0.start, $0.end] } + path
            guard let first = points.first else { return }
            let low = points.reduce(first) { simd_min($0, $1) }
            let high = points.reduce(first) { simd_max($0, $1) }
            let span = simd_max(high - low, [0.5, 0.5])
            let scale = min((size.width - 24) / CGFloat(span.x), (size.height - 24) / CGFloat(span.y))
            let place = { (p: SIMD2<Float>) in CGPoint(x: 12 + CGFloat(p.x - low.x) * scale, y: 12 + CGFloat(p.y - low.y) * scale) }
            func line(_ wall: Wall, _ color: Color, _ width: CGFloat) {
                context.stroke(Path { $0.move(to: place(wall.start)); $0.addLine(to: place(wall.end)) }, with: .color(color), lineWidth: width)
            }
            capture.mergedWalls.forEach { line($0, .gray.opacity(0.45), 8) }
            context.stroke(Path { $0.addLines(path.map(place)) }, with: .color(.secondary), style: StrokeStyle(lineWidth: 1, dash: [2, 3]))
            walls.forEach { line($0, colors[$0.room % colors.count], 2.5) }
            for tag in capture.tags {
                let p = place([tag.best.x, tag.best.z])
                context.fill(Path(ellipseIn: CGRect(x: p.x - 5, y: p.y - 5, width: 10, height: 10)), with: .color(.orange))
            }
        }
        .accessibilityLabel("Plan of \(capture.rooms.count) scanned rooms")
    }
}
