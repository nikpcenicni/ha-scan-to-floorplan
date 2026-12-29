/// Runs one test: scan rooms in a single AR session, take photos meanwhile, tag lights, merge.
import ARKit
import OSLog
import RoomPlan
import UIKit

@MainActor
final class ScanModel: NSObject, ObservableObject {
    enum Phase: Equatable { case scanning, processing, between, merging, done }

    @Published private(set) var phase = Phase.scanning
    @Published private(set) var capture = Capture()
    @Published private(set) var liveFrames = 0
    @Published private(set) var message: String?

    let folder: URL
    /// Owns the AR session. Nothing else may draw from it, or the scan can lose its camera picture.
    let captureView = RoomCaptureView(frame: UIScreen.main.bounds)
    /// Shown between rooms, for aiming at lights.
    let aimView = AimView()

    private var session: ARSession { captureView.captureSession.arSession }
    private let log = Logger(subsystem: "io.github.nikpcenicni.capturetest", category: "scan")
    private let photos: PhotoSaver
    private var rooms: [CapturedRoom] = []
    private var anchors: [UUID: ARAnchor] = [:]
    private var roomAnchors: [Int: ARAnchor] = [:]
    private var sharpPhotoTaken = false
    private var timer: Timer?
    private var roomStarted = Date()
    private var lastFrame: TimeInterval = 0
    private var lastPathPoint: TimeInterval = 0
    private var stopped = false

    /// The room being scanned, or most recently scanned.
    private var room: Int { max(0, capture.rooms.count - 1) }

    init(folder: URL) {
        self.folder = folder
        photos = PhotoSaver(folder: folder.appending(path: "photos"))
        super.init()
        capture.device = Self.deviceModel
        capture.system = UIDevice.current.systemVersion
        captureView.captureSession.delegate = self
    }

    // MARK: Steps

