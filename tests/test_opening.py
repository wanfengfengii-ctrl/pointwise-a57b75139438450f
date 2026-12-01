import tempfile
import unittest

from tests.fixture import RehearsalRig, issue_request, q, sample_requests, scenario


class OpeningTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.rig = self.enterContext(RehearsalRig(directory))

    def test_open_and_seed_again(self):
        config = sample_requests()['config']
        identity = {'rehearsal_id': 'river'}
        seeded = self.rig.call('control', '/seed', identity)
        self.assertEqual(seeded['initial_level'], 0)
        self.rig.call('control', '/config', config)
        self.rig.reopen_control()
        self.assertEqual(self.rig.call('control', '/seed', identity), config)
        self.assertEqual(self.rig.call('control', '/config', params=identity), config)
        invalid = {**config, 'segments': [config['segments'][0]] * 2}
        error = self.rig.call('control', '/open', invalid, status=400)
        self.assertEqual(error['error'], 'INVALID_SEGMENTS')
        self.assertEqual(self.rig.call('control', '/config', params=identity), config)
        opened = self.rig.open_sample()
        self.assertEqual(opened, {**config, 'status': 'open'})
        self.assertEqual([item['id'] for item in opened['segments']], ['z', 'a', 'm'])
        self.rig.reopen_control()
        self.assertEqual(self.rig.open_sample(), opened)
        error = self.rig.call('control', '/open', {**config, 'initial_level': 9}, status=409)
        self.assertEqual(error['error'], 'OPENING_CONFLICT')
        self.assertEqual(self.rig.call('control', '/seed', identity), config)
        emitted = self.rig.tick(1)
        self.assertEqual(emitted['manual_level'], 1)
        self.assertEqual(emitted['total'], q(1))
        self.assertEqual(emitted['contributions'], [])

    def test_issue_fractional_preview(self):
        self.rig.open_sample()
        inputs = sample_requests()['fades']
        a = self.rig.call('control', '/preview', inputs[0]['preview'])
        b = self.rig.call('control', '/preview', inputs[1]['preview'])
        expected = [q(0), q(3, 2), q(3), q(9, 2), q(6)]
        observed = [cell['value'] for cell in a['values']]
        self.assertEqual(observed, expected)
        issue_a = issue_request(a, 'A')
        first = self.rig.call('control', '/issue', issue_a)
        self.assertEqual(first['status'], 'issued')
        self.assertEqual(self.rig.call('control', '/issue', issue_a), first)
        self.rig.call('control', '/issue', issue_request(b, 'B'))
        conflict = self.rig.call('control', '/issue', issue_request(b, 'A'), status=409)
        self.assertEqual(conflict['error'], 'ISSUE_CONFLICT')
        self.rig.call('control', '/open', {**sample_requests()['config'], 'rehearsal_id': 'other'})
        foreign = self.rig.call('control', '/issue', {**issue_a, 'rehearsal_id': 'other'}, status=404)
        self.assertEqual(foreign['error'], 'PREVIEW_NOT_FOUND')
        one = self.rig.tick(1)
        two = self.rig.tick(2)
        self.assertEqual(one['total'], q(1))
        self.assertEqual(one['contributions'], [{
            'fade_id': 'A', 'preview_id': a['preview_id'], 'value': q(0), 'source': {'kind': 'plan'},
        }])
        self.assertEqual(two['manual_level'], 1)
        self.assertEqual(two['contributions'], [
            {'fade_id': 'A', 'preview_id': a['preview_id'], 'value': q(3, 2), 'source': {'kind': 'plan'}},
            {'fade_id': 'B', 'preview_id': b['preview_id'], 'value': q(2), 'source': {'kind': 'plan'}},
        ])
        self.assertEqual(two['total'], q(9, 2))
        self.assertEqual(self.rig.excerpt(1, 2)['frames'], [one, two])
        scenario(
            'v2', inputs, expected, observed, q(9, 2), two['total'],
            ['planning/curve.py', 'planning/delivery.py', 'play/admission.py', 'play/mix.py', 'play/output.py'],
            'A advances 6/4 per beat. At beat 2 add B=2 and manual=1 to A=3/2.',
        )

    def test_preview_is_silent_and_single_beat_uses_end_value(self):
        self.rig.open_sample()
        preview = self.rig.preview('river', 2, 2, 20, -3)
        self.assertEqual(preview['values'], [{'beat': 2, 'value': q(-3)}])
        self.assertEqual(self.rig.tick(1)['contributions'], [])
        self.rig.call('control', '/issue', issue_request(preview, 'single'))
        self.assertEqual(self.rig.tick(2)['total'], q(-2))
        last = self.rig.tick(3)
        self.assertEqual(last['contributions'], [])
        self.assertEqual(last['total'], q(1))

    def test_reject_reversed_span(self):
        self.rig.open_sample()
        original = self.rig.preview('river', 1, 3, 2, 4)
        initial_id = original['preview_id']
        self.rig.call('control', '/issue', issue_request(original, 'A'))
        error = self.rig.call('control', '/preview', {
            'rehearsal_id': 'river', 'start_beat': 5, 'end_beat': 2,
            'start_level': 1, 'end_level': 9,
        }, status=400)
        self.assertEqual(error['error'], 'REVERSED_SPAN')
        self.assertNotIn('preview_id', error)
        missing = self.rig.call('control', '/issue', {
            'rehearsal_id': 'river', 'preview_id': initial_id + 1, 'fade_id': 'B',
        }, status=404)
        self.assertEqual(missing['error'], 'PREVIEW_NOT_FOUND')
        loaded = self.rig.call('control', '/preview', params={'rehearsal_id': 'river', 'preview_id': initial_id})
        self.assertEqual(loaded, original)
        self.assertEqual(self.rig.tick(1)['total'], q(3))

    def test_tick_gap(self):
        self.rig.open_sample()
        first = self.rig.tick(1)
        self.assertEqual(self.rig.tick(3, status=409)['error'], 'WRONG_BEAT')
        self.assertEqual(self.rig.excerpt(1, 2, status=409)['error'], 'INCOMPLETE_EXCERPT')
        second = self.rig.tick(2)
        self.assertEqual(self.rig.tick(2, status=409)['error'], 'WRONG_BEAT')
        self.assertEqual(self.rig.tick(1, status=409)['error'], 'WRONG_BEAT')
        self.assertEqual(self.rig.excerpt(1, 2)['frames'], [first, second])
