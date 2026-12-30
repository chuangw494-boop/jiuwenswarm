# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Offline Vision helper. Accept a bounded local image via stdin, never a path or URL."""

from __future__ import annotations

import re
import struct
import sys


def _heif_thumbnail(raw: bytes) -> bytes:
    """Decode a bounded HEIF thumbnail through ImageIO without forwarding original metadata."""
    import Quartz
    from Foundation import NSData, NSMutableData

    data = NSData.dataWithBytes_length_(raw, len(raw))
    source = Quartz.CGImageSourceCreateWithData(data, None)
    if not source:
        raise ValueError("invalid HEIF")
    properties = Quartz.CGImageSourceCopyPropertiesAtIndex(source, 0, None)
    width = properties.get(Quartz.kCGImagePropertyPixelWidth, 0)
    height = properties.get(Quartz.kCGImagePropertyPixelHeight, 0)
    if not 0 < width * height <= 48_000_000:
        raise ValueError("oversized HEIF")
    options = {
        Quartz.kCGImageSourceCreateThumbnailFromImageAlways: True,
        Quartz.kCGImageSourceCreateThumbnailWithTransform: True,
        Quartz.kCGImageSourceThumbnailMaxPixelSize: 2400,
    }
    image = Quartz.CGImageSourceCreateThumbnailAtIndex(source, 0, options)
    buffer = NSMutableData.data()
    target = Quartz.CGImageDestinationCreateWithData(buffer, "public.png", 1, None)
    if not image or not target:
        raise ValueError("unreadable HEIF")
    Quartz.CGImageDestinationAddImage(target, image, None)
    if not Quartz.CGImageDestinationFinalize(target):
        raise ValueError("unreadable HEIF")
    return bytes(buffer)


def _read(image: bytes, collect):
    """Keep observations and recognized text inside the local autorelease pool."""
    import objc
    from Foundation import NSArray, NSData, NSDictionary, NSBundle

    with objc.autorelease_pool():
        framework = NSBundle.bundleWithPath_("/System/Library/Frameworks/Vision.framework")
        if not framework or not framework.load():
            raise ImportError("Vision")
        request = objc.lookUpClass("VNRecognizeTextRequest").alloc().init()
        request.setRecognitionLevel_(0)
        request.setRecognitionLanguages_(["zh-Hans", "en-US"])
        data = NSData.dataWithBytes_length_(image, len(image))
        handler = objc.lookUpClass("VNImageRequestHandler").alloc().initWithData_options_(data, NSDictionary.dictionary())
        if not handler.performRequests_error_(NSArray.arrayWithObject_(request), objc.NULL):
            raise ValueError("recognition failed")
        return collect([c[0] for match in request.results() if (c := match.topCandidates_(1))])


def recognize(png: bytes) -> str:
    """Recognize Chinese and English text with the system Vision framework."""
    return _read(png, lambda lines: "\n".join(str(line.string()) for line in lines))


def label_centers(jpeg: bytes, label: str) -> list[tuple[float, float]]:
    """Return only candidate screen fractions. Never use OCR alone to authorize a click."""
    import objc

    if not 2 <= len(label) <= 64 or not 0 < len(jpeg) <= 20 * 1024 * 1024:
        return []

    def collect(lines) -> list[tuple[float, float]]:
        # Vision merges neighboring buttons into one observation. Ask for only
        # the matched range, using NSString's UTF-16 offsets even after emoji.
        centers = []
        for line in lines:
            value = str(line.string())
            for match in re.finditer(re.escape(label), value, re.IGNORECASE):
                start = len(value[:match.start()].encode("utf-16-le")) // 2
                size = len(match[0].encode("utf-16-le")) // 2
                rect = line.boundingBoxForRange_error_((start, size), objc.NULL)
                if rect is None or len(centers) >= 32:
                    return []
                (x, y), (width, height) = rect.boundingBox()
                point = x + width / 2, 1 - y - height / 2
                if width <= 0 or height <= 0 or not all(0 < n < 1 for n in point):
                    return []
                centers.append(point)
        return centers

    return _read(jpeg, collect)


def main() -> int:
    """Reject oversized or unexpected input before passing data to Vision."""
    limit = 20 * 1024 * 1024
    png = sys.stdin.buffer.read(limit + 1)
    if len(sys.argv) != 1 or not 24 <= len(png) <= limit:
        return 2
    if png[4:12] in {b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypheif"}:
        png = _heif_thumbnail(png)
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        return 2
    if not all(0 < dimension <= 2400 for dimension in struct.unpack_from(">II", png, 16)):
        return 2
    sys.stdout.buffer.write(recognize(png)[:200_001].encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