    func startRoom() {
        capture.rooms.append(RoomStats())
        roomStarted = Date()
        sharpPhotoTaken = false
        message = nil
        phase = .scanning
        UIApplication.shared.isIdleTimerDisabled = true
        log.notice("Starting room \(self.capture.rooms.count), view \(self.captureView.bounds.debugDescription), in window \(self.captureView.window != nil)")
        captureView.captureSession.run(configuration: RoomCaptureSession.Configuration())
        guard timer == nil else { return }
        // Polling leaves the session's delegate alone, which RoomPlan may be using itself.
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 60, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.poll() }
        }
    }

    func finishRoom() {
        guard phase == .scanning else { return }
        phase = .processing
        captureView.captureSession.stop(pauseARSession: false)
    }

    func finishAll() async {
        phase = .merging
        if let frame = session.currentFrame {
            updateTags(frame)
            for (room, anchor) in roomAnchors {
                guard let now = frame.anchors.first(where: { $0.identifier == anchor.identifier }) else { continue }
                capture.rooms[room].toFinal = (now.transform * anchor.transform.inverse).columnList
            }
        }
        await saveMap()
        shutDown()
        do {
            let structure = try await StructureBuilder(options: [.beautifyObjects]).capturedStructure(from: rooms)
            capture.mergedWalls = structure.walls.map { Wall(surface: $0, room: 0) }
            try save(structure, as: "merged.json")
            try structure.export(to: folder.appending(path: "merged.usdz"))
        } catch {
            capture.mergeError = String(describing: error)
        }
        await photos.finish()
        saveCapture()
        phase = .done
    }

    /// Safe to call more than once.
    func shutDown() {
        guard !stopped else { return }
        stopped = true
        timer?.invalidate()
        captureView.captureSession.stop()
        session.pause()
        UIApplication.shared.isIdleTimerDisabled = false
    }

    // MARK: Photos

    private func poll() {
        guard let frame = session.currentFrame, frame.timestamp != lastFrame else { return }
        lastFrame = frame.timestamp
        // For a moment after a room starts, frames can still use the previous room's zero point.
        let settled = phase != .scanning || Date().timeIntervalSince(roomStarted) > 1
        if settled, frame.timestamp - lastPathPoint > 0.25 {
            lastPathPoint = frame.timestamp
            let p = frame.camera.transform.position
            capture.path.append([p.x, p.z])
            capture.pathRooms = (capture.pathRooms ?? []) + [room]
            noteTemperature()
        }
        if phase == .between {
            updateTags(frame)
            aimView.show(frame, tags: capture.tags.map(\.best))
        }
        guard phase == .scanning else { return }
        if capture.rooms[room].frames % 300 == 0 {
            log.notice("Frame \(self.capture.rooms[self.room].frames), tracking \(String(describing: frame.camera.trackingState))")
        }
        capture.rooms[room].frames += 1
        capture.rooms[room].seconds = Date().timeIntervalSince(roomStarted)
        if case .normal = frame.camera.trackingState { capture.rooms[room].goodTracking += 1 }
        liveFrames = Int(capture.rooms[room].framesPerSecond.rounded())
        if settled, photos.wants(frame) { store(frame, highResolution: false) }
        // One per room without being asked, so the question always gets an answer.
        if !sharpPhotoTaken, capture.rooms[room].seconds > 10 { takeSharpPhoto() }
    }

    func takeSharpPhoto() {
        sharpPhotoTaken = true
        capture.highResolutionAttempts += 1
        session.captureHighResolutionFrame { [weak self] frame, error in
            Task { @MainActor in
                guard let self else { return }
                if let frame { self.store(frame, highResolution: true) }
                if let error { self.capture.highResolutionError = error.localizedDescription }
                self.message = frame.map { "Photo: \(Int($0.camera.imageResolution.width)) × \(Int($0.camera.imageResolution.height))" } ?? "Photo failed"
            }
        }
    }

    private func store(_ frame: ARFrame, highResolution: Bool) {
        let camera = frame.camera
        let file = photos.save(frame.capturedImage, highResolution: highResolution)
        capture.photos.append(Photo(
            file: file, room: room, time: frame.timestamp,
            transform: camera.transform.columnList, intrinsics: camera.intrinsics.columnList,
            width: Int(camera.imageResolution.width), height: Int(camera.imageResolution.height),
            exposure: camera.exposureDuration, lux: frame.lightEstimate.map { Double($0.ambientIntensity) },
            highResolution: highResolution
        ))
    }

    // MARK: Lights

    var lightNames: [String] {
        capture.tags.map(\.name).reduce(into: []) { names, name in if !names.contains(name) { names.append(name) } }
    }

    /// Anchors follow ARKit's corrections and RoomPlan's changes of zero point. Raw positions don't.
    private func updateTags(_ frame: ARFrame) {
        let now = Dictionary(frame.anchors.map { ($0.identifier, $0.transform.position) }) { first, _ in first }
        for index in capture.tags.indices {
            if let id = anchors[capture.tags[index].id]?.identifier, let position = now[id], position != capture.tags[index].finalPosition {
                capture.tags[index].finalPosition = position
            }
        }
    }

    /// Marks whatever is in the middle of the screen: a new light, or another try at an earlier one.
    func tag(again earlier: String? = nil) {
        let name = earlier ?? "Light \(lightNames.count + 1)"
        guard let frame = session.currentFrame, let hit = aim(frame) else {
            message = "Couldn't measure that. Move closer, or aim at the edge of the fitting."
            return
        }
        updateTags(frame)
        let camera = frame.camera.transform.position
        let tag = Tag(name: name, room: room, method: hit.method, distance: simd_distance(camera, hit.point), position: hit.point)
        var place = matrix_identity_float4x4
        place.columns.3 = SIMD4(hit.point, 1)
        let anchor = ARAnchor(name: name, transform: place)
        session.add(anchor: anchor)
        anchors[tag.id] = anchor
        capture.tags.append(tag)

        let spread = Analysis.tagSpreads(capture.tags)[name].map { ", \(Analysis.cm($0)) from the earlier tag" } ?? ""
        message = "\(name): \(Analysis.number(Double(tag.distance), 1)) m away by \(hit.method)\(spread)"
    }

    private func aim(_ frame: ARFrame) -> (point: SIMD3<Float>, method: String)? {
        if let depth = (frame.sceneDepth ?? frame.smoothedSceneDepth)?.depthMap.centerValue, depth > 0.1, depth < 5 {
            let size = frame.camera.imageResolution
            let k = frame.camera.intrinsics
            let x = (Float(size.width) / 2 - k.columns.2.x) / k.columns.0.x * depth
            let y = (Float(size.height) / 2 - k.columns.2.y) / k.columns.1.y * depth
            let world = frame.camera.transform * SIMD4(x, -y, -depth, 1)
            return (SIMD3(world.x, world.y, world.z), "depth")
        }
        let forward = -frame.camera.transform.columns.2
        let query = ARRaycastQuery(
            origin: frame.camera.transform.position, direction: SIMD3(forward.x, forward.y, forward.z),
            allowing: .estimatedPlane, alignment: .any
        )
        return session.raycast(query).first.map { ($0.worldTransform.position, "surface") }
    }

    /// RoomPlan chooses the session's settings, which may not include depth. Asking for it without
    /// resetting keeps the same coordinates.
    private func enableDepth() {
        guard session.currentFrame?.sceneDepth == nil,
              ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth),
              let configuration = session.configuration?.copy() as? ARWorldTrackingConfiguration else { return }
        configuration.frameSemantics.insert(.sceneDepth)
        session.run(configuration)
    }

    // MARK: Saving

    private func roomEnded(_ data: CapturedRoomData, _ error: Error?) async {
        // Ending the test also ends the scan, which is not a result.
        guard !stopped else { return }
        phase = .processing
        if let error {
            log.error("Room ended: \(String(describing: error))")
            capture.rooms[room].error = String(describing: error)
        }
        do {
            let result = try await RoomBuilder(options: [.beautifyObjects]).capturedRoom(from: data)
            guard !stopped else { return }
            rooms.append(result)
            capture.roomWalls += result.walls.map { Wall(surface: $0, room: room) }
            try save(result, as: "room-\(room + 1).json")
            await saveMap()
        } catch {
            capture.rooms[room].error = String(describing: error)
        }
        guard !stopped else { return }
        if let frame = session.currentFrame {
            let anchor = ARAnchor(name: "Room \(room + 1)", transform: frame.camera.transform)
            session.add(anchor: anchor)
            roomAnchors[room] = anchor
        }
        enableDepth()
        // After every room, so that a crash costs one room at most.
        saveCapture()
        phase = .between
    }

    private func saveMap() async {
        guard !capture.rooms.isEmpty, let map = try? await session.currentWorldMap(),
              let data = try? NSKeyedArchiver.archivedData(withRootObject: map, requiringSecureCoding: true) else { return }
        try? data.write(to: folder.appending(path: "world.arworldmap"))
        capture.rooms[room].mapBytes = data.count
    }

    private func save(_ value: some Encodable, as name: String) throws {
        try JSONEncoder().encode(value).write(to: folder.appending(path: name))
    }

    private func saveCapture() {
        do {
            try save(capture, as: "capture.json")
            try Analysis.text(capture).write(to: folder.appending(path: "report.txt"), atomically: true, encoding: .utf8)
        } catch {
            message = "Could not save: \(error.localizedDescription)"
        }
    }

    private func noteTemperature() {
        let names: [ProcessInfo.ThermalState: String] = [.nominal: "nominal", .fair: "fair", .serious: "serious", .critical: "critical"]
        let order = ["nominal", "fair", "serious", "critical"]
        let now = names[ProcessInfo.processInfo.thermalState] ?? "nominal"
        if order.firstIndex(of: now)! > order.firstIndex(of: capture.hottest)! { capture.hottest = now }
    }

    private static var deviceModel: String {
        var info = utsname()
        uname(&info)
        return withUnsafeBytes(of: &info.machine) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
    }
}

