"""Exercise the browser relay against the real sibling HTTP and HTTPS server."""
from contextlib import contextmanager
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import ssl
import subprocess
import tempfile
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import warnings

from main import ClientHandler, ThreadingHTTPServer


HOST = '127.0.0.1'
OPENSSL = shutil.which('openssl')
SIBLING_SERVER = Path(__file__).resolve().parent.parent / 'BPaZD_local_server' / 'main.py'


@contextmanager
def serve(server):
    with server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        try:
            yield server.server_address[1]
        finally:
            server.shutdown()
            thread.join()


def make_certificate(directory, name, san):
    cert, key = directory / (name + '.crt'), directory / (name + '.key')
    subprocess.run([
        OPENSSL, 'req', '-x509', '-newkey', 'rsa:2048', '-sha256', '-nodes', '-days', '1',
        '-subj', '/CN=localhost', '-addext', 'subjectAltName=' + san,
        '-out', str(cert), '-keyout', str(key),
    ], check=True, capture_output=True, timeout=15)
    return cert, key


@unittest.skipUnless(OPENSSL and SIBLING_SERVER.is_file(), 'The OpenSSL CLI and sibling server are required')
class ClientTLSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('lab', SIBLING_SERVER)
        cls.lab = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.lab)
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        directory = Path(temp.name)
        cert, key = make_certificate(directory, 'server', 'DNS:localhost,IP:127.0.0.1')
        wrong_cert, wrong_key = make_certificate(directory, 'wrong', 'DNS:wrong.example,IP:127.0.0.2')
        cls.pem = cert.read_text(encoding='ascii')
        cls.private_key = key.read_text(encoding='ascii')
        cls.wrong_pem = wrong_cert.read_text(encoding='ascii')
        cls.files = (cert, key)
        cls.context = cls.lab.load_tls_context(cert, key)
        cls.context.maximum_version = ssl.TLSVersion.TLSv1_2
        cls.wrong_context = cls.lab.load_tls_context(wrong_cert, wrong_key)
        store = cls.lab.ResourceStore()
        cls.http = cls.start(cls.lab.LabServer((HOST, 0), store=store), 'http')
        cls.https = cls.start(cls.lab.LabServer((HOST, 0), store=store, tls_context=cls.context), 'https')
        cls.ui = cls.start(ThreadingHTTPServer((HOST, 0), ClientHandler), 'http')

    @classmethod
    def start(cls, server, scheme):
        running = serve(server)
        port = running.__enter__()
        cls.addClassCleanup(running.__exit__, None, None, None)
        return f'{scheme}://{HOST}:{port}'

    def request(self, base, *, mode=None, certificate=None, method='GET', kind='Patient', resource_id='', body=None):
        args = dict(base=base, method=method, kind=kind, resource_id=resource_id, body=body)
        if mode is not None:
            args['tls_mode'] = mode
        if certificate is not None:
            args['tls_certificate'] = certificate
        request = Request(self.ui + '/api/request', data=json.dumps(args).encode('utf-8'),
                          headers={'Content-Type': 'application/json'})
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def assert_verification_failed(self, status, result):
        self.assertEqual(status, 502)
        self.assertNotIn('status', result)
        self.assertIn('No HTTP response was received.', result['error'])
        self.assertEqual(result['connection_security']['state'], 'HTTPS – Certificate verification failed')

    def test_http_and_default_trust(self):
        status, result = self.request(self.http)
        self.assertEqual((status, result['status']), (200, 200))
        self.assertEqual(result['connection_security']['state'], 'HTTP – Unencrypted connection')
        self.assertNotIn('trust_mode', result['connection_security'])
        status, result = self.request(self.https)
        self.assert_verification_failed(status, result)
        self.assertIn('not trusted', result['error'])

    def test_custom_certificate_details_and_both_sans(self):
        for base in (self.https, self.https.replace(HOST, 'localhost')):
            with self.subTest(base=base):
                status, result = self.request(base, mode='custom', certificate=self.pem)
                self.assertEqual((status, result['status']), (200, 200))
                security = result['connection_security']
                self.assertEqual(security['state'], 'HTTPS – Encrypted, certificate verified')
                self.assertEqual(security['tls_version'], 'TLSv1.2')
                self.assertTrue(security['cipher_suite'])
                self.assertEqual(security['certificate_verification'], 'Verified')
                self.assertEqual(security['identity_verification'], 'Verified')
                self.assertEqual(security['trust_mode'], 'Custom trusted certificate')
                self.assertIn('commonName=localhost', security['subject'])
                self.assertEqual(security['issuer'], security['subject'])
                self.assertTrue(security['not_before'])
                self.assertTrue(security['not_after'])
                self.assertIn('DNS: localhost', security['san'])
                self.assertIn('IP Address: 127.0.0.1', security['san'])
                fingerprint = sha256(ssl.PEM_cert_to_DER_cert(self.pem)).digest().hex(':').upper()
                self.assertEqual(security['fingerprint'], fingerprint)

    def test_insecure_is_explicit_and_never_reported_as_verified(self):
        status, result = self.request(self.https, mode='insecure')
        self.assertEqual((status, result['status']), (200, 200))
        security = result['connection_security']
        self.assertEqual(security['state'], 'HTTPS – Encrypted, certificate not verified')
        self.assertEqual(security['certificate_verification'], 'Disabled')
        self.assertEqual(security['identity_verification'], 'Disabled')
        self.assertTrue(security['fingerprint'])
        self.assertIsNone(security['subject'])
        self.assert_verification_failed(*self.request(self.https))

    def test_wrong_trust_anchor_and_mismatched_san(self):
        self.assert_verification_failed(*self.request(self.https, mode='custom', certificate=self.wrong_pem))
        with serve(self.lab.LabServer((HOST, 0), tls_context=self.wrong_context)) as port:
            status, result = self.request(f'https://{HOST}:{port}', mode='custom', certificate=self.wrong_pem)
        self.assert_verification_failed(status, result)
        self.assertEqual(result['connection_security']['identity_verification'], 'Failed')
        self.assertIn('SAN', result['error'])

    def test_missing_invalid_or_private_custom_certificate(self):
        for certificate in (None, 'not a certificate', self.private_key, self.pem + self.private_key,
                            '-----BEGIN CERTIFICATE-----\nbm90IERFUg==\n-----END CERTIFICATE-----'):
            with self.subTest(case=certificate is None):
                status, result = self.request(self.https, mode='custom', certificate=certificate)
                self.assertEqual(status, 400)
                self.assertIn('certificate', result['error'].lower())
                self.assertNotIn('BEGIN', result['error'])
                self.assertNotIn('status', result)

    def test_post_and_sharing_across_both_transports(self):
        status, created = self.request(self.https, mode='custom', certificate=self.pem, method='POST',
                                       body={'resourceType': 'Patient', 'name': [{'family': 'TLS-Test'}]})
        self.assertEqual((status, created['status']), (200, 201))
        patient_id = created['data']['id']
        self.assertEqual(self.request(self.http, resource_id=patient_id)[1]['data'], created['data'])
        status, created = self.request(self.http, kind='Observation', method='POST', body={
            'resourceType': 'Observation', 'subject': {'reference': 'Patient/' + patient_id},
        })
        self.assertEqual((status, created['status']), (200, 201))
        _, result = self.request(self.https, mode='custom', certificate=self.pem, kind='Observation',
                                 resource_id=created['data']['id'])
        self.assertEqual(result['data'], created['data'])
        status, result = self.request(self.https, mode='custom', certificate=self.pem, resource_id='missing')
        self.assertEqual((status, result['status']), (200, 404))
        self.assertEqual(result['connection_security']['certificate_verification'], 'Verified')

    def test_unavailable_server_and_tls_handshake_errors(self):
        with socket.socket() as reserved:
            reserved.bind((HOST, 0))
            port = reserved.getsockname()[1]
        status, result = self.request(f'https://{HOST}:{port}')
        self.assertEqual(status, 502)
        self.assertIn('Check the URL and whether the server is running', result['error'])
        self.assertNotIn('status', result)
        class PlaintextHandler(BaseRequestHandler):
            def handle(self):
                self.request.recv(4096)
                self.request.sendall(b'HTTP/1.0 400 Bad Request\r\nContent-Length: 0\r\n\r\n')

        with serve(ThreadingTCPServer((HOST, 0), PlaintextHandler)) as port:
            status, result = self.request(f'https://{HOST}:{port}')
        self.assertEqual(status, 502)
        self.assertIn('TLS handshake', result['error'])
        self.assertNotIn('status', result)

    def test_expired_certificate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'index.txt').touch()
            (path / 'serial').write_text('01\n', encoding='ascii')
            (path / 'ca.cnf').write_text(
                '[ca]\ndefault_ca=lab\n[lab]\ndatabase=index.txt\nserial=serial\nnew_certs_dir=.\n'
                'policy=dn\ndefault_md=sha256\nx509_extensions=ext\n[dn]\ncommonName=supplied\n'
                '[ext]\nbasicConstraints=critical,CA:TRUE\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n',
                encoding='ascii',
            )
            cert, key = self.files
            subprocess.run([OPENSSL, 'req', '-new', '-key', str(key), '-subj', '/CN=localhost',
                            '-out', 'expired.csr'], cwd=directory, check=True, capture_output=True, timeout=15)
            subprocess.run([OPENSSL, 'ca', '-config', 'ca.cnf', '-selfsign', '-batch', '-notext',
                            '-cert', str(cert), '-keyfile', str(key), '-in', 'expired.csr', '-out', 'expired.crt',
                            '-startdate', '20000101000000Z', '-enddate', '20010101000000Z'],
                           cwd=directory, check=True, capture_output=True, timeout=15)
            expired = path / 'expired.crt'
            context = self.lab.load_tls_context(expired, key)
            with serve(self.lab.LabServer((HOST, 0), tls_context=context)) as port:
                status, result = self.request(f'https://{HOST}:{port}', mode='custom',
                                              certificate=expired.read_text(encoding='ascii'))
        self.assert_verification_failed(status, result)
        self.assertIn('expired', result['error'])

    @unittest.skipUnless(ssl.HAS_TLSv1_1, 'Python’s TLS library does not support a TLS 1.1 test server')
    def test_rejects_tls_below_12_even_in_insecure_mode(self):
        context = self.lab.load_tls_context(*self.files)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_1
        try:
            context.set_ciphers('DEFAULT:@SECLEVEL=0')
        except ssl.SSLError:
            context.set_ciphers('DEFAULT')
        with serve(self.lab.LabServer((HOST, 0), tls_context=context)) as port:
            status, result = self.request(f'https://{HOST}:{port}', mode='insecure')
        self.assertEqual(status, 502)
        self.assertNotIn('status', result)
        self.assertIn('requires TLS 1.2 or newer', result['error'])

    @unittest.skipUnless(ssl.HAS_TLSv1_3, 'Python’s TLS library does not support TLS 1.3')
    def test_tls_13(self):
        context = self.lab.load_tls_context(*self.files)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        with serve(self.lab.LabServer((HOST, 0), tls_context=context)) as port:
            status, result = self.request(f'https://{HOST}:{port}', mode='custom', certificate=self.pem)
        self.assertEqual((status, result['status']), (200, 200))
        self.assertEqual(result['connection_security']['tls_version'], 'TLSv1.3')
