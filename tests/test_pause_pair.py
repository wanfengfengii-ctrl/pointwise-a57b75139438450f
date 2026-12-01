import tempfile
import unittest
from unittest import mock

from tests.fixture import RehearsalRig, q, sample_requests


PAIR = {'rehearsal_id': 'river', 'pause_id': 'P1', 'fade_ids': ['A', 'B']}
STOP = {'rehearsal_id': 'river', 'fade_id': 'A', 'stop_id': 'S1'}
SCENE = {'rehearsal_id': 'river'}


def parts(frame):
    return {row['fade_id']: row['value'] for row in frame['contributions']}


def sources(frame):
    return {row['fade_id']: row['source'] for row in frame['contributions']}


def prepare(rig, short=False):
    rig.call('control', '/open', {**sample_requests()['config'], 'initial_level': 0})
    a = rig.sign('river', 'A', 1, 2 if short else 5, 2, 4 if short else 10)
    b = rig.sign('river', 'B', 1, 5, 10, 2)
    return {'A': a['preview_id'], 'B': b['preview_id']}


class PairPauseTests(unittest.TestCase):
    policy = 'heard'

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        patcher = mock.patch('play.pair.STOP_POLICY', self.policy)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.rig = self.enterContext(RehearsalRig(directory))

    def pair(self, body=PAIR, status=200, params=None):
        if params is not None and body is PAIR:
            body = None
        return self.rig.call('control', '/pause-pair', body, status=status, params=params)

    def check_window(self, frame, unrelated=None):
        expected = {'A': q(4), 'B': q(8), **(unrelated or {})}
        self.assertEqual(parts(frame), expected)
        for name in ('A', 'B'):
            self.assertEqual(
                (sources(frame)[name]['kind'], sources(frame)[name]['pause_id']),
                ('pair_pause', 'P1'),
            )

    def test_pair_fixes_two_beats_and_reopens(self):
        plans = prepare(self.rig)
        self.rig.sign('river', 'C', 3, 4, 10, 12)
        first = self.rig.tick(1)
        self.rig.call('playback', '/close', {**SCENE, 'close_id': 'old'})
        receipt = self.pair()
        self.assertEqual(
            {key: receipt[key] for key in ('status', 'rehearsal_id', 'pause_id', 'fade_ids')},
            {'status': 'confirmed', **PAIR},
        )
        self.assertEqual((receipt['start_beat'], receipt['resume_beat']), (2, 4))
        self.assertEqual(receipt['stop_policy'], self.policy)
        self.assertEqual(
            {item['fade_id']: (item['preview_id'], item['value']) for item in receipt['contributions']},
            {'A': (plans['A'], q(4)), 'B': (plans['B'], q(8))},
        )
        # The same request replays the original receipt; a changed request or a new id conflicts.
        self.assertEqual(self.pair(), receipt)
        self.pair({**PAIR, 'fade_ids': ['A', 'C']}, status=409)
        self.pair({**PAIR, 'pause_id': 'other'}, status=409)
        self.pair(params={'pause_id': 'missing'}, status=404)
        # Unknown issued fade is a 404, malformed fields are 400.
        self.pair({**PAIR, 'pause_id': 'p2', 'fade_ids': ['A', 'Z']}, status=404)
        self.pair({**PAIR, 'fade_ids': ['A', 'A']}, status=400)
        two = self.rig.tick(2)
        self.check_window(two)
        self.rig.call('playback', '/adjust', {**SCENE, 'level': 1})
        three = self.rig.tick(3)
        self.check_window(three, {'C': q(10)})
        self.assertEqual((three['manual_level'], three['total']), (1, q(23)))
        self.rig.reopen_playback()
        self.rig.reopen_control()
        self.assertEqual(self.pair(params={'pause_id': 'P1'}), receipt)
        self.assertEqual(self.rig.excerpt(1, 3)['frames'], [first, two, three])
        closed = self.rig.call('playback', '/close', {**SCENE, 'close_id': 'new'})
        self.assertEqual(
            [row['contributions'] for row in closed['timeline']],
            [frame['contributions'] for frame in (first, two, three)],
        )
        old = self.rig.call('playback', '/read', params={'close_id': 'old'})
        self.assertEqual([row['contributions'] for row in old['timeline']], [first['contributions']])

    def test_stop_in_window_and_late_stop(self):
        prepare(self.rig)
        self.rig.tick(1)
        pause = self.pair()
        self.rig.tick(2)
        if self.policy == 'heard':
            stop = self.rig.call('control', '/stop', STOP)
            self.assertEqual(
                (stop['status'], stop['beat'], stop['contribution'], stop['pause_id']),
                ('confirmed', 3, q(4), 'P1'),
            )
        else:
            stop = self.rig.call('control', '/stop', STOP, status=202)
            self.assertEqual(
                (stop['status'], stop['effective_beat'], stop['pause_id']),
                ('scheduled', pause['resume_beat'], 'P1'),
            )
        three = self.rig.tick(3)
        self.check_window(three)
        four = self.rig.tick(4)
        beat, value = (3, 4) if self.policy == 'heard' else (4, 8)
        self.assertEqual(parts(four), {'A': q(value), 'B': q(4)})
        self.assertEqual(sources(four)['A']['stop_id'], 'S1')
        self.assertEqual(sources(four)['B']['kind'], 'plan')
        stop = self.rig.call('control', '/stop', params={'stop_id': 'S1'})
        self.assertEqual(
            (stop['status'], stop['beat'], stop['contribution'], stop['pause_id']),
            ('confirmed', beat, q(value), 'P1'),
        )
        self.assertEqual(self.rig.call('control', '/stop', STOP), stop)
        # A fade outside the pair keeps the ordinary stop path.
        self.rig.tick(5)
        self.rig.sign('river', 'C', 5, 6, 0, 2)
        plain = self.rig.call('control', '/stop', {**SCENE, 'fade_id': 'C', 'stop_id': 'S2'})
        self.assertEqual(plain['beat'], 6)
        self.assertNotIn('pause_id', plain)

    def test_short_plan_delayed_stop_takes_zero(self):
        prepare(self.rig, short=True)
        self.rig.tick(1)
        pause = self.pair()
        self.check_window(self.rig.tick(2))
        self.rig.call('control', '/stop', STOP, status=200 if self.policy == 'heard' else 202)
        self.check_window(self.rig.tick(3))
        tail = self.rig.tick(4)
        beat, value = (3, 4) if self.policy == 'heard' else (4, 0)
        stop = self.rig.call('control', '/stop', params={'stop_id': 'S1'})
        self.assertEqual((stop['beat'], stop['contribution'], stop['pause_id']), (beat, q(value), 'P1'))
        self.assertEqual(parts(tail), {'A': q(value), 'B': q(4)})
        if self.policy == 'heard':
            self.assertEqual(parts(tail), {'A': q(4), 'B': q(4)})

    def test_stop_before_pair_blocks_pair_but_not_quota(self):
        prepare(self.rig)
        self.rig.sign('river', 'C', 3, 4, 10, 12)
        self.rig.tick(1)
        early = self.rig.call('control', '/stop', STOP)
        self.assertEqual((early['status'], early['beat'], early['contribution']), ('confirmed', 2, q(4)))
        self.assertNotIn('pause_id', early)
        self.pair(status=409)
        # A rejected attempt does not spend the once-per-rehearsal success.
        self.rig.tick(2)
        second = self.pair({**PAIR, 'pause_id': 'P2', 'fade_ids': ['B', 'C']})
        self.assertEqual(second['pause_id'], 'P2')
        self.assertEqual((second['start_beat'], second['resume_beat']), (3, 5))
        self.rig.tick(3)
        frame = self.rig.tick(4)
        self.assertEqual(parts(frame), {'A': q(4), 'B': q(6), 'C': q(10)})

    def test_pair_with_no_plan_at_first_open_beat_is_rejected(self):
        prepare(self.rig)
        self.rig.sign('river', 'C', 3, 4, 10, 12)
        self.rig.tick(1)
        self.pair({**PAIR, 'pause_id': 'early', 'fade_ids': ['A', 'C']}, status=409)
        # Nothing was recorded, so the same id may be retried once the plan has begun.
        self.rig.tick(2)
        receipt = self.pair({**PAIR, 'pause_id': 'early', 'fade_ids': ['A', 'C']})
        self.assertEqual((receipt['start_beat'], receipt['resume_beat']), (3, 5))
        self.assertEqual(parts(receipt), {'A': q(6), 'C': q(10)})
        window = self.rig.tick(3)
        self.assertEqual(parts(window), {'A': q(6), 'B': q(6), 'C': q(10)})
        self.assertEqual(sources(window)['C'], {'kind': 'pair_pause', 'pause_id': 'early'})

    def test_pair_pending_reply_is_recovered(self):
        prepare(self.rig)
        self.rig.tick(1)
        gate = self.rig.relay.intercept('POST', '/pause-pair', phase='after', drop=True)
        self.pair(status=202)  # reply is dropped on its way back to the console
        gate.wait()
        gate.release()
        # The same id and parameters re-fetch the original receipt once the desk has it.
        confirmed = self.pair()
        self.assertEqual((confirmed['status'], confirmed['start_beat']), ('confirmed', 2))
        self.rig.reopen_control()
        self.assertEqual(self.pair(params={'pause_id': 'P1'}), confirmed)


class PairPauseHeardTests(PairPauseTests):
    policy = 'heard'


class PairPauseResumeTests(PairPauseTests):
    policy = 'resume'


class PairPauseValidationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.rig = self.enterContext(RehearsalRig(directory))

    def test_unknown_rehearsal_and_fields(self):
        prepare(self.rig)
        self.rig.call('control', '/pause-pair', {**PAIR, 'rehearsal_id': 'other'}, status=404)
        self.rig.call('control', '/pause-pair', {**PAIR, 'pause_id': ''}, status=400)
        self.rig.call('control', '/pause-pair', {**PAIR, 'fade_ids': 'A'}, status=400)
        self.rig.call('control', '/pause-pair', params={'pause_id': 'nope'}, status=404)
