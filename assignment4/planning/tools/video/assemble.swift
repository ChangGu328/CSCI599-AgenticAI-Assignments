// Demo video assembler (Assignment 4, M12 planning tool; not part of the application or the archive).
//
// Builds a 1920x1080, 30 fps H.264 video with one AAC audio track in an MP4 container from a JSON plan
// (schema a4-video-plan/1, written by assemble.py). Each beat contributes its narration audio file unchanged
// and a list of still frames, each with a share of the beat's duration; tall frames pan from top to bottom at
// a readable scale. Overlays are drawn into the frames with CoreGraphics and CoreText: the beat label, extra
// labels, the provenance label, the per-frame label, timed labels, the narration caption cards, a footer line
// and an opening caption card.
//
// Build:  swiftc -O -swift-version 5 assemble.swift -o <build folder>/assemble
// Usage:  assemble render <plan.json>                  writes the MP4 and the result JSON the plan names
//         assemble frame <plan.json> <seconds> <png>    renders one frame of the plan without encoding
//         assemble probe <file.mp4>                     prints duration and streams (AVFoundation) as JSON
//         assemble stills <file.mp4> <folder> <seconds>...   writes still frames as PNG
//
// Only Apple frameworks are used (AVFoundation, CoreGraphics, CoreText, ImageIO); no ffmpeg.

import AVFoundation
import CoreGraphics
import CoreMedia
import CoreText
import CoreVideo
import Foundation
import ImageIO
import UniformTypeIdentifiers

// MARK: - Plan

struct PlanImage: Decodable {
    let path: String
    let share: Double
    let regions: [[Double]]?
    let trim: Bool?
    let label: String?
    let holdTop: Double?
    let holdBottom: Double?
    let panSeconds: Double?
}

struct PlanCaption: Decodable {
    let text: String
    let start: Double
    let end: Double
}

struct PlanTimedLabel: Decodable {
    let text: String
    let start: Double
    let end: Double
}

struct PlanBeat: Decodable {
    let id: String
    let number: Int
    let audio: String
    let label: String
    let extraLabels: [String]
    let captions: [PlanCaption]
    let timedLabels: [PlanTimedLabel]?
    let images: [PlanImage]
}

struct PlanCard: Decodable {
    let title: String
    let lines: [String]
    let seconds: Double
}

struct Plan: Decodable {
    let schema: String
    let output: String
    let result: String
    let width: Int
    let height: Int
    let fps: Int
    let videoBitrate: Int
    let topRight: [String]
    let footerLeft: String
    let footerRight: String
    let openingCard: PlanCard?
    let beats: [PlanBeat]
}

struct Failure: Error, CustomStringConvertible {
    let description: String
    init(_ text: String) { description = text }
}

func loadPlan(_ path: String) throws -> Plan {
    let data = try Data(contentsOf: URL(fileURLWithPath: path))
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let plan = try decoder.decode(Plan.self, from: data)
    guard plan.schema == "a4-video-plan/1" else { throw Failure("the plan's schema is not a4-video-plan/1") }
    guard plan.width == 1920, plan.height == 1080 else { throw Failure("the plan must be 1920x1080") }
    guard plan.fps > 0, !plan.beats.isEmpty else { throw Failure("the plan has no beats or no frame rate") }
    for beat in plan.beats where beat.images.isEmpty {
        throw Failure("\(beat.id) has no images")
    }
    return plan
}

// MARK: - Drawing helpers

let sRGB = CGColorSpace(name: CGColorSpace.sRGB)!
let bitmapInfo = CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue

func rgba(_ r: Int, _ g: Int, _ b: Int, _ a: Double = 1.0) -> CGColor {
    CGColor(colorSpace: sRGB, components: [CGFloat(r) / 255, CGFloat(g) / 255, CGFloat(b) / 255, CGFloat(a)])!
}

func font(_ name: String, _ size: CGFloat) -> CTFont {
    CTFontCreateWithName(name as CFString, size, nil)
}

let boldName = "HelveticaNeue-Bold"
let mediumName = "HelveticaNeue-Medium"
let regularName = "HelveticaNeue"

func attributed(_ text: String, _ face: CTFont, _ color: CGColor, align: CTTextAlignment = .left) -> NSAttributedString {
    var alignment = align
    let setting = withUnsafeBytes(of: &alignment) { pointer in
        CTParagraphStyleSetting(
            spec: .alignment, valueSize: MemoryLayout<CTTextAlignment>.size, value: pointer.baseAddress!)
    }
    let style = [setting].withUnsafeBufferPointer { CTParagraphStyleCreate($0.baseAddress, 1) }
    let attributes: [NSAttributedString.Key: Any] = [
        NSAttributedString.Key(kCTFontAttributeName as String): face,
        NSAttributedString.Key(kCTForegroundColorAttributeName as String): color,
        NSAttributedString.Key(kCTParagraphStyleAttributeName as String): style,
    ]
    return NSAttributedString(string: text, attributes: attributes)
}

