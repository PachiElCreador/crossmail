import AppKit
import Foundation

// Render the approved StudioMark at each AppKit icon size using the original palette.
func color(_ hex: Int) -> NSColor {
    NSColor(
        srgbRed: CGFloat(hex >> 16) / 255, green: CGFloat((hex >> 8) & 255) / 255,
        blue: CGFloat(hex & 255) / 255, alpha: 1)
}

func path(_ pairs: [(CGFloat, CGFloat)], _ fill: Int, _ width: CGFloat = 0) {
    let p = NSBezierPath()
    for (n, pair) in pairs.enumerated() {
        let point = NSPoint(x: pair.0, y: 96 - pair.1)
        if n == 0 { p.move(to: point) } else { p.line(to: point) }
    }
    color(fill).set()
    if width > 0 {
        p.lineWidth = width
        p.lineJoinStyle = .round
        p.stroke()
    } else {
        p.close()
        p.fill()
    }
}

let destination = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = size * scale
        let bitmap = NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
            samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
            bytesPerRow: 0, bitsPerPixel: 0)!
        let gc = NSGraphicsContext(bitmapImageRep: bitmap)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = gc
        let factor = CGFloat(pixels) / 110
        gc.cgContext.scaleBy(x: factor, y: factor)
        gc.cgContext.translateBy(x: 7, y: 7)
        let rect = NSRect(x: 3, y: 3, width: 90, height: 90)
        let base = NSBezierPath(roundedRect: rect, xRadius: 21, yRadius: 21)
        NSGraphicsContext.saveGraphicsState()
        let shadow = NSShadow()
        shadow.shadowBlurRadius = factor * 2.5
        shadow.shadowOffset = NSSize(width: 0, height: -factor * 1.65)
        shadow.shadowColor = NSColor.black.withAlphaComponent(0.31)
        shadow.set()
        color(0x5555d8).setFill()
        base.fill()
        NSGraphicsContext.restoreGraphicsState()
        NSGradient(colors: [color(0x939fff), color(0x666aff), color(0x494be5)])!.draw(in: base, angle: -65)
        NSColor.white.withAlphaComponent(0.22).setStroke()
        base.lineWidth = 0.6
        base.stroke()
        path([(20, 31), (31, 31), (76, 65), (64, 65), (20, 32)], 0xffffff)
        path([(20, 65), (64, 31), (76, 31), (32, 65)], 0xffffff)
        path([(20, 47), (20, 31), (36, 31)], 0xffffff, 6)
        path([(60, 31), (76, 31), (76, 47)], 0xffffff, 6)
        path([(20, 49), (20, 65), (36, 65)], 0xffffff, 6)
        path([(60, 65), (76, 65), (76, 49)], 0xffffff, 6)
        path([(41, 48), (64, 31), (76, 31), (47, 53)], 0x9ffff0)
        path([(60, 31), (76, 31), (76, 47)], 0x9ffff0, 6)
        NSGraphicsContext.restoreGraphicsState()
        let file = "icon_\(size)x\(size)" + (scale == 2 ? "@2x" : "") + ".png"
        try bitmap.representation(using: .png, properties: [:])!.write(
            to: destination.appendingPathComponent(file))
    }
}
