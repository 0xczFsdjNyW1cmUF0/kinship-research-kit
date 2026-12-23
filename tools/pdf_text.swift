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
let input = FileHandle.standardInput.readDataToEndOfFile()
guard input.count <= 32 * mib, let document = PDFDocument(data: input),
      !document.isEncrypted, document.allowsCopying, (1...512).contains(document.pageCount)
else { exit(2) }

var pages = [String]()
var remaining = 2 * mib
for index in 0..<document.pageCount {
    autoreleasepool {
        guard let page = document.page(at: index) else { exit(2) }
        let text = page.string ?? ""
        remaining -= text.utf8.count
        guard remaining >= 0 else { exit(2) }
        pages.append(text)
    }
}
guard let output = try? JSONEncoder().encode(pages), output.count <= 4 * mib else { exit(2) }
FileHandle.standardOutput.write(output)
