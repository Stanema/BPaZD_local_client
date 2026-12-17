"""Per-request TLS configuration and metadata from the upstream HTTPS socket."""
from functools import partial
from hashlib import sha256
from http.client import HTTPSConnection
import re
import ssl
from urllib.request import HTTPSHandler


MAX_CERTIFICATE = 64 * 1024
TRUST_MODES = {
    'default': 'Default trust store',
    'custom': 'Custom trusted certificate',
    'insecure': 'Certificate verification disabled (INSECURE)',
}
PEM_CERTIFICATE = re.compile(r'-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\r\n]+\r?\n-----END CERTIFICATE-----')


def create_tls_context(mode, certificate):
    if mode == 'default':
        context = ssl.create_default_context()
    else:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if mode == 'custom':
            if certificate is None or certificate == '':
                raise ValueError('Choose a public server.crt file for Custom trusted certificate.')
            if (not isinstance(certificate, str) or len(certificate) > MAX_CERTIFICATE
                    or not PEM_CERTIFICATE.fullmatch(certificate.strip())):
                raise ValueError('Choose one public PEM certificate up to 64 KiB. Private keys are not accepted.')
            try:
                context.load_verify_locations(cadata=certificate.strip())
            except ssl.SSLError as error:
                raise ValueError('The selected file is not a valid PEM certificate.') from error
        elif mode == 'insecure':
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        else:
            raise ValueError('Select a supported TLS trust mode.')
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def distinguished_name(fields):
    return ', '.join(f'{key}={value}' for group in fields for key, value in group) or None


class InspectingHTTPSConnection(HTTPSConnection):
    def __init__(self, host, *, context, security, **kwargs):
        super().__init__(host, context=context, **kwargs)
        self.security = security
        self.verifies_certificate = context.verify_mode == ssl.CERT_REQUIRED
        self.verifies_identity = context.check_hostname

    def connect(self):
        super().connect()
        # urllib closes or detaches this socket as soon as it has the response.
        cipher = self.sock.cipher()
        certificate = self.sock.getpeercert() or {}
        der = self.sock.getpeercert(binary_form=True)
        self.security.update({
            'state': ('HTTPS – Encrypted, certificate verified' if self.verifies_certificate
                      else 'HTTPS – Encrypted, certificate not verified'),
            'tls_version': self.sock.version(),
            'cipher_suite': cipher[0] if cipher else None,
            'certificate_verification': 'Verified' if self.verifies_certificate else 'Disabled',
            'identity_verification': 'Verified' if self.verifies_identity else 'Disabled',
            'subject': distinguished_name(certificate.get('subject', ())),
            'issuer': distinguished_name(certificate.get('issuer', ())),
            'not_before': certificate.get('notBefore'),
            'not_after': certificate.get('notAfter'),
            'san': ', '.join(f'{kind}: {name}' for kind, name in certificate.get('subjectAltName', ())) or None,
            'fingerprint': sha256(der).digest().hex(':').upper() if der else None,
        })


class InspectingHTTPSHandler(HTTPSHandler):
    def __init__(self, context, security):
        super().__init__(context=context)
        self.connection = partial(InspectingHTTPSConnection, context=context, security=security)

    def https_open(self, request):
        return self.do_open(self.connection, request)


def tls_failure_message(error, security):
    if isinstance(error, ssl.SSLCertVerificationError):
        detail = getattr(error, 'verify_message', None) or str(error)
        code = getattr(error, 'verify_code', None)
        mismatch = code in (62, 64) or 'mismatch' in detail.lower()
        security.update(state='HTTPS – Certificate verification failed',
                        certificate_verification='Failed',
                        identity_verification='Failed' if mismatch else 'Not verified')
        if mismatch:
            return 'Server identity does not match the hostname or IP address in the URL. Check the certificate SAN.'
        if code == 10 or 'expired' in detail.lower():
            return 'The server certificate has expired. Use a valid server certificate.'
        if code in (18, 19, 20, 21) or 'self signed' in detail.lower():
            return ('The server certificate is not trusted. For the local self-signed certificate, '
                    'select Custom trusted certificate and upload the server’s public server.crt.')
        return f'Certificate verification failed: {detail}.'
    if getattr(error, 'reason', None) in ('TLSV1_ALERT_PROTOCOL_VERSION', 'UNSUPPORTED_PROTOCOL',
                                         'WRONG_SSL_VERSION', 'VERSION_TOO_LOW', 'NO_PROTOCOLS_AVAILABLE'):
        return 'The client and server could not agree on a TLS version. The client requires TLS 1.2 or newer.'
    return f'TLS handshake or connection failed: {error}. Check that the selected port serves HTTPS.'
