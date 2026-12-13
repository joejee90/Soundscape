"""Check the animation paths seen in the Pocket Deck crash reports."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sd = Path(__file__).resolve().parents[1] / 'sd'
spec = importlib.util.spec_from_file_location('soundscape', sd / 'py/soundscape.py')
app = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {k: Mock() for k in ('audio', 'codec_config', 'pdeck', 'esclib')}):
    spec.loader.exec_module(app)


class WriterAnimation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'soundwriter.md'
        artwork = sd / 'soundscape'
        for context in (
            patch.object(app, 'SPLASH_PATH', str(artwork / 'splash.xbmr')),
            patch.object(app, 'SCENE_PATH', str(artwork / 'moon-scape.xbmr')),
            patch.object(app, 'STATE', str(self.path.with_suffix('.json'))),
            patch.object(app, 'WRITER_PATH', str(self.path)),
            patch.object(app, 'ERROR_LOG', str(self.path.with_suffix('.log'))),
            patch.object(time, 'ticks_ms', return_value=0, create=True),
        ):
            context.start()
            self.addCleanup(context.stop)
        self.screen = Mock()
        self.screen.poll.return_value = True
        self.engine = Mock(output=True, live=False, room_direct=False, mic=False)
        self.engine.pcm.next_tick = 0

    def test_expiry_preserves_callback_snapshot_and_later_landings(self):
        writer = app.Soundwriter(self.screen)
        self.assertEqual([img[1] for img in writer.splash], list(app.SPLASH_WIDTHS))
        self.assertEqual(writer.splash[0][4], 10)
        a, b, c = [SimpleNamespace(impact=t) for t in (1800, 1450, 1500)]
        old = writer.drops = (a, b, c)
        self.assertIs(writer.visible(2249), old)
        self.assertEqual(writer.visible(2250), (a, c))
        self.assertEqual(old, (a, b, c))
        self.assertEqual(writer.visible(2600), ())

    def test_long_custom_splash_finishes_after_letter(self):
        with patch.object(app, 'read_splash', return_value=[('Splash', 32, 16, b'', 12)]):
            writer = app.Soundwriter(self.screen)
        writer.drops = (SimpleNamespace(impact=0),)
        self.assertTrue(writer.visible(959))
        self.assertFalse(writer.visible(960))

    def test_splash_startup_error_uses_builtin_ripple(self):
        with patch.object(app, 'scale_splash', side_effect=NotImplementedError('opcode')):
            ui = app.App(SimpleNamespace(v=self.screen), self.engine)
        self.assertIsNone(ui.writer.splash)
        self.assertEqual(ui.page, 'scene')
        self.screen.read_nb_bytes.return_value = (1, b'A')
        ui.writer.poll(True, 0, True)
        drop = ui.writer.drops[0]
        ui.clock = drop.impact
        ui.prepare()
        ui.draw()
        self.assertTrue(self.screen.draw_line.called)
        self.assertTrue(self.path.read_bytes().endswith(b'A'))

    def test_frame_error_preserves_text_and_arp(self):
        ui = app.App(SimpleNamespace(v=self.screen), self.engine)
        ui.s['mode'] = app.MODE_WRITER
        self.screen.read_nb_bytes.return_value = (2, b'ab')
        ui.keyboard(True)
        failure = TypeError('function takes 3 positional arguments but 2 were given')
        with patch.object(ui.writer, 'visible', side_effect=failure) as check:
            ui.prepare()
            ui.clock += 40
            self.screen.read_nb_bytes.return_value = (1, b'c')
            ui.keyboard(True)
            ui.prepare()
            check.assert_called_once()
        self.assertFalse(ui.writer.animate)
        self.assertFalse(ui.frame[3])
        self.assertEqual(ui.page, 'scene')
        self.engine.quiet.assert_not_called()
        for i in range(3):
            self.engine.pcm.next_tick = i * app.BLOCK
            ui.writer.step(self.engine, ui.s, ui.clock)
        self.assertEqual(self.engine.writer_step.call_count, 3)
        ui.show_menu()
        self.assertTrue(self.path.read_bytes().endswith(b'abc'))
