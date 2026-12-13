"""Run with python3 -m unittest discover -s tests on a development machine."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

source = Path(__file__).resolve().parents[1] / 'sd/py/soundscape.py'
spec = importlib.util.spec_from_file_location('soundscape', source)
app = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {name: Mock() for name in ('audio', 'codec_config', 'pdeck', 'esclib')}):
    spec.loader.exec_module(app)


class Levels(unittest.TestCase):
    def setUp(self):
        with patch.object(app.Engine, 'setup'):
            self.e = app.Engine()
        self.e.chorus = 1

    def balance(self, value):
        state = app.settings({'effects': {'arp_balance': value}})
        self.e.update_effect(state, 'arp_balance')

    def test_balance_retains_solo_gain_and_displayed_ratio(self):
        for index, patch in enumerate(app.PATCHES):
            e = self.e
            e.patch_index = index
            e.play_mode = app.MODE_DRONE
            held, double = e.voice_gain(patch, 0), e.chorus_level()
            e.play_mode = app.MODE_ARP
            arp = e.voice_gain(patch, app.ARP_FIRST)
            for e.play_mode in app.LAYERED_MODES:
                for value in range(101):
                    self.balance(value)
                    a = e.voice_gain(patch, app.ARP_FIRST) / arp
                    c = e.voice_gain(patch, 0) / held
                    self.assertAlmostEqual(max(a, c), 1)
                    self.assertAlmostEqual(100 * a / (a+c), value)
                    self.assertAlmostEqual(e.chorus_level() / double, c)

    def test_master_and_synth_are_independent(self):
        e = self.e
        e.mix = Mock()
        e.output = True
        e.play_mode = app.MODE_WRITER
        e.set_level(100)
        e.mix.set_params.assert_called_once_with(1, 0, 150)
        e.set_synth_level(0)
        self.assertEqual(e.voice_gain(app.PATCHES[0], 0), 0)
        self.assertEqual(e.voice_gain(app.PATCHES[0], app.ARP_FIRST), 0)
        self.assertEqual(e.chorus_level(), 0)
        self.assertEqual(e.level, 1)
        self.assertEqual(e.mic_mix, 0.58)

    def test_clip_remembers_level_across_restarts(self):
        graph = Mock()
        clip = app.PCMClip(graph)
        clip.set_level(80)
        graph.control.assert_not_called()
        clip.play()
        graph.control.assert_called_with(app.DSP_SAMPLE, app.DSP_ON, 0.8)
        clip.set_level(25)
        graph.control.assert_called_with(app.DSP_SAMPLE, app.DSP_VOLUME, 0.25, milliseconds=90)
        clip.stop_all()
        clip.play()
        graph.control.assert_called_with(app.DSP_SAMPLE, app.DSP_ON, 0.25)

    def test_upgrade_and_resave(self):
        for old_level in (1, 5, 10, 100):
            old = dict(preset_version=3, mode=app.MODE_WRITER, patch=7, level=old_level)
            new = app.settings(old, stored=True)
            self.assertEqual(new['level'], min(old_level, 5))
            self.assertEqual(old['level'], old_level)
            self.assertEqual((new['mode'], new['patch']), (app.MODE_WRITER, 7))
            new.update(level=100, synth_level=60, sample_level=40)
            self.assertEqual(app.settings(new, stored=True), new)
