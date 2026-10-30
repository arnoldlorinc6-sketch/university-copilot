import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from moodle_acquisition.auth import BASE, MoodleError, authenticated, login, request
from moodle_acquisition.client import MoodleClient
from moodle_acquisition.download import download_file, safe_filename
from moodle_acquisition.models import Course, LectureArea
from moodle_acquisition.parsing import areas, courses, lectures, resource, stable_url

COURSE = Course(42, "Example", BASE + "course/view.php?id=42")
LOGGED_IN = '<a href="/moodle/login/logout.php">Logout</a>'
FRAGMENT = '''<ul><li class="activity modtype_label" data-modtype="label"
 data-cmid="101" data-contextid="202" data-title="Lecture one">
 <a href="/moodle/pluginfile.php/1/slides.PDF?forcedownload=1">Slides</a>
 <a href="https://university.zoom.us/j/123">Live</a>
 <a href="https://kaltura.semmelweis.hu/media/example/1_example">Recording</a>
 </li><li class="activity" data-modtype="label" data-title="Future lecture"></li>
 <li class="activity"></li><li>Helper</li></ul>'''


def response(html="", url=BASE, content=b"%PDF-example", content_type="application/pdf"):
    r = Mock()
    r.text, r.url = html, url
    r.status_code = 200
    r.headers = {"Content-Type": content_type}
    r.iter_content.return_value = iter([content])
    r.__enter__ = Mock(return_value=r)
    r.__exit__ = Mock(return_value=False)
    return r


class ParsingTests(unittest.TestCase):
    def test_courses(self):
        html = '''<a href="/moodle/course/view.php?id=42">Example</a>
        <a href="/moodle/course/view.php?id=42">Duplicate</a>
        <a href="/moodle/course/index.php?categoryid=2">Faculty</a>
        <a href="https://elsewhere.test/moodle/course/view.php?id=9">External</a>'''
        self.assertEqual(courses(html, BASE), [COURSE])

    def test_candidates_and_unresolved_tiles(self):
        html = '''<li class="section" id="section-2"><h3>Előadások</h3></li>
        <li class="section" id="section-8"><h3>Korábbi előadások</h3></li>
        <div class="tile" id="tile-3"><h3>Lectures</h3></div>'''
        candidates = areas(html, COURSE)
        self.assertEqual(len(candidates), 3)
        self.assertEqual(candidates[0].dom_id, "section-2")
        self.assertIsNone(candidates[2].section_id)
        self.assertIsNotNone(candidates[2].unresolved)

    def test_explicit_tile_metadata(self):
        html = '<div class="tile" data-sectionid="55" data-contextid="66"><h3>Előadások</h3></div>'
        area = areas(html, COURSE)[0]
        self.assertEqual((area.section_id, area.context_id), (55, 66))
        self.assertIsNone(area.unresolved)

    def test_tile_joins_hidden_section_by_number(self):
        html = '''<div class="tile" id="tile-4" data-section="4"
        data-contextid="66"><h3>Lectures</h3></div>
        <li class="section" id="section-4" data-section="4" data-sectionid="55"></li>
        <li class="section" data-section="5" data-sectionid="77"></li>'''
        candidates = areas(html, COURSE)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].section_id, 55)
        self.assertIsNone(candidates[0].unresolved)

    def test_conflicting_hidden_section_ids_stay_unresolved(self):
        html = '''<div class="tile" data-section="4" data-contextid="66"><h3>Lectures</h3></div>
        <li class="section" data-section="4" data-sectionid="55"></li>
        <li class="section" data-section="4" data-sectionid="77"></li>'''
        self.assertIsNone(areas(html, COURSE)[0].section_id)

    def test_ambiguous_contexts_not_guessed(self):
        html = '''<script>var a={"contextid":3},b={"contextid":4};</script>
        <div class="tile" data-sectionid="55"><h3>Lectures</h3></div>'''
        self.assertIsNone(areas(html, COURSE)[0].context_id)

    def test_parent_association_and_helpers(self):
        found = lectures(FRAGMENT, BASE)
        self.assertEqual(len(found), 2)
        self.assertEqual([r.kind for r in found[0].resources], ["pdf", "zoom", "kaltura"])
        self.assertEqual(found[0].resources[2].metadata, {"entry_id": "1_example"})
        self.assertEqual(found[1].resources, [])
        self.assertIsNone(found[0].date)

    def test_standard_activity_metadata(self):
        found = lectures('<li class="activity modtype_resource" id="module-44"><span class="instancename">Slides</span></li>', BASE)
        self.assertEqual(found[0].cmid, 44)
        self.assertEqual(found[0].title, "Slides")

    def test_classification(self):
        for extension in ("pdf", "ppt", "pptx", "mp3"):
            self.assertEqual(resource("Misleading text", BASE + "pluginfile.php/1/f." + extension).kind, extension)
        self.assertEqual(resource("", BASE + "pluginfile.php/1/file.zip").kind, "generic_file")
        self.assertEqual(resource("", "https://zoom.us.evil.test/j/1").kind, "generic_link")
        self.assertIsNone(resource("", "javascript:alert(1)"))
        self.assertIsNone(resource("", "https://cdn.example.test/video.m3u8"))

    def test_url_allowlist(self):
        self.assertEqual(stable_url(BASE + "course/view.php?id=42&unknown=omit#fragment"), COURSE.url)

    def test_visible_url_text_is_also_sanitized(self):
        url = "https://university.zoom.us/j/123?unknown=omit"
        item = resource(url, url)
        self.assertEqual(item.title, "https://university.zoom.us/j/123")
        self.assertEqual(item.url, item.title)

    def test_safe_names(self):
        self.assertEqual(safe_filename(BASE + "pluginfile.php/1/a%20b.pdf"), "a b.pdf")
        self.assertEqual(safe_filename(BASE, 'attachment; filename="../../CON.pdf"'), "_CON.pdf")
        self.assertEqual(safe_filename(BASE, "attachment; filename*=UTF-8''lecture%20one.pdf"), "lecture one.pdf")
        self.assertEqual(safe_filename(BASE + "pluginfile.php/1/.."), "download")
        self.assertNotIn(":", safe_filename(BASE + "pluginfile.php/1/a:b.pdf"))


