#!/usr/bin/env python3
"""Serve the web app on http://localhost:8061 (Web MIDI SysEx needs localhost or HTTPS).

    python3 web/serve.py [port]

Then open http://localhost:8061 in Chrome/Edge/Opera (or Firefox with MIDI permission).
Add ?demo to the URL to start with a simulated Xboard.
"""
import functools
import http.server
import os
import sys
import webbrowser


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      '.mjs': 'text/javascript', '.js': 'text/javascript', '.css': 'text/css'}

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8061
    here = os.path.dirname(os.path.abspath(__file__))
    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', port), functools.partial(Handler, directory=here))
    url = 'http://localhost:%d/' % port
    print('Serving Xboard web app at', url, '(Ctrl-C to stop)')
    if '--no-browser' not in sys.argv:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
