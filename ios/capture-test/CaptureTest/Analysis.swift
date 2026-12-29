/// Turns a capture into answers. No ARKit or RoomPlan here, so it can be tested on a Mac.
import Foundation
import simd

struct Wall: Codable {
    var room: Int
    var start: SIMD2<Float>
    var end: SIMD2<Float>

    var center: SIMD2<Float> { (start + end) / 2 }
    var length: Float { simd_distance(start, end) }
    var direction: SIMD2<Float> { length > 0 ? (end - start) / length : [1, 0] }

    func moved(by transform: simd_float4x4) -> Wall {
        Wall(room: room, start: transform.movePlanPoint(start), end: transform.movePlanPoint(end))
    }
}

extension simd_float4x4 {
    init?(columnList v: [Float]) {
        guard v.count == 16 else { return nil }
        self.init(columns: (SIMD4(v[0..<4]), SIMD4(v[4..<8]), SIMD4(v[8..<12]), SIMD4(v[12..<16])))
    }

    func movePoint(_ p: SIMD3<Float>) -> SIMD3<Float> {
        let moved = self * SIMD4(p, 1)
        return [moved.x, moved.y, moved.z]
    }

    /// Moves a point given as `[x, z]`, seen from above.
    func movePlanPoint(_ p: SIMD2<Float>) -> SIMD2<Float> {
        let moved = self * SIMD4(p.x, 0, p.y, 1)
        return [moved.x, moved.z]
    }
}

/// One aim at a light. Aiming twice at the same light, from different places, shows the error.
struct Tag: Codable, Identifiable {
    var id = UUID()
    var name: String
    var room: Int
    var method: String
    var distance: Float
    var position: SIMD3<Float>
    /// Where the phone was. Carried across jumps, like `carried`.
    var camera: SIMD3<Float>?
    /// Where ARKit's anchor for this tag is now.
    var finalPosition: SIMD3<Float>?
    /// `position` carried across every jump by our own reckoning, as a check on the anchor.
    var carried: SIMD3<Float>?

    var best: SIMD3<Float> { finalPosition ?? carried ?? position }

    mutating func carry(by jump: simd_float4x4) {
        camera = camera.map(jump.movePoint)
        carried = jump.movePoint(carried ?? position)
    }
}

/// Something that happened to tracking, to find out what sets off a jump.
struct Event: Codable {
    var time: Double
    var room: Int
    var kind: String
    var detail: String
    /// For jumps within a room: how far, and the change from old to new coordinates.
    var metres: Float?
    var change: [Float]?
}

enum Jump {
    /// The change of coordinates between two frames, if the phone can't really have moved that far.
    /// The phone's own movement is included, which is small because frames are close together.
    static func between(_ old: simd_float4x4, _ new: simd_float4x4, seconds: Double) -> simd_float4x4? {
        let seconds = Float(max(seconds, 1.0 / 60))
        let distance = simd_distance(old.columns.3, new.columns.3)
        let turn = simd_quatf(old).inverse * simd_quatf(new)
        let angle = 2 * acos(min(1, abs(turn.real)))
        guard (distance > 0.15 && distance / seconds > 4) || (angle > 0.15 && angle / seconds > 12) else { return nil }
        return new * old.inverse
    }
}

struct Photo: Codable {
    var file: String
    var room: Int
    var time: Double
    /// Camera to world, and pinhole intrinsics in pixels. Both column by column.
    var transform: [Float]
    var intrinsics: [Float]
    var width: Int
    var height: Int
    var exposure: Double
    var lux: Double?
    var highResolution: Bool
}

struct RoomStats: Codable {
    var seconds = 0.0
    var frames = 0
    var goodTracking = 0
    var error: String?
    var mapBytes: Int?
    /// RoomPlan starts each room at a new zero point. This moves the room to where it is by the end,
    /// which is also where merging puts it. Applies to the room's walls, photos and path.
    var toFinal: [Float]?

    var framesPerSecond: Double { seconds > 0 ? Double(frames) / seconds : 0 }
}

struct Capture: Codable {
    var device = ""
    var system = ""
    var rooms: [RoomStats] = []
    var roomWalls: [Wall] = []
    var mergedWalls: [Wall] = []
    var mergeError: String?
    var tags: [Tag] = []
    var photos: [Photo] = []
    var highResolutionAttempts = 0
    var highResolutionError: String?
    var hottest = "nominal"
    var path: [SIMD2<Float>] = []
    var pathRooms: [Int]?
    var events: [Event]?

    func transform(ofRoom room: Int) -> simd_float4x4? {
        rooms.indices.contains(room) ? rooms[room].toFinal.flatMap(simd_float4x4.init(columnList:)) : nil
    }

    var alignedWalls: [Wall] { roomWalls.map { $0.moved(by: transform(ofRoom: $0.room) ?? matrix_identity_float4x4) } }

