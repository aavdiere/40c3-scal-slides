"""Serve the current folder on port 8931 and store the frames that scene.html POSTs in frames/."""
import http.server
import os


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        path = os.path.join('frames', *(os.path.basename(p) for p in self.path.split('/')[2:]))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(self.rfile.read(int(self.headers['Content-Length'])))
        self.send_response(204)
        self.end_headers()


http.server.ThreadingHTTPServer(('127.0.0.1', 8931), Handler).serve_forever()
