// Compare approved images locally. No OCR, filesystem paths, rendering or network.
import Foundation
import CoreGraphics
import ImageIO

struct Region {
    let x, y, w, h: Int
}

struct Plane {
    let width, height, nativeWidth, nativeHeight: Int
    let integral: [Int]
    var whole: Region { Region(x: 0, y: 0, w: width, h: height) }

    init(_ data: Data) {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              CGImageSourceGetCount(source) == 1,
              let type = CGImageSourceGetType(source) as String?,
              ["public.jpeg", "public.png"].contains(type),
              let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString:Any],
              let w = props[kCGImagePropertyPixelWidth] as? Int,
              let h = props[kCGImagePropertyPixelHeight] as? Int,
              (32...65536).contains(w), (32...65536).contains(h), w * h <= 96000000
        else { exit(2) }
        let orientation = props[kCGImagePropertyOrientation] as? Int ?? 1
        nativeWidth = orientation >= 5 ? h : w
        nativeHeight = orientation >= 5 ? w : h
        let opts: [CFString:Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                    kCGImageSourceCreateThumbnailWithTransform: true,
                                    kCGImageSourceThumbnailMaxPixelSize: 800]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, opts as CFDictionary),
              max(image.width,image.height) <= 800, min(image.width,image.height) >= 24,
              let context = CGContext(data: nil, width: image.width, height: image.height,
                    bitsPerComponent: 8, bytesPerRow: image.width, space: CGColorSpaceCreateDeviceGray(),
                    bitmapInfo: CGImageAlphaInfo.none.rawValue)
        else { exit(2) }
        width = image.width
        height = image.height
        let rect = CGRect(x: 0, y: 0, width: width, height: height)
        context.setFillColor(gray: 1.0, alpha: 1.0)
        context.fill(rect)
        context.draw(image, in: rect)
        guard let bytes = context.data?.assumingMemoryBound(to: UInt8.self) else { exit(2) }
        var values = [Int](repeating: 0, count: (width+1)*(height+1))
        for y in 0..<height {
            var sum = 0
            for x in 0..<width {
                sum += Int(bytes[y*width + x])
                values[(y+1)*(width+1)+x+1] = sum + values[y*(width+1)+x+1]
            }
        }
        withExtendedLifetime(context) {}
        integral = values
    }

    @inline(__always)
    func mean(_ x: Int, _ y: Int, _ right: Int, _ bottom: Int) -> Double {
        let a = y*(width+1), b = bottom*(width+1)
        return Double(integral[b+right] - integral[a+right] - integral[b+x] + integral[a+x])
            / Double((right-x)*(bottom-y))
    }
}

// Normalized cross-correlation of box-filtered cells. Flat regions are uninformative.
struct Template {
    let n: Int
    let weights: [Double]
    init(_ plane: Plane, _ n: Int) {
        self.n = n
        var pixels = [Double]()
        for y in 0..<n {
            for x in 0..<n {
                pixels.append(plane.mean(x*plane.width/n, y*plane.height/n,
                                         (x+1)*plane.width/n, (y+1)*plane.height/n))
            }
        }
        let average = pixels.reduce(0,+) / Double(n*n)
        let centered = pixels.map { $0 - average }
        let length = sqrt(centered.reduce(0) { $0 + $1*$1 })
        weights = length < Double(n)*2.5 ? [] : centered.map { $0/length }
    }

    func score(_ p: Plane, _ r: Region) -> Double {
        if weights.isEmpty || min(r.w,r.h) < n { return 0 }
        var sum = 0.0, squares = 0.0, dot = 0.0
        for y in 0..<n {
            let top = r.y + y*r.h/n, bottom = r.y + (y+1)*r.h/n
            for x in 0..<n {
                let v = p.mean(r.x+x*r.w/n, top, r.x+(x+1)*r.w/n, bottom)
                sum += v
                squares += v*v
                dot += weights[y*n+x]*v
            }
        }
        let variance = squares - sum*sum/Double(n*n)
        if variance < 6.25*Double(n*n) { return 0 }
        return max(0, min(1,dot / sqrt(variance)))
    }
}

