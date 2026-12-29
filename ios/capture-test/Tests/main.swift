/// Checks the measuring code on a Mac:
///     swiftc CaptureTest/Analysis.swift Tests/main.swift -o /tmp/analysis-tests && /tmp/analysis-tests
import Foundation
import simd

var failures = 0
func check(_ condition: Bool, _ message: String) {
    if !condition { failures += 1 }
    print(condition ? "ok   " : "FAIL ", message)
}
func near(_ a: Float?, _ b: Float, _ tolerance: Float = 0.001) -> Bool { a.map { abs($0 - b) <= tolerance } ?? false }
func wall(_ room: Int, _ x0: Float, _ y0: Float, _ x1: Float, _ y1: Float) -> Wall { Wall(room: room, start: [x0, y0], end: [x1, y1]) }
func tag(_ name: String, _ x: Float, final: Float? = nil) -> Tag {
    Tag(name: name, room: 0, method: "depth", distance: 1, position: [x, 2, 0], finalPosition: final.map { [$0, 2, 0] })
}

let square = [wall(0, 0, 0, 4, 0), wall(0, 4, 0, 4, 3), wall(0, 4, 3, 0, 3), wall(0, 0, 3, 0, 0)]
func turned(_ walls: [Wall], by degrees: Float, room: Int) -> [Wall] {
    let a = degrees * .pi / 180
    let r = { (p: SIMD2<Float>) in SIMD2(p.x * cos(a) - p.y * sin(a), p.x * sin(a) + p.y * cos(a)) }
    return walls.map { Wall(room: room, start: r($0.start), end: r($0.end)) }
}

check(Analysis.displacements(from: square, to: square).allSatisfy { near($0, 0) }, "unmoved walls have not moved")
let shifted = square.map { Wall(room: 0, start: $0.start + [0.05, 0], end: $0.end + [0.05, 0]) }
check(near(Analysis.displacements(from: square, to: shifted).compactMap { $0 }.max(), 0.05), "a 5 cm shift is measured as 5 cm")
check(near(Analysis.displacements(from: [square[0]], to: [wall(0, 4, 0, 0, 0)])[0], 0), "a wall drawn the other way round still matches")
check(Analysis.displacements(from: [square[0]], to: [square[1]])[0] == nil, "a wall at right angles is no match")
check(Analysis.displacements(from: [square[0]], to: [wall(0, 10, 0, 14, 0)])[0] == nil, "a wall further along the same line is no match")

check(Analysis.largestTurn(square) == nil, "one room has nothing to compare with")
check(near(Analysis.largestTurn(square + turned(square, by: 3, room: 1)), 3, 0.01), "a 3 degree turn is found")
check(near(Analysis.largestTurn(square + turned(square, by: 90, room: 1)), 0, 0.01), "a right angle is not a turn")
check(near(Analysis.largestTurn(turned(square, by: 44, room: 0) + turned(square, by: 46, room: 1)), 2, 0.01), "turns are found either side of 45 degrees")

check(Analysis.tagSpreads([tag("a", 0), tag("b", 5)]).isEmpty, "single tags have no spread")
check(near(Analysis.tagSpreads([tag("a", 0), tag("a", 0.08), tag("a", 0.03)])["a"], 0.08), "spread is the widest gap")
check(near(Analysis.tagSpreads([tag("a", 0, final: 0.05), tag("a", 0.06)])["a"], 0.01), "corrected positions are used")

var capture = Capture()
check(Analysis.findings(capture).allSatisfy { $0.verdict == .untested }, "an empty capture proves nothing")
capture.rooms = Array(repeating: RoomStats(seconds: 10, frames: 300, goodTracking: 290), count: 3)
check(Analysis.frames(capture).verdict == .fail, "frames without saved photos fail")
check(Analysis.rooms(capture).verdict == .pass, "three rooms pass")
capture.rooms[1].error = "too hot"
check(Analysis.rooms(capture).verdict == .fail, "a room that ended in an error fails")
capture.mergeError = "too big"
check(Analysis.merge(capture).verdict == .fail, "a failed merge fails")
capture.tags = [tag("a", 0), tag("a", 0.2)]
check(Analysis.tags(capture).verdict == .fail, "tags 20 cm apart fail")

