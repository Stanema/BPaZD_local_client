# BPaZD FHIR client

Use Python 3.9 or newer. From the client project directory, run `python3 main.py`
on macOS and Linux, `py -3 main.py` in Windows PowerShell, or run `main.py` in
PyCharm. Open `http://127.0.0.1:8090` if the browser does not open automatically.
The client uses the Python standard library. Use `--no-browser` to suppress
browser launch or `--port 8091` to choose another loopback port. Stop with Ctrl+C.

## Server profiles

Start the desired server separately, then select a profile in the client.

| Profile | Base URL |
| --- | --- |
| BPaZD_local_server – HTTP (8080) | `http://127.0.0.1:8080` |
| BPaZD_local_server – HTTPS (8443) | `https://127.0.0.1:8443` |
| BPaZD_server · port 5000 | `http://127.0.0.1:5000` through the course SSH tunnel |
| Custom server | Enter an HTTP or HTTPS base URL |

The client appends `/fhir/Patient` or `/fhir/Observation` to the base URL. Both
local-server profiles support GET and POST and share the same in-memory data.
For `BPaZD_server`, open the course SSH tunnel with local port 5000 before
selecting the profile.

## HTTPS for the local server

1. Follow the [local server README](https://github.com/Stanema/BPaZD_local_server/blob/main/README.md) to create
   `certs/server.crt` and `certs/server.key`, then start the server. Its public
   certificate should have SAN entries for `DNS:localhost` and `IP:127.0.0.1`.
2. Select **BPaZD_local_server – HTTPS (8443)** and click **List resources**.
   A fresh self-signed certificate is rejected by **Default trust store**.
3. Select **Custom trusted certificate**. Under **Public PEM certificate**, choose
   the server’s `certs/server.crt`. The client accepts one public PEM certificate.
   The private key belongs on the server.
4. Click **List resources** again. In **Connection Security**, check that both
   certificate and server identity verification say **Verified**. Choose another
   certificate to replace the current one or use **Remove certificate** to clear it.

| TLS mode | What the Python relay verifies |
| --- | --- |
| **Default trust store** | The certificate chain, dates, and URL hostname or IP using Python’s default trust store. This is the initial mode and the mode selected when the target changes. |
| **Custom trusted certificate** | The certificate chain, dates, and URL hostname or IP using the uploaded public certificate as the trust source for that request. |
| **Certificate verification disabled (INSECURE)** | TLS encrypts traffic. The server’s certificate and identity are unverified, so an attacker could impersonate the server in a man-in-the-middle attack. Use only for the teaching demonstration. |

The relay requires TLS 1.2 or newer and negotiates TLS 1.3 when the endpoints
support it. A validation failure ends the request. The selected certificate is
kept in the current page’s memory and passed to the relay only for a custom-trust
request. HTTP targets hide the TLS settings.

Encryption protects traffic from passive reading. Certificate verification
authenticates the peer so you know which server you established that encrypted
connection with. **Connection Security** displays the TLS version, cipher suite,
and SHA-256 fingerprint from the actual connection. When verification is disabled,
Python exposes the peer certificate in DER form for the fingerprint and leaves its
decoded subject, issuer, dates, and SAN unavailable. A failed TLS handshake is
reported separately from an HTTP status. [Python `getpeercert()` documentation](https://docs.python.org/3.9/library/ssl.html#ssl.SSLSocket.getpeercert)

## FHIR operations

- **List resources** receives a Bundle and displays a readable table and raw JSON.
- **Select** loads a resource into the editor and fills its ID. **Read ID** fetches it again.
- **New example** fills a synthetic resource and clears the ID. For Observation,
  change `subject.reference` to an existing Patient ID on the selected server.
- **Create** sends POST; omit the body `id` and clear the Resource ID field.
- **Replace** sends PUT of the entire editor resource to the entered ID.
- **Delete** asks for confirmation, then deletes the entered resource ID.
  PUT and DELETE are disabled for both local-server presets.
- Import a single Patient/Observation JSON file into the editor; export saves the
  latest received response, including Bundles. Importing does not send anything.
- Response status, headers, raw JSON, and server validation errors appear below.
  After creation, select the returned row to read or edit the assigned ID.

These projects exchange a teaching subset of **HL7 FHIR JSON over HTTP or HTTPS**.
Use synthetic course data. Reload the list to see changes made by another client.

The browser UI and request relay bind only to `127.0.0.1`. The relay checks Host
and Origin, bypasses HTTP proxies and redirects, and times out upstream requests
after 15 seconds. Outgoing FHIR JSON is limited to 1 MiB and displayed responses
to 8 MiB.

## Compare traffic in Wireshark

1. Start the server and select the loopback interface in Wireshark (`lo0` on
   macOS, `lo` on Linux, or the Npcap loopback adapter on Windows).
2. Start a capture with `tcp port 8080 or tcp port 8443` as the **capture filter**.
3. List the same FHIR resources once in the HTTP profile and once in the HTTPS
   profile with **Custom trusted certificate**.
4. Apply the **display filters** `tcp.port == 8080`, `tcp.port == 8443`, and
   `tls` in turn. Use **Follow → TCP Stream** to compare the readable HTTP JSON
   with the TLS handshake and encrypted application records.

The browser communicates with the local client over HTTP on **port 8090**.
The Python relay uses a separate connection to the FHIR server. This connection
is plaintext on **8080** and uses TLS on **8443**. The capture filter above
selects the relay-to-server traffic.

## Integration tests

Run `python3 -m unittest -v` on macOS and Linux or `py -3 -m unittest -v` in
Windows PowerShell. Tests use the sibling `BPaZD_local_server`, ephemeral ports,
and in-memory resources. The HTTPS tests generate certificates in a temporary
directory when the `openssl` command is available. The full-server CRUD check
uses a temporary database when `BPaZD_server` and its Flask dependencies are
available on `PYTHONPATH`.
