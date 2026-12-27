"""Offline tests. Do not start the controller, open sockets or write to sysfs."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from email.message import Message

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
if sys.platform.startswith('linux'):
    import engine


@unittest.skipUnless(sys.platform.startswith('linux'), 'fnOS runtime uses fcntl')
class EngineTests(unittest.TestCase):
    def test_gateway_routes(self):
        handler = object.__new__(engine.Handler)
        for route in ('/api/status', '/app/fanconsole/api/status?x=1'):
            handler.path = route
            self.assertEqual(handler.route(), '/api/status')
        handler.path = '/app/fanconsole/'
        self.assertEqual(handler.route(), '/')

    def test_missing_identity_denied(self):
        handler = object.__new__(engine.Handler)
        handler.headers = Message()
        self.assertFalse(handler.admin())
        with patch.object(handler, 'deny') as deny:
            handler.do_GET()
            handler.do_POST()
            self.assertEqual(deny.call_count, 2)

    def test_write_requires_page_verification(self):
        handler = object.__new__(engine.Handler)
        handler.headers = Message()
        handler.headers['Content-Type'] = 'application/json'
        handler.path = '/app/fanconsole/api/mode'
        with patch.object(handler, 'admin', return_value=True), patch.object(handler, 'send') as send:
            handler.do_POST()
            self.assertEqual(send.call_args.args[1], 409)

    def test_restart_does_not_resume_pause(self):
        with patch.object(engine, 'CONF') as config:
            config.read_text.return_value = '{"mode":"off","manual_duty":67}'
            controller = engine.Engine()
        self.assertEqual(controller.c['mode'], 'auto')
        self.assertEqual(controller.c['manual_duty'], 67)

    def test_pwm_fault_and_recovery(self):
        with patch.object(engine, 'CONF') as config:
            config.exists.return_value = False
            controller = engine.Engine()
        with patch.object(engine, 'temperatures', return_value=(42, 40)), \
                patch.object(engine, 'apply', side_effect=[OSError('mock'), 0]), \
                patch.object(engine, 'atomic'), patch.object(engine, 'log'):
            controller.tick()
            self.assertFalse(controller.state['pwm_ok'])
            self.assertIsNone(controller.state['duty'])
            controller.tick()
            self.assertTrue(controller.state['pwm_ok'])
            self.assertEqual(controller.state['duty'], 0)
