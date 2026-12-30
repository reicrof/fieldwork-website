"""Functional checks for independent site credentials and session lifetimes."""
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

spec = importlib.util.spec_from_file_location('fieldwork_auth', Path(__file__).resolve().parents[1] / 'server/auth.py')
auth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(auth)


class AuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hashes = {site: auth.HASHER.hash('fixture-' + site) for site in auth.SITES}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for filename in ('invite.html', 'rickfiles-invite.html'):
            (root / filename).write_text('Sign in <!--LOGIN_MESSAGE-->')
        self.apps = {}
        with patch.dict(os.environ, CREDENTIALS_DIRECTORY=str(root)), patch.object(auth, '__file__', str(root / 'auth.py')):
            for site in auth.SITES:
                (root / 'password.hash').write_text(self.hashes[site])
                self.apps[site] = auth.Playtest(site)

    def request(self, site, path, method='GET', password='', cookie='', origin=auth.ORIGIN):
        body = urlencode({'password': password}).encode()
        env = {
            'REQUEST_METHOD': method, 'PATH_INFO': path, 'HTTP_COOKIE': cookie,
            'HTTP_ORIGIN': origin, 'HTTP_X_LOGIN_IP': '192.0.2.10',
            'CONTENT_TYPE': 'application/x-www-form-urlencoded', 'wsgi.input': io.BytesIO(body),
        }
        result = {}
        def respond(status, headers):
            result.update(status=int(status.split()[0]), headers=dict(headers))
        result['body'] = b''.join(self.apps[site](env, respond))
        return result

    def login(self, site):
        response = self.request(site, self.apps[site].login, 'POST', 'fixture-' + site)
        self.assertEqual(response['status'], 303)
        return response['headers']['Set-Cookie'].split(';')[0]

    def test_default_grenville_behavior(self):
        response = self.request('grenville', '/check')
        self.assertEqual(response['headers']['Location'], '/')
        cookie = self.login('grenville')
        self.assertTrue(cookie.startswith('__Host-grenville='))
        response = self.request('grenville', '/', cookie=cookie)
        self.assertEqual(response['headers']['Location'], '/download/')

    def test_rickfiles_login_and_cookie_flags(self):
        self.assertEqual(self.request('rickfiles', '/check')['headers']['Location'], '/rickfiles/login')
        response = self.request('rickfiles', '/rickfiles/login', 'POST', 'fixture-rickfiles')
        self.assertEqual(response['headers']['Location'], '/rickfiles/')
        cookie = response['headers']['Set-Cookie']
        for flag in ('__Host-rickfiles=', 'Path=/', 'Secure', 'HttpOnly', 'SameSite=Lax'):
            self.assertIn(flag, cookie)
        self.assertEqual(self.request('rickfiles', '/check', cookie=cookie.split(';')[0])['status'], 200)

    def test_passwords_and_sessions_are_independent(self):
        for site, other in (('rickfiles', 'grenville'), ('grenville', 'rickfiles')):
            with self.subTest(site=site):
                self.assertEqual(self.request(site, self.apps[site].login, 'POST', 'fixture-' + other)['status'], 401)
                other_cookie = self.login(other)
                self.assertEqual(self.request(site, '/check', cookie=other_cookie)['status'], 303)

    def test_expired_session_requires_sign_in(self):
        cookie = self.login('rickfiles')
        self.apps['rickfiles'].sessions[cookie.split('=', 1)[1]] = auth.monotonic() - 1
        self.assertEqual(self.request('rickfiles', '/check', cookie=cookie)['status'], 303)

    def test_logout_only_ends_its_own_session(self):
        rickfiles = self.login('rickfiles')
        grenville = self.login('grenville')
        response = self.request('rickfiles', '/rickfiles/logout', 'POST', cookie=rickfiles)
        self.assertEqual(response['headers']['Location'], '/rickfiles/login')
        self.assertIn('Max-Age=0', response['headers']['Set-Cookie'])
        self.assertEqual(self.request('rickfiles', '/check', cookie=rickfiles)['status'], 303)
        self.assertEqual(self.request('grenville', '/check', cookie=grenville)['status'], 200)

    def test_login_attempt_limit(self):
        for _ in range(5):
            self.assertEqual(self.request('rickfiles', '/rickfiles/login', 'POST', 'incorrect-fixture')['status'], 401)
        response = self.request('rickfiles', '/rickfiles/login', 'POST', 'fixture-rickfiles')
        self.assertEqual(response['status'], 429)
        self.assertEqual(response['headers']['Retry-After'], '60')

    def test_same_origin_form_required(self):
        self.assertEqual(self.request('rickfiles', '/rickfiles/login', 'POST', 'fixture-rickfiles', origin='https://example.org')['status'], 403)

    def test_head_does_not_return_page_body(self):
        response = self.request('rickfiles', '/rickfiles/login', 'HEAD')
        self.assertEqual(response['status'], 200)
        self.assertEqual(response['body'], b'')


if __name__ == '__main__':
    unittest.main()
