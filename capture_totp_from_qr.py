import argparse
from pathlib import Path
import time

import cv2
import pyotp
from dotenv import set_key


def decode_totp_from_qr(image_path):
    image = cv2.imread(str(image_path))

    if image is None:
        raise RuntimeError(
            "The QR image could not be opened. "
            "Check the file path and image format."
        )

    detector = cv2.QRCodeDetector()
    decoded_uri, points, _ = detector.detectAndDecode(image)

    if not decoded_uri:
        raise RuntimeError(
            "No readable QR code was found in the image."
        )

    if not decoded_uri.startswith("otpauth://totp/"):
        raise RuntimeError(
            "The QR code is not a standard TOTP enrollment QR code."
        )

    try:
        totp = pyotp.parse_uri(decoded_uri)
    except ValueError as error:
        raise RuntimeError(
            "The QR code contains an invalid TOTP configuration."
        ) from error

    if totp.digits != 6:
        raise RuntimeError(
            f"Unexpected TOTP digit count: {totp.digits}. "
            "Neptun login expects a six-digit code."
        )

    return totp


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Extract a TOTP credential from a local QR image "
            "and store its secret in an environment file."
        )
    )

    parser.add_argument(
        "image_path",
        type=Path,
        help="Path to the locally saved QR-code image.",
    )

    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help=(
            "Environment file to update. "
            "Defaults to .env."
        ),
    )

    args = parser.parse_args()

    totp = decode_totp_from_qr(args.image_path)

    set_key(
        str(args.env_file),
        "NEPTUN_TOTP_SECRET",
        totp.secret,
        quote_mode="never",
    )

    current_time = int(time.time())
    current_code = totp.at(current_time)
    seconds_remaining = (
        totp.interval
        - (current_time % totp.interval)
    )

    print("QR code decoded and validated successfully.")
    print(
        "TOTP secret stored in:",
        args.env_file.resolve(),
    )
    print("Digits:", totp.digits)
    print("Period:", totp.interval, "seconds")
    print()
    print(
        "Current verification code:",
        current_code,
    )
    print(
        "Seconds remaining for this code:",
        seconds_remaining,
    )
    print()
    print(
        "Do not share the QR image, URI, "
        "secret, or verification code."
    )


if __name__ == "__main__":
    main()