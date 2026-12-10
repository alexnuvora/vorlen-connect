import unittest
from worker import allowed_url, validate

class ValidationTests(unittest.TestCase):
    def test_allowed(self):
        self.assertTrue(allowed_url("https://channel-desk-61xl.vercel.app/groups"))
        for device, width in [("desktop",1440),("mobile",390)]:
            self.assertEqual(validate({"action":"inspect","url":"https://channel-desk-61xl.vercel.app/groups","viewport":device})[2]["width"],width)

    def test_denied(self):
        for url in ["http://channel-desk-61xl.vercel.app", "https://channel-desk-61xl.vercel.app.evil.test", "https://channel-desk-61xl.vercel.app@evil.test", "https://127.0.0.1", "https://169.254.169.254", "file:///etc/passwd", "https://channel-desk-61xl.vercel.app:444", "https://x@channel-desk-61xl.vercel.app"]:
            self.assertFalse(allowed_url(url),url)

    def test_no_arbitrary_actions(self):
        for request in [{"action":"eval","script":"1+1"}, {"action":"click"}, {"action":"health","extra":True}, {"action":"inspect","viewport":"huge","url":"https://channel-desk-61xl.vercel.app"}]:
            with self.assertRaises(ValueError):
                validate(request)

    def test_health(self):
        self.assertEqual(validate({"action":"health"}),("health",None,None))

if __name__ == "__main__":
    unittest.main()
