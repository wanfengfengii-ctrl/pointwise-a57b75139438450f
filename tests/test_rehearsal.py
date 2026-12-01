import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from tests.fixture import RehearsalRig, issue_request, q, sample_requests, scenario


def parts(frame):
    return {row['fade_id']: row['value'] for row in frame['contributions']}


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.rig = self.enterContext(RehearsalRig(directory))
        self.sample = sample_requests()

    def test_stop_one_fade_and_adjust(self):
        self.rig.open_sample()
        a, b = self.rig.sign_sample()
        one = self.rig.tick(1)
        two = self.rig.tick(2)
        self.assertEqual(self.rig.call('playback', '/adjust', {
            'rehearsal_id': 'foreign', 'level': 20,
        }, status=404)['error'], 'REHEARSAL_NOT_OPEN')
        manual = self.rig.call('playback', '/adjust', self.sample['adjust'])
        self.assertEqual(manual['effective_beat'], 3)
        self.assertEqual(self.rig.tick(3)['total'], q(8))
        receipt = self.rig.call('control', '/stop', self.sample['stop'])
        expected = {**self.sample['stop'], 'status': 'confirmed', 'beat': 4, 'contribution': q(9, 2)}
        self.assertEqual(receipt, expected)
        four = self.rig.tick(4)
        five = self.rig.tick(5)
        self.assertEqual(four['total'], q(21, 2))
        self.assertEqual(five['total'], q(23, 2))
        self.assertEqual(parts(five), {'A': q(9, 2), 'B': q(5)})
        self.assertEqual(five['manual_level'], 2)
        self.assertEqual(five['manual_source']['adjustment_id'], manual['adjustment_id'])
        self.assertEqual(five['contributions'][0], {
            'fade_id': 'A', 'preview_id': a['preview_id'], 'value': q(9, 2),
            'source': {'kind': 'hold', 'stop_id': receipt['stop_id'], 'beat': 4},
        })
        self.assertEqual(five['contributions'][1]['preview_id'], b['preview_id'])
        self.assertEqual(self.rig.excerpt(1, 2)['frames'], [one, two])
        self.rig.tick(6)
        seven = self.rig.tick(7)
        self.assertEqual(parts(seven), {'A': q(9, 2)})
        self.assertEqual(seven['total'], q(13, 2))
        scenario(
            'v5', {'fades': self.sample['fades'], 'stop': self.sample['stop'], 'adjust': self.sample['adjust']},
            expected, receipt, [q(21, 2), q(23, 2)], [four['total'], five['total']],
            ['planning/stop.py', 'play/holds.py', 'play/levels.py', 'play/mix.py', 'play/output.py'],
            'A is 9/2 at beat 4 and then holds. B is 4 and 5 at beats 4 and 5; local adjustment is 2.',
        )

    def test_same_total_target(self):
        cases = [((6, 10), (2, 6), 6, 10), ((2, 14), (6, 2), 2, 6)]
        for a, b, hold, next_total in cases:
            with self.subTest(a=a, b=b), tempfile.TemporaryDirectory() as directory:
                with RehearsalRig(directory) as rig:
                    rig.call('control', '/open', {**self.sample['config'], 'initial_level': 0})
                    rig.sign('river', 'A', 4, 6, *a)
                    rig.sign('river', 'B', 4, 6, *b)
                    for beat in (1, 2, 3):
                        self.assertEqual(rig.tick(beat)['total'], q(0))
                    receipt = rig.call('control', '/stop', self.sample['stop'])
                    self.assertEqual((receipt['beat'], receipt['contribution']), (4, q(hold)))
                    self.assertEqual(rig.tick(4)['total'], q(8))
                    five = rig.tick(5)
                    self.assertEqual(parts(five), {'A': q(hold), 'B': q(4)})
                    self.assertEqual(five['total'], q(next_total))
                    self.assertEqual(rig.call('control', '/stop', params={'stop_id': receipt['stop_id']}), receipt)

    def test_late_target_delivery_keeps_hold(self):
        rig = self.rig
        rig.call('control', '/open', {**self.sample['config'], 'initial_level': 0})
        a = rig.sign('river', 'A', 4, 6, 6, 10)
        rig.sign('river', 'B', 4, 6, 2, 6)
        for beat in (1, 2, 3):
            rig.tick(beat)
        old = rig.relay.intercept('POST', '/issue', phase='before')
        reply = rig.relay.intercept('POST', '/stop', phase='after', drop=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            late_issue = pool.submit(rig.call, 'control', '/issue', issue_request(a, 'A'))
            try:
                old.wait()
                stop = pool.submit(rig.call, 'control', '/stop', self.sample['stop'], status=202)
                reply.wait()
                original = rig.call('playback', '/stop', params={'stop_id': 'S1'})
                self.assertEqual((original['beat'], original['contribution']), (4, q(6)))
                old.release()
                self.assertEqual(late_issue.result(), a)
                manual = rig.call('playback', '/adjust', {'rehearsal_id': 'river', 'level': 1})
                self.assertEqual(manual['effective_beat'], 4)
                four, five = rig.tick(4), rig.tick(5)
                self.assertEqual(four['total'], q(9))
                self.assertEqual(five['total'], q(11))
                self.assertEqual(parts(five), {'A': q(6), 'B': q(4)})
                self.assertEqual(five['contributions'][0]['source'], {'kind': 'hold', 'stop_id': 'S1', 'beat': 4})
            finally:
                old.release()
                reply.release()
            self.assertEqual(stop.result()['status'], 'pending')
        rig.reopen_control()
        self.assertEqual(rig.call('control', '/stop', params={'stop_id': 'S1'}), original)
        frozen = rig.call('playback', '/close', self.sample['close'])
        self.assertEqual(frozen['timeline'][4]['contributions'], five['contributions'])
        self.assertEqual(frozen['timeline'][4]['manual_level'], 1)

    def test_stop_receipt_reopen(self):
        self.rig.open_sample()
        self.rig.sign_sample()
        for beat in (1, 2, 3):
            self.rig.tick(beat)
        hold = self.rig.relay.intercept('POST', '/stop', phase='after', drop=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.rig.call, 'control', '/stop', self.sample['stop'], status=202)
            try:
                hold.wait()
                peer = self.rig.call('playback', '/stop', params={'stop_id': 'S1'})
                self.assertEqual((peer['beat'], peer['contribution']), (4, q(9, 2)))
            finally:
                hold.release()
            pending = future.result()
        self.assertEqual(pending, {**self.sample['stop'], 'status': 'pending'})
        self.rig.reopen_control()
        query_drop = self.rig.relay.intercept('GET', '/stop', phase='before', drop=True)
        query_drop.release()
        self.assertEqual(self.rig.call('control', '/stop', params={'stop_id': 'S1'}, status=202), pending)
        confirmed = self.rig.call('control', '/stop', params={'stop_id': 'S1'})
        self.assertEqual(confirmed, peer)
        fourth = self.rig.tick(4)
        previous = self.rig.excerpt(1, 4)
        self.assertEqual(self.rig.call('control', '/stop', self.sample['stop']), confirmed)
        conflict = self.rig.call('control', '/stop', {**self.sample['stop'], 'fade_id': 'B'}, status=409)
        self.assertEqual(conflict['error'], 'STOP_CONFLICT')
        self.assertEqual(self.rig.excerpt(1, 4), previous)
        self.assertEqual(self.rig.excerpt(1, 5, status=409)['error'], 'INCOMPLETE_EXCERPT')
        self.assertEqual(fourth['contributions'][0]['source']['stop_id'], confirmed['stop_id'])

    def test_tick_wins_when_stop_is_still_in_transit(self):
        self.rig.open_sample()
        self.rig.sign('river', 'A', 4, 6, 6, 10)
        for beat in (1, 2, 3):
            self.rig.tick(beat)
        early = self.rig.relay.intercept('POST', '/stop', phase='before')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.rig.call, 'control', '/stop', self.sample['stop'])
            try:
                early.wait()
                four = self.rig.tick(4)
                self.assertEqual(parts(four), {'A': q(6)})
                self.assertEqual(four['contributions'][0]['source'], {'kind': 'plan'})
            finally:
                early.release()
            receipt = future.result()
        self.assertEqual((receipt['beat'], receipt['contribution']), (5, q(8)))
        self.assertEqual(parts(self.rig.tick(5)), {'A': q(8)})
        self.assertEqual(self.rig.excerpt(4, 4)['frames'], [four])

    def test_single_fade_finishes_with_latest_manual_level(self):
        self.rig.open_sample()
        self.rig.sign('river', 'A', 1, 3, 2, 3)
        first = self.rig.tick(1)
        self.assertEqual(first['total'], q(3))
        for level in (6, -1):
            adjust = self.rig.call('playback', '/adjust', {'rehearsal_id': 'river', 'level': level})
            self.assertEqual(adjust['effective_beat'], 2)
        second = self.rig.tick(2)
        self.assertEqual(parts(second), {'A': q(5, 2)})
        self.assertEqual(second['total'], q(3, 2))
        self.assertEqual(second['manual_source']['adjustment_id'], adjust['adjustment_id'])
        self.assertEqual(self.rig.tick(3)['total'], q(2))
        fourth = self.rig.tick(4)
        self.assertEqual((fourth['total'], fourth['contributions']), (q(-1), []))
        self.assertEqual(self.rig.excerpt(1, 1)['frames'], [first])

    def test_mark_only_emitted_frame(self):
        self.rig.open_sample()
        self.rig.sign_sample()
        first = self.rig.tick(1)
        future = self.rig.call('playback', '/mark', {
            'rehearsal_id': 'river', 'beat': 6, 'text': '尚未听到',
        }, status=404)
        self.assertEqual(future['error'], 'FRAME_NOT_FOUND')
        unknown = self.rig.call('playback', '/mark', {
            'rehearsal_id': 'other', 'beat': 1, 'text': '别场',
        }, status=404)
        self.assertEqual(unknown['error'], 'FRAME_NOT_FOUND')
        ids = []
        for text in ('片头可辨', '开场平稳'):
            result = self.rig.call('playback', '/mark', {'rehearsal_id': 'river', 'beat': 1, 'text': text})
            self.assertEqual(result['frame'], first)
            ids.append(result['note']['note_id'])
        review = self.rig.call('playback', '/close', self.sample['close'])
        self.assertEqual(len(review['timeline']), 1)
        notes = review['timeline'][0]['notes']
        self.assertEqual([note['text'] for note in notes], ['片头可辨', '开场平稳'])
        self.assertEqual([note['note_id'] for note in notes], ids)
        self.assertTrue(all(note['anchor'] == {'rehearsal_id': 'river', 'beat': 1} for note in notes))