extension ScanModel: RoomCaptureSessionDelegate {
    nonisolated func captureSession(_ session: RoomCaptureSession, didEndWith data: CapturedRoomData, error: (any Error)?) {
        Task { @MainActor in await roomEnded(data, error) }
    }
}

/// The camera picture with a dot on each tag. Drawn by hand from frames, so that it leaves the
/// session alone. Fills the view, which keeps the middle of the picture in the middle of the screen.
final class AimView: UIView {
    private let context = CIContext()
    private let dots = CAShapeLayer()

    init() {
        super.init(frame: .zero)
        backgroundColor = .black
        clipsToBounds = true
        layer.contentsGravity = .resizeAspectFill
        dots.fillColor = UIColor.systemOrange.cgColor
        layer.addSublayer(dots)
    }

    required init?(coder: NSCoder) { fatalError("Not used") }

    func show(_ frame: ARFrame, tags: [SIMD3<Float>]) {
        guard let orientation = window?.windowScene?.interfaceOrientation else { return }
        // The sensor's own picture is landscape.
        let turn: CGImagePropertyOrientation = switch orientation {
        case .landscapeRight: .up
        case .landscapeLeft: .down
        case .portraitUpsideDown: .left
        default: .right
        }
        let picture = CIImage(cvPixelBuffer: frame.capturedImage).oriented(turn).transformed(by: .init(scaleX: 0.5, y: 0.5))
        let path = UIBezierPath()
        let toCamera = frame.camera.transform.inverse
        for tag in tags where (toCamera * SIMD4(tag, 1)).z < 0 {
            let point = frame.camera.projectPoint(tag, orientation: orientation, viewportSize: bounds.size)
            path.append(UIBezierPath(ovalIn: CGRect(x: point.x - 7, y: point.y - 7, width: 14, height: 14)))
        }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        layer.contents = context.createCGImage(picture, from: picture.extent)
        dots.path = path.cgPath
        CATransaction.commit()
    }
}

