import argparse
import json
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue
from threading import Thread

from tests.fixture import DEADLINE, ROOT, RehearsalRig, q, sample_requests, scenario


class ProcessEndpoint:
    def __init__(self, module, db, *extra):
        argv = [sys.executable, '-B', '-m', module, '--db', str(db), '--port', '0', *extra]
        self.process = subprocess.Popen(
            argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8',
        )
        self.closed = False
        ready = Queue(maxsize=1)
        reader = Thread(target=lambda: ready.put(self.process.stdout.readline()), daemon=True)
        reader.start()
        try:
            line = ready.get(timeout=DEADLINE)
            self.url = json.loads(line)['url']
        except (Empty, ValueError, KeyError, TypeError) as exc:
            self.close()
            raise RuntimeError(f'{module} did not announce a loopback address') from exc

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=DEADLINE)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=DEADLINE)
        self.process.stdout.close()


def process_playback(db):
    return ProcessEndpoint('play.http', db)


def process_control(db, url):
    return ProcessEndpoint('planning.http', db, '--playback-url', url)


class ProcessRecoveryTests(unittest.TestCase):
    def test_two_processes_reopen_and_resume_original_stop(self):
        sample = sample_requests()
        with tempfile.TemporaryDirectory() as directory, RehearsalRig(
            directory, playback_factory=process_playback, control_factory=process_control,
        ) as rig:
            rig.open_sample()
            rig.sign_sample()
            rig.tick(1)
            before = rig.relay.intercept('POST', '/stop', phase='before', drop=True)
            before.release()
            pending = rig.call('control', '/stop', sample['stop'], status=202)
            self.assertEqual(pending, {**sample['stop'], 'status': 'pending'})
            self.assertEqual(rig.call('playback', '/stop', params={'stop_id': 'S1'}, status=404)['error'], 'STOP_NOT_FOUND')
            self.assertEqual(rig.call('control', '/stop', params={'stop_id': 'S1'}, status=202), pending)
            first_console = rig.control.process
            rig.reopen_control()
            self.assertIsNotNone(first_console.poll())
            rig.tick(2)
            after = rig.relay.intercept('POST', '/stop', phase='after', drop=True)
            with ThreadPoolExecutor(max_workers=1) as pool:
                call = pool.submit(rig.call, 'control', '/stop', sample['stop'], status=202)
                try:
                    after.wait()
                    receipt = rig.call('playback', '/stop', params={'stop_id': 'S1'})
                    self.assertEqual((receipt['beat'], receipt['contribution']), (3, q(3)))
                finally:
                    after.release()
                self.assertEqual(call.result(), pending)
            frame = rig.tick(3)
            self.assertEqual(frame['total'], q(7))
            snapshot = rig.call('playback', '/close', sample['close'])
            old_control, old_playback = rig.control.process, rig.playback.process
            rig.reopen_playback()
            rig.reopen_control()
            self.assertIsNotNone(old_control.poll())
            self.assertIsNotNone(old_playback.poll())
            self.assertEqual(rig.call('control', '/stop', params={'stop_id': 'S1'}), receipt)
            self.assertEqual(rig.call('control', '/stop', sample['stop']), receipt)
            self.assertEqual(rig.call('playback', '/read', params={'close_id': 'C1'}), snapshot)
            self.assertEqual(rig.excerpt(3, 3)['frames'], [frame])


def demo():
    sample = sample_requests()
    with tempfile.TemporaryDirectory() as directory, RehearsalRig(
        directory, playback_factory=process_playback, control_factory=process_control,
    ) as rig:
        identity = {'rehearsal_id': sample['config']['rehearsal_id']}
        rig.call('control', '/seed', identity)
        rig.call('control', '/config', sample['config'])
        seeded_again = rig.call('control', '/seed', identity)
        opening = rig.open_sample()
        issues = rig.sign_sample()
        first_frames = [rig.tick(1), rig.tick(2)]
        adjustment = rig.call('playback', '/adjust', sample['adjust'])
        first_frames.append(rig.tick(3))
        gate = rig.relay.intercept('POST', '/stop', phase='after', drop=True)
        gate.release()
        pending = rig.call('control', '/stop', sample['stop'], status=202)
        tail = [rig.tick(4), rig.tick(5)]
        note = rig.call('playback', '/mark', sample['mark'])
        excerpt = rig.call('playback', '/excerpt', params=sample['excerpt'])
        closed = rig.call('playback', '/close', sample['close'])
        rig.reopen_control()
        rig.reopen_playback()
        receipt = rig.call('control', '/stop', params={'stop_id': sample['stop']['stop_id']})
        review = rig.call('playback', '/read', params={'close_id': sample['close']['close_id']})
        expected = {**sample['stop'], 'status': 'confirmed', 'beat': 4, 'contribution': q(9, 2)}
        expected_totals = [q(21, 2), q(23, 2)]
        actual_totals = [frame['total'] for frame in tail]
        if (seeded_again != sample['config'] or receipt != expected or actual_totals != expected_totals
                or review != closed or pending['status'] != 'pending'
                or excerpt['frames'] != first_frames[1:] + tail):
            raise AssertionError('Demo did not preserve the sample rehearsal and original stop')
        scenario(
            'v6', {'config': sample['config'], 'fades': sample['fades'], 'stop': sample['stop']},
            expected, receipt, expected_totals, actual_totals,
            ['planning/stop.py', 'planning/receipts.py', 'play/holds.py', 'play/output.py', 'review/readback.py'],
            'At beat 4, A has reached 3 of 4 steps toward 6. Add B=4 then 5 and manual=2.',
        )
        print(json.dumps({
            'opening': opening, 'issues': issues, 'adjustment': adjustment, 'pending': pending,
            'receipt': receipt, 'mark': note['note'], 'excerpt': excerpt, 'review': review,
        }, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Rehearsal demo using two local service processes')
    parser.add_argument('--demo', action='store_true', required=True)
    parser.parse_args()
    demo()