func measure(_ text: NSAttributedString, width: CGFloat) -> CGSize {
    let setter = CTFramesetterCreateWithAttributedString(text)
    let size = CTFramesetterSuggestFrameSizeWithConstraints(
        setter, CFRange(location: 0, length: 0), nil, CGSize(width: width, height: 10000), nil)
    return CGSize(width: ceil(size.width), height: ceil(size.height))
}

func lineWidth(_ text: NSAttributedString) -> CGFloat {
    CGFloat(CTLineGetTypographicBounds(CTLineCreateWithAttributedString(text), nil, nil, nil))
}

/// Draws text in a rectangle given in top-left coordinates of a context of the given height.
func drawText(_ context: CGContext, _ text: NSAttributedString, x: CGFloat, top: CGFloat, width: CGFloat,
              height: CGFloat, canvasHeight: CGFloat) {
    let setter = CTFramesetterCreateWithAttributedString(text)
    let rect = CGRect(x: x, y: canvasHeight - top - height, width: width, height: height)
    let frame = CTFramesetterCreateFrame(setter, CFRange(location: 0, length: 0), CGPath(rect: rect, transform: nil), nil)
    CTFrameDraw(frame, context)
}

/// A single-line label: the largest size from `size` down to `minimum` whose line fits the width.
func fitted(_ text: String, _ name: String, size: CGFloat, minimum: CGFloat, color: CGColor, width: CGFloat,
            align: CTTextAlignment = .left) -> NSAttributedString {
    var current = size
    while current > minimum {
        let candidate = attributed(text, font(name, current), color, align: align)
        if lineWidth(candidate) <= width { return candidate }
        current -= 1
    }
    return attributed(text, font(name, minimum), color, align: align)
}

func makeContext(_ width: Int, _ height: Int) -> CGContext {
    let context = CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0, space: sRGB,
        bitmapInfo: bitmapInfo)!
    context.interpolationQuality = .high
    return context
}

func roundedRect(_ rect: CGRect, radius: CGFloat) -> CGPath {
    CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

func loadImage(_ path: String) throws -> CGImage {
    guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
    else { throw Failure("cannot read the image \(path)") }
    return image
}

func writePNG(_ image: CGImage, _ path: String) throws {
    let url = URL(fileURLWithPath: path) as CFURL
    guard let destination = CGImageDestinationCreateWithURL(url, UTType.png.identifier as CFString, 1, nil) else {
        throw Failure("cannot write \(path)")
    }
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination) else { throw Failure("cannot write \(path)") }
}

// MARK: - Prepared frames

/// A frame scaled for the video: the regions of the source image stacked, at most 1.5 times its width.
final class Prepared {
    let image: CGImage
    let width: CGFloat
    let height: CGFloat
    let background: CGColor
    init(image: CGImage, background: CGColor) {
        self.image = image
        width = CGFloat(image.width)
        height = CGFloat(image.height)
        self.background = background
    }
}

