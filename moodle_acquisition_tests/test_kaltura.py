from contextlib import contextmanager
from dataclasses import asdict
import io
import json
from pathlib import Path
import subprocess
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from moodle_acquisition.auth import MoodleError
from moodle_acquisition.kaltura import (
    acquire_kaltura_audio, capture_manifest, extract_entry_id, is_target_manifest,
    lowest_bandwidth_manifest, select_lowest_bandwidth_variant,
)
from moodle_acquisition.models import Resource

PAGE = 'https://kaltura.semmelweis.hu/media/example/1_example'
# Synthetic endpoint shape only: no live hosts, session values or signatures.
MANIFEST = 'https://media.example.test/playManifest/entryId/1_example/format/applehttp/a.m3u8'


class VariantSelectionTests(unittest.TestCase):
    MASTER = '''#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=721887,RESOLUTION=1920x1080
high/index.m3u8?token=SYNTHETIC_HIGH
#EXT-X-STREAM-INF:BANDWIDTH=224913,RESOLUTION=640x360
low/index.m3u8?token=SYNTHETIC_LOW
'''
    CHILD = '#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\nsegment.ts\n'

    def test_lowest_same_origin_variant_selected(self):
        result = select_lowest_bandwidth_variant(MANIFEST, self.MASTER)
        self.assertEqual(result, 'https://media.example.test/playManifest/entryId/1_example/format/applehttp/low/index.m3u8?token=SYNTHETIC_LOW')

    def test_cross_origin_and_non_https_children_rejected(self):
        playlist = '''#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=1
https://evil.test/steal.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2
http://media.example.test/insecure.m3u8
'''
        with self.assertRaises(ValueError):
            select_lowest_bandwidth_variant(MANIFEST, playlist)

    def test_validated_child_is_returned(self):
        with patch('moodle_acquisition.kaltura._read_playlist', side_effect=[self.MASTER, self.CHILD]) as read:
            result = lowest_bandwidth_manifest(MANIFEST)
        self.assertIn('/low/index.m3u8', result)
        self.assertEqual(read.call_count, 2)

    def test_malformed_or_non_media_child_falls_back_without_leaking(self):
        secret = MANIFEST + '?ks=SYNTHETIC_SECRET'
        with patch('moodle_acquisition.kaltura._read_playlist', side_effect=[self.MASTER, '#EXTM3U\n']):
            result = lowest_bandwidth_manifest(secret)
        self.assertEqual(result, secret)

    def test_cancellation_stops_before_fetch(self):
        with patch('moodle_acquisition.kaltura._read_playlist') as read:
            with self.assertRaisesRegex(MoodleError, 'cancelled'):
                lowest_bandwidth_manifest(MANIFEST, cancelled=lambda: True)
        read.assert_not_called()


