"""Phone photo decoding tests using generated, nonpersonal barcodes."""

from io import BytesIO
import unittest

from PIL import Image
import zxingcpp

from zkp.user_identaty_util import extract_identity_from_image


def barcode_image(format_, text):
    generated = zxingcpp.write_barcode_to_image(
        zxingcpp.create_barcode(text, format_), scale=3
    )
    height, width = generated.shape
    return Image.frombytes('L', (width, height), bytes(generated))


def photo_bytes(*barcodes):
    photo = Image.new('RGB', (1600, 1000), 'white')
    top = 80
    for barcode in barcodes:
        photo.paste(barcode, (120, top))
        top += barcode.height + 80
    buffer = BytesIO()
    photo.save(buffer, format='JPEG', quality=85)
    return buffer.getvalue()


class PhoneScannerTest(unittest.TestCase):
    def test_pdf417_is_used_even_when_a_licence_number_barcode_is_visible(self):
        number = barcode_image(zxingcpp.BarcodeFormat.Code128, 'D123456789')
        payload = (
            '@\nANSI 636012090002DL00410227DLDCAG1\n'
            'DCSDOE\nDACJANE\nDBB19900101\n'
        )
        licence = barcode_image(zxingcpp.BarcodeFormat.PDF417, payload)

        result = extract_identity_from_image(photo_bytes(number, licence))

        self.assertEqual(result['status'], 'supported')
        self.assertEqual(result['identity']['birth_date'], '1990-01-01')

    def test_only_a_number_barcode_does_not_verify_age(self):
        number = barcode_image(zxingcpp.BarcodeFormat.Code128, 'D123456789')

        result = extract_identity_from_image(photo_bytes(number))

        self.assertEqual(result['status'], 'wrong_barcode')

    def test_unfamiliar_pdf417_does_not_verify_age(self):
        other = barcode_image(zxingcpp.BarcodeFormat.PDF417, 'not an AAMVA licence')

        result = extract_identity_from_image(photo_bytes(other))

        self.assertEqual(result['status'], 'unsupported')

    def test_tilted_pdf417_can_be_straightened(self):
        payload = (
            '@\nANSI 636012090002DL00410227DLDCAG1\n'
            'DCSDOE\nDACJANE\nDBB19900101\n'
        )
        licence = barcode_image(zxingcpp.BarcodeFormat.PDF417, payload)
        for angle in (10, 15, 20, 25, 30):
            with self.subTest(angle=angle):
                tilted = licence.rotate(angle, expand=True, fillcolor='white')
                result = extract_identity_from_image(photo_bytes(tilted))
                self.assertEqual(result['status'], 'supported')


if __name__ == '__main__':
    unittest.main()