/// RGBA pixels of an image, for the trim of its empty bottom and its background colour.
func pixels(_ image: CGImage) -> (data: [UInt8], width: Int, height: Int) {
    let width = image.width, height = image.height
    var data = [UInt8](repeating: 0, count: width * height * 4)
    data.withUnsafeMutableBytes { buffer in
        let context = CGContext(
            data: buffer.baseAddress, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
            space: sRGB, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
    }
    return (data, width, height)
}

/// The height of the image without its uniform bottom (the empty page under the content), plus a margin.
func contentHeight(_ image: CGImage) -> (height: Int, background: CGColor) {
    let (data, width, height) = pixels(image)
    let probe = ((height - 3) * width + 3) * 4
    let bg = (Int(data[probe]), Int(data[probe + 1]), Int(data[probe + 2]))
    var row = height - 1
    scan: while row > 0 {
        var column = 0
        while column < width {
            let index = (row * width + column) * 4
            if abs(Int(data[index]) - bg.0) > 12 || abs(Int(data[index + 1]) - bg.1) > 12
                || abs(Int(data[index + 2]) - bg.2) > 12
            {
                break scan
            }
            column += 2
        }
        row -= 1
    }
    return (min(height, row + 1 + 28), rgba(bg.0, bg.1, bg.2))
}

func prepare(_ item: PlanImage, maxWidth: CGFloat) throws -> Prepared {
    let source = try loadImage(item.path)
    let (trimmedHeight, background) = contentHeight(source)
    var bands: [CGRect] = []
    if let regions = item.regions, !regions.isEmpty {
        for region in regions {
            guard region.count == 2 else { throw Failure("a region is [top, bottom] in \(item.path)") }
            let top = max(0, min(Double(source.height), region[0]))
            let bottom = max(top + 1, min(Double(source.height), region[1]))
            bands.append(CGRect(x: 0, y: top, width: Double(source.width), height: bottom - top))
        }
    } else {
        let height = (item.trim ?? true) ? trimmedHeight : source.height
        bands.append(CGRect(x: 0, y: 0, width: source.width, height: height))
    }
    let scale = min(1.5, maxWidth / CGFloat(source.width))
    let divider: CGFloat = 10
    let width = Int((CGFloat(source.width) * scale).rounded())
    let total = bands.reduce(CGFloat(0)) { $0 + ($1.height * scale).rounded() } + divider * CGFloat(bands.count - 1)
    let height = Int(total.rounded())
    let context = makeContext(width, height)
    context.setFillColor(background)
    context.fill(CGRect(x: 0, y: 0, width: width, height: height))
    var top: CGFloat = 0
    for (index, band) in bands.enumerated() {
        guard let piece = source.cropping(to: band) else { throw Failure("cannot crop \(item.path)") }
        let bandHeight = (band.height * scale).rounded()
        context.draw(piece, in: CGRect(x: 0, y: CGFloat(height) - top - bandHeight, width: CGFloat(width), height: bandHeight))
        top += bandHeight
        if index < bands.count - 1 {
            context.setFillColor(rgba(52, 64, 78))
            context.fill(CGRect(x: 0, y: CGFloat(height) - top - divider, width: CGFloat(width), height: divider))
            top += divider
        }
    }
    return Prepared(image: context.makeImage()!, background: background)
}

// MARK: - Timeline

struct Segment {
    let beat: Int
    let image: Int
    let start: Double
    let duration: Double
}

struct BeatTiming {
    let start: Double
    let duration: Double
}

// MARK: - Renderer

final class Renderer {
    let plan: Plan
    let width = 1920
    let height = 1080
    let top: CGFloat = 132
    let bottom: CGFloat = 156
    let fade = 0.4
    var beats: [BeatTiming] = []
    var segments: [Segment] = []
    var prepared: [String: Prepared] = [:]
    var preparedOrder: [String] = []
    var overlays: [String: CGImage] = [:]

    init(plan: Plan, durations: [Double]) {
        self.plan = plan
        var cursor = 0.0
        for (index, beat) in plan.beats.enumerated() {
            beats.append(BeatTiming(start: cursor, duration: durations[index]))
            let shares = beat.images.map { max($0.share, 0.0001) }
            let sum = shares.reduce(0, +)
            var local = 0.0
            for (position, share) in shares.enumerated() {
                let length = durations[index] * share / sum
                segments.append(Segment(beat: index, image: position, start: cursor + local, duration: length))
                local += length
            }
            cursor += durations[index]
        }
    }

    var visible: CGFloat { CGFloat(height) - top - bottom }

    func key(_ item: PlanImage) -> String {
        "\(item.path)|\(item.regions ?? [])|\(item.trim ?? true)"
    }

    func preparedImage(_ item: PlanImage) throws -> Prepared {
        let name = key(item)
        if let found = prepared[name] { return found }
        let made = try prepare(item, maxWidth: CGFloat(width))
        prepared[name] = made
        preparedOrder.append(name)
        if preparedOrder.count > 3 {
            prepared.removeValue(forKey: preparedOrder.removeFirst())
        }
        return made
    }

    func segmentIndex(at time: Double) -> Int {
        var low = 0, high = segments.count - 1
        while low < high {
            let middle = (low + high + 1) / 2
            if segments[middle].start <= time { low = middle } else { high = middle - 1 }
        }
        return low
    }

    /// The vertical offset of the frame into its prepared image at a local time of its segment.
    func offset(_ item: PlanImage, _ image: Prepared, local: Double, duration: Double) -> CGFloat {
        let travel = image.height - visible
        if travel <= 2 { return 0 }
        var holdTop = item.holdTop ?? 1.5
        var holdBottom = item.holdBottom ?? 1.5
        let limit = duration * 0.7
        if holdTop + holdBottom > limit {
            let factor = limit / (holdTop + holdBottom)
            holdTop *= factor
            holdBottom *= factor
        }
        var pan = duration - holdTop - holdBottom
        if let wanted = item.panSeconds { pan = min(pan, max(wanted, 0.5)) }
        if local <= holdTop { return 0 }
        if local >= holdTop + pan { return travel }
        let x = (local - holdTop) / pan
        let eased = x * x * (3 - 2 * x)
        return (travel * CGFloat(eased)).rounded()
    }

    func drawImage(_ context: CGContext, _ segment: Segment, local: Double, alpha: CGFloat) throws {
        let item = plan.beats[segment.beat].images[segment.image]
        let image = try preparedImage(item)
        let shift = offset(item, image, local: local, duration: segment.duration)
        let x = ((CGFloat(width) - image.width) / 2).rounded()
        let yTop = top - shift
        context.saveGState()
        context.setAlpha(alpha)
        context.draw(image.image, in: CGRect(x: x, y: CGFloat(height) - yTop - image.height, width: image.width, height: image.height))
        context.restoreGState()
    }

    func overlay(_ name: String, _ make: () -> CGImage) -> CGImage {
        if let found = overlays[name] { return found }
        let made = make()
        overlays[name] = made
        return made
    }

    func topBand(_ beat: Int) -> CGImage {
        overlay("top|\(beat)") {
            let canvas = makeContext(width, Int(top))
            let h = top
            canvas.setFillColor(rgba(10, 14, 20, 0.93))
            canvas.fill(CGRect(x: 0, y: 0, width: CGFloat(width), height: h))
            let rightWidth: CGFloat = 520
            var lineTop: CGFloat = 12
            for line in plan.topRight {
                let text = fitted(line, regularName, size: 19, minimum: 13, color: rgba(205, 213, 222), width: rightWidth, align: .right)
                drawText(canvas, text, x: CGFloat(width) - 32 - rightWidth, top: lineTop, width: rightWidth, height: 28, canvasHeight: h)
                lineTop += 25
            }
            let leftWidth = CGFloat(width) - 64 - rightWidth - 24
            let label = fitted(plan.beats[beat].label, boldName, size: 38, minimum: 24, color: rgba(255, 255, 255), width: leftWidth)
            drawText(canvas, label, x: 32, top: 10, width: leftWidth, height: 50, canvasHeight: h)
            let extras = plan.beats[beat].extraLabels.joined(separator: "   |   ")
            if !extras.isEmpty {
                let text = fitted(extras, mediumName, size: 25, minimum: 15, color: rgba(255, 200, 87), width: leftWidth)
                drawText(canvas, text, x: 32, top: 60, width: leftWidth, height: 34, canvasHeight: h)
            }
            return canvas.makeImage()!
        }
    }

    func frameLabel(_ text: String) -> CGImage {
        overlay("frame|\(text)") {
            let canvas = makeContext(width - 64 - 520 - 24, 34)
            let line = fitted(text, regularName, size: 22, minimum: 14, color: rgba(216, 222, 230), width: CGFloat(canvas.width))
            drawText(canvas, line, x: 0, top: 2, width: CGFloat(canvas.width), height: 32, canvasHeight: 34)
            return canvas.makeImage()!
        }
    }

    func captionBand(_ text: String?) -> CGImage {
        overlay("caption|\(text ?? "")") {
            let h = bottom
            let canvas = makeContext(width, Int(h))
            canvas.setFillColor(rgba(10, 14, 20, 0.93))
            canvas.fill(CGRect(x: 0, y: 0, width: CGFloat(width), height: h))
            let area: CGFloat = 108
            if let text, !text.isEmpty {
                var size: CGFloat = 42
                var body = attributed(text, font(mediumName, size), rgba(255, 255, 255), align: .center)
                var measured = measure(body, width: 1800)
                while measured.height > area && size > 26 {
                    size -= 2
                    body = attributed(text, font(mediumName, size), rgba(255, 255, 255), align: .center)
                    measured = measure(body, width: 1800)
                }
                let top = 10 + (area - measured.height) / 2
                drawText(canvas, body, x: 60, top: top, width: 1800, height: measured.height + 4, canvasHeight: h)
            }
            canvas.setFillColor(rgba(70, 82, 96, 0.9))
            canvas.fill(CGRect(x: 32, y: 36, width: CGFloat(width) - 64, height: 1))
            let left = fitted(plan.footerLeft, regularName, size: 19, minimum: 13, color: rgba(190, 200, 212), width: 900)
            drawText(canvas, left, x: 32, top: h - 32, width: 900, height: 28, canvasHeight: h)
            let right = fitted(plan.footerRight, regularName, size: 19, minimum: 13, color: rgba(190, 200, 212), width: 900, align: .right)
            drawText(canvas, right, x: CGFloat(width) - 32 - 900, top: h - 32, width: 900, height: 28, canvasHeight: h)
            return canvas.makeImage()!
        }
    }

    func chip(_ text: String) -> CGImage {
        overlay("chip|\(text)") {
            let body = attributed(text, font(boldName, 30), rgba(255, 200, 87))
            let size = CGSize(width: lineWidth(body), height: 36)
            let canvas = makeContext(Int(size.width) + 40, 56)
            canvas.setFillColor(rgba(16, 18, 22, 0.9))
            canvas.addPath(roundedRect(CGRect(x: 0, y: 0, width: CGFloat(canvas.width), height: 56), radius: 12))
            canvas.fillPath()
            canvas.setStrokeColor(rgba(255, 200, 87))
            canvas.setLineWidth(2)
            canvas.addPath(roundedRect(CGRect(x: 1, y: 1, width: CGFloat(canvas.width) - 2, height: 54), radius: 12))
            canvas.strokePath()
            drawText(canvas, body, x: 20, top: 9, width: size.width + 4, height: 40, canvasHeight: 56)
            return canvas.makeImage()!
        }
    }

    func card(_ card: PlanCard) -> CGImage {
        overlay("card") {
            let w = 1280, rowHeight: CGFloat = 60
            let h = Int(64 + 56 + CGFloat(card.lines.count) * rowHeight + 40)
            let canvas = makeContext(w, h)
            canvas.setFillColor(rgba(10, 14, 20, 0.95))
            canvas.addPath(roundedRect(CGRect(x: 0, y: 0, width: CGFloat(w), height: CGFloat(h)), radius: 20))
            canvas.fillPath()
            canvas.setStrokeColor(rgba(255, 200, 87))
            canvas.setLineWidth(3)
            canvas.addPath(roundedRect(CGRect(x: 1.5, y: 1.5, width: CGFloat(w) - 3, height: CGFloat(h) - 3), radius: 20))
            canvas.strokePath()
            let title = fitted(card.title, boldName, size: 42, minimum: 28, color: rgba(255, 200, 87), width: CGFloat(w) - 96)
            drawText(canvas, title, x: 48, top: 40, width: CGFloat(w) - 96, height: 56, canvasHeight: CGFloat(h))
            var lineTop: CGFloat = 40 + 72
            for (index, line) in card.lines.enumerated() {
                let text = fitted("\(index + 1).  \(line)", mediumName, size: 40, minimum: 28, color: rgba(255, 255, 255), width: CGFloat(w) - 96)
                drawText(canvas, text, x: 48, top: lineTop, width: CGFloat(w) - 96, height: rowHeight, canvasHeight: CGFloat(h))
                lineTop += rowHeight
            }
            return canvas.makeImage()!
        }
    }

    func place(_ context: CGContext, _ image: CGImage, x: CGFloat, top: CGFloat, alpha: CGFloat = 1) {
        context.saveGState()
        context.setAlpha(alpha)
        context.draw(image, in: CGRect(x: x, y: CGFloat(height) - top - CGFloat(image.height), width: CGFloat(image.width), height: CGFloat(image.height)))
        context.restoreGState()
    }

    func draw(_ context: CGContext, time: Double) throws {
        let index = segmentIndex(at: time)
        let segment = segments[index]
        let beat = plan.beats[segment.beat]
        let beatTiming = beats[segment.beat]
        let beatLocal = time - beatTiming.start
        let local = time - segment.start
        context.setFillColor(rgba(27, 33, 41))
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        try drawImage(context, segment, local: local, alpha: 1)
        if index > 0 && local < fade {
            let previous = segments[index - 1]
            try drawImage(context, previous, local: previous.duration, alpha: CGFloat(1 - local / fade))
        }
        if segment.beat == 0, let opening = plan.openingCard, beatLocal < opening.seconds {
            let remaining = opening.seconds - beatLocal
            let alpha = CGFloat(min(1, remaining / 0.5))
            let image = card(opening)
            let x = (CGFloat(width) - CGFloat(image.width)) / 2
            let y = top + (visible - CGFloat(image.height)) / 2
            place(context, image, x: x, top: y, alpha: alpha)
        }
        var chipTop = top + 18
        for label in beat.timedLabels ?? [] where beatLocal >= label.start && beatLocal < label.end {
            let fadeIn = min(1, (beatLocal - label.start) / 0.25)
            let fadeOut = min(1, (label.end - beatLocal) / 0.25)
            place(context, chip(label.text), x: 32, top: chipTop, alpha: CGFloat(min(fadeIn, fadeOut)))
            chipTop += 66
        }
        place(context, topBand(segment.beat), x: 0, top: 0)
        if let label = beat.images[segment.image].label, !label.isEmpty {
            place(context, frameLabel(label), x: 32, top: 94)
        }
        let caption = beat.captions.first { beatLocal >= $0.start && beatLocal < $0.end }
        place(context, captionBand(caption?.text), x: 0, top: CGFloat(height) - bottom)
    }
}

// MARK: - Audio

func audioDurations(_ plan: Plan) async throws -> [(asset: AVURLAsset, track: AVAssetTrack, range: CMTimeRange)] {
    var items: [(asset: AVURLAsset, track: AVAssetTrack, range: CMTimeRange)] = []
    for beat in plan.beats {
        let asset = AVURLAsset(url: URL(fileURLWithPath: beat.audio))
        let tracks = try await asset.loadTracks(withMediaType: .audio)
        guard let track = tracks.first else { throw Failure("\(beat.audio) has no audio track") }
        let range = try await track.load(.timeRange)
        items.append((asset, track, range))
    }
    return items
}

// MARK: - Render command

final class Progress: @unchecked Sendable {
    var frame = 0
    var videoDone = false
    var audioDone = false
    var error: Error?
}

func render(_ planPath: String) async throws {
    let plan = try loadPlan(planPath)
    let audio = try await audioDurations(plan)
    let composition = AVMutableComposition()
    guard let track = composition.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) else {
        throw Failure("cannot add the audio track")
    }
    var cursor = CMTime.zero
    var durations: [Double] = []
    for item in audio {
        try track.insertTimeRange(item.range, of: item.track, at: cursor)
        cursor = CMTimeAdd(cursor, item.range.duration)
        durations.append(CMTimeGetSeconds(item.range.duration))
    }
    let total = cursor
    let totalSeconds = CMTimeGetSeconds(total)
    let renderer = Renderer(plan: plan, durations: durations)
    let fps = plan.fps
    let frames = Int((totalSeconds * Double(fps)).rounded(.up))

    let url = URL(fileURLWithPath: plan.output)
    try? FileManager.default.removeItem(at: url)
    let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
    writer.shouldOptimizeForNetworkUse = true
    let videoSettings: [String: Any] = [
        AVVideoCodecKey: AVVideoCodecType.h264,
        AVVideoWidthKey: plan.width,
        AVVideoHeightKey: plan.height,
        AVVideoCompressionPropertiesKey: [
            AVVideoAverageBitRateKey: plan.videoBitrate,
            AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
            AVVideoMaxKeyFrameIntervalKey: fps * 2,
            AVVideoExpectedSourceFrameRateKey: fps,
        ],
        AVVideoColorPropertiesKey: [
            AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
            AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
            AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2,
        ],
    ]
    let videoInput = AVAssetWriterInput(mediaType: .video, outputSettings: videoSettings)
    videoInput.expectsMediaDataInRealTime = false
    let adaptor = AVAssetWriterInputPixelBufferAdaptor(
        assetWriterInput: videoInput,
        sourcePixelBufferAttributes: [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
            kCVPixelBufferWidthKey as String: plan.width,
            kCVPixelBufferHeightKey as String: plan.height,
            kCVPixelBufferCGBitmapContextCompatibilityKey as String: true,
        ])
    let audioInput = AVAssetWriterInput(
        mediaType: .audio,
        outputSettings: [
            AVFormatIDKey: kAudioFormatMPEG4AAC,
            AVSampleRateKey: 48000,
            AVNumberOfChannelsKey: 2,
            AVEncoderBitRateKey: 128000,
        ])
    audioInput.expectsMediaDataInRealTime = false
    guard writer.canAdd(videoInput), writer.canAdd(audioInput) else { throw Failure("the writer refuses an input") }
    writer.add(videoInput)
    writer.add(audioInput)

    let reader = try AVAssetReader(asset: composition)
    let mix = AVAssetReaderAudioMixOutput(
        audioTracks: composition.tracks(withMediaType: .audio),
        audioSettings: [
            AVFormatIDKey: kAudioFormatLinearPCM,
            AVSampleRateKey: 48000,
            AVNumberOfChannelsKey: 2,
            AVLinearPCMBitDepthKey: 16,
            AVLinearPCMIsFloatKey: false,
            AVLinearPCMIsBigEndianKey: false,
            AVLinearPCMIsNonInterleaved: false,
        ])
    guard reader.canAdd(mix) else { throw Failure("the reader refuses the audio output") }
    reader.add(mix)
    guard reader.startReading() else { throw Failure("cannot read the audio: \(String(describing: reader.error))") }
    guard writer.startWriting() else { throw Failure("cannot start writing: \(String(describing: writer.error))") }
    writer.startSession(atSourceTime: .zero)

    let state = Progress()
    let group = DispatchGroup()
    let started = Date()
    group.enter()
    videoInput.requestMediaDataWhenReady(on: DispatchQueue(label: "a4.video")) {
        while videoInput.isReadyForMoreMediaData && !state.videoDone {
            if state.frame >= frames || state.error != nil {
                videoInput.markAsFinished()
                state.videoDone = true
                group.leave()
                return
            }
            autoreleasepool {
                do {
                    guard let pool = adaptor.pixelBufferPool else { throw Failure("no pixel buffer pool") }
                    var buffer: CVPixelBuffer?
                    CVPixelBufferPoolCreatePixelBuffer(nil, pool, &buffer)
                    guard let pixels = buffer else { throw Failure("no pixel buffer") }
                    CVPixelBufferLockBaseAddress(pixels, [])
                    let context = CGContext(
                        data: CVPixelBufferGetBaseAddress(pixels), width: plan.width, height: plan.height,
                        bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(pixels), space: sRGB,
                        bitmapInfo: bitmapInfo)!
                    context.interpolationQuality = .high
                    try renderer.draw(context, time: Double(state.frame) / Double(fps))
                    CVPixelBufferUnlockBaseAddress(pixels, [])
                    let time = CMTime(value: CMTimeValue(state.frame), timescale: CMTimeScale(fps))
                    if !adaptor.append(pixels, withPresentationTime: time) {
                        throw Failure("the frame \(state.frame) was refused: \(String(describing: writer.error))")
                    }
                    state.frame += 1
                    if state.frame % (fps * 30) == 0 {
                        let rate = Double(state.frame) / Date().timeIntervalSince(started)
                        FileHandle.standardError.write(
                            "frame \(state.frame) of \(frames), \(String(format: "%.0f", rate)) frames/s\n".data(using: .utf8)!)
                    }
                } catch {
                    state.error = error
                }
            }
        }
    }
    group.enter()
    audioInput.requestMediaDataWhenReady(on: DispatchQueue(label: "a4.audio")) {
        while audioInput.isReadyForMoreMediaData && !state.audioDone {
            if let sample = mix.copyNextSampleBuffer() {
                if !audioInput.append(sample) {
                    state.error = Failure("an audio sample was refused: \(String(describing: writer.error))")
                }
            } else {
                audioInput.markAsFinished()
                state.audioDone = true
                group.leave()
                return
            }
        }
    }
    group.wait()
    if let error = state.error {
        writer.cancelWriting()
        throw error
    }
    writer.endSession(atSourceTime: total)
    await writer.finishWriting()
    guard writer.status == .completed else { throw Failure("the writer failed: \(String(describing: writer.error))") }

    var beats: [[String: Any]] = []
    for (index, beat) in plan.beats.enumerated() {
        let timing = renderer.beats[index]
        beats.append([
            "beat": beat.id, "start_seconds": timing.start, "end_seconds": timing.start + timing.duration,
            "seconds": timing.duration,
            "images": renderer.segments.filter { $0.beat == index }.map {
                ["start_seconds": $0.start, "end_seconds": $0.start + $0.duration] as [String: Any]
            },
        ])
    }
    let probeResult = try await probe(plan.output)
    let result: [String: Any] = [
        "schema": "a4-video-render/1",
        "frames_written": state.frame,
        "fps": fps,
        "audio_sum_seconds": totalSeconds,
        "render_seconds": Date().timeIntervalSince(started),
        "beats": beats,
        "probe": probeResult,
    ]
    let data = try JSONSerialization.data(withJSONObject: result, options: [.prettyPrinted, .sortedKeys])
    try data.write(to: URL(fileURLWithPath: plan.result))
    print("wrote \(plan.output) (\(state.frame) frames, audio \(String(format: "%.3f", totalSeconds)) s)")
}

