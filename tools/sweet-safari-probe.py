"""Drive a controlled Safari navigation through QMP and record its load callback."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import runpy
import secrets
import threading
import time


def navigate(mon, url):
    inputs = runpy.run_path(str(Path(__file__).with_name('sweet-input.py')))
    sock, call = inputs['load_qemu_sweet']().qmp_session(inputs['parse_endpoint'](mon))

    def keys(*codes):
        result = call('send-key', keys=[{'type': 'qcode', 'data': c} for c in codes],
                      **{'hold-time': 80})
        if 'error' in result:
            raise RuntimeError(result['error'])
        time.sleep(0.14)

    punctuation = {'.': ('dot',), '/': ('slash',), ':': ('shift', 'semicolon')}
    with sock:
        keys('meta_l', 'l')  # Safari address field
        time.sleep(1)
        for char in url:
            keys(*punctuation.get(char, (char,)))
        keys('ret')


def probe(drive, timeout=25):
    token = secrets.token_hex(16)
    receipt = secrets.token_hex(16)
    loaded = threading.Event()

    class Page(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != '/' + token:
                self.send_error(404)
                return
            body = (f'<!doctype html><body style="background:white">Safari network test'
                    f'<script>onload=()=>requestAnimationFrame(()=>requestAnimationFrame('
                    f'()=>fetch("/{receipt}",{{method:"POST"}})))</script>').encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            ua = self.headers.get('User-Agent', '')
            if self.path != '/' + receipt or 'Mobile/' not in ua or 'Safari/' not in ua:
                self.send_error(404)
                return
            self.send_response(204)
            self.end_headers()
            loaded.set()

    # QEMU user networking exposes host loopback to the guest at 10.0.2.2.
    with ThreadingHTTPServer(('127.0.0.1', 0), Page) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f'http://10.0.2.2:{server.server_port}/{token}'
            drive(url)
            observed = loaded.wait(timeout)
        finally:
            server.shutdown()
            thread.join()
    return {'url': url, 'safari_load_callback': observed}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mon', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.unlink(missing_ok=True)
    evidence = probe(lambda url: navigate(args.mon, url))
    args.output.write_text(json.dumps(evidence), encoding='utf-8')
