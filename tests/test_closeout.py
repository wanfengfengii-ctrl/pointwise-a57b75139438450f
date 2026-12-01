import tempfile
import unittest

from tests.fixture import RehearsalRig, q, sample_requests, scenario


class CloseoutTests(unittest.TestCase):
    def test_excerpt_and_frozen_review(self):
        sample = sample_requests()
        with tempfile.TemporaryDirectory() as directory, RehearsalRig(directory) as rig:
            rig.open_sample()
            rig.sign_sample()
            frames = [rig.tick(1), rig.tick(2)]
            rig.call('playback', '/adjust', sample['adjust'])
            frames.append(rig.tick(3))
            stop = rig.call('control', '/stop', sample['stop'])
            frames.extend([rig.tick(4), rig.tick(5)])
            note = rig.call('playback', '/mark', sample['mark'])
            excerpt = rig.call('playback', '/excerpt', params=sample['excerpt'])
            self.assertEqual(excerpt['frames'], frames[1:])
            self.assertEqual(rig.excerpt(4, 2, status=400)['error'], 'REVERSED_SPAN')
            self.assertEqual(rig.excerpt(2, 6, status=409)['error'], 'INCOMPLETE_EXCERPT')
            closed = rig.call('playback', '/close', sample['close'])
            observed_totals = [row['total'] for row in closed['timeline']]
            expected_totals = [q(1), q(9, 2), q(8), q(21, 2), q(23, 2)]
            self.assertEqual(observed_totals, expected_totals)
            self.assertEqual(closed['opening'], sample['config'])
            for index, evidence in enumerate(closed['timeline']):
                self.assertEqual({key: value for key, value in evidence.items() if key != 'notes'}, frames[index])
            evidence = closed['timeline'][3]
            self.assertEqual(evidence['notes'], [{
                'note_id': note['note']['note_id'], 'text': sample['mark']['text'],
                'anchor': {'rehearsal_id': 'river', 'beat': 4},
            }])
            self.assertEqual(evidence['contributions'][0]['source'], {'kind': 'hold', 'stop_id': 'S1', 'beat': 4})
            self.assertEqual(evidence['contributions'][0]['value'], stop['contribution'])
            rig.call('playback', '/mark', {**sample['mark'], 'text': '结册后补记'})
            rig.reopen_playback()
            rig.reopen_control()
            self.assertEqual(rig.call('playback', '/close', sample['close']), closed)
            replay = rig.call('playback', '/read', params={'close_id': sample['close']['close_id']})
            self.assertEqual(replay, closed)
            self.assertEqual(rig.call('control', '/stop', params={'stop_id': 'S1'}), stop)
            early = rig.call('playback', '/close', {**sample['close'], 'rehearsal_id': 'other'}, status=409)
            self.assertEqual(early['error'], 'CLOSE_CONFLICT')
            missing = rig.call('playback', '/read', params={'close_id': 'missing'}, status=404)
            self.assertEqual(missing['error'], 'CLOSE_NOT_FOUND')
            fresh = rig.call('playback', '/close', {**sample['close'], 'close_id': 'C2'})
            self.assertEqual([item['text'] for item in fresh['timeline'][3]['notes']], ['桥边对白可辨', '结册后补记'])
            scenario(
                'v8', {'excerpt': sample['excerpt'], 'mark': sample['mark'], 'close': sample['close']},
                expected_totals[1:], [frame['total'] for frame in excerpt['frames']],
                [sample['mark']['text']], [item['text'] for item in replay['timeline'][3]['notes']],
                ['desk/listenback.py', 'desk/markers.py', 'review/close.py', 'review/timeline.py', 'review/readback.py'],
                'Compute beats 2–5 from the sample curves, manual adjustment, and A held at 9/2. Only the first note existed at close.',
            )