    var alignedPath: [SIMD2<Float>] {
        guard let pathRooms, pathRooms.count == path.count else { return path }
        return zip(path, pathRooms).map { (transform(ofRoom: $1) ?? matrix_identity_float4x4).movePlanPoint($0) }
    }

    var isAligned: Bool { rooms.indices.allSatisfy { transform(ofRoom: $0) != nil } }
}

enum Verdict: String, Codable { case pass, fail, untested }

struct Finding: Codable, Identifiable {
    var question: String
    var verdict: Verdict
    var detail: String
    var id: String { question }
}

enum Analysis {
    static let tagLimit: Float = 0.10
    static let mergeLimit: Float = 0.10

    static func findings(_ c: Capture) -> [Finding] {
        [frames(c), steady(c), rooms(c), merge(c), tags(c), highResolution(c)]
    }

    static func frames(_ c: Capture) -> Finding {
        let question = "Do camera frames arrive during a scan?"
        guard !c.rooms.isEmpty else { return Finding(question: question, verdict: .untested, detail: "No rooms scanned.") }
        let slowest = c.rooms.map(\.framesPerSecond).min() ?? 0
        let saved = c.photos.filter { !$0.highResolution }.count
        return Finding(
            question: question,
            verdict: slowest >= 10 && saved > 0 ? .pass : .fail,
            detail: "At least \(number(slowest, 0)) frames a second in every room. \(saved) photos saved with position."
        )
    }

    static func steady(_ c: Capture) -> Finding {
        let question = "Does the position stay steady while scanning?"
        guard let events = c.events, !c.rooms.isEmpty else { return Finding(question: question, verdict: .untested, detail: "Not recorded.") }
        let jumps = events.filter { $0.metres != nil }
        guard !jumps.isEmpty else { return Finding(question: question, verdict: .pass, detail: "No jumps.") }
        let list = jumps.map { "\(number(Double($0.metres ?? 0), 2)) m in room \($0.room + 1) (\($0.detail))" }
        return Finding(question: question, verdict: .fail, detail: "\(jumps.count) jumps: " + list.joined(separator: "; ") + ". Tags are carried across them.")
    }

    static func rooms(_ c: Capture) -> Finding {
        let question = "Can three rooms be lined up?"
        let scanned = c.rooms.count
        let failed = c.rooms.compactMap(\.error)
        let total = c.rooms.map(\.frames).reduce(0, +)
        let good = total > 0 ? 100 * Double(c.rooms.map(\.goodTracking).reduce(0, +)) / Double(total) : 0
        var detail = "\(scanned) of 3 rooms. Tracking was good \(number(good, 0))% of the time."
        let shifts = c.rooms.indices.compactMap { c.transform(ofRoom: $0) }.map { simd_length(SIMD2($0.columns.3.x, $0.columns.3.z)) }
        if let shift = shifts.max() { detail += " Corrected zero points up to \(number(Double(shift), 1)) m apart." }
        if let turn = largestTurn(c.alignedWalls) { detail += " Rooms are turned up to \(number(Double(turn), 1))° against each other." }
        if !failed.isEmpty { detail += " Errors: " + failed.joined(separator: "; ") }
        let verdict: Verdict = !failed.isEmpty ? .fail : scanned >= 3 ? .pass : .untested
        return Finding(question: question, verdict: verdict, detail: detail + " Check the drawing: walls should line up.")
    }

    static func merge(_ c: Capture) -> Finding {
        let question = "Does merging keep rooms in place?"
        if let error = c.mergeError { return Finding(question: question, verdict: .fail, detail: "Merging failed: \(error)") }
        guard c.isAligned else {
            return Finding(question: question, verdict: .untested, detail: "This test did not record how the rooms' zero points relate.")
        }
        let moves = displacements(from: c.alignedWalls, to: c.mergedWalls)
        guard c.rooms.count > 1, !moves.isEmpty else {
            return Finding(question: question, verdict: .untested, detail: "Needs at least two rooms.")
        }
        let found = moves.compactMap { $0 }.sorted()
        let missing = moves.count - found.count
        guard !found.isEmpty else { return Finding(question: question, verdict: .fail, detail: "No wall could be matched after merging.") }
        let median = found[found.count / 2]
        return Finding(
            question: question,
            verdict: median <= mergeLimit && missing * 4 <= moves.count ? .pass : .fail,
            detail: "Walls moved \(cm(median)) typically, \(cm(found.last!)) at most. \(missing) of \(moves.count) have no match."
        )
    }

