import unittest
from unittest.mock import Mock

from moodle_acquisition.auth import BASE, MoodleError
from moodle_acquisition.client import MoodleClient
from moodle_acquisition.parsing import lectures, resource


def page(body='', location=None):
    r = Mock()
    r.status_code = 302 if location else 200
    r.headers = {'Location': location} if location else {}
    r.text = '<a href="/moodle/login/logout.php">Logout</a>' + body
    r.__enter__ = Mock(return_value=r)
    r.__exit__ = Mock(return_value=False)
    return r


SUBSECTION = '''<ul><li class="activity modtype_subsection" data-cmid="10"
data-title="Lecture one"><a href="/moodle/course/view.php?id=42">Course</a>
<a href="/moodle/course/section.php?id=99">Lecture one</a><ul>
<li class="activity modtype_resource" data-cmid="11"><a href="/moodle/mod/resource/view.php?id=11">Slides</a></li>
<li class="activity modtype_url" data-cmid="12"><a href="/moodle/mod/url/view.php?id=12">Video</a></li>
</ul></li><li class="activity modtype_resource" data-cmid="13" data-title="Standalone">
<a href="/moodle/pluginfile.php/1/other.pdf">Other</a></li></ul>'''


class ResolutionTests(unittest.TestCase):
    def client(self, *responses):
        session = Mock()
        session.request.side_effect = responses
        return MoodleClient(session)

    def item(self, path='mod/url/view.php?id=1'):
        return resource('Resource', BASE + path)

    def test_subsection_ownership(self):
        found = lectures(SUBSECTION, BASE)
        self.assertEqual([l.title for l in found], ['Lecture one', 'Standalone'])
        self.assertEqual(len(found[0].resources), 2)

    def test_resource_pdf(self):
        c = self.client(page('<main role="main"><object data="/moodle/pluginfile.php/1/slides.pdf"></object></main>'))
        self.assertEqual(c.resolve_resource(self.item('mod/resource/view.php?id=1'))[0].kind, 'pdf')

    def test_url_redirect_kaltura_not_fetched(self):
        c = self.client(page(location='https://kaltura.semmelweis.hu/media/example/1_example'))
        found = c.resolve_resource(self.item())
        self.assertEqual(found[0].kind, 'kaltura')
        self.assertEqual(found[0].metadata['entry_id'], '1_example')
        self.assertEqual(c.session.request.call_count, 1)
        self.assertFalse(c.session.request.call_args.kwargs['allow_redirects'])

    def test_url_html_external(self):
        c = self.client(page('<div class="urlworkaround"><a href="https://example.org/article">Open</a></div>'))
        self.assertEqual(c.resolve_resource(self.item())[0].url, 'https://example.org/article')
        self.assertEqual(c.session.request.call_count, 1)

    def test_chain(self):
        c = self.client(page(location='/moodle/mod/resource/view.php?id=2'),
                        page(location='/moodle/pluginfile.php/1/slides.pdf'))
        self.assertEqual(c.resolve_resource(self.item())[0].kind, 'pdf')

    def test_cycle(self):
        c = self.client(page(location='/moodle/mod/url/view.php?id=2'),
                        page(location='/moodle/mod/url/view.php?id=1'))
        self.assertEqual(c.resolve_resource(self.item()), [])
        self.assertEqual(c.session.request.call_count, 2)

    def test_limits(self):
        for options in ({'max_depth': 1}, {'max_resources': 1}):
            c = self.client(page(location='/moodle/mod/url/view.php?id=2'))
            with self.assertRaisesRegex(MoodleError, 'limit'):
                c.resolve_resource(self.item(), **options)

    def test_two_wrappers_same_terminal(self):
        c = self.client(page(location='/moodle/pluginfile.php/1/a.pdf'),
                        page(location='/moodle/pluginfile.php/1/a.pdf'))
        found = c.resolve_resources([self.item(), self.item('mod/url/view.php?id=2')])
        self.assertEqual(len(found), 1)

    def test_normalized_query_safety(self):
        c = self.client(page(location='https://example.org/article?unapproved=synthetic#fragment'))
        self.assertEqual(c.resolve_resource(self.item())[0].url, 'https://example.org/article')

    def test_parent_terminal_resources(self):
        c = self.client(page(location='/moodle/pluginfile.php/1/a.pdf'),
                        page(location='https://kaltura.semmelweis.hu/media/example/1_example'))
        found = lectures(SUBSECTION, BASE)
        found[0].resources = c.resolve_resources(found[0].resources)
        self.assertEqual([r.kind for r in found[0].resources], ['pdf', 'kaltura'])

    def test_meta_refresh(self):
        c = self.client(page('<meta http-equiv="refresh" content="0; url=https://example.org/article">'))
        self.assertEqual(c.resolve_resource(self.item())[0].url, 'https://example.org/article')

    def test_embed_destination(self):
        c = self.client(page('<main role="main"><iframe src="https://example.org/article"></iframe></main>'))
        self.assertEqual(c.resolve_resource(self.item())[0].kind, 'generic_link')

    def test_external_wrapper_lookalike_not_fetched(self):
        c = self.client()
        found = c.resolve_resource(resource('External', 'https://example.org/mod/url/view.php?id=1'))
        self.assertEqual(found[0].kind, 'generic_link')
        c.session.request.assert_not_called()

    def test_content_preferred_over_navigation(self):
        c = self.client(page('''<main role="main"><a href="https://example.org/navigation">Nav</a>
        <div class="urlworkaround"><a href="https://example.org/article">Open</a></div></main>'''))
        self.assertEqual([r.url for r in c.resolve_resource(self.item())], ['https://example.org/article'])

    def test_section_container(self):
        c = self.client(page('''<main role="main"><li class="section" data-sectionid="9">
        <a href="/moodle/pluginfile.php/1/a.pdf">Slides</a></li>
        <li class="section" data-sectionid="8"><a href="https://example.org/other">Other</a></li></main>'''))
        self.assertEqual([r.kind for r in c.resolve_resource(self.item('course/section.php?id=9'))], ['pdf'])

    def test_empty_folder(self):
        c = self.client(page('<div class="foldertree"></div>'))
        self.assertEqual(c.resolve_resource(self.item('mod/folder/view.php?id=1')), [])

    def test_login_redirect_is_error(self):
        c = self.client(page(location='/moodle/login/index.php'))
        with self.assertRaisesRegex(MoodleError, 'authentication'):
            c.resolve_resource(self.item())

    def test_direct_terminals_do_not_make_requests(self):
        c = self.client()
        items = [resource('Slides', BASE + 'pluginfile.php/1/a.pdf'),
                 resource('Video', 'https://kaltura.semmelweis.hu/media/example/1_example'),
                 resource('Live', 'https://zoom.us/j/123')]
        self.assertEqual([r.kind for r in c.resolve_resources(items)], ['pdf', 'kaltura', 'zoom'])
        c.session.request.assert_not_called()


if __name__ == '__main__':
    unittest.main()
