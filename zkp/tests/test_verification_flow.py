"""Verification session behavior after a phone upload or interrupted page."""

from io import BytesIO
import unittest

import zxingcpp

from app import app, verification_sessions
from zkp.tests.test_phone_scanner import barcode_image, photo_bytes


class VerificationFlowTest(unittest.TestCase):
    def setUp(self):
        verification_sessions.clear()
        self.client = app.test_client()
        self.session_id = self.client.post('/api/verification/sessions').json['session_id']
        self.url = f'/api/verification/sessions/{self.session_id}'

    def upload(self, image):
        return self.client.post(
            f'{self.url}/document',
            data={'document': (BytesIO(image), 'demo.jpg', 'image/jpeg')},
            content_type='multipart/form-data',
        )

    def test_failure_is_available_after_page_reload_and_retry_succeeds(self):
        number = barcode_image(zxingcpp.BarcodeFormat.Code128, 'D123456789')
        response = self.upload(photo_bytes(number))
        self.assertEqual(response.status_code, 422)

        refreshed = self.client.get(self.url).json
        self.assertEqual(refreshed['status'], 'wrong_barcode')
        self.assertIn('Please try again', refreshed['error'])

        payload = (
            '@\nANSI 636012090002DL00410227DLDCAG1\n'
            'DCSDOE\nDACJANE\nDBB19900101\n'
        )
        pdf417 = barcode_image(zxingcpp.BarcodeFormat.PDF417, payload)
        response = self.upload(photo_bytes(number, pdf417))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(self.url).json['status'], 'verified')


if __name__ == '__main__':
    unittest.main()
