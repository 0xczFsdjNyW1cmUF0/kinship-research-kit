// Local single-frame Vision adapter. Data only, no source URL or automatic correction.
import Foundation
import Vision
import ImageIO
import UniformTypeIdentifiers
let data = FileHandle.standardInput.readDataToEndOfFile()
guard let source = CGImageSourceCreateWithData(data as CFData, nil),
      CGImageSourceGetCount(source) == 1,
      let kind = CGImageSourceGetType(source) as String?,
      [UTType.jpeg.identifier, UTType.png.identifier].contains(kind)
else { exit(2) }
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["ru-RU", "en-US"]
request.usesLanguageCorrection = false
do {
    let languages = try request.supportedRecognitionLanguages()
    guard request.recognitionLanguages.allSatisfy(languages.contains) else {
        FileHandle.standardError.write(Data("Missing installed OCR language\n".utf8))
        exit(3)
    }
    let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString:Any]
    let orientation = CGImagePropertyOrientation(rawValue: props?[kCGImagePropertyOrientation] as? UInt32 ?? 1) ?? .up
    try VNImageRequestHandler(data: data, orientation: orientation).perform([request])
    var lines = [[String:Any]]()
    for box in request.results ?? [] {
        guard let hit = box.topCandidates(1).first else { exit(4) }
        let b = box.boundingBox
        lines.append(["text": hit.string, "confidence": hit.confidence,
                      "box": [b.minX, b.minY, b.width, b.height]])
    }
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject:
        ["revision": request.revision, "lines": lines], options: [.sortedKeys]))
} catch { FileHandle.standardError.write(Data("\(error)\n".utf8)); exit(1) }
