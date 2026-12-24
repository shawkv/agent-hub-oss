import Vision
import AppKit

// ocr.swift — macOS Vision OCR
//
// 用法:
//   ocr <image>            输出纯文本（每行一段，向后兼容）
//   ocr <image> --json     输出 JSON 行：{"text","x","y","w","h","conf"}（归一化、左上原点）
//
// 为什么需要 --json
//   检测器需要按"区域"屏蔽噪声：地图瓦片上的第三方地名、状态栏电量/时间、
//   调试浮层里的请求日志。只有文本没有坐标时只能靠关键词猜，误报高。
//
// 归一化约定
//   Vision 的 boundingBox 原点在左下；这里转成左上原点、0~1 归一化，便于跨分辨率使用。

let args = CommandLine.arguments
guard args.count >= 2 else {
    FileHandle.standardError.write("用法: ocr <image> [--json]\n".data(using: .utf8)!)
    exit(2)
}
let path = args[1]
let asJSON = args.contains("--json")

guard let img = NSImage(contentsOfFile: path),
      let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    exit(1)
}

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
// 语言：德顿语(tet)无对应识别语言，退 en-US；印尼语走 id-ID
let envLangs = ProcessInfo.processInfo.environment["OCR_LANGS"]?
    .split(separator: ",").map { String($0) } ?? []
request.recognitionLanguages = envLangs.isEmpty ? ["zh-Hans", "en-US"] : envLangs
request.usesLanguageCorrection = false
let handler = VNImageRequestHandler(cgImage: cg, options: [:])
try handler.perform([request])

let obs = (request.results ?? []).sorted {
    let dy = $0.boundingBox.midY - $1.boundingBox.midY
    if abs(dy) > 0.015 { return dy > 0 }
    return $0.boundingBox.minX < $1.boundingBox.minX
}

func jsonEscape(_ s: String) -> String {
    var out = ""
    for ch in s.unicodeScalars {
        switch ch {
        case "\"": out += "\\\""
        case "\\": out += "\\\\"
        case "\n": out += "\\n"
        case "\t": out += "\\t"
        default:
            if ch.value < 0x20 { out += String(format: "\\u%04x", ch.value) } else { out.unicodeScalars.append(ch) }
        }
    }
    return out
}

for o in obs {
    guard let c = o.topCandidates(1).first else { continue }
    let bb = o.boundingBox
    // 左下原点 → 左上原点
    let x = bb.minX
    let y = 1.0 - (bb.minY + bb.height)
    let w = bb.width
    let h = bb.height
    if asJSON {
        let line = String(format: "{\"text\":\"%@\",\"x\":%.4f,\"y\":%.4f,\"w\":%.4f,\"h\":%.4f,\"conf\":%.3f}",
                          jsonEscape(c.string), x, y, w, h, c.confidence)
        print(line)
    } else {
        print(c.string)
    }
}