class ClientTests(unittest.TestCase):
    def test_course_home_fallback(self):
        client = MoodleClient(Mock())
        client.html = Mock(side_effect=[LOGGED_IN,
            LOGGED_IN + '<a href="/moodle/course/view.php?id=42">Example</a>'])
        self.assertEqual(client.list_courses(), [COURSE])
        self.assertEqual([c.args[0] for c in client.html.call_args_list], [BASE + "my/", BASE])

    def test_empty_course_discovery_is_explicit(self):
        client = MoodleClient(Mock())
        client.html = Mock(return_value=LOGGED_IN)
        with self.assertRaises(MoodleError):
            client.list_courses()

    def test_auth_signal(self):
        self.assertTrue(authenticated(LOGGED_IN))
        self.assertFalse(authenticated('<div class="usermenu">Guest</div>'))

    @patch("moodle_acquisition.auth.load_dotenv")
    @patch.dict("os.environ", {"MOODLE_USERNAME": "synthetic-user", "MOODLE_PASSWORD": "synthetic-password"})
    @patch("moodle_acquisition.auth.requests.Session")
    def test_login_sequence(self, factory, _dotenv):
        # Runtime sentinels are synthetic, never captured live authentication material.
        session = factory.return_value
        session.request.side_effect = [
            response('<form method="post"><input name="username"><input name="password"><input name="AuthState" value="synthetic"></form>', url='https://seka.semmelweis.hu/simplesaml/module.php/core/loginuserpass.php'),
            response('<form action="https://itc.semmelweis.hu/Shibboleth.sso/SAML2/POST"><input name="SAMLResponse" value="synthetic"><input name="RelayState" value="synthetic"></form>'),
            response(), response(LOGGED_IN),
        ]
        self.assertIs(login(), session)
        self.assertEqual([c.args[0] for c in session.request.call_args_list], ["GET", "POST", "POST", "GET"])

    def test_request_error_redaction(self):
        import requests
        session = Mock()
        session.request.side_effect = requests.ConnectionError("sensitive diagnostic")
        with self.assertRaises(MoodleError) as error:
            request(session, "GET", BASE)
        self.assertNotIn("sensitive", str(error.exception))

    def test_tiles(self):
        session = Mock()
        r = response()
        r.json.return_value = [{"error": False, "data": {"html": FRAGMENT, "javascript": "ignored"}}]
        session.request.return_value = r
        client = MoodleClient(session)
        area = LectureArea("Lectures", "tiles", COURSE.url, 55, 66)
        html = '<script>var config={"sesskey":"synthetic"};</script>'
        self.assertEqual(client.tile_fragment(area, html), FRAGMENT)
        args = session.request.call_args.kwargs["json"][0]["args"]
        self.assertEqual(args["contextid"], 66)
        self.assertEqual(args["args"], [{"name": "sectionid", "value": 55}])
        for bad in ([], {}, [{"error": True}], [{"error": False, "data": {"html": 4}}]):
            r.json.return_value = bad
            with self.assertRaises(MoodleError):
                client.tile_fragment(area, html)

    def test_folder_and_standard_section(self):
        client = MoodleClient(Mock())
        client.html = Mock(side_effect=[
            '<li class="section" id="section-2"><h3>Lectures</h3><li class="activity modtype_folder" id="module-5"><a href="/moodle/mod/folder/view.php?id=5">Files</a></li></li>',
        ])
        client.session.request.side_effect = [
            response(LOGGED_IN + '<div class="foldertree"><a href="/moodle/pluginfile.php/1/slide.pdf">Slide</a><a href="/moodle/mod/folder/view.php?id=6">Subfolder</a></div>'),
            response(LOGGED_IN + '<div class="foldertree"><a href="/moodle/pluginfile.php/1/audio.mp3">Audio</a><a href="/moodle/mod/folder/view.php?id=5">Parent</a></div>'),
        ]
        found = client.list_lectures(COURSE, LectureArea("Lectures", "section", COURSE.url, dom_id="section-2"))
        self.assertEqual([r.kind for r in found[0].resources], ["pdf", "mp3"])
        self.assertEqual(client.html.call_count, 1)
        self.assertEqual(client.session.request.call_count, 2)

    def test_expired_page(self):
        session = Mock()
        session.request.return_value = response('<input name="password">')
        with self.assertRaises(MoodleError):
            MoodleClient(session).list_courses()


