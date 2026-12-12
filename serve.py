#!/usr/bin/env python3
"""정적 사이트용 개발 서버 / 배포 준비 스크립트 (Python 표준 라이브러리만 사용).

    python3 serve.py            # http://localhost:5262 에서 개발 서버 실행
    python3 serve.py --build    # 배포 준비: 사이트 파일을 _site/ 에 복사하고 posts.json, 404.html 생성 (GitHub Actions 에서 실행)

GitHub Pages 는 폴더의 파일 목록을 알려 주지 않으므로 Posts/*.md 목록(posts.json)을 따로 만든다.
개발 서버는 이 목록을 요청마다 새로 만들고, 없는 주소에는 GitHub Pages 의 404.html 처럼
index.html 을 404 상태로 돌려주어 /post/... 같은 주소에서 새로고침해도 동작하게 한다.
"""

import argparse
import http.server
import json
import shutil
import threading
import time
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "_site"

# 배포되는 파일과 폴더. 그 밖의 파일(serve.py, CLAUDE.md 등)은 올라가지 않는다.
SITE = ["index.html", "icon-192.png", "games.json", "arts.json", "css", "js", "Posts", "Arts", "Games"]


def post_index() -> bytes:
    slugs = sorted(path.stem for path in (ROOT / "Posts").glob("*.md"))
    return json.dumps(slugs, ensure_ascii=False, indent=2).encode("utf-8")


# 개발 서버 전용 자동 새로고침: 사이트 파일이 바뀌면 /__reload (SSE) 로 알리고, 페이지가 location.reload() 한다.
RELOAD_PATH = "/__reload"
RELOAD_SCRIPT = b"""<script>
(() => {
  let opened = false;
  const es = new EventSource("/__reload");
  es.onmessage = () => location.reload();
  es.onopen = () => { if (opened) location.reload(); opened = true; };
})();
</script>
"""
changes = threading.Condition()
version = 0


def snapshot() -> tuple:
    entries = []
    for name in SITE:
        src = ROOT / name
        for path in [src, *src.rglob("*")] if src.is_dir() else [src]:
            try:
                st = path.stat()
            except OSError:
                continue
            entries.append((str(path), st.st_mtime_ns, st.st_size))
    return tuple(entries)


def watch() -> None:
    global version
    last = snapshot()
    while True:
        time.sleep(0.5)
        current = snapshot()
        if current != last:
            last = current
            with changes:
                version += 1
                changes.notify_all()


def inject_reload(body: bytes) -> bytes:
    if b"</body>" in body:
        return body.replace(b"</body>", RELOAD_SCRIPT + b"</body>", 1)
    return body + RELOAD_SCRIPT


def build() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir()
    for name in SITE:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(src, OUT / name)
        else:
            shutil.copy2(src, OUT / name)
    (OUT / "posts.json").write_bytes(post_index())
    shutil.copyfile(ROOT / "index.html", OUT / "404.html")
    print(f"wrote {OUT}")


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".md": "text/markdown; charset=utf-8",
    }

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        top = path.lstrip("/").split("/", 1)[0]
        if path == RELOAD_PATH:
            self.stream_reload()
        elif path in ("/", "/index.html"):
            self.send_body(200, "text/html; charset=utf-8", inject_reload((ROOT / "index.html").read_bytes()))
        elif top and top != "posts.json" and top not in SITE:
            # 배포되지 않는 파일(serve.py, .git 등)은 로컬에서도 내주지 않는다.
            self.send_body(404, "text/html; charset=utf-8", inject_reload((ROOT / "index.html").read_bytes()))
        elif path == "/posts.json":
            self.send_body(200, "application/json; charset=utf-8", post_index())
        elif not Path(self.translate_path(self.path)).exists():
            self.send_body(404, "text/html; charset=utf-8", inject_reload((ROOT / "index.html").read_bytes()))
        else:
            super().do_GET()

    def stream_reload(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            seen = version
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                with changes:
                    changes.wait_for(lambda: version != seen, timeout=15)
                    changed = version != seen
                    seen = version
                self.wfile.write(b"data: reload\n\n" if changed else b": ping\n\n")
                self.wfile.flush()
        except (OSError, ValueError):
            pass

    def send_body(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build", action="store_true", help="_site/ 에 배포용 파일을 만들고 종료")
    parser.add_argument("--port", type=int, default=5262)
    args = parser.parse_args()

    if args.build:
        build()
        return

    threading.Thread(target=watch, daemon=True).start()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, directory=str(ROOT)))
    print(f"http://localhost:{args.port}  (파일 변경 시 자동 새로고침, Ctrl+C 로 종료)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
