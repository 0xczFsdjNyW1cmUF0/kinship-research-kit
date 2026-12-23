// Local text layer only. Never render, open a URL, launch an action or run OCR.
import Foundation
import PDFKit
import Darwin

let mib = 1024 * 1024
var cpu = rlimit(rlim_cur: 20, rlim_max: 20)
guard setrlimit(RLIMIT_CPU, &cpu) == 0 else { exit(2) }
// Darwin may reject RLIMIT_DATA. Stop on observed peak resident memory instead.
let monitor = DispatchSource.makeTimerSource(queue: .global(qos: .userInitiated))
monitor.schedule(deadline: .now(), repeating: .milliseconds(50))
monitor.setEventHandler {
    var usage = rusage()
    guard getrusage(RUSAGE_SELF, &usage) == 0, usage.ru_maxrss < 768 * mib else { exit(2) }
}
monitor.resume()
guard CommandLine.arguments.count == 2, let start = Int(CommandLine.arguments[1]), start >= 0
else { exit(2) }
let input = FileHandle.standardInput.readDataToEndOfFile()
guard input.count <= 128 * mib, let document = PDFDocument(data: input),
      !document.isEncrypted, document.allowsCopying, start < document.pageCount
else { exit(2) }

// Preserve page numbers even when a page has no layer or cannot fit by itself.
struct Block: Encodable {
    let total: Int
    let start: Int
    var pages: [String?] = []
}
var block = Block(total: document.pageCount, start: start)
var remaining = 2 * mib
for index in start..<min(document.pageCount, start + 512) {
    let text = autoreleasepool { document.page(at: index)?.string }
    let size = text?.utf8.count ?? 0
    if size > 2 * mib {
        block.pages.append(nil)
    } else if size > remaining {
        break
    } else {
        remaining -= size
        block.pages.append(text ?? "")
    }
}
guard let output = try? JSONEncoder().encode(block), output.count <= 4 * mib else { exit(2) }
FileHandle.standardOutput.write(output)