class DownloadTests(unittest.TestCase):
    url = BASE + "pluginfile.php/1/slide.pdf"

    def test_download_and_collision(self):
        session = Mock()
        session.request.side_effect = [response(url=self.url), response(url=self.url)]
        with tempfile.TemporaryDirectory() as folder:
            first = download_file(session, self.url, folder)
            second = download_file(session, self.url, folder)
            self.assertNotEqual(first, second)
            self.assertEqual(first.read_bytes(), b"%PDF-example")
            self.assertEqual(second.read_bytes(), b"%PDF-example")

    def test_html_and_login_rejected(self):
        for r in (response(url=self.url, content_type="text/html"),
                  response(url=BASE + "login/index.php"),
                  response(url=self.url, content=b"<html>Login</html>")):
            session = Mock()
            session.request.return_value = r
            with tempfile.TemporaryDirectory() as folder:
                with self.assertRaises(MoodleError):
                    download_file(session, self.url, folder)
                self.assertEqual(list(Path(folder).iterdir()), [])

    def test_partial_removed(self):
        def chunks():
            yield b"%PDF-example"
            raise OSError("synthetic failure")
        session = Mock()
        r = response(url=self.url)
        r.iter_content.return_value = chunks()
        session.request.return_value = r
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(MoodleError):
                download_file(session, self.url, folder)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_kaltura_rejected_before_request(self):
        session = Mock()
        with self.assertRaises(MoodleError):
            download_file(session, "https://kaltura.semmelweis.hu/media/test/1_example")
        session.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