// MARK: - Frame command

func renderFrame(_ planPath: String, _ seconds: Double, _ output: String) async throws {
    let plan = try loadPlan(planPath)
    let durations = try await audioDurations(plan).map { CMTimeGetSeconds($0.range.duration) }
    let renderer = Renderer(plan: plan, durations: durations)
    let context = makeContext(plan.width, plan.height)
    try renderer.draw(context, time: seconds)
    try writePNG(context.makeImage()!, output)
}

// MARK: - Probe command

func fourCC(_ code: FourCharCode) -> String {
    let bytes = [24, 16, 8, 0].map { UInt8((code >> UInt32($0)) & 0xFF) }
    return String(bytes: bytes, encoding: .ascii) ?? String(code)
}

func probe(_ path: String) async throws -> [String: Any] {
    let asset = AVURLAsset(url: URL(fileURLWithPath: path))
    let duration = try await asset.load(.duration)
    var streams: [[String: Any]] = []
    for track in try await asset.load(.tracks) {
        let range = try await track.load(.timeRange)
        let descriptions = try await track.load(.formatDescriptions)
        var stream: [String: Any] = [
            "track_id": Int(track.trackID),
            "media_type": track.mediaType.rawValue,
            "duration_seconds": CMTimeGetSeconds(range.duration),
            "start_seconds": CMTimeGetSeconds(range.start),
            "estimated_data_rate": Double(try await track.load(.estimatedDataRate)),
        ]
        if let description = descriptions.first {
            stream["codec"] = fourCC(CMFormatDescriptionGetMediaSubType(description))
            if track.mediaType == .video {
                let size = try await track.load(.naturalSize)
                stream["width"] = Int(size.width)
                stream["height"] = Int(size.height)
                stream["nominal_frame_rate"] = Double(try await track.load(.nominalFrameRate))
                if let atoms = CMFormatDescriptionGetExtension(
                    description, extensionKey: kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms)
                    as? [String: Any], let avcC = atoms["avcC"] as? Data, avcC.count > 3
                {
                    let profiles: [UInt8: String] = [66: "Baseline", 77: "Main", 100: "High"]
                    stream["h264_profile"] = profiles[avcC[1]] ?? String(avcC[1])
                    stream["h264_level"] = Double(avcC[3]) / 10
                }
            } else if track.mediaType == .audio,
                      let basic = CMAudioFormatDescriptionGetStreamBasicDescription(description)?.pointee
            {
                stream["sample_rate"] = basic.mSampleRate
                stream["channels"] = Int(basic.mChannelsPerFrame)
            }
        }
        streams.append(stream)
    }
    let attributes = try FileManager.default.attributesOfItem(atPath: path)
    return [
        "duration_seconds": CMTimeGetSeconds(duration),
        "bytes": (attributes[.size] as? NSNumber)?.intValue ?? 0,
        "streams": streams,
    ]
}

