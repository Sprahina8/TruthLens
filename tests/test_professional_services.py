from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from professional_services import SERVICES, default_service, mailto


class ProfessionalServices(TestCase):
    @patch("professional_services.EMAIL", "contact@example.org")
    def test_only_static_contact_template(self):
        for service,(title,_,prompt) in SERVICES.items():
            uri=urlsplit(mailto(service))
            self.assertEqual((uri.scheme,uri.path),("mailto","contact@example.org"))
            fields=parse_qs(uri.query,strict_parsing=True)
            self.assertEqual(set(fields),{"subject","body"})
            self.assertEqual(fields["subject"],["TruthLens 服务咨询 · "+title])
            self.assertIn(prompt,fields["body"][0])
        with self.assertRaises(KeyError):
            mailto("unknown")

    def test_page_defaults(self):
        for page,expected in [("match","查重解读"),("reports","查重解读"),
                              ("proof","格式定制"),("single","全文复核"),("","全文复核")]:
            self.assertEqual(default_service(page),expected)

