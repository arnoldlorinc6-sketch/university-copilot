"""Developer diagnostic for the safe reusable TOTP importer."""
import argparse
from pathlib import Path

from totp import decode_totp_from_image, decode_totp_from_crop, generate_totp_preview


def main():
    parser = argparse.ArgumentParser(description='Decode and validate a local TOTP enrollment QR image.')
    parser.add_argument('image_path', type=Path)
    parser.add_argument('--crop', type=int, nargs=4, metavar=('X', 'Y', 'WIDTH', 'HEIGHT'),
                        help='Retry only this rectangle of the original image.')
    parser.add_argument('--show-code', action='store_true',
                        help='Developer-only: print the sensitive current verification code.')
    args = parser.parse_args()

    result = (decode_totp_from_crop(args.image_path, args.crop) if args.crop
              else decode_totp_from_image(args.image_path))
    print('Status:', result.status.value)
    print('Strategy:', result.strategy or 'none')
    print('QR detected:', result.qr_detected)
    print('Perspective correction used:', result.perspective_corrected)
    print('Manual crop recommended:', result.manual_crop_recommended)
    if result.config:
        print('Issuer:', result.config.issuer or 'not provided')
        print('Account:', result.config.account or 'not provided')
        print('Digits:', result.config.digits)
        print('Period:', result.config.period)
        print('Algorithm:', result.config.algorithm)
        if args.show_code:
            preview = generate_totp_preview(result.config)
            print('SENSITIVE current verification code:', preview.code)
            print('Seconds remaining:', preview.seconds_remaining)
    return 0 if result.success else 2


if __name__ == '__main__':
    raise SystemExit(main())
