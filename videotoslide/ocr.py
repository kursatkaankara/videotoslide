"""Text recognition with the Vision framework that comes with macOS."""

from __future__ import annotations

import sys
from dataclasses import dataclass

LANGUAGES = ("tr-TR", "en-US")


@dataclass(frozen=True)
class Line:
    text: str
    x: float  # all in shares of the picture, origin at the bottom left
    y: float
    width: float
    height: float


def available() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        import Vision  # noqa: F401
    except ImportError:
        return False
    return True


def recognize(jpeg: bytes) -> list[Line]:
    import objc
    import Vision
    from Foundation import NSData

    with objc.autorelease_pool():
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        supported, _ = request.supportedRecognitionLanguagesAndReturnError_(None)
        # Turkish needs macOS 15 or later; older systems read it with the Latin model.
        request.setRecognitionLanguages_([x for x in LANGUAGES if x in (supported or ())] or ["en-US"])
        request.setAutomaticallyDetectsLanguage_(True)
        data = NSData.dataWithBytes_length_(jpeg, len(jpeg))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
        done, error = handler.performRequests_error_([request], None)
        if not done:
            raise RuntimeError(str(error))
        lines = []
        for found in request.results() or ():
            best = found.topCandidates_(1)
            if best:
                box = found.boundingBox()
                lines.append(
                    Line(str(best[0].string()), box.origin.x, box.origin.y, box.size.width, box.size.height)
                )
        return lines