class CaptureTests(unittest.TestCase):
    def setUp(self):
        # Offline tests do not require the optional Playwright installation.
        root = ModuleType('playwright')
        api = ModuleType('playwright.sync_api')
        api.sync_playwright = Mock()
        root.sync_api = api
        modules = patch.dict('sys.modules', {'playwright': root, 'playwright.sync_api': api})
        modules.start()
        self.addCleanup(modules.stop)

    def test_url_validation(self):
        self.assertEqual(extract_entry_id(PAGE), '1_example')
        for bad in (PAGE.replace('https:', 'http:'), PAGE + '?extra=synthetic',
                    PAGE.replace('/media/', '/other/'), PAGE.replace('1_example', 'invalid'),
                    PAGE.replace('kaltura.semmelweis.hu', 'kaltura.semmelweis.hu.evil.test'),
                    PAGE.replace('https://', 'https://user@')):
            with self.assertRaises(MoodleError):
                extract_entry_id(bad)

    def test_manifest_selection(self):
        self.assertTrue(is_target_manifest(MANIFEST, '1_example'))
        for bad in (MANIFEST + '?responseFormat=jsonp', MANIFEST + '?callback=',
                    MANIFEST + '?responseFormat=JSONP', MANIFEST.replace('1_example', '1_other'),
                    MANIFEST.replace('/a.m3u8', '/metadata.json')):
            self.assertFalse(is_target_manifest(bad, '1_example'))

    def setup_browser(self, destination=MANIFEST, status=200):
        manager = Mock()
        manager.__enter__ = Mock(return_value=manager)
        manager.__exit__ = Mock(return_value=False)
        browser = manager.chromium.launch.return_value
        context = browser.new_context.return_value
        page = context.new_page.return_value
        page.frames = []
        if destination:
            page.goto.side_effect = lambda *a, **k: context.on.call_args.args[1](
                SimpleNamespace(status=status, url=destination))
        return manager, browser, context, page

    @patch.dict('os.environ', {'DEBUG': '', 'PWDEBUG': ''})
    def test_capture_yields_in_memory_browser_stays_open(self):
        manager, browser, context, page = self.setup_browser()
        with patch('playwright.sync_api.sync_playwright', return_value=manager):
            with capture_manifest(PAGE, '1_example') as manifest:
                self.assertEqual(manifest, MANIFEST)
                browser.close.assert_not_called()
                context.close.assert_not_called()
            browser.close.assert_called_once()
            context.close.assert_called_once()
        self.assertTrue(manager.chromium.launch.call_args.kwargs['headless'])

    @patch.dict('os.environ', {'DEBUG': '', 'PWDEBUG': ''})
    def test_timeout_and_failed_response_cleanup(self):
        manager, browser, context, _ = self.setup_browser(status=403)
        with patch('playwright.sync_api.sync_playwright', return_value=manager), \
                patch('moodle_acquisition.kaltura.time.monotonic', side_effect=[0, 0, 2]):
            with self.assertRaisesRegex(MoodleError, 'timeout'):
                with capture_manifest(PAGE, '1_example', timeout_seconds=1):
                    self.fail('Failed response must not be captured')
        browser.close.assert_called_once()
        context.close.assert_called_once()

    @patch.dict('os.environ', {'DEBUG': '', 'PWDEBUG': ''})
    def test_error_redacted_browser_closed(self):
        manager, browser, context, _ = self.setup_browser()
        context.new_page.side_effect = RuntimeError(MANIFEST)
        with patch('playwright.sync_api.sync_playwright', return_value=manager):
            with self.assertRaises(MoodleError) as error:
                with capture_manifest(PAGE, '1_example'):
                    pass
        self.assertNotIn(MANIFEST, str(error.exception))
        context.close.assert_called_once()
        browser.close.assert_called_once()

    @patch.dict('os.environ', {'DEBUG': '', 'PWDEBUG': ''})
    def test_visible_mode_and_cleanup_when_consumer_fails(self):
        manager, browser, context, _ = self.setup_browser()
        with patch('playwright.sync_api.sync_playwright', return_value=manager):
            with self.assertRaises(MoodleError):
                with capture_manifest(PAGE, '1_example', visible=True):
                    raise MoodleError('Consumer failed safely')
        self.assertFalse(manager.chromium.launch.call_args.kwargs['headless'])
        context.close.assert_called_once()
        browser.close.assert_called_once()

    @patch.dict('os.environ', {'DEBUG': '', 'PWDEBUG': ''})
    def test_playback_trigger_after_navigation_error(self):
        manager, browser, context, page = self.setup_browser(destination=None)
        page.frames = [Mock()]
        page.goto.side_effect = RuntimeError('synthetic navigation failure')
        page.wait_for_timeout.side_effect = lambda *a: context.on.call_args.args[1](
            SimpleNamespace(status=200, url=MANIFEST))
        with patch('playwright.sync_api.sync_playwright', return_value=manager):
            with capture_manifest(PAGE, '1_example') as manifest:
                self.assertEqual(manifest, MANIFEST)
        page.frames[0].evaluate.assert_called_once()
        context.close.assert_called_once()

    @patch.dict('os.environ', {'DEBUG': 'synthetic'})
    def test_debug_logging_blocks_capture(self):
        with self.assertRaisesRegex(MoodleError, 'DEBUG'):
            with capture_manifest(PAGE, '1_example'):
                pass


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.destination = Path(self.directory.name) / 'lecture.mp3'
        self.item = Resource('Example', PAGE, 'kaltura', metadata={'entry_id': '1_example'})
        self.captures = []
        self.active = False

        @contextmanager
        def capture(*args, **kwargs):
            self.captures.append(len(self.captures) + 1)
            self.active = True
            try:
                yield MANIFEST + f'?attempt={len(self.captures)}'
            finally:
                self.active = False

        self.capture = patch('moodle_acquisition.kaltura.capture_manifest', side_effect=capture).start()
        self.variant = patch('moodle_acquisition.kaltura.lowest_bandwidth_manifest',
                             side_effect=lambda url, **kwargs: url).start()
        self.which = patch('moodle_acquisition.kaltura.shutil.which', return_value='ffmpeg').start()
        self.run = patch('moodle_acquisition.kaltura.subprocess.run', side_effect=self.success).start()
        self.addCleanup(patch.stopall)

    def success(self, command, **kwargs):
        self.assertTrue(self.active)
        Path(command[-1]).write_bytes(b'ID3synthetic-audio')
        return SimpleNamespace(returncode=0, stderr=b'')

    def test_audio_only_finalization_and_no_clipboard(self):
        with patch.dict('os.environ', {'FFREPORT': 'synthetic'}):
            result = acquire_kaltura_audio(self.item, self.destination)
        self.assertEqual(result, self.destination)
        self.assertEqual(result.read_bytes(), b'ID3synthetic-audio')
        self.assertEqual(list(self.destination.parent.iterdir()), [result])
        args, kwargs = self.run.call_args.args[0], self.run.call_args.kwargs
        self.assertEqual(args[0], 'ffmpeg')
        self.assertIn('-vn', args)
        self.assertEqual(args[args.index('-map') + 1], '0:a:0')
        self.assertEqual(args[args.index('-c:a') + 1], 'libmp3lame')
        self.assertFalse(kwargs['shell'])
        self.assertNotIn('FFREPORT', kwargs['env'])
        self.assertEqual(kwargs['stderr'], subprocess.PIPE)
        self.assertEqual(kwargs['stdout'], subprocess.DEVNULL)
        self.assertEqual(self.run.call_count, 1)
        self.variant.assert_called_once()
        self.assertNotIn('playManifest', json.dumps(asdict(self.item)))

    def test_collision(self):
        self.destination.write_bytes(b'existing')
        result = acquire_kaltura_audio(self.item, self.destination)
        self.assertEqual(result.name, 'lecture (1).mp3')
        self.assertEqual(self.destination.read_bytes(), b'existing')

    def test_non_authorization_failure_no_retry_and_no_output(self):
        self.run.return_value = SimpleNamespace(returncode=1, stderr=MANIFEST.encode())
        self.run.side_effect = None
        with self.assertRaises(MoodleError) as error:
            acquire_kaltura_audio(self.item, self.destination)
        self.assertNotIn(MANIFEST, str(error.exception))
        self.assertEqual(self.capture.call_count, 1)
        self.assertEqual(list(self.destination.parent.iterdir()), [])

    def test_one_fresh_capture_retry(self):
        calls = []
        def run(command, **kwargs):
            calls.append(command[command.index('-i') + 1])
            if len(calls) == 1:
                Path(command[-1]).write_bytes(b'partial')
                return SimpleNamespace(returncode=1, stderr=b'HTTP 403 Forbidden')
            return self.success(command, **kwargs)
        self.run.side_effect = run
        self.assertTrue(acquire_kaltura_audio(self.item, self.destination).exists())
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(calls[0], calls[1])
        self.assertEqual(len(list(self.destination.parent.iterdir())), 1)

    def test_retry_stops_and_redacts(self):
        self.run.side_effect = lambda *a, **k: SimpleNamespace(returncode=1, stderr=b'403 ' + MANIFEST.encode())
        with self.assertRaisesRegex(MoodleError, 'one fresh-manifest retry') as error:
            acquire_kaltura_audio(self.item, self.destination)
        self.assertEqual(self.capture.call_count, 2)
        self.assertNotIn(MANIFEST, str(error.exception))
        self.assertEqual(list(self.destination.parent.iterdir()), [])

    def test_missing_ffmpeg(self):
        self.which.return_value = None
        with self.assertRaisesRegex(MoodleError, 'FFmpeg was not found'):
            acquire_kaltura_audio(self.item, self.destination)
        self.capture.assert_not_called()

    def test_non_kaltura_rejected(self):
        self.item.kind = 'pdf'
        with self.assertRaisesRegex(MoodleError, 'requires a Kaltura'):
            acquire_kaltura_audio(self.item, self.destination)
        self.capture.assert_not_called()

    def test_mismatched_entry_id(self):
        self.item.metadata['entry_id'] = '1_other'
        with self.assertRaisesRegex(MoodleError, 'does not match'):
            acquire_kaltura_audio(self.item, self.destination)

    def test_subprocess_timeout_redacted(self):
        self.run.side_effect = subprocess.TimeoutExpired(['ffmpeg', MANIFEST], 1)
        with self.assertRaisesRegex(MoodleError, 'timed out') as error:
            acquire_kaltura_audio(self.item, self.destination)
        self.assertNotIn(MANIFEST, str(error.exception))
        self.assertEqual(list(self.destination.parent.iterdir()), [])

    def test_empty_output_rejected(self):
        self.run.side_effect = lambda *a, **k: SimpleNamespace(returncode=0, stderr=b'')
        with self.assertRaisesRegex(MoodleError, 'no audio'):
            acquire_kaltura_audio(self.item, self.destination)
        self.assertFalse(self.destination.exists())

    def test_cli_direct_skips_moodle(self):
        from moodle_acquisition.__main__ import main
        with patch('sys.argv', ['moodle_acquisition', 'kaltura-audio', PAGE, '--output', str(self.destination.parent)]), \
                patch('moodle_acquisition.__main__.MoodleClient.connect') as connect, \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            main()
        connect.assert_not_called()
        self.assertNotIn('playManifest', output.getvalue())
        self.assertTrue((self.destination.parent / '1_example.mp3').exists())


if __name__ == '__main__':
    unittest.main()
