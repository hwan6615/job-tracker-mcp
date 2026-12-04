import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from job_tracker import posting
from job_tracker.db import TrackerError

JOB_HTML = """<!doctype html>
<html><head>
<meta charset="utf-8">
<title>백엔드 개발자 채용 | 예시잡</title>
<meta property="og:title" content="[카카오] 백엔드 개발자">
<meta property="og:site_name" content="예시잡">
<meta property="og:description" content="서버 개발 경력 3년 이상">
<script type="application/ld+json">
{"@context": "https://schema.org", "@type": "JobPosting",
 "title": "백엔드 개발자",
 "hiringOrganization": {"@type": "Organization", "name": "카카오"},
 "validThrough": "2026-12-20T23:59:59",
 "employmentType": "FULL_TIME",
 "description": "<p>아주 긴 설명</p>"}
</script>
<style>.x{color:red}</style>
<script>var secret = "스크립트 내용은 본문에 나오면 안 됨";</script>
</head><body>
<h1>백엔드 개발자</h1><p>우리 팀과 함께 하세요.</p>
<noscript>자바스크립트를 켜주세요</noscript>
</body></html>"""

PLAIN_HTML = "<html><head><title>간단한 공고</title></head><body><p>본문입니다</p></body></html>"


# --- parse_posting ----------------------------------------------------------


def test_parse_jsonld_job_posting():
    r = posting.parse_posting(JOB_HTML, "https://example.com/job/1")
    assert r["suggested"] == {"company": "카카오", "position": "백엔드 개발자", "deadline": "2026-12-20"}
    assert r["job_posting"]["employmentType"] == "FULL_TIME"
    assert "description" not in r["job_posting"]  # 긴 설명은 page_text로 충분
    assert r["title"] == "[카카오] 백엔드 개발자"  # og:title 우선
    assert r["site_name"] == "예시잡"
    assert r["description"] == "서버 개발 경력 3년 이상"


def test_parse_text_excludes_script_style_noscript():
    r = posting.parse_posting(JOB_HTML, "https://example.com/job/1")
    assert "우리 팀과 함께 하세요" in r["page_text"]
    assert "스크립트 내용" not in r["page_text"]
    assert "color:red" not in r["page_text"]
    assert "자바스크립트를 켜주세요" not in r["page_text"]


def test_parse_without_structured_data():
    r = posting.parse_posting(PLAIN_HTML, "https://example.com/x")
    assert r["suggested"] == {}
    assert r["job_posting"] is None
    assert r["title"] == "간단한 공고"
    assert r["page_text"] == "본문입니다"


def test_parse_jsonld_in_graph_and_bad_date():
    html = (
        '<script type="application/ld+json">{"@graph": [{"@type": "WebSite"},'
        '{"@type": ["JobPosting"], "title": "서버", "hiringOrganization": "네이버",'
        '"validThrough": "상시채용"}]}</script>'
    )
    r = posting.parse_posting(html, "https://example.com/x")
    assert r["suggested"] == {"company": "네이버", "position": "서버"}  # 잘못된 날짜는 제외


def test_parse_ignores_broken_jsonld():
    html = '<script type="application/ld+json">{not json</script><title>t</title>'
    assert posting.parse_posting(html, "https://example.com/x")["suggested"] == {}


def test_text_truncated():
    html = "<p>" + "가" * (posting.TEXT_LIMIT + 500) + "</p>"
    r = posting.parse_posting(html, "https://example.com/x")
    assert len(r["page_text"]) == posting.TEXT_LIMIT and r["page_text_truncated"] is True


def test_untrusted_notice_present():
    assert "신뢰할 수 없는" in posting.parse_posting(PLAIN_HTML, "https://e.com")["notice"]