    static func tags(_ c: Capture) -> Finding {
        let question = "Do light tags land within 10 cm?"
        let spreads = tagSpreads(c.tags)
        guard let worst = spreads.values.max() else {
            return Finding(question: question, verdict: .untested, detail: "While scanning, tag a light, then use Check again on it from a different place.")
        }
        let list = spreads.sorted { $0.key < $1.key }.map { name, spread in
            let group = c.tags.filter { $0.name == name }
            let far = group.map { number(Double($0.distance), 1) }.joined(separator: " and ")
            let carried = widest(group.map { $0.carried ?? $0.position })
            let aim = aimGap(group).map { " Aim lines pass within \(cm($0))." } ?? ""
            return "\(name): \(cm(spread)) by anchors, \(cm(carried)) by our own reckoning, from \(far) m away.\(aim)"
        }
        return Finding(question: question, verdict: worst <= tagLimit ? .pass : .fail, detail: "Distance between repeat tags. " + list.joined(separator: " "))
    }

    static func highResolution(_ c: Capture) -> Finding {
        let question = "Can sharper photos be taken mid-scan?"
        guard c.highResolutionAttempts > 0 else { return Finding(question: question, verdict: .untested, detail: "Press Photo during a scan.") }
        let taken = c.photos.filter(\.highResolution)
        let ordinary = c.photos.first { !$0.highResolution }
        let gain = taken.first.flatMap { sharp in ordinary.map { Double(sharp.width * sharp.height) / Double($0.width * $0.height) } }
        let size = taken.first.map { " at \($0.width) × \($0.height)" } ?? ""
        let comparison = gain.map { ", \(number($0, 1)) times the pixels of an ordinary frame" } ?? ""
        let error = c.highResolutionError.map { " Last error: \($0)" } ?? ""
        return Finding(
            question: question,
            verdict: taken.count == c.highResolutionAttempts && (gain ?? 0) >= 2 ? .pass : .fail,
            detail: "\(taken.count) of \(c.highResolutionAttempts) worked\(size)\(comparison).\(error)"
        )
    }

    /// The largest distance between any two tags with the same name, for names used more than once.
    static func tagSpreads(_ tags: [Tag]) -> [String: Float] {
        Dictionary(grouping: tags, by: \.name).filter { $0.value.count > 1 }.mapValues { group in
            widest(group.map(\.best))
        }
    }

    static func widest(_ points: [SIMD3<Float>]) -> Float {
        points.flatMap { a in points.map { simd_distance(a, $0) } }.max() ?? 0
    }

    /// The largest distance by which any two aims miss each other. Small when tags were aimed at one
    /// thing, even if it is wide and they hit opposite sides of it. Ignores nearly parallel aims.
    static func aimGap(_ tags: [Tag]) -> Float? {
        let aims = tags.compactMap { tag in
            tag.camera.map { (from: $0, along: simd_normalize((tag.carried ?? tag.position) - $0)) }
        }
        var gaps: [Float] = []
        for i in aims.indices {
            for j in aims.indices where j < i {
                let across = simd_cross(aims[i].along, aims[j].along)
                guard simd_length(across) > 0.17 else { continue }
                gaps.append(abs(simd_dot(aims[i].from - aims[j].from, simd_normalize(across))))
            }
        }
        return gaps.max()
    }

    /// How far each wall is from the nearest merged wall that runs alongside it. Nil if there is none.
    /// Merging gives walls new identifiers, so they have to be matched by position.
    static func displacements(from walls: [Wall], to merged: [Wall]) -> [Float?] {
        walls.map { wall in
            merged.compactMap { other -> Float? in
                guard abs(simd_dot(wall.direction, other.direction)) > 0.985 else { return nil }
                let offset = wall.center - other.center
                guard abs(simd_dot(offset, other.direction)) <= other.length / 2 + 0.3 else { return nil }
                let across = SIMD2(-other.direction.y, other.direction.x)
                let distance = abs(simd_dot(offset, across))
                return distance < 0.75 ? distance : nil
            }.min()
        }
    }

    /// Compares the directions rooms' walls run in, ignoring right angles. Assumes square corners.
    static func largestTurn(_ walls: [Wall]) -> Float? {
        let angles = Dictionary(grouping: walls, by: \.room).values.map { room -> Float in
            // Angles repeat every 90°, so average them on a circle, with longer walls counting more.
            let sum = room.reduce(SIMD2<Float>.zero) { total, wall in
                let angle = 4 * atan2(wall.direction.y, wall.direction.x)
                return total + wall.length * SIMD2(cos(angle), sin(angle))
            }
            return atan2(sum.y, sum.x) / 4
        }
        guard angles.count > 1 else { return nil }
        let quarter = Float.pi / 2
        let turns = angles.flatMap { a in angles.map { abs(remainder(a - $0, quarter)) } }
        return turns.max().map { $0 * 180 / .pi }
    }

    static func cm(_ metres: Float) -> String { "\(number(Double(metres) * 100, 1)) cm" }
    static func number(_ value: Double, _ places: Int) -> String { String(format: "%.\(places)f", value) }

    static func text(_ c: Capture) -> String {
        let head = "Capture test on \(c.device), iOS \(c.system). Hottest state: \(c.hottest).\n"
        return head + findings(c).map { "\n[\($0.verdict.rawValue.uppercased())] \($0.question)\n\($0.detail)\n" }.joined()
    }
}
