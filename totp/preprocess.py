"""Bounded in-memory image loading and QR preprocessing candidates."""
from pathlib import Path
import cv2
import numpy as np


MAX_PIXELS = 80_000_000
MAX_UPSCALED_PIXELS = 30_000_000


class ImageInputError(ValueError):
    pass


def load_image(source):
    if isinstance(source, np.ndarray):
        image = source.copy()
    else:
        try:
            raw = np.fromfile(str(Path(source)), dtype=np.uint8)
            image = cv2.imdecode(raw, cv2.IMREAD_COLOR) if raw.size else None
        except (OSError, TypeError, ValueError):
            image = None
    if image is None or image.size == 0 or image.ndim not in (2, 3):
        raise ImageInputError('image_unreadable')
    if image.shape[0] < 8 or image.shape[1] < 8 or image.shape[0] * image.shape[1] > MAX_PIXELS:
        raise ImageInputError('image_dimensions_invalid')
    if image.ndim == 3 and image.shape[2] not in (3, 4):
        raise ImageInputError('image_channels_invalid')
    if image.ndim == 3 and image.shape[2] == 4:
        image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    if image.dtype != np.uint8:
        image = cv2.normalize(image, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    return image


def crop_image(image, crop_rect):
    try:
        x, y, width, height = (int(value) for value in crop_rect)
    except (TypeError, ValueError):
        raise ImageInputError('invalid_crop') from None
    if x < 0 or y < 0 or width < 8 or height < 8 or x + width > image.shape[1] or y + height > image.shape[0]:
        raise ImageInputError('invalid_crop')
    return image[y:y + height, x:x + width].copy()


def variants(image):
    """Yield a deterministic, bounded set; the unchanged image is always first."""
    yield 'direct', image
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    yield 'grayscale', gray
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    yield 'clahe', clahe
    blurred = cv2.GaussianBlur(clahe, (0, 0), 1.0)
    sharpened = cv2.addWeighted(clahe, 1.7, blurred, -0.7, 0)
    yield 'mild_sharpen', sharpened
    yield 'otsu', cv2.threshold(clahe, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    yield 'adaptive', cv2.adaptiveThreshold(clahe, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                            cv2.THRESH_BINARY, 31, 5)
    for scale in (2, 3):
        if gray.shape[0] * gray.shape[1] * scale * scale > MAX_UPSCALED_PIXELS:
            continue
        enlarged = cv2.resize(clahe, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        yield f'clahe_upscale_{scale}x', enlarged
    for angle, rotated in ((90, cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)),
                           (180, cv2.rotate(image, cv2.ROTATE_180)),
                           (270, cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE))):
        yield f'rotate_{angle}', rotated


def rectify(image, points):
    try:
        corners = np.asarray(points, dtype=np.float32).reshape(4, 2)
        sums, diffs = corners.sum(axis=1), np.diff(corners, axis=1).reshape(-1)
        ordered = np.array((corners[np.argmin(sums)], corners[np.argmin(diffs)],
                            corners[np.argmax(sums)], corners[np.argmax(diffs)]), dtype=np.float32)
        top_left, top_right, bottom_right, bottom_left = ordered
        side = int(max(np.linalg.norm(top_right - top_left), np.linalg.norm(bottom_right - bottom_left),
                       np.linalg.norm(bottom_left - top_left), np.linalg.norm(bottom_right - top_right)))
        if side < 24 or side > 10_000:
            return None
        destination = np.array(((0, 0), (side - 1, 0), (side - 1, side - 1), (0, side - 1)), dtype=np.float32)
        warped = cv2.warpPerspective(image, cv2.getPerspectiveTransform(ordered, destination), (side, side),
                                     flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        border = max(8, side // 18)
        return cv2.copyMakeBorder(warped, border, border, border, border, cv2.BORDER_CONSTANT, value=255)
    except (cv2.error, TypeError, ValueError):
        return None
