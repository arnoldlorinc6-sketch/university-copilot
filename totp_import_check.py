"""Offline synthetic checks for the optional TOTP QR importer."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import cv2
import numpy as np
import pyotp
import qrcode

from totp import (decode_totp_from_image, decode_totp_from_crop, generate_totp_preview,
                  validate_totp_config, TotpImportStatus, TotpValidationError)


SECRET = 'JBSWY3DPEHPK3PXP'
ACCOUNT = 'synthetic.student@example.test'


def enrollment(secret=SECRET, digits=6):
    return pyotp.TOTP(secret, digits=digits).provisioning_uri(ACCOUNT, issuer_name='Synthetic University')


def qr_image(payload, box_size=9):
    code = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_H,
                         box_size=box_size, border=4)
    code.add_data(payload)
    code.make(fit=True)
    rgb = np.array(code.make_image(fill_color='black', back_color='white').convert('RGB'))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def perspective_photo(image):
    height, width = image.shape[:2]
    source = np.float32(((0, 0), (width - 1, 0), (width - 1, height - 1), (0, height - 1)))
    destination = np.float32(((150, 95), (690, 145), (640, 650), (105, 590)))
    matrix = cv2.getPerspectiveTransform(source, destination)
    return cv2.warpPerspective(image, matrix, (820, 720), flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_CONSTANT, borderValue=(242, 242, 242))


class TotpImporterChecks(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, image, quality=95):
        path = self.root / name
        options = [cv2.IMWRITE_JPEG_QUALITY, quality] if path.suffix.lower() in ('.jpg', '.jpeg') else []
        self.assertTrue(cv2.imwrite(str(path), image, options))
        return path

    def test_clean_png_and_jpeg_decode(self):
        image = qr_image(enrollment())
        for name in ('clean.png', 'clean.jpg'):
            with self.subTest(name=name):
                result = decode_totp_from_image(self.write(name, image))
                self.assertTrue(result.success, result)
                self.assertEqual((result.config.issuer, result.config.account, result.config.digits,
                                  result.config.period, result.config.algorithm),
                                 ('Synthetic University', ACCOUNT, 6, 30, 'SHA1'))

    def test_non_totp_qr_is_rejected(self):
        result = decode_totp_from_image(qr_image('https://example.test/not-a-credential'))
        self.assertEqual(result.status, TotpImportStatus.NOT_TOTP)
        self.assertIsNone(result.config)
        self.assertFalse(result.manual_crop_recommended)

    def test_malformed_totp_is_rejected(self):
        result = decode_totp_from_image(qr_image('otpauth://totp/Test?secret=NOT*BASE32'))
        self.assertEqual(result.status, TotpImportStatus.INVALID_CONFIG)
        self.assertIsNone(result.config)

    def test_six_digits_accepted_and_other_count_unsupported(self):
        self.assertEqual(validate_totp_config(enrollment()).digits, 6)
        with self.assertRaises(TotpValidationError) as caught:
            validate_totp_config(enrollment(digits=8))
        self.assertEqual(caught.exception.code, TotpImportStatus.UNSUPPORTED_CONFIG)
        with self.assertRaises(TotpValidationError) as algorithm:
            validate_totp_config(enrollment() + '&algorithm=MD5')
        self.assertEqual(algorithm.exception.code, TotpImportStatus.UNSUPPORTED_CONFIG)

    def test_zxing_secondary_decoder(self):
        with patch('totp.decode._opencv', return_value=((), ())):
            result = decode_totp_from_image(qr_image(enrollment()))
        self.assertTrue(result.success, result)
        self.assertEqual(result.strategy, 'zxing/direct')

    def test_preview_matches_pyotp_and_repr_hides_code(self):
        config = validate_totp_config(enrollment())
        timestamp = 1_700_000_000
        preview = generate_totp_preview(config, timestamp)
        expected = pyotp.TOTP(SECRET).at(timestamp)
        self.assertEqual(preview.code, expected)
        self.assertEqual(preview.seconds_remaining, 10)
        self.assertEqual(preview.rolls_over_at, datetime.fromtimestamp(timestamp + 10, timezone.utc))
        self.assertNotIn(expected, repr(preview))
        self.assertNotIn(SECRET, repr(config))

    def test_crop_based_decode(self):
        qr = qr_image(enrollment(), box_size=7)
        canvas = np.full((900, 1400, 3), 238, np.uint8)
        y, x = 245, 710
        canvas[y:y + qr.shape[0], x:x + qr.shape[1]] = qr
        result = decode_totp_from_crop(canvas, (x - 15, y - 15, qr.shape[1] + 30, qr.shape[0] + 30))
        self.assertTrue(result.success, result)
        self.assertTrue(result.strategy.startswith('crop/'))

    def test_rotated_and_perspective_photo_decode(self):
        qr = qr_image(enrollment(), box_size=10)
        rotated = cv2.rotate(qr, cv2.ROTATE_90_CLOCKWISE)
        self.assertTrue(decode_totp_from_image(rotated).success)
        result = decode_totp_from_image(perspective_photo(qr))
        self.assertTrue(result.success, result)

    def test_explicit_perspective_retry_reports_strategy(self):
        points = np.float32([[[15, 20], [180, 10], [190, 185], [10, 195]]])
        calls = iter((((), (points,)), ((enrollment(),), ())))
        with patch('totp.decode._opencv', side_effect=lambda image: next(calls)), \
             patch('totp.decode._zxing', return_value=()):
            result = decode_totp_from_image(np.full((210, 210, 3), 255, np.uint8))
        self.assertTrue(result.success, result)
        self.assertTrue(result.perspective_corrected)
        self.assertTrue(result.strategy.startswith('perspective/'))

    def test_moderately_degraded_photo_like_jpeg_decode(self):
        photo = perspective_photo(qr_image(enrollment(), box_size=11)).astype(np.float32)
        gradient = np.linspace(.72, 1.12, photo.shape[1], dtype=np.float32)[None, :, None]
        photo = np.clip(photo * gradient, 0, 255).astype(np.uint8)
        photo = cv2.GaussianBlur(photo, (3, 3), .65)
        for x in range(0, photo.shape[1], 7):
            photo[:, x:x + 1] = np.clip(photo[:, x:x + 1].astype(np.int16) + 7, 0, 255)
        result = decode_totp_from_image(self.write('photo.jpg', photo, quality=82))
        self.assertTrue(result.success, result)

    def test_failures_are_structured_and_safe(self):
        missing = self.root / ('missing-' + SECRET + '.png')
        result = decode_totp_from_image(missing)
        self.assertEqual(result.status, TotpImportStatus.INPUT_FAILURE)
        self.assertNotIn(SECRET, repr(result))
        self.assertNotIn(str(missing), repr(result))
        blank = decode_totp_from_image(np.full((300, 400, 3), 255, np.uint8))
        self.assertEqual(blank.status, TotpImportStatus.NO_QR_DETECTED)
        self.assertTrue(blank.manual_crop_recommended)

    def test_detected_but_undecodable_is_distinct(self):
        points = np.float32([[[10, 10], [100, 10], [100, 100], [10, 100]]])
        with patch('totp.decode._opencv', return_value=((), (points,))), \
             patch('totp.decode._zxing', return_value=()):
            result = decode_totp_from_image(np.full((150, 150, 3), 255, np.uint8))
        self.assertEqual(result.status, TotpImportStatus.QR_UNDECODABLE)
        self.assertTrue(result.qr_detected)
        self.assertTrue(result.manual_crop_recommended)

    def test_result_and_safe_cli_do_not_leak_seed_uri_or_code(self):
        uri = enrollment()
        image_path = self.write('safe-cli.png', qr_image(uri))
        result = decode_totp_from_image(image_path)
        code = generate_totp_preview(result.config, 1_700_000_000).code
        combined = repr(result) + repr(result.config) + repr(generate_totp_preview(result.config, 1_700_000_000))
        self.assertNotIn(SECRET, combined)
        self.assertNotIn(uri, combined)
        self.assertNotIn(code, combined)
        from capture_totp_from_qr import main
        output = StringIO()
        with patch('sys.argv', ['capture_totp_from_qr.py', str(image_path)]), redirect_stdout(output):
            self.assertEqual(main(), 0)
        text = output.getvalue()
        self.assertNotIn(SECRET, text)
        self.assertNotIn(uri, text)
        self.assertNotIn(code, text)


if __name__ == '__main__':
    unittest.main()
