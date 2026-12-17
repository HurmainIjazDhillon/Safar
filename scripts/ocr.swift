// Prints the text lines macOS can read in an image or PDF (first 3 pages). Usage: ocr <file>
// Built once by passports.py with swiftc; uses Apple's on-device Vision text recognition, nothing leaves the computer.
import AppKit
import PDFKit
import Vision

func images(_ url: URL) -> [CGImage] {
    if url.pathExtension.lowercased() == "pdf", let doc = PDFDocument(url: url) {
        return (0..<min(doc.pageCount, 3)).compactMap { i in
            guard let page = doc.page(at: i) else { return nil }
            let box = page.bounds(for: .mediaBox)
            let scale: CGFloat = 2.5  // PDF points to pixels, enough for the small passport code lines
            let size = NSSize(width: box.width * scale, height: box.height * scale)
            return page.thumbnail(of: size, for: .mediaBox).cgImage(forProposedRect: nil, context: nil, hints: nil)
        }
    }
    guard let img = NSImage(contentsOf: url), let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return [] }
    return [cg]
}

let url = URL(fileURLWithPath: CommandLine.arguments[1])
let pages = images(url)
if pages.isEmpty { FileHandle.standardError.write("unreadable file\n".data(using: .utf8)!); exit(2) }
for cg in pages {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false  // the passport code is not words; correction would "fix" it wrongly
    try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
    for obs in request.results ?? [] {
        if let text = obs.topCandidates(1).first?.string { print(text) }
    }
}