# --- validate_url (SSRF 방어, 오프라인) -------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/x",
        "javascript:alert(1)",
        "not a url",
        "http://127.0.0.1/",
        "http://127.0.0.1:8080/admin",
        "http://localhost/",
        "http://10.0.0.5/",
        "http://192.168.0.1/",
        "http://169.254.169.254/latest/meta-data/",  # 클라우드 메타데이터
        "http://[::1]/",
        "http://0.0.0.0/",
    ],
)
def test_validate_url_rejects(url):
    with pytest.raises(TrackerError):
        posting.validate_url(url)


def test_validate_url_accepts_public_ip_literal():
    posting.validate_url("https://93.184.216.34/job")  # 공인 IP는 통과 (DNS 조회 없음)


# --- fetch (로컬 HTTP 서버) -------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", ctype="text/html; charset=utf-8", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/job":
            self._send(200, JOB_HTML.encode("utf-8"))
        elif self.path == "/euckr":
            html = "<html><head><title>한글 제목</title></head><body>본문</body></html>"
            self._send(200, html.encode("euc-kr"), "text/html; charset=euc-kr")
        elif self.path == "/redirect":
            self._send(302, headers={"Location": "/job"})
        elif self.path == "/loop":
            self._send(302, headers={"Location": "/loop"})
        elif self.path == "/pdf":
            self._send(200, b"%PDF-1.4", "application/pdf")
        elif self.path == "/big":
            self._send(200, b"<p>" + b"a" * (posting.MAX_BYTES * 2) + b"</p>")
        else:
            self._send(404, b"not found")


@pytest.fixture(scope="module")
def base_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_fetch_and_parse(base_url):
    r = posting.fetch_job_posting(base_url + "/job", allow_private=True)
    assert r["suggested"]["company"] == "카카오"
    assert r["url"] == base_url + "/job"


def test_fetch_follows_redirect(base_url):
    r = posting.fetch_job_posting(base_url + "/redirect", allow_private=True)
    assert r["url"] == base_url + "/job"
    assert r["suggested"]["position"] == "백엔드 개발자"


def test_fetch_redirect_loop_stops(base_url):
    with pytest.raises(TrackerError, match="리다이렉트"):
        posting.fetch_html(base_url + "/loop", allow_private=True)


def test_fetch_decodes_euckr(base_url):
    r = posting.fetch_job_posting(base_url + "/euckr", allow_private=True)
    assert r["title"] == "한글 제목"


def test_fetch_http_error(base_url):
    with pytest.raises(TrackerError, match="HTTP 404"):
        posting.fetch_html(base_url + "/missing", allow_private=True)


def test_fetch_rejects_non_html(base_url):
    with pytest.raises(TrackerError, match="HTML 페이지가 아닙니다"):
        posting.fetch_html(base_url + "/pdf", allow_private=True)


def test_fetch_caps_size(base_url):
    _, html = posting.fetch_html(base_url + "/big", allow_private=True)
    assert len(html.encode("utf-8")) <= posting.MAX_BYTES


def test_fetch_blocks_loopback_by_default(base_url):
    # allow_private를 주지 않으면 로컬 서버에는 접근할 수 없어야 한다
    with pytest.raises(TrackerError, match="내부 네트워크"):
        posting.fetch_job_posting(base_url + "/job")


def test_redirect_to_private_is_blocked(monkeypatch):
    """공개 주소가 내부 주소로 리다이렉트하면 두 번째 단계에서 막혀야 한다."""
    import urllib.error
    from email.message import Message

    calls = []

    def fake_open(req, timeout=None):
        calls.append(req.full_url)
        headers = Message()
        headers["Location"] = "http://169.254.169.254/latest/meta-data/"
        raise urllib.error.HTTPError(req.full_url, 302, "Found", headers, None)

    monkeypatch.setattr(posting._opener, "open", fake_open)
    with pytest.raises(TrackerError, match="내부 네트워크"):
        posting.fetch_html("https://93.184.216.34/job")
    assert calls == ["https://93.184.216.34/job"]  # 내부 주소로는 요청을 보내지 않았다
