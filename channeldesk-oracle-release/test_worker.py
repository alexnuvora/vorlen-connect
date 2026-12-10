import unittest
from worker import allowed_url, validate, redirect_destination, public_destination, public_resource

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

    def test_public_inspection(self):
        req={"action":"public_inspect","url":"https://channel-desk-61xl.vercel.app/groups","viewport":"mobile","scrollY":800}
        self.assertEqual(validate(req)[0],"public_inspect")
        for changes in [{"url":"https://channel-desk-61xl.vercel.app/groups?token=x"},{"url":"https://channel-desk-61xl.vercel.app/api/oauth"},{"scrollY":4001},{"scrollY":True},{"password":"x"}]:
            with self.assertRaises(ValueError):
                validate({**req,**changes})

    def test_redirect_destinations(self):
        base="https://channel-desk-61xl.vercel.app/groups"
        self.assertEqual(redirect_destination(base,"/login"),"https://channel-desk-61xl.vercel.app/login")
        for target in ["//evil.test/login","https://169.254.169.254","https://channel-desk-61xl.vercel.app.evil.test/login","/api/oauth","/login?token=x","/login#token","/\\evil.test","javascript:alert(1)",None]:
            self.assertIsNone(redirect_destination(base,target),target)
        self.assertFalse(public_destination(base+"?token=123"))

    def test_public_resource_policy(self):
        base="https://channel-desk-61xl.vercel.app"
        self.assertTrue(public_resource(base+"/login",True))
        self.assertTrue(public_resource(base+"/_next/static/app.js",False))
        self.assertFalse(public_resource(base+"/api/scheduler",False))
        self.assertFalse(public_resource(base+"/auth/callback",True))
        self.assertFalse(public_resource(base+"/_next/static/app.js",True))
        self.assertFalse(public_resource("https://evil.test/_next/static/app.js",False))

    def test_health(self):
        self.assertEqual(validate({"action":"health"}),("health",None,None))

if __name__ == "__main__":
    unittest.main()
