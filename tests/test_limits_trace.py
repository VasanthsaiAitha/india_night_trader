import unittest
from kotak_session import limits_safe


class Trace(unittest.TestCase):
    def test_nested_private_values(self):
        self.assertEqual(limits_safe({"data": [{"token": "secret", "account": 123}], "Net": "1.00"}),
                         {"data": [{"token": "[redacted]", "account": "[redacted]"}], "Net": "1.00"})

    def test_failure_codes(self):
        self.assertEqual(limits_safe({"stat": "Not_Ok", "stCode": 401, "message": "private"}),
                         {"stat": "Not_Ok", "stCode": 401, "message": "[redacted]"})