func search(_ small: Plane, _ large: Plane) -> (Double, Region) {
    let coarse = Template(small, 9)
    let fine = Template(small, 22)
    if coarse.weights.isEmpty || fine.weights.isEmpty { return (0,large.whole) }
    let ratio = Double(small.nativeWidth) / Double(small.nativeHeight)
    let widest = min(Double(large.width), Double(large.height)*ratio)
    let original = Double(small.nativeWidth)*Double(large.width)/Double(large.nativeWidth)
    var widths = Set<Int>([Int(original.rounded())])
    var w = widest
    while w >= widest*0.095 {
        widths.insert(Int(w.rounded()))
        w *= 0.91
    }
    var candidates = [(Double,Region)]()
    for width in widths.sorted(by: >) {
        let height = Int((Double(width)/ratio).rounded())
        if width > large.width || height > large.height || min(width,height) < 22 { continue }
        var best = (0.0,large.whole)
        let dx = max(1,width/26), dy = max(1,height/26)
        for j in stride(from: 0, to: large.height-height+dy, by: dy) {
            for i in stride(from: 0, to: large.width-width+dx, by: dx) {
                let box = Region(x: min(i,large.width-width), y: min(j,large.height-height), w: width,h:height)
                let value = coarse.score(large,box)
                if value > best.0 { best = (value,box) }
            }
        }
        if best.0 > 0.48 { candidates.append(best) }
    }
    var result = (0.0,large.whole)
    for (_, box) in candidates.sorted(by: { $0.0 > $1.0 }).prefix(8) {
        var current = box
        var best = fine.score(large,box)
        for step in [0.026,0.013,0.0065,0.003] {
            let last = current
            let dx = max(1,Int((Double(last.w)*step).rounded()))
            let dy = max(1,Int((Double(last.h)*step).rounded()))
            for dw in -1...1 {
                let w = last.w + dw*dx, h = Int((Double(w)/ratio).rounded())
                if w > large.width || h > large.height || min(w,h)<22 { continue }
                for j in -2...2 {
                    for i in -2...2 {
                        let x = min(large.width-w, max(0, last.x + i*dx))
                        let y = min(large.height-h, max(0, last.y + j*dy))
                        let region = Region(x:x, y:y, w:w, h:h)
                        let value = fine.score(large,region)
                        if value > best { current = region; best = value }
                    }
                }
            }
        }
        if best > result.0 { result = (best,current) }
    }
    return result
}

func compare(_ a: Plane, _ b: Plane) -> [String:Any] {
    let full = Template(a,24).score(b,b.whole)
    let ratio = Double(a.nativeWidth*b.nativeHeight)/Double(a.nativeHeight*b.nativeWidth)
    let similar = full >= 0.90 && abs(log(ratio)) <= 0.08
    var report: [String:Any] = ["full_score":full, "relation":similar ? "same_layout" : "no_strong_match",
        "first_size":[a.nativeWidth,a.nativeHeight], "second_size":[b.nativeWidth,b.nativeHeight]]
    if !similar {
        let left = search(a,b)
        let right = search(b,a)
        let first = left.0 > right.0
        let (score,box) = first ? left : right
        let source = first ? b : a
        report["region_score"] = score
        if score >= 0.84 {
            report["relation"] = "fragment_or_screenshot"
            report["contains_region"] = first ? "second" : "first"
            report["region"] = [Double(box.x)/Double(source.width), Double(box.y)/Double(source.height),
                                Double(box.w)/Double(source.width), Double(box.h)/Double(source.height)]
        }
    }
    return report
}

let input = FileHandle.standardInput.readDataToEndOfFile()
var offset = 0
func nextImage() -> Plane {
    guard offset+4 <= input.count else { exit(2) }
    var n = 0
    for _ in 0..<4 { n = n*256 + Int(input[offset]); offset += 1 }
    guard n > 0, offset+n <= input.count else { exit(2) }
    defer { offset += n }
    return Plane(input.subdata(in: offset..<(offset+n)))
}
var results = [[String:Any]]()
while offset < input.count {
    autoreleasepool {
        let a = nextImage(), b = nextImage()
        results.append(compare(a,b))
    }
}
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: results, options: [.sortedKeys]))
