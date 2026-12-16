"""Static query routing and release byte identity; no provider calls."""
import base64,hashlib,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from xml.etree import ElementTree
from http.server import ThreadingHTTPServer
from html.parser import HTMLParser
import app

ROOT=Path(__file__).resolve().parents[1]
APPROVED_JS_SHA256='4abdff80b2bb2e0e8f745f357a97d9e1c96139a8a93453e99fdca244db63a7bc'
APPROVED_MASCOT_SHA256 = 'fa0f7a89251498aa0961efa5192560d34afdb0557c6196d3a7f6fa50240f71ad'


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.images = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self.scripts.append(dict(attrs))
        elif tag == 'img':
            self.images.append(dict(attrs))


class StaticAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.servers=[ThreadingHTTPServer(('127.0.0.1',0),app.Handler)]
        cls.threads=[threading.Thread(target=s.serve_forever,daemon=True) for s in cls.servers]
        for t in cls.threads:t.start()
    @classmethod
    def tearDownClass(cls):
        for s in cls.servers:s.shutdown();s.server_close()
        for t in cls.threads:t.join(timeout=2)
    def get(self,path,index=0):
        try:r=urllib.request.urlopen(f'http://127.0.0.1:{self.servers[index].server_port}'+path,timeout=5)
        except urllib.error.HTTPError as e:r=e
        with r:return r.status,r.read(),dict(r.headers)
    def test_versioned_script_returns_exact_approved_bytes(self):
        status,body,headers=self.get('/app.js?v='+APPROVED_JS_SHA256)
        self.assertEqual(status,200)
        self.assertEqual(hashlib.sha256(body).hexdigest(),APPROVED_JS_SHA256)
        self.assertEqual(body,(ROOT/'app.js').read_bytes())
        self.assertEqual(headers['Content-Type'],'text/javascript; charset=utf-8')
    def test_only_static_whitelist_accepts_query(self):
        self.assertEqual(self.get('/style.css?v=test')[0],200)
        self.assertEqual(self.get('/?preview=1')[0],200)
        for path in ['/app.py?v=x','/../app.py?v=x','/missing.js?v=x','/api/session?v=x','/health?v=x']:
            with self.subTest(path=path):self.assertEqual(self.get(path)[0],404)
    def test_unversioned_script_remains_compatible(self):
        self.assertEqual(self.get('/app.js')[1],self.get('/app.js?v=another&x=1')[1])
    def test_html_pins_script_url_and_integrity_to_approved_bytes(self):
        parser=Assets();parser.feed((ROOT/'index.html').read_text(encoding='utf-8'))
        self.assertEqual(len(parser.scripts),1)
        tag=parser.scripts[0];digest=hashlib.sha256((ROOT/'app.js').read_bytes()).digest()
        self.assertEqual(tag['src'],'/app.js?v='+digest.hex())
        self.assertEqual(tag['integrity'],'sha256-'+base64.b64encode(digest).decode())
        self.assertIn('defer',tag)

    def test_page_references_the_versioned_same_origin_svg(self):
        page_status, page, _ = self.get('/')
        self.assertEqual(page_status, 200)
        parser = Assets()
        parser.feed(page.decode('utf-8'))
        self.assertEqual(len(parser.images), 1)
        source = parser.images[0]['src']
        self.assertEqual(source, '/mascot.svg?v=' + APPROVED_MASCOT_SHA256)

        status, body, headers = self.get(source)
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'image/svg+xml')
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(body, (ROOT / 'mascot.svg').read_bytes())
        self.assertEqual(hashlib.sha256(body).hexdigest(), APPROVED_MASCOT_SHA256)

        drawing = ElementTree.fromstring(body)
        self.assertEqual(drawing.tag, '{http://www.w3.org/2000/svg}svg')
        self.assertEqual(drawing.get('viewBox'), '0 0 320 240')
        allowed = {'svg', 'title', 'desc', 'defs', 'g', 'path', 'circle', 'use',
                   'radialGradient', 'linearGradient', 'stop'}
        for element in drawing.iter():
            self.assertIn(element.tag.rsplit('}', 1)[-1], allowed)
            for name, value in element.attrib.items():
                self.assertFalse(name.lower().startswith('on'))
                if name.rsplit('}', 1)[-1] == 'href':
                    self.assertTrue(value.startswith('#'))
