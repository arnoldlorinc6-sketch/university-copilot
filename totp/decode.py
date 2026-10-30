"""Robust bounded OpenCV/ZXing QR decoding with sanitized results."""
from itertools import islice
import cv2

from .models import TotpImportResult, TotpImportStatus, TotpValidationError
from .preprocess import ImageInputError, load_image, crop_image, variants, rectify
from .service import validate_totp_config


def _opencv(image):
    detector = cv2.QRCodeDetector()
    payloads, points = [], []
    try:
        value, corners, _ = detector.detectAndDecode(image)
        if corners is not None:
            points.append(corners)
        if value:
            payloads.append(value)
        if not value and hasattr(detector, 'detectAndDecodeMulti'):
            ok, values, corners, _ = detector.detectAndDecodeMulti(image)
            if corners is not None:
                points.extend(corners)
            if ok:
                payloads.extend(value for value in values if value)
    except (cv2.error, ValueError):
        pass
    return tuple(payloads), tuple(points)


def _zxing(image):
    try:
        import zxingcpp
        return tuple(result.text for result in zxingcpp.read_barcodes(
            image, formats=zxingcpp.BarcodeFormat.QRCode, try_rotate=True, try_downscale=True) if result.text)
    except (ImportError, RuntimeError, ValueError):
        return ()


def _success(payloads, strategy, detected, perspective):
    failures = []
    for payload in payloads:
        try:
            config = validate_totp_config(payload)
            return TotpImportResult(TotpImportStatus.SUCCESS, config, strategy, True, perspective, False,
                                    ('totp_validated',))
        except TotpValidationError as error:
            failures.append(error.code)
    return None, failures


def _decode(source, crop_rect=None):
    try:
        image = load_image(source)
        if crop_rect is not None:
            image = crop_image(image, crop_rect)
    except ImageInputError as error:
        return TotpImportResult(TotpImportStatus.INPUT_FAILURE, diagnostics=(str(error),))

    prefix = 'crop/' if crop_rect is not None else ''
    detected = perspective_used = False
    validation_failures = []
    rectified_attempts = 0
    candidate_count = 0
    for name, candidate in variants(image):
        candidate_count += 1
        payloads, point_sets = _opencv(candidate)
        detected = detected or bool(point_sets) or bool(payloads)
        if payloads:
            result = _success(payloads, prefix + 'opencv/' + name, detected, False)
            if isinstance(result, TotpImportResult):
                return result
            validation_failures.extend(result[1])
        fallback = _zxing(candidate)
        if fallback:
            detected = True
            result = _success(fallback, prefix + 'zxing/' + name, detected, False)
            if isinstance(result, TotpImportResult):
                return result
            validation_failures.extend(result[1])
        for points in point_sets[:2]:
            if rectified_attempts >= 4:
                break
            rectified = rectify(candidate, points)
            if rectified is None:
                continue
            rectified_attempts += 1
            perspective_used = True
            for rect_name, rect_candidate in islice(variants(rectified), 6):
                payloads, more_points = _opencv(rect_candidate)
                detected = detected or bool(more_points) or bool(payloads)
                if not payloads:
                    payloads = _zxing(rect_candidate)
                if payloads:
                    result = _success(payloads, prefix + 'perspective/' + rect_name, True, True)
                    if isinstance(result, TotpImportResult):
                        return result
                    validation_failures.extend(result[1])

    diagnostics = (f'candidates_tried:{candidate_count}', f'perspective_candidates:{rectified_attempts}')
    if TotpImportStatus.UNSUPPORTED_CONFIG in validation_failures:
        status = TotpImportStatus.UNSUPPORTED_CONFIG
    elif TotpImportStatus.INVALID_CONFIG in validation_failures:
        status = TotpImportStatus.INVALID_CONFIG
    elif TotpImportStatus.NOT_TOTP in validation_failures:
        status = TotpImportStatus.NOT_TOTP
    elif detected:
        status = TotpImportStatus.QR_UNDECODABLE
    else:
        status = TotpImportStatus.NO_QR_DETECTED
    crop_recommended = status in (TotpImportStatus.NO_QR_DETECTED, TotpImportStatus.QR_UNDECODABLE)
    return TotpImportResult(status, strategy='', qr_detected=detected,
                            perspective_corrected=perspective_used,
                            manual_crop_recommended=crop_recommended, diagnostics=diagnostics)


def decode_totp_from_image(path_or_image):
    return _decode(path_or_image)


def decode_totp_from_crop(path_or_image, crop_rect):
    return _decode(path_or_image, crop_rect)