/// Picks steady, well-spread frames and writes them away from the main thread.
@MainActor
final class PhotoSaver {
    private let folder: URL
    private let queue = DispatchQueue(label: "photos", qos: .utility)
    private let context = CIContext()
    private var count = 0
    private var writing = 0
    private var saved: (time: TimeInterval, pose: simd_float4x4)?
    private var previous: (time: TimeInterval, pose: simd_float4x4)?

    init(folder: URL) {
        self.folder = folder
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    }

    func wants(_ frame: ARFrame) -> Bool {
        let pose = frame.camera.transform
        defer { previous = (frame.timestamp, pose) }
        guard case .normal = frame.camera.trackingState, let previous, writing == 0 else { return false }
        let step = max(0.001, frame.timestamp - previous.time)
        let turning = Double(pose.angle(to: previous.pose)) / step
        let moving = Double(simd_distance(pose.position, previous.pose.position)) / step
        // Faster than this blurs indoors: radians and metres a second.
        guard turning < 0.35, moving < 0.4 else { return false }
        if let saved {
            let far = simd_distance(pose.position, saved.pose.position) > 0.3 || pose.angle(to: saved.pose) > 0.3
            guard far, frame.timestamp - saved.time > 0.5 else { return false }
        }
        saved = (frame.timestamp, pose)
        return true
    }

    /// Keeps only the picture, because holding on to whole frames stalls ARKit.
    func save(_ image: CVPixelBuffer, highResolution: Bool) -> String {
        count += 1
        let name = String(format: highResolution ? "sharp-%04d.jpg" : "frame-%04d.jpg", count)
        let url = folder.appending(path: name)
        writing += 1
        queue.async { [context] in
            let picture = CIImage(cvPixelBuffer: image)
            let space = CGColorSpace(name: CGColorSpace.sRGB)!
            try? context.writeJPEGRepresentation(of: picture, to: url, colorSpace: space)
            Task { @MainActor in self.writing -= 1 }
        }
        return name
    }

    func finish() async {
        await withCheckedContinuation { done in queue.async { done.resume() } }
    }
}

// MARK: Helpers

extension Wall {
    /// Seen from above. A surface's local X runs along its width.
    init(surface: CapturedRoom.Surface, room: Int) {
        let center = surface.transform.position
        let along = surface.transform.columns.0
        let half = SIMD2(along.x, along.z) * surface.dimensions.x / 2
        self.init(room: room, start: SIMD2(center.x, center.z) - half, end: SIMD2(center.x, center.z) + half)
    }
}

extension simd_float4x4 {
    var position: SIMD3<Float> { SIMD3(columns.3.x, columns.3.y, columns.3.z) }
    var columnList: [Float] { [columns.0, columns.1, columns.2, columns.3].flatMap { [$0.x, $0.y, $0.z, $0.w] } }
    func angle(to other: simd_float4x4) -> Float { abs((simd_quatf(self).inverse * simd_quatf(other)).angle.remainder(dividingBy: 2 * .pi)) }
}

extension simd_float3x3 {
    var columnList: [Float] { [columns.0, columns.1, columns.2].flatMap { [$0.x, $0.y, $0.z] } }
}

extension ARSession {
    func currentWorldMap() async throws -> ARWorldMap {
        try await withCheckedThrowingContinuation { done in
            getCurrentWorldMap { map, error in
                if let map { done.resume(returning: map) } else { done.resume(throwing: error ?? CocoaError(.featureUnsupported)) }
            }
        }
    }
}

extension CVPixelBuffer {
    /// Median of the middle 5 x 5 depth values, in metres.
    var centerValue: Float? {
        CVPixelBufferLockBaseAddress(self, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(self, .readOnly) }
        guard CVPixelBufferGetPixelFormatType(self) == kCVPixelFormatType_DepthFloat32, let base = CVPixelBufferGetBaseAddress(self) else { return nil }
        let (width, height, stride) = (CVPixelBufferGetWidth(self), CVPixelBufferGetHeight(self), CVPixelBufferGetBytesPerRow(self))
        var values: [Float] = []
        for y in height / 2 - 2 ... height / 2 + 2 {
            let row = base.advanced(by: y * stride).assumingMemoryBound(to: Float32.self)
            for x in width / 2 - 2 ... width / 2 + 2 where row[x].isFinite && row[x] > 0 { values.append(row[x]) }
        }
        return values.isEmpty ? nil : values.sorted()[values.count / 2]
    }
}