// MARK: - Stills command

func stills(_ path: String, _ folder: String, _ times: [Double]) async throws {
    let asset = AVURLAsset(url: URL(fileURLWithPath: path))
    let generator = AVAssetImageGenerator(asset: asset)
    generator.requestedTimeToleranceBefore = .zero
    generator.requestedTimeToleranceAfter = .zero
    try FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: true)
    let stem = URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent
    for time in times {
        let (image, actual) = try await generator.image(at: CMTime(seconds: time, preferredTimescale: 600))
        let name = String(format: "%@-%07.2fs.png", stem, CMTimeGetSeconds(actual))
        let target = (folder as NSString).appendingPathComponent(name)
        try writePNG(image, target)
        print(target)
    }
}

// MARK: - Main

let arguments = CommandLine.arguments
do {
    guard arguments.count >= 3 else { throw Failure("usage: assemble render|frame|probe|stills ...") }
    switch arguments[1] {
    case "render":
        try await render(arguments[2])
    case "frame":
        guard arguments.count == 5, let seconds = Double(arguments[3]) else { throw Failure("usage: frame <plan> <seconds> <png>") }
        try await renderFrame(arguments[2], seconds, arguments[4])
    case "probe":
        let data = try JSONSerialization.data(withJSONObject: try await probe(arguments[2]), options: [.prettyPrinted, .sortedKeys])
        print(String(data: data, encoding: .utf8)!)
    case "stills":
        guard arguments.count >= 5 else { throw Failure("usage: stills <mp4> <folder> <seconds>...") }
        try await stills(arguments[2], arguments[3], arguments[4...].compactMap { Double($0) })
    default:
        throw Failure("unknown command \(arguments[1])")
    }
} catch {
    FileHandle.standardError.write("assemble: \(error)\n".data(using: .utf8)!)
    exit(2)
}