func placed(_ x: Float, _ z: Float, turn degrees: Float = 0) -> [Float] {
    let a = degrees * .pi / 180
    return [cos(a), 0, -sin(a), 0, 0, 1, 0, 0, sin(a), 0, cos(a), 0, x, 0, z, 1]
}
var home = Capture()
home.rooms = Array(repeating: RoomStats(), count: 2)
home.roomWalls = square + square.map { Wall(room: 1, start: $0.start, end: $0.end) }
home.mergedWalls = square.map { Wall(room: 0, start: $0.start + [3.2, 0], end: $0.end + [3.2, 0]) } + square
check(Analysis.merge(home).verdict == .untested, "merging can't be judged without the rooms' zero points")
home.rooms[0].toFinal = placed(3.2, 0)
home.rooms[1].toFinal = placed(0, 0)
check(Analysis.merge(home).verdict == .pass, "a change of zero point is not a merge error")
home.rooms[0].toFinal = placed(3.2, 0.3)
check(near(home.alignedWalls[0].start.y, 0.3), "a room's walls move with its zero point")
home.rooms[0].toFinal = placed(20, 0)
check(Analysis.merge(home).verdict == .fail, "many unmatched walls fail, even if the rest are close")
home.rooms[0].toFinal = placed(0, 0, turn: 90)
check(near(home.alignedWalls[0].end.x, 0) && near(abs(home.alignedWalls[0].end.y), 4), "a room's walls turn with it")

func photo(_ width: Int, _ height: Int, sharp: Bool) -> Photo {
    Photo(file: "", room: 0, time: 0, transform: [], intrinsics: [], width: width, height: height, exposure: 0, lux: nil, highResolution: sharp)
}
var pictures = Capture()
pictures.highResolutionAttempts = 1
pictures.photos = [photo(1920, 1440, sharp: false), photo(2016, 1512, sharp: true)]
check(Analysis.highResolution(pictures).verdict == .fail, "a photo barely larger than a frame is not sharper")
pictures.photos[1] = photo(4032, 3024, sharp: true)
check(Analysis.highResolution(pictures).verdict == .pass, "a 12 megapixel photo is sharper")

func pose(_ x: Float, _ z: Float, turn degrees: Float = 0) -> simd_float4x4 { simd_float4x4(columnList: placed(x, z, turn: degrees))! }
check(Jump.between(pose(0, 0), pose(0.03, 0, turn: 2), seconds: 1.0 / 60) == nil, "walking is not a jump")
check(Jump.between(pose(0, 0), pose(0.4, 0), seconds: 0.5) == nil, "a step during a pause is not a jump")
check(Jump.between(pose(0, 0), pose(0, 0, turn: 24), seconds: 1.0 / 60) != nil, "a sudden turn on the spot is a jump")

// As seen on a real phone: held still on a lamp while the coordinates moved 1.8 m and turned 24 degrees.
let (before, after) = (pose(1.84, 0.43, turn: 158), pose(3.29, 1.49, turn: 134))
var lamp = tag("a", 0)
lamp.position = before.movePoint([0, -0.6, -1.5])
lamp.camera = before.movePoint([0, 0, 0])
if let jump = Jump.between(before, after, seconds: 1.0 / 30) {
    lamp.carry(by: jump)
    check(simd_distance(lamp.best, after.movePoint([0, -0.6, -1.5])) < 0.001, "a tag is carried across a jump")
    check(simd_distance(lamp.camera!, after.movePoint([0, 0, 0])) < 0.001, "so is the place it was tagged from")
} else { check(false, "a 1.8 m jump is noticed") }

func aimed(from camera: SIMD3<Float>, at point: SIMD3<Float>) -> Tag {
    Tag(name: "a", room: 0, method: "depth", distance: 1, position: point, camera: camera)
}
// Opposite sides of a 30 cm lampshade, both aimed at its middle.
check(near(Analysis.aimGap([aimed(from: [-2, 0, 0], at: [-0.15, 0, 0]), aimed(from: [0, 0, 2], at: [0, 0, 0.15])]), 0), "aims at the middle of a wide lamp meet")
check(near(Analysis.aimGap([aimed(from: [-2, 0, 0], at: [0, 0, 0]), aimed(from: [0, 0.2, 2], at: [0, 0.2, 0])]), 0.2), "aims at different heights miss")

let copy = try JSONDecoder().decode(Capture.self, from: JSONEncoder().encode(capture))
check(copy.tags.count == 2 && copy.rooms.count == 3, "a capture survives saving")

print(failures == 0 ? "All passed" : "\(failures) failed")
exit(failures == 0 ? 0 : 1)
